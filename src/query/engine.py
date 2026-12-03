"""Main query engine — ties store, retriever, context assembler, and LLM together."""
import time
from typing import Optional

from src.knowledge.store_factory import create_graph_store, create_stores
from src.query.retriever import KnowledgeRetriever
from src.query.context_assembler import ContextAssembler
from src.query.graph_engine import LangGraphQueryRunner
from src.query.llm_chain import DotaLLM
from src.utils.logging import get_logger

logger = get_logger(__name__)


class QueryEngine:
    def __init__(self, db=None, vectors=None, graph=None, llm: Optional[DotaLLM] = None):
        logger.info("Initializing QueryEngine...")
        if db is None or vectors is None:
            default_db, default_vectors = create_stores()
            self.db = db or default_db
            self.vectors = vectors or default_vectors
        else:
            self.db = db
            self.vectors = vectors

        self.graph = graph or create_graph_store(self.db)
        self.retriever = KnowledgeRetriever(self.db, self.vectors, graph=self.graph)
        self.assembler = ContextAssembler()
        self.llm = llm or DotaLLM()
        self.runner = LangGraphQueryRunner(self.retriever, self.assembler, self.llm)
        self.last_trace: list[str] = []
        logger.info("QueryEngine initialized.")

    def set_api_key(self, api_key: str, provider: str | None = None):
        """Update or set an API key at runtime, detecting provider automatically."""
        key = api_key.strip()
        if key.startswith("gsk_") or provider == "groq":
            self.llm.groq_api_key = key
        elif key.startswith("sk-or-") or provider == "openrouter":
            self.llm.openrouter_api_key = key
        else:
            self.llm.gemini_api_key = key
            try:
                from google import genai
                self.llm.gemini_client = genai.Client(api_key=key)
            except Exception:
                pass

    @property
    def active_provider(self) -> str:
        return self.llm.active_provider_name

    def query(
        self,
        question: str,
        use_cache: bool = True,
        history: Optional[list[dict]] = None,
        session_id: Optional[str] = None,
        live_context: str = "",
    ) -> str:
        """Full pipeline: cache check -> retrieve -> assemble context -> LLM answer."""
        answer, _, _ = self.query_with_details(
            question, use_cache=use_cache, history=history, session_id=session_id, live_context=live_context
        )
        return answer

    def _log_turn(
        self,
        question: str,
        answer: str,
        patch_version: str,
        session_id: Optional[str],
        rewritten_question: Optional[str],
        confidence: str,
        from_cache: bool,
        latency_ms: int,
        trace: list[str],
    ):
        if hasattr(self.db, "log_chat"):
            try:
                self.db.log_chat(
                    question=question,
                    answer=answer,
                    patch_version=patch_version,
                    session_id=session_id,
                    rewritten_question=rewritten_question,
                    confidence=confidence,
                    provider=self.active_provider,
                    from_cache=from_cache,
                    latency_ms=latency_ms,
                    metadata={"trace": trace},
                )
            except Exception as e:
                logger.debug(f"Chat logging skipped: {e}")

    def query_with_details(
        self,
        question: str,
        use_cache: bool = True,
        history: Optional[list[dict]] = None,
        session_id: Optional[str] = None,
        live_context: str = "",
    ) -> tuple[str, str, any]:
        """Full pipeline returning (answer, assembled_context, retrieval_result)."""
        t0 = time.monotonic()
        logger.info(f"Processing detailed query: {question}")
        current_patch = ""
        try:
            current_patch = self.db.get_current_patch()
        except Exception:
            pass

        # Only serve direct cache when there is no prior multi-turn or live GSI context
        if not history and not live_context and use_cache and current_patch and hasattr(self.db, "get_cached_answer") and self.llm.is_available:
            try:
                cached = self.db.get_cached_answer(question, current_patch)
                if cached and cached.get("answer"):
                    logger.info(f"Serving cached response for patch {current_patch}")
                    latency_ms = int((time.monotonic() - t0) * 1000)
                    self._log_turn(
                        question=question,
                        answer=cached["answer"],
                        patch_version=current_patch,
                        session_id=session_id,
                        rewritten_question=question,
                        confidence="cached",
                        from_cache=True,
                        latency_ms=latency_ms,
                        trace=cached.get("metadata", {}).get("trace", []),
                    )
                    return cached["answer"], cached.get("metadata", {}).get("context", ""), None
            except Exception as e:
                logger.debug(f"Cache lookup skipped: {e}")

        state = self.runner.run(question, history=history, live_context=live_context)
        self.last_trace = state.get("trace", [])
        response = state.get("answer", "")
        context = state.get("context", "")
        result = state.get("retrieval_result")
        rewritten = state.get("question") or question
        confidence = result.confidence if result else "low"
        latency_ms = int((time.monotonic() - t0) * 1000)

        self._log_turn(
            question=question,
            answer=response,
            patch_version=current_patch,
            session_id=session_id,
            rewritten_question=rewritten,
            confidence=confidence,
            from_cache=False,
            latency_ms=latency_ms,
            trace=self.last_trace,
        )

        if use_cache and current_patch and hasattr(self.db, "set_cached_answer") and self.llm.is_available:
            try:
                is_negative = "don't have current data" in response.lower() or "do not have current data" in response.lower()
                if not response.startswith("⚠️") and not is_negative and result and result.confidence != "low":
                    self.db.set_cached_answer(
                        rewritten,
                        current_patch,
                        response,
                        metadata={
                            "confidence": result.confidence,
                            "context": context[:2000],
                            "trace": self.last_trace,
                        },
                    )
            except Exception as e:
                logger.debug(f"Cache store skipped: {e}")

        return response, context, result

    def save_feedback(self, question: str, answer: str, rating: int, comment: str = ""):
        if hasattr(self.db, "save_feedback"):
            patch = self.db.get_current_patch() if hasattr(self.db, "get_current_patch") else ""
            self.db.save_feedback(question, answer, rating=rating, patch_version=patch, comment=comment)

    def is_ready(self) -> bool:
        """Check if the engine has data and active LLM access."""
        try:
            stats = self.db.get_stats()
            has_data = stats.get('heroes', 0) > 0
            has_llm = self.llm.is_available
            return has_data and has_llm
        except Exception:
            return False

    def get_stats(self) -> dict:
        """Get database statistics."""
        try:
            return self.db.get_stats()
        except Exception:
            return {}
