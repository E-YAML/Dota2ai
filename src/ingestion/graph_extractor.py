"""Offline LLM-assisted Patch-to-Graph extractor (runs once per new patch).

Converts unstructured patch notes into validated Pydantic graph edges
(Ability<->Ability interactions, Item/Ability<->Mechanic rules, Removed features)
that can be synced into Neo4j AuraDB or LocalGraphStore.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Optional

from pydantic import BaseModel, Field

from src.config import settings
from src.knowledge.models import PatchNote
from src.query.llm_chain import DotaLLM
from src.utils.logging import get_logger

logger = get_logger(__name__)

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL)


class ExtractedInteraction(BaseModel):
    source_ability: str
    target_ability: str
    outcome: str
    rule: str


class ExtractedMechanicEdge(BaseModel):
    source_type: str  # "Ability" | "Item" | "Hero"
    source_name: str
    rel_type: str     # "GRANTS" | "APPLIES" | "PIERCES" | "BYPASSES" | "DISPELS" | "SYNERGIZES_WITH" | "COUNTERS"
    target_type: str  # "Mechanic" | "Hero"
    target_name: str
    detail: str


class ExtractedRemovedFeature(BaseModel):
    feature_name: str
    summary: str


class ExtractedGraphUpdates(BaseModel):
    patch_version: str
    interactions: list[ExtractedInteraction] = Field(default_factory=list)
    mechanic_edges: list[ExtractedMechanicEdge] = Field(default_factory=list)
    removed_features: list[ExtractedRemovedFeature] = Field(default_factory=list)


EXTRACTION_PROMPT_TEMPLATE = """You are a Dota 2 mechanics data engineer.
Extract ONLY explicit, verifiable mechanic changes, ability interactions, item synergies/counters,
and removed game features from the patch notes below for Patch {patch_version}.

Return ONLY valid JSON matching this schema (no markdown commentary):
{{
  "patch_version": "{patch_version}",
  "interactions": [
    {{"source_ability": "Ability Name", "target_ability": "Other Ability", "outcome": "short_code", "rule": "Concise explanation"}}
  ],
  "mechanic_edges": [
    {{"source_type": "Ability|Item|Hero", "source_name": "Name", "rel_type": "GRANTS|APPLIES|PIERCES|BYPASSES|DISPELS|SYNERGIZES_WITH|COUNTERS", "target_type": "Mechanic|Hero", "target_name": "Name", "detail": "Concise explanation"}}
  ],
  "removed_features": [
    {{"feature_name": "System or Item Name", "summary": "What was removed and what replaced it"}}
  ]
}}

Patch Notes:
{notes_text}
"""


def parse_extracted_json(raw_text: str, patch_version: str) -> ExtractedGraphUpdates:
    """Parse LLM text output into validated ExtractedGraphUpdates."""
    cleaned = (raw_text or "").strip()
    fence_match = _JSON_FENCE_RE.search(cleaned)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        cleaned = cleaned[start : end + 1]

    data = json.loads(cleaned)
    if "patch_version" not in data:
        data["patch_version"] = patch_version
    return ExtractedGraphUpdates.model_validate(data)


class PatchGraphExtractor:
    def __init__(self, llm: Optional[DotaLLM] = None):
        self.llm = llm or DotaLLM()

    def extract_from_patch_notes(
        self,
        patch_notes: list[PatchNote],
        patch_version: str,
        cache_dir: Optional[Path] = None,
        max_notes: int = 80,
    ) -> ExtractedGraphUpdates:
        out_dir = cache_dir or settings.processed_data_dir
        out_dir.mkdir(parents=True, exist_ok=True)
        cache_file = out_dir / f"extracted_graph_{patch_version}.json"

        if cache_file.exists():
            try:
                return ExtractedGraphUpdates.model_validate_json(cache_file.read_text(encoding="utf-8"))
            except Exception:
                pass

        relevant = [p for p in patch_notes if p.patch_version == patch_version][:max_notes]
        if not relevant or not self.llm.is_available:
            return ExtractedGraphUpdates(patch_version=patch_version)

        notes_lines = [
            f"- [{p.category}] {p.target or 'general'}: {'; '.join(p.changes[:6])}"
            for p in relevant
            if p.changes
        ]
        prompt = EXTRACTION_PROMPT_TEMPLATE.format(
            patch_version=patch_version,
            notes_text="\n".join(notes_lines)[:12000],
        )

        try:
            raw = self.llm.ask("Extract structured Dota 2 graph updates as JSON.", prompt)
            extracted = parse_extracted_json(raw, patch_version)
            cache_file.write_text(extracted.model_dump_json(indent=2), encoding="utf-8")
            logger.info(
                f"Extracted graph updates for {patch_version}: "
                f"{len(extracted.interactions)} interactions, "
                f"{len(extracted.mechanic_edges)} edges, "
                f"{len(extracted.removed_features)} removed features."
            )
            return extracted
        except Exception as e:
            logger.warning(f"Graph extraction skipped for {patch_version}: {e}")
            return ExtractedGraphUpdates(patch_version=patch_version)
