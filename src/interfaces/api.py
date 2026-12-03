"""FastAPI backend for Dota 2 AI Assistant (V2).

Designed for free-tier cloud hosting (GCP Cloud Run / e2-micro) and
multi-client access (Streamlit Cloud, Vercel Next.js, or future Discord bots).
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from collections import defaultdict, deque
from datetime import datetime, timezone
from typing import Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field

from src.config import settings
from src.ingestion.opendota import OpenDotaClient
from src.interfaces.gsi import GSIManager, generate_gsi_cfg
from src.interfaces.live_coach_ui import get_live_coach_html
from src.interfaces.mcp import handle_mcp_request
from src.query.engine import QueryEngine
from src.query.live_coach import CoachDecision, LiveCoach
from src.utils.logging import get_logger

logger = get_logger(__name__)


def _clean_access_key(raw: str | None) -> Optional[str]:
    if not raw:
        return None
    k = raw.strip()
    if not k or k.startswith("optional_") or k.startswith("your_"):
        return None
    return k


class ChatRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=1000)
    use_cache: bool = True
    use_live_gsi: bool = True
    history: list[dict] = Field(default_factory=list)
    session_id: Optional[str] = None


class ChatResponse(BaseModel):
    answer: str
    current_patch: str = ""
    confidence: str = "low"
    graph_facts: list[str] = Field(default_factory=list)
    trace: list[str] = Field(default_factory=list)
    context: str = ""
    provider: str = ""


class FeedbackRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=1000)
    answer: str = Field(..., min_length=1, max_length=8000)
    rating: int = Field(..., ge=-1, le=1)
    comment: str = Field(default="", max_length=1000)


class SlidingWindowRateLimiter:
    """In-memory per-client rate limiter to protect Groq free-tier TPM/RPM."""

    def __init__(self, max_per_minute: int = 20):
        self.max_per_minute = max(1, max_per_minute)
        self._buckets: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, client_id: str) -> bool:
        now = time.monotonic()
        cutoff = now - 60.0
        bucket = self._buckets[client_id]
        while bucket and bucket[0] < cutoff:
            bucket.popleft()
        if len(bucket) >= self.max_per_minute:
            return False
        bucket.append(now)
        return True


class DailyQuotaGuard:
    """Global daily request cap to protect free-tier Groq/Gemini quotas."""

    def __init__(self, max_per_day: int = 500):
        self.max_per_day = max(1, max_per_day)
        self._day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        self._count = 0

    def _rollover_if_needed(self):
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if today != self._day:
            self._day = today
            self._count = 0

    @property
    def used(self) -> int:
        self._rollover_if_needed()
        return self._count

    def allow(self) -> bool:
        self._rollover_if_needed()
        if self._count >= self.max_per_day:
            return False
        self._count += 1
        return True


class MatchupRequest(BaseModel):
    enemy_heroes: Optional[list[str]] = Field(default=None, max_length=5)
    role: Optional[str] = None
    lane: Optional[str] = None
    game_mode: Optional[str] = None


class PostMatchReviewRequest(BaseModel):
    match_id: int = Field(..., gt=0)


def create_app(
    engine: Optional[QueryEngine] = None,
    access_key: Optional[str] = None,
    rate_limit_per_min: Optional[int] = None,
    daily_query_limit: Optional[int] = None,
) -> FastAPI:
    app = FastAPI(
        title="Dota 2 AI Assistant API",
        version="2.0.0",
        description="Patch-aware Dota 2 mechanics, items, and GraphRAG assistant.",
    )

    cors_raw = os.getenv("CORS_ORIGINS", "*")
    allow_origins = [o.strip() for o in cors_raw.split(",") if o.strip()] or ["*"]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=allow_origins,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    configured_key = _clean_access_key(
        access_key if access_key is not None else (getattr(settings, "app_access_key", None) or os.getenv("APP_ACCESS_KEY"))
    )
    limit = rate_limit_per_min if rate_limit_per_min is not None else int(getattr(settings, "rate_limit_per_min", 20))
    daily_cap = daily_query_limit if daily_query_limit is not None else int(getattr(settings, "daily_query_limit", 500))
    limiter = SlidingWindowRateLimiter(max_per_minute=limit)
    quota_guard = DailyQuotaGuard(max_per_day=daily_cap)

    state = {
        "engine": engine,
        "gsi": GSIManager(),
        "coach": None,
        "decision": CoachDecision(),
        "sse_subscribers": set(),
    }

    def get_engine() -> QueryEngine:
        if state["engine"] is None:
            state["engine"] = QueryEngine()
        return state["engine"]

    def get_coach() -> LiveCoach:
        if state["coach"] is None:
            eng = get_engine()
            state["coach"] = LiveCoach(
                llm=getattr(eng, "llm", None),
                graph=getattr(eng, "graph", None),
                opendota=OpenDotaClient(),
            )
        return state["coach"]

    def _build_sse_payload() -> str:
        live = state["gsi"].get_state()
        decision: CoachDecision = state["decision"]
        return json.dumps(
            {
                "state": live.model_dump(),
                "decision": decision.model_dump(),
                "events": [e.model_dump() for e in state["gsi"].get_last_events()],
            }
        )

    def _broadcast_sse() -> None:
        if not state["sse_subscribers"]:
            return
        payload_str = _build_sse_payload()
        for q in list(state["sse_subscribers"]):
            try:
                if q.full():
                    q.get_nowait()
                q.put_nowait(payload_str)
            except Exception:
                pass

    def verify_access(
        request: Request,
        x_api_key: Optional[str] = Header(default=None, alias="X-API-Key"),
    ):
        if configured_key and x_api_key != configured_key:
            raise HTTPException(status_code=401, detail="Invalid or missing X-API-Key.")
        client_ip = request.client.host if request.client else "unknown"
        if not limiter.allow(client_ip):
            raise HTTPException(status_code=429, detail="Rate limit exceeded. Please wait a minute.")
        if not quota_guard.allow():
            raise HTTPException(status_code=429, detail="Global daily quota reached. Try again tomorrow.")

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/status")
    def status(eng: QueryEngine = Depends(get_engine)):
        stats = eng.get_stats()
        graph_backend = "neo4j" if eng.graph.__class__.__name__ == "Neo4jGraphStore" else "local"
        return {
            **stats,
            "graph_backend": graph_backend,
            "provider": eng.active_provider,
            "ready": eng.is_ready(),
            "daily_requests_used": quota_guard.used,
            "daily_requests_limit": quota_guard.max_per_day,
        }

    @app.post("/chat", response_model=ChatResponse, dependencies=[Depends(verify_access)])
    def chat(req: ChatRequest, eng: QueryEngine = Depends(get_engine)):
        live_ctx = state["gsi"].format_context() if req.use_live_gsi else ""
        answer, context, result = eng.query_with_details(
            req.question,
            use_cache=req.use_cache,
            history=req.history,
            session_id=req.session_id,
            live_context=live_ctx,
        )
        stats = eng.get_stats()
        current_patch = (result.current_patch if result and result.current_patch else stats.get("current_patch", ""))
        return ChatResponse(
            answer=answer,
            current_patch=current_patch,
            confidence=result.confidence if result else "cached",
            graph_facts=result.graph_facts if result else [],
            trace=list(getattr(eng, "last_trace", [])),
            context=context,
            provider=eng.active_provider,
        )

    @app.post("/gsi")
    def receive_gsi(payload: dict):
        if configured_key:
            auth_token = (payload.get("auth") or {}).get("token")
            if auth_token != configured_key:
                raise HTTPException(status_code=401, detail="Invalid GSI auth token.")
        live = state["gsi"].update(payload)
        events = state["gsi"].get_last_events()
        decision = get_coach().evaluate(live, events)
        state["decision"] = decision
        _broadcast_sse()
        return {
            "status": "ok",
            "active": live.active,
            "hero": live.hero_name,
            "clock": live.clock_display,
            "silent": decision.silent,
            "suggestions_count": len(decision.suggestions),
        }

    @app.get("/gsi")
    def get_gsi_state():
        return state["gsi"].get_state()

    @app.post("/gsi/matchup")
    def set_gsi_matchup(req: MatchupRequest):
        heroes = (
            state["gsi"].set_enemy_heroes(req.enemy_heroes)
            if req.enemy_heroes is not None
            else state["gsi"].get_state().enemy_heroes
        )
        player_ctx = state["gsi"].set_player_context(
            role=req.role,
            lane=req.lane,
            game_mode=req.game_mode,
        )
        live = state["gsi"].get_state()
        if live.active:
            state["decision"] = get_coach().evaluate(live, [])
        _broadcast_sse()
        return {
            "status": "ok",
            "enemy_heroes": heroes,
            "player_context": player_ctx,
            "decision": state["decision"].model_dump(),
        }

    @app.get("/gsi/suggestions")
    def get_gsi_suggestions():
        return state["decision"]

    @app.get("/gsi/summary")
    def get_gsi_summary():
        return get_coach().get_post_game_summary()

    @app.post("/gsi/review")
    def post_match_review(req: PostMatchReviewRequest):
        coach = get_coach()
        summary = coach.get_post_game_summary()
        od = getattr(coach, "opendota", None) or OpenDotaClient()
        evidence = od.fetch_match_evidence(req.match_id)

        takeaway = ""
        llm = getattr(coach, "llm", None)
        if evidence and llm and getattr(llm, "is_available", False) and hasattr(llm, "ask_fast"):
            try:
                takeaway = llm.ask_fast(
                    "You are a Dota 2 post-match coach. Give 3 concise bullet takeaways comparing live coaching compliance vs actual match stats.",
                    f"Coach Summary: {json.dumps(summary)}\nMatch Evidence:\n{evidence[:2000]}",
                    max_tokens=220,
                )
            except Exception as e:
                logger.warning(f"Post-match review LLM failed: {e}")

        return {
            "status": "ok",
            "match_id": req.match_id,
            "coach_summary": summary,
            "match_evidence": evidence,
            "takeaway": takeaway,
        }

    @app.get("/gsi/stream")
    async def stream_gsi(request: Request):
        queue: asyncio.Queue[str] = asyncio.Queue(maxsize=10)
        state["sse_subscribers"].add(queue)

        async def event_generator():
            try:
                yield f"data: {_build_sse_payload()}\n\n"
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        msg = await asyncio.wait_for(queue.get(), timeout=15.0)
                        yield f"data: {msg}\n\n"
                    except asyncio.TimeoutError:
                        yield ": keepalive\n\n"
            finally:
                state["sse_subscribers"].discard(queue)

        return StreamingResponse(event_generator(), media_type="text/event-stream")

    @app.get("/coach", response_class=HTMLResponse)
    def live_coach_dashboard():
        return HTMLResponse(content=get_live_coach_html())

    @app.get("/gsi/config", response_class=PlainTextResponse)
    def download_gsi_config(request: Request):
        uri = str(request.url_for("receive_gsi"))
        return generate_gsi_cfg(uri=uri, token=configured_key)

    @app.post("/mcp", dependencies=[Depends(verify_access)])
    def mcp_endpoint(payload: dict, eng: QueryEngine = Depends(get_engine)):
        return handle_mcp_request(payload, eng)

    @app.post("/feedback", dependencies=[Depends(verify_access)])
    def feedback(req: FeedbackRequest, eng: QueryEngine = Depends(get_engine)):
        eng.save_feedback(req.question, req.answer, rating=req.rating, comment=req.comment)
        return {"status": "saved"}

    return app


app = create_app()
