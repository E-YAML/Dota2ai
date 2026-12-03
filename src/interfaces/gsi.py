"""Real-time Dota 2 Game State Integration (GSI) parser, state store, and .cfg generator."""

from __future__ import annotations

import time
from typing import Any, Optional

from pydantic import BaseModel, Field


class LiveMatchState(BaseModel):
    active: bool = False
    game_state: str = ""
    clock_time: int = 0
    clock_display: str = "00:00"
    daytime: bool = True
    roshan_state: str = ""
    hero_internal: str = ""
    hero_name: str = ""
    level: int = 1
    health_pct: int = 100
    mana_pct: int = 100
    alive: bool = True
    gold: int = 0
    net_worth: int = 0
    gpm: int = 0
    xpm: int = 0
    kills: int = 0
    deaths: int = 0
    assists: int = 0
    last_hits: int = 0
    denies: int = 0
    buyback_cost: int = 0
    buyback_cooldown: int = 0
    aghanims_scepter: bool = False
    aghanims_shard: bool = False
    items: list[str] = Field(default_factory=list)
    alerts: list[str] = Field(default_factory=list)
    updated_at: float = 0.0


def _format_clock(seconds: int) -> str:
    sign = "-" if seconds < 0 else ""
    s = abs(int(seconds))
    return f"{sign}{s // 60:02d}:{s % 60:02d}"


def _clean_entity_name(raw: str) -> str:
    if not raw:
        return ""
    cleaned = raw.replace("npc_dota_hero_", "").replace("item_", "").replace("_", " ")
    return cleaned.title()


def compute_live_alerts(state: LiveMatchState) -> list[str]:
    """Generate real-time objective & timing reminders from live GSI clock/economy."""
    alerts: list[str] = []
    t = state.clock_time
    if t < 0:
        alerts.append("Pre-horn: 0:00 Bounty Runes spawn soon.")
        return alerts

    sec_in_min = t % 60
    if 48 <= sec_in_min <= 56:
        alerts.append("Stack window (:53–:55): pull neutral camp out of spawn box.")
    if t >= 360 and (t % 120) >= 105:
        alerts.append("Power Rune spawns at the next even minute.")
    if t >= 300 and (t % 420) >= 400:
        alerts.append("Wisdom Rune/Shrine window approaching (every 7:00).")
    if 870 <= t < 900:
        alerts.append("Tormentor spawns at 15:00 — prepare to take Shard.")
    if state.gold >= state.buyback_cost > 0 and state.buyback_cooldown == 0:
        alerts.append(f"Buyback ready (cost: {state.buyback_cost}g).")
    elif state.buyback_cost > state.gold and t >= 1200:
        alerts.append(f"Need {state.buyback_cost - state.gold}g more for Buyback ({state.buyback_cost}g).")
    return alerts


def parse_gsi_payload(payload: dict[str, Any]) -> LiveMatchState:
    """Parse Valve Dota 2 GSI JSON POST payload into LiveMatchState."""
    map_data = payload.get("map") or {}
    player_data = payload.get("player") or {}
    hero_data = payload.get("hero") or {}
    items_data = payload.get("items") or {}

    clock_time = int(map_data.get("clock_time") or 0)
    hero_internal = str(hero_data.get("name") or "")
    hp = int(hero_data.get("health") or 0)
    hp_max = int(hero_data.get("max_health") or 0)
    mp = int(hero_data.get("mana") or 0)
    mp_max = int(hero_data.get("max_mana") or 0)

    items: list[str] = []
    if isinstance(items_data, dict):
        for slot_name, slot_val in items_data.items():
            if not isinstance(slot_val, dict):
                continue
            item_raw = str(slot_val.get("name") or "")
            if item_raw and item_raw != "empty" and (
                slot_name.startswith("slot") or slot_name.startswith("neutral")
            ):
                items.append(_clean_entity_name(item_raw))

    state = LiveMatchState(
        active=bool(map_data or hero_data),
        game_state=str(map_data.get("game_state") or ""),
        clock_time=clock_time,
        clock_display=_format_clock(clock_time),
        daytime=bool(map_data.get("daytime", True)),
        roshan_state=str(map_data.get("roshan_state") or ""),
        hero_internal=hero_internal,
        hero_name=_clean_entity_name(hero_internal),
        level=int(hero_data.get("level") or 1),
        health_pct=int(round((hp / hp_max) * 100)) if hp_max > 0 else 100,
        mana_pct=int(round((mp / mp_max) * 100)) if mp_max > 0 else 100,
        alive=bool(hero_data.get("alive", True)),
        gold=int(player_data.get("gold") or 0),
        net_worth=int(player_data.get("net_worth") or 0),
        gpm=int(player_data.get("gpm") or 0),
        xpm=int(player_data.get("xpm") or 0),
        kills=int(player_data.get("kills") or 0),
        deaths=int(player_data.get("deaths") or 0),
        assists=int(player_data.get("assists") or 0),
        last_hits=int(player_data.get("last_hits") or 0),
        denies=int(player_data.get("denies") or 0),
        buyback_cost=int(hero_data.get("buyback_cost") or 0),
        buyback_cooldown=int(hero_data.get("buyback_cooldown") or 0),
        aghanims_scepter=bool(hero_data.get("aghanims_scepter", False)),
        aghanims_shard=bool(hero_data.get("aghanims_shard", False)),
        items=items,
        updated_at=time.time(),
    )
    state.alerts = compute_live_alerts(state)
    return state


