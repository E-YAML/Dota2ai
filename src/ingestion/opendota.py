"""OpenDota API client for live hero win rates, item popularity, and counter matchups."""

from __future__ import annotations

import os
from typing import Any, Optional

import httpx

from src.config import settings
from src.ingestion.valve_patches import load_id_maps
from src.utils.logging import get_logger

logger = get_logger(__name__)

OPENDOTA_BASE_URL = "https://api.opendota.com/api"


def _clean_opendota_key(raw: str | None) -> Optional[str]:
    if not raw:
        return None
    k = raw.strip()
    if not k or k.startswith("optional_") or k.startswith("your_"):
        return None
    return k


class OpenDotaClient:
    def __init__(self, api_key: Optional[str] = None, timeout: float = 8.0):
        raw = api_key if api_key is not None else (
            getattr(settings, "opendota_api_key", None) or os.getenv("OPENDOTA_API_KEY")
        )
        self.api_key = _clean_opendota_key(raw)
        self.timeout = timeout

    def _get(self, path: str) -> Any:
        params = {"api_key": self.api_key} if self.api_key else {}
        with httpx.Client(timeout=self.timeout, follow_redirects=True) as client:
            resp = client.get(f"{OPENDOTA_BASE_URL}{path}", params=params)
            resp.raise_for_status()
            return resp.json()

    def fetch_hero_stats(self) -> list[dict]:
        """Fetch live win/pick/ban stats for all heroes in a single API call."""
        try:
            raw = self._get("/heroStats")
        except Exception as e:
            logger.warning(f"OpenDota /heroStats failed: {e}")
            return []

        if not isinstance(raw, list):
            return []

        results: list[dict] = []
        for row in raw:
            if not isinstance(row, dict) or not row.get("name"):
                continue
            pub_pick = int(row.get("pub_pick") or 0)
            pub_win = int(row.get("pub_win") or 0)
            pro_pick = int(row.get("pro_pick") or 0)
            pro_win = int(row.get("pro_win") or 0)
            imm_pick = int(row.get("8_pick") or 0)
            imm_win = int(row.get("8_win") or 0)

            results.append(
                {
                    "hero_id": row.get("id"),
                    "internal_name": row["name"],
                    "name": row.get("localized_name") or row["name"],
                    "pub_pick": pub_pick,
                    "pub_win_rate": round((pub_win / pub_pick) * 100, 1) if pub_pick > 0 else None,
                    "immortal_win_rate": round((imm_win / imm_pick) * 100, 1) if imm_pick > 0 else None,
                    "pro_pick": pro_pick,
                    "pro_ban": int(row.get("pro_ban") or 0),
                    "pro_win_rate": round((pro_win / pro_pick) * 100, 1) if pro_pick > 0 else None,
                    "popular_items": {},
                    "best_against": [],
                    "worst_against": [],
                }
            )
        return results

    def fetch_hero_details(
        self,
        hero_id: int,
        item_id_map: Optional[dict[str, str]] = None,
        hero_id_map: Optional[dict[str, str]] = None,
    ) -> dict:
        """Fetch itemPopularity and counter matchups for a single hero."""
        if item_id_map is None or hero_id_map is None:
            maps = load_id_maps(settings.dotaconstants_dir)
            item_id_map = item_id_map or maps.get("items", {})
            hero_id_map = hero_id_map or maps.get("heroes", {})

        popular_items: dict[str, list[str]] = {}
        try:
            pop_raw = self._get(f"/heroes/{hero_id}/itemPopularity")
            if isinstance(pop_raw, dict):
                for phase in ("start_game_items", "early_game_items", "mid_game_items", "late_game_items"):
                    phase_dict = pop_raw.get(phase)
                    if isinstance(phase_dict, dict):
                        top_ids = sorted(phase_dict.items(), key=lambda kv: int(kv[1]), reverse=True)[:5]
                        names = [item_id_map.get(str(iid), f"item_{iid}") for iid, _ in top_ids]
                        popular_items[phase] = names
        except Exception as e:
            logger.debug(f"OpenDota itemPopularity failed for hero {hero_id}: {e}")

        best_against: list[dict] = []
        worst_against: list[dict] = []
        try:
            matchups_raw = self._get(f"/heroes/{hero_id}/matchups")
            if isinstance(matchups_raw, list):
                scored = []
                for m in matchups_raw:
                    if not isinstance(m, dict):
                        continue
                    games = int(m.get("games_played") or 0)
                    wins = int(m.get("wins") or 0)
                    if games < 20:
                        continue
                    wr = round((wins / games) * 100, 1)
                    opp_name = hero_id_map.get(str(m.get("hero_id")), f"hero_{m.get('hero_id')}")
                    scored.append({"hero": opp_name, "win_rate": wr, "games": games})
                scored.sort(key=lambda x: x["win_rate"], reverse=True)
                best_against = scored[:5]
                worst_against = list(reversed(scored[-5:]))
        except Exception as e:
            logger.debug(f"OpenDota matchups failed for hero {hero_id}: {e}")

        return {
            "popular_items": popular_items,
            "best_against": best_against,
            "worst_against": worst_against,
        }

    def fetch_match_evidence(
        self,
        match_id: int | str,
        hero_id_map: Optional[dict[str, str]] = None,
        item_id_map: Optional[dict[str, str]] = None,
    ) -> Optional[dict]:
        """Fetch and summarize post-match evidence from OpenDota /matches/{match_id}."""
        try:
            raw = self._get(f"/matches/{match_id}")
        except Exception as e:
            logger.warning(f"OpenDota /matches/{match_id} failed: {e}")
            return None

        if not isinstance(raw, dict) or not raw.get("match_id"):
            return None

        if hero_id_map is None or item_id_map is None:
            maps = load_id_maps(settings.dotaconstants_dir)
            hero_id_map = hero_id_map or maps.get("heroes", {})
            item_id_map = item_id_map or maps.get("items", {})

        duration_s = int(raw.get("duration") or 0)
        duration_str = f"{duration_s // 60}:{duration_s % 60:02d}"
        winner = "Radiant" if raw.get("radiant_win") else "Dire"

        players_summary: list[dict] = []
        for p in (raw.get("players") or []):
            if not isinstance(p, dict):
                continue
            team = "Radiant" if int(p.get("player_slot") or 0) < 128 else "Dire"
            hero_name = hero_id_map.get(str(p.get("hero_id")), f"hero_{p.get('hero_id')}")

            final_items = []
            for slot in ("item_0", "item_1", "item_2", "item_3", "item_4", "item_5", "item_neutral"):
                iid = int(p.get(slot) or 0)
                if iid > 0:
                    final_items.append(item_id_map.get(str(iid), f"item_{iid}"))

            key_timings = []
            for entry in (p.get("purchase_log") or []):
                if not isinstance(entry, dict):
                    continue
                k = str(entry.get("key") or "")
                t = int(entry.get("time") or 0)
                if k in ("blink", "black_king_bar", "ultimate_scepter", "aghanims_shard", "blade_mail", "maelstrom", "mjollnir", "desolator", "manta", "butterfly", "heart", "skadi", "sheepstick"):
                    key_timings.append(f"{k.replace('_', ' ').title()}@{t // 60}:{abs(t) % 60:02d}")

            players_summary.append(
                {
                    "team": team,
                    "hero": hero_name,
                    "kda": f"{p.get('kills', 0)}/{p.get('deaths', 0)}/{p.get('assists', 0)}",
                    "gpm": p.get("gold_per_min", 0),
                    "xpm": p.get("xp_per_min", 0),
                    "net_worth": p.get("net_worth") or p.get("total_gold") or 0,
                    "hero_damage": p.get("hero_damage", 0),
                    "tower_damage": p.get("tower_damage", 0),
                    "items": final_items,
                    "key_timings": key_timings[:6],
                }
            )

        # Gold swing turning points (from radiant_gold_adv per minute)
        gold_adv = raw.get("radiant_gold_adv") or []
        turning_points = []
        if isinstance(gold_adv, list) and gold_adv:
            max_rad = max(enumerate(gold_adv), key=lambda x: x[1])
            min_rad = min(enumerate(gold_adv), key=lambda x: x[1])
            turning_points.append(f"Peak Radiant lead: +{max_rad[1]}g at {max_rad[0]}:00")
            turning_points.append(f"Peak Dire lead: +{abs(min_rad[1])}g at {min_rad[0]}:00" if min_rad[1] < 0 else f"Min Radiant adv: {min_rad[1]}g at {min_rad[0]}:00")
            turning_points.append(f"Final Radiant gold diff: {gold_adv[-1]:+d}g")

        # Key objectives (Roshan / Tormentor / Barracks)
        objectives = []
        for obj in (raw.get("objectives") or []):
            if not isinstance(obj, dict):
                continue
            otype = str(obj.get("type") or "")
            if any(k in otype.lower() for k in ("roshan", "tormentor", "barracks", "aegis")):
                t = int(obj.get("time") or 0)
                objectives.append(f"{otype}@{t // 60}:{abs(t) % 60:02d}")

        return {
            "match_id": raw["match_id"],
            "winner": winner,
            "duration": duration_str,
            "radiant_score": raw.get("radiant_score"),
            "dire_score": raw.get("dire_score"),
            "parsed": bool(gold_adv or raw.get("objectives")),
            "turning_points": turning_points,
            "objectives": objectives[:10],
            "players": players_summary,
        }
