"""Deterministic Dota 2 combat, economy, and XP calculators (zero LLM math)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Optional

from src.config import settings


def calculate_armor_multiplier(armor: float) -> float:
    """Dota 2 physical damage multiplier from armor: 1 - (0.06*A)/(1 + 0.06*|A|)."""
    return 1.0 - ((0.06 * armor) / (1.0 + 0.06 * abs(armor)))


def calculate_physical_ehp(hp: float, armor: float) -> float:
    mult = calculate_armor_multiplier(armor)
    if mult <= 0:
        return float("inf")
    return hp / mult


def calculate_magical_ehp(hp: float, magic_res_pct: float = 25.0) -> float:
    mult = max(0.01, 1.0 - (magic_res_pct / 100.0))
    return hp / mult


def calculate_buyback_cost(net_worth: int) -> int:
    return round(200 + (max(0, net_worth) / 13.0))


def _load_xp_table(dotaconstants_dir: Optional[Path] = None) -> list[int]:
    dc = dotaconstants_dir or settings.dotaconstants_dir
    for sub in ("build", "json"):
        p = dc / sub / "xp_level.json"
        if p.exists():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(data, list) and len(data) >= 30:
                    return [int(x) for x in data]
            except Exception:
                pass
    return []


def calculate_xp_between_levels(current_level: int, target_level: int, xp_table: Optional[list[int]] = None) -> Optional[dict]:
    table = xp_table if xp_table is not None else _load_xp_table()
    if not table or current_level < 1 or target_level > len(table) or target_level <= current_level:
        return None
    cur_xp = table[current_level - 1]
    tgt_xp = table[target_level - 1]
    return {
        "from_level": current_level,
        "to_level": target_level,
        "from_total_xp": cur_xp,
        "to_total_xp": tgt_xp,
        "xp_needed": tgt_xp - cur_xp,
    }


def evaluate_query_calculations(question: str, xp_table: Optional[list[int]] = None) -> list[str]:
    """Detect numeric combat/economy/XP queries and compute exact verified answers."""
    q = question.lower()
    results: list[str] = []

    # 1. Buyback cost at Net Worth
    if "buyback" in q:
        nw_match = re.search(r"(\d[\d,]*)\s*(?:k)?\s*(?:net\s*worth|nw|gold)", q)
        if nw_match:
            raw_num = int(nw_match.group(1).replace(",", ""))
            if "k" in nw_match.group(0).lower() and raw_num < 500:
                raw_num *= 1000
            cost = calculate_buyback_cost(raw_num)
            results.append(
                f"Buyback Cost at {raw_num:,} Net Worth = {cost:,} gold "
                f"(Formula: 200 + NetWorth/13; 480s cooldown, +25s next death timer)."
            )

    # 2. Physical EHP / Armor reduction
    if "armor" in q or "ehp" in q:
        armor_m = re.search(r"(-?\d+(?:\.\d+)?)\s*armor", q)
        hp_m = re.search(r"(\d[\d,]*)\s*(?:hp|health)", q)
        if armor_m:
            armor = float(armor_m.group(1))
            mult = calculate_armor_multiplier(armor)
            red_pct = (1.0 - mult) * 100.0
            if hp_m:
                hp = float(hp_m.group(1).replace(",", ""))
                ehp = calculate_physical_ehp(hp, armor)
                results.append(
                    f"Physical Mitigation at {armor:g} Armor: {red_pct:.1f}% reduction "
                    f"(multiplier {mult:.3f}x); {hp:,.0f} HP = {ehp:,.0f} Physical EHP."
                )
            else:
                results.append(
                    f"Physical Mitigation at {armor:g} Armor: {red_pct:.1f}% damage reduction "
                    f"(damage multiplier {mult:.3f}x)."
                )

    # 3. Magic resistance EHP
    if "magic" in q and ("res" in q or "ehp" in q):
        mr_m = re.search(r"(\d+(?:\.\d+)?)\s*%?\s*magic\s*res", q)
        hp_m = re.search(r"(\d[\d,]*)\s*(?:hp|health)", q)
        if mr_m and hp_m:
            mr = float(mr_m.group(1))
            hp = float(hp_m.group(1).replace(",", ""))
            ehp = calculate_magical_ehp(hp, mr)
            results.append(f"Magical EHP at {hp:,.0f} HP and {mr:g}% Magic Resistance = {ehp:,.0f} Magical EHP.")

    # 4. XP between levels
    if "xp" in q or "experience" in q or "level" in q:
        lvl_m = re.search(r"level\s*(\d{1,2})\s*(?:to|->|-)\s*(?:level\s*)?(\d{1,2})", q)
        if lvl_m:
            l1, l2 = int(lvl_m.group(1)), int(lvl_m.group(2))
            xp_info = calculate_xp_between_levels(l1, l2, xp_table=xp_table)
            if xp_info:
                results.append(
                    f"XP from Level {l1} ({xp_info['from_total_xp']:,} XP) to Level {l2} "
                    f"({xp_info['to_total_xp']:,} XP) requires {xp_info['xp_needed']:,} XP."
                )

    return results