class GSIManager:
    """In-memory store for the latest live match state pushed by Dota 2 GSI."""

    def __init__(self, stale_after_seconds: float = 120.0):
        self.stale_after_seconds = stale_after_seconds
        self._state: LiveMatchState = LiveMatchState()

    def update(self, payload: dict[str, Any]) -> LiveMatchState:
        self._state = parse_gsi_payload(payload)
        return self._state

    def get_state(self) -> LiveMatchState:
        if not self._state.active:
            return LiveMatchState(active=False)
        if (time.time() - self._state.updated_at) > self.stale_after_seconds:
            return LiveMatchState(active=False)
        return self._state

    def format_context(self) -> str:
        s = self.get_state()
        if not s.active:
            return ""
        lines = [
            f"- Hero: {s.hero_name} (Level {s.level}, {'Alive' if s.alive else 'Dead'})",
            f"- Game Clock: {s.clock_display} ({'Day' if s.daytime else 'Night'}) | State: {s.game_state or 'In-Game'}",
            f"- K/D/A: {s.kills}/{s.deaths}/{s.assists} | LH/DN: {s.last_hits}/{s.denies} | GPM/XPM: {s.gpm}/{s.xpm}",
            f"- Gold: {s.gold}g | Net Worth: {s.net_worth}g | Buyback Cost: {s.buyback_cost}g (CD: {s.buyback_cooldown}s)",
            f"- Aghanim's Scepter: {'Yes' if s.aghanims_scepter else 'No'} | Shard: {'Yes' if s.aghanims_shard else 'No'}",
        ]
        if s.items:
            lines.append(f"- Current Inventory: {', '.join(s.items)}")
        if s.roshan_state:
            lines.append(f"- Roshan State: {s.roshan_state}")
        if s.alerts:
            lines.append(f"- Active Timing Alerts: {'; '.join(s.alerts)}")
        return "\n".join(lines)


def generate_gsi_cfg(uri: str = "http://127.0.0.1:8000/gsi", token: Optional[str] = None) -> str:
    """Generate a ready-to-use Valve Dota 2 GSI .cfg file."""
    auth_block = f'    "auth"\n    {{\n        "token" "{token}"\n    }}\n' if token else ""
    return (
        '"Dota 2 AI Assistant Integration"\n'
        "{\n"
        f'    "uri"       "{uri}"\n'
        '    "timeout"   "5.0"\n'
        '    "buffer"    "0.5"\n'
        '    "throttle"  "0.5"\n'
        '    "heartbeat" "30.0"\n'
        f"{auth_block}"
        '    "data"\n'
        "    {\n"
        '        "provider"     "1"\n'
        '        "map"          "1"\n'
        '        "player"       "1"\n'
        '        "hero"         "1"\n'
        '        "abilities"    "1"\n'
        '        "items"        "1"\n'
        "    }\n"
        "}\n"
    )
