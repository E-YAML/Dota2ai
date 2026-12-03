"""Zero-dependency Valve VDF/KeyValues parser and GameTracking-Dota2 patch-day fetcher.

Allows extracting fresh hero, ability, and item values directly from Valve's
tracked Source 2 NPC scripts (`npc_abilities.txt`, `items.txt`) on patch day,
before downstream community JSON repos finish rebuilding.
"""

from __future__ import annotations

import re
from typing import Any, Optional

import httpx

from src.knowledge.models import HeroData, ItemData
from src.utils.logging import get_logger

logger = get_logger(__name__)

GAMETRACKING_NPC_BASE = (
    "https://raw.githubusercontent.com/SteamDatabase/GameTracking-Dota2/master/game/dota/scripts/npc"
)

_TOKEN_RE = re.compile(
    r'//[^\n]*|"((?:[^"\\]|\\.)*)"|(\{)|(\})|([^\s"{}]+)',
    re.MULTILINE,
)


def parse_vdf(text: str) -> dict[str, Any]:
    """Parse Valve KeyValues (VDF) text into nested Python dicts."""
    tokens: list[str] = []
    for match in _TOKEN_RE.finditer(text):
        quoted, lbrace, rbrace, bare = match.groups()
        if quoted is not None:
            tokens.append(quoted.replace('\\"', '"'))
        elif lbrace is not None:
            tokens.append("{")
        elif rbrace is not None:
            tokens.append("}")
        elif bare is not None:
            tokens.append(bare)

    idx = 0
    n = len(tokens)

    def _parse_block() -> dict[str, Any]:
        nonlocal idx
        obj: dict[str, Any] = {}
        while idx < n:
            tok = tokens[idx]
            if tok == "}":
                idx += 1
                return obj
            key = tok
            idx += 1
            if idx >= n:
                break
            if tokens[idx] == "{":
                idx += 1
                val = _parse_block()
            else:
                val = tokens[idx]
                idx += 1
            # Preserve repeated keys if needed, else overwrite with latest
            obj[key] = val
        return obj

    return _parse_block()


def fetch_gametracking_vdf(filename: str, timeout: float = 15.0) -> Optional[dict[str, Any]]:
    """Fetch and parse a VDF script file from SteamDatabase/GameTracking-Dota2."""
    url = f"{GAMETRACKING_NPC_BASE}/{filename}"
    try:
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            resp = client.get(url)
            resp.raise_for_status()
            return parse_vdf(resp.text)
    except Exception as e:
        logger.warning(f"GameTracking-Dota2 fetch skipped for {filename}: {e}")
        return None


def _parse_float_list(raw: Any) -> Optional[list[float]]:
    if not isinstance(raw, str):
        return None
    vals = []
    for part in raw.split():
        try:
            vals.append(float(part))
        except ValueError:
            pass
    return vals or None


def extract_ability_overrides_from_vdf(vdf_data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Extract live cooldown, mana cost, damage type, BKB pierce, and AbilityValues."""
    root = vdf_data.get("DOTAAbilities") or vdf_data
    if not isinstance(root, dict):
        return {}

    overrides: dict[str, dict[str, Any]] = {}
    for ab_name, ab_block in root.items():
        if not isinstance(ab_block, dict) or ab_name in ("Version", "ability_base"):
            continue
        entry: dict[str, Any] = {}

        dmg = ab_block.get("AbilityUnitDamageType")
        if isinstance(dmg, str):
            entry["damage_type"] = dmg.replace("DAMAGE_TYPE_", "").title()

        imm = ab_block.get("SpellImmunityType")
        if isinstance(imm, str):
            if "ENEMIES_YES" in imm or "ALLIES_YES" in imm:
                entry["pierces_spell_immunity"] = True
            elif "ENEMIES_NO" in imm:
                entry["pierces_spell_immunity"] = False

        cd = _parse_float_list(ab_block.get("AbilityCooldown"))
        if cd:
            entry["cooldown"] = cd

        mc = _parse_float_list(ab_block.get("AbilityManaCost"))
        if mc:
            entry["mana_cost"] = [int(x) for x in mc]

        ab_vals = ab_block.get("AbilityValues")
        if isinstance(ab_vals, dict):
            specials: dict[str, str] = {}
            for k, v in ab_vals.items():
                if isinstance(v, str):
                    specials[k] = "/".join(v.split())
                elif isinstance(v, dict) and isinstance(v.get("value"), str):
                    specials[k] = "/".join(v["value"].split())
            if specials:
                entry["special_values"] = specials

        if entry:
            overrides[ab_name] = entry
    return overrides


def extract_item_overrides_from_vdf(vdf_data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Extract live item cost, cooldown, and AbilityValues from Valve items.txt VDF."""
    root = vdf_data.get("DOTAAbilities") or vdf_data
    if not isinstance(root, dict):
        return {}

    overrides: dict[str, dict[str, Any]] = {}
    for item_key, item_block in root.items():
        if not isinstance(item_block, dict) or not item_key.startswith("item_"):
            continue
        short_key = item_key.removeprefix("item_")
        entry: dict[str, Any] = {}

        cost_raw = item_block.get("ItemCost")
        if isinstance(cost_raw, str) and cost_raw.isdigit():
            entry["cost"] = int(cost_raw)

        ab_vals = item_block.get("AbilityValues")
        if isinstance(ab_vals, dict):
            specials: dict[str, str] = {}
            for k, v in ab_vals.items():
                if isinstance(v, str):
                    specials[k] = "/".join(v.split())
                elif isinstance(v, dict) and isinstance(v.get("value"), str):
                    specials[k] = "/".join(v["value"].split())
            if specials:
                entry["special_values"] = specials

        if entry:
            overrides[short_key] = entry
            overrides[item_key] = entry
    return overrides


def apply_vdf_overrides(
    heroes: list[HeroData],
    items: list[ItemData],
    ability_overrides: dict[str, dict[str, Any]],
    item_overrides: dict[str, dict[str, Any]],
) -> tuple[int, int]:
    """Patch HeroData.abilities and ItemData in-place with fresher VDF values."""
    ab_updated = 0
    for hero in heroes:
        for ab in hero.abilities:
            ov = ability_overrides.get(ab.internal_name)
            if not ov:
                continue
            if "damage_type" in ov:
                ab.damage_type = ov["damage_type"]
            if "pierces_spell_immunity" in ov:
                ab.pierces_spell_immunity = ov["pierces_spell_immunity"]
            if "cooldown" in ov:
                ab.cooldown = ov["cooldown"]
            if "mana_cost" in ov:
                ab.mana_cost = ov["mana_cost"]
            if "special_values" in ov:
                merged = dict(ab.special_values or {})
                merged.update(ov["special_values"])
                ab.special_values = merged
            ab_updated += 1

    item_updated = 0
    for item in items:
        ov = item_overrides.get(item.internal_name)
        if not ov:
            continue
        if "cost" in ov and ov["cost"] > 0:
            item.cost = ov["cost"]
        if "special_values" in ov:
            merged = dict(item.special_values or {})
            merged.update(ov["special_values"])
            item.special_values = merged
        item_updated += 1

    return ab_updated, item_updated
