"""Builds comprehensive Dota 2 world, map, creep, economy, and combat mechanics docs."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from src.config import settings


def load_world_mechanics_docs(
    raw_dir: Optional[Path] = None,
    dotaconstants_dir: Optional[Path] = None,
) -> list[dict]:
    """Load curated world/map/creeps/combat docs + dynamic dotaconstants tables (XP, Ancients, Neutrals)."""
    rdir = raw_dir or settings.raw_data_dir
    dc_dir = dotaconstants_dir or settings.dotaconstants_dir
    docs: list[dict] = []

    for filename in ("mechanics.json", "world_mechanics.json"):
        p = rdir / filename
        if p.exists():
            try:
                loaded = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(loaded, list):
                    docs.extend(loaded)
            except Exception:
                pass

    build_dir = dc_dir / "build"
    if not build_dir.exists():
        build_dir = dc_dir / "json"

    # Dynamic XP table up to Level 30 from dotaconstants/xp_level.json
    xp_file = build_dir / "xp_level.json"
    if xp_file.exists():
        try:
            xp_list = json.loads(xp_file.read_text(encoding="utf-8"))
            if isinstance(xp_list, list) and len(xp_list) >= 30:
                samples = ", ".join(f"Lv{lvl}={xp_list[lvl - 1]}" for lvl in (1, 6, 10, 15, 20, 25, 30))
                docs.append(
                    {
                        "title": "Hero Experience (XP) & Leveling Table",
                        "category": "economy",
                        "content": (
                            f"Hero XP & Leveling: Heroes scale from Level 1 to Level 30. "
                            f"Total cumulative XP milestones: {samples}. "
                            f"At Level 30, all remaining unchosen talents from Levels 10, 15, 20, and 25 unlock automatically."
                        ),
                    }
                )
        except Exception:
            pass

    # Dynamic Ancient creeps & Neutral abilities from dotaconstants
    anc_file = build_dir / "ancients.json"
    neut_file = build_dir / "neutral_abilities.json"
    if anc_file.exists() or neut_file.exists():
        try:
            anc_names = []
            if anc_file.exists():
                anc_raw = json.loads(anc_file.read_text(encoding="utf-8"))
                if isinstance(anc_raw, dict):
                    anc_names = [k.replace("npc_dota_neutral_", "").replace("_", " ").title() for k in anc_raw.keys()]
            neut_names = []
            if neut_file.exists():
                neut_raw = json.loads(neut_file.read_text(encoding="utf-8"))
                if isinstance(neut_raw, dict):
                    neut_names = [k.replace("_", " ").title() for k in list(neut_raw.keys())[:20]]
            docs.append(
                {
                    "title": "Ancient Creeps & Neutral Creep Abilities",
                    "category": "creeps",
                    "content": (
                        f"Ancient Creeps: {', '.join(anc_names[:12])}. "
                        f"Notable Neutral Creep Abilities (usable by Chen, Enchantress, Doom, Helm of the Dominator): "
                        f"{', '.join(neut_names)}."
                    ),
                }
            )
        except Exception:
            pass

    return docs
