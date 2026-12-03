"""LangGraph stateful hybrid RAG pipeline for Dota 2 AI Assistant."""

from __future__ import annotations

import re
from typing import Any, Optional, TypedDict

from langgraph.graph import END, StateGraph

from src.knowledge.aliases import resolve_aliases_in_text
from src.query.context_assembler import ContextAssembler
from src.query.llm_chain import DotaLLM
from src.query.retriever import KnowledgeRetriever, RetrievalResult
from src.utils.logging import get_logger

logger = get_logger(__name__)


class DotaQueryState(TypedDict, total=False):
    question: str
    normalized_question: str
    intent: str
    matched_aliases: list[str]
    retrieval_result: Any
    context: str
    retry_count: int
    needs_retry: bool
    answer: str
    confidence: str
    current_patch: str
    trace: list[str]


def classify_intent(question: str) -> str:
    q = question.lower()
    if any(k in q for k in ("facet", "facets", "removed")):
        return "removed_feature"
    if any(k in q for k in ("patch", "changed", "nerf", "buff", "rework", "7.4")):
        return "patch_diff"
    if any(k in q for k in ("purpose", "why buy", "should i buy", "build", "item for", "aghanim", "agahnim", "aghs", "shard")):
        return "item_purpose"
    if any(k in q for k in ("happens when", "interact", "pierce", "kill through", "dispel", "vs", "against", "ult")):
        return "interaction"
    return "general"


class LangGraphQueryRunner:
    """Orchestrates normalize -> retrieve -> grade -> (optional retry) -> assemble -> synthesize."""

    def __init__(
        self,
        retriever: KnowledgeRetriever,
        assembler: ContextAssembler,
        llm: DotaLLM,
    ):
        self.retriever = retriever
        self.assembler = assembler
        self.llm = llm
        self.graph = self._build_graph()

    def _normalize_node(self, state: DotaQueryState) -> dict:
        question = state["question"]
        intent = classify_intent(question)

        aliases = resolve_aliases_in_text(question)
        canonical_terms = [a.canonical_name for a in aliases]

        # Optional fast LLM entity normalization for heavy typos/slang when Groq is available
        if hasattr(self.llm, "ask_fast") and getattr(self.llm, "is_available", False):
            try:
                raw_entities = self.llm.ask_fast(
                    "Extract canonical Dota 2 hero, item, and ability names mentioned (even with typos or slang). "
                    "Return ONLY a comma-separated list of official English names, or NONE.",
                    question,
                    max_tokens=80,
                )
                if isinstance(raw_entities, str) and raw_entities and "NONE" not in raw_entities.upper():
                    for part in raw_entities.split(","):
                        cleaned = part.strip().strip(".\"'")
                        if cleaned and len(cleaned) >= 2 and cleaned not in canonical_terms:
                            canonical_terms.append(cleaned)
            except Exception:
                pass

        expanded = question
        if canonical_terms:
            missing = [c for c in canonical_terms if c.lower() not in question.lower()]
            if missing:
                expanded = f"{question} ({', '.join(missing)})"

        trace = list(state.get("trace", []))
        trace.append(f"normalize: intent={intent}, entities={canonical_terms}")
        return {
            "normalized_question": expanded,
            "intent": intent,
            "matched_aliases": canonical_terms,
            "retry_count": 0,
            "needs_retry": False,
            "trace": trace,
        }

    def _retrieve_node(self, state: DotaQueryState) -> dict:
        query_text = state.get("normalized_question") or state["question"]
        result = self.retriever.retrieve(query_text)

        # If patch_diff intent, enrich from structured DB patch notes (matching requested version if present)
        if state.get("intent") == "patch_diff" and hasattr(self.retriever.db, "get_patch_notes"):
            try:
                ver_match = re.search(r"\b(\d+\.\d+[a-z]?)\b", state["question"].lower())
                target_ver = ver_match.group(1) if ver_match else result.current_patch
                patch_notes = self.retriever.db.get_patch_notes(target_ver)
                for p in patch_notes[:25]:
                    summary = f"Patch {p.patch_version} - {p.category} - {p.target or 'general'}: {'; '.join(p.changes[:4])}"
                    if summary not in result.patch_docs:
                        result.patch_docs.append(summary)
            except Exception:
                pass

        trace = list(state.get("trace", []))
        trace.append(
            f"retrieve(attempt={state.get('retry_count', 0) + 1}): "
            f"heroes={len(result.heroes)}, items={len(result.items)}, "
            f"graph_facts={len(result.graph_facts)}, confidence={result.confidence}"
        )
        return {
            "retrieval_result": result,
            "confidence": result.confidence,
            "current_patch": result.current_patch,
            "trace": trace,
        }

    def _grade_node(self, state: DotaQueryState) -> dict:
        result: Optional[RetrievalResult] = state.get("retrieval_result")
        retry_count = state.get("retry_count", 0)
        trace = list(state.get("trace", []))

        low_grounding = result is None or (
            result.confidence == "low"
            and len(result.graph_facts) == 0
            and len(result.mechanic_docs) == 0
            and len(result.patch_docs) == 0
        )

        if low_grounding and retry_count < 1:
            cleaned = re.sub(r"[^a-zA-Z0-9\s']", " ", state["question"]).strip()
            broadened = f"{cleaned} dota 2 mechanics patch".strip()
            trace.append("grade: low grounding -> triggering broadened retry")
            return {
                "needs_retry": True,
                "retry_count": retry_count + 1,
                "normalized_question": broadened,
                "trace": trace,
            }

        trace.append(f"grade: accepted (confidence={state.get('confidence', 'unknown')})")
        return {"needs_retry": False, "trace": trace}

    @staticmethod
    def _route_after_grade(state: DotaQueryState) -> str:
        return "retry" if state.get("needs_retry") else "assemble"

    def _assemble_node(self, state: DotaQueryState) -> dict:
        result: RetrievalResult = state["retrieval_result"]
        context = self.assembler.assemble(result, state["question"])
        trace = list(state.get("trace", []))
        trace.append(f"assemble: context_chars={len(context)}")
        return {"context": context, "trace": trace}

    def _synthesize_node(self, state: DotaQueryState) -> dict:
        answer = self.llm.ask(state["question"], state["context"])
        trace = list(state.get("trace", []))
        trace.append(f"synthesize: provider={self.llm.active_provider_name}")
        return {"answer": answer, "trace": trace}

    def _build_graph(self):
        builder = StateGraph(DotaQueryState)
        builder.add_node("normalize", self._normalize_node)
        builder.add_node("retrieve", self._retrieve_node)
        builder.add_node("grade", self._grade_node)
        builder.add_node("assemble", self._assemble_node)
        builder.add_node("synthesize", self._synthesize_node)

        builder.set_entry_point("normalize")
        builder.add_edge("normalize", "retrieve")
        builder.add_edge("retrieve", "grade")
        builder.add_conditional_edges(
            "grade",
            self._route_after_grade,
            {
                "retry": "retrieve",
                "assemble": "assemble",
            },
        )
        builder.add_edge("assemble", "synthesize")
        builder.add_edge("synthesize", END)
        return builder.compile()

    def run(self, question: str) -> DotaQueryState:
        return self.graph.invoke({"question": question, "trace": []})
