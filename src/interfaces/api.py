"""FastAPI backend for Dota 2 AI Assistant (V2).

Designed for free-tier cloud hosting (GCP Cloud Run / e2-micro) and
multi-client access (Streamlit Cloud, Vercel Next.js, or future Discord bots).
"""

from __future__ import annotations

import os
import time
from collections import defaultdict, deque
from datetime import datetime, timezone
from typing import Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from src.config import settings
from src.interfaces.gsi import GSIManager, generate_gsi_cfg
from src.interfaces.mcp import handle_mcp_request
from src.query.engine import QueryEngine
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

    state = {"engine": engine, "gsi": GSIManager()}

    def get_engine() -> QueryEngine:
        if state["engine"] is None:
            state["engine"] = QueryEngine()
        return state["engine"]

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
        return {"status": "ok", "active": live.active, "hero": live.hero_name, "clock": live.clock_display}

    @app.get("/gsi")
    def get_gsi_state():
        return state["gsi"].get_state()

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
