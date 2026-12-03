"""Real-time Dota 2 Game State Integration (GSI) parser, state store, and .cfg generator."""

from __future__ import annotations

import time
from typing import Any, Optional

from pydantic import BaseModel, Field


class AbilityState(BaseModel):
    slot: str
    name: str
    internal_name: str = ""
    level: int = 0
    can_cast: bool = False
    passive: bool = False
    cooldown: int = 0
    ultimate: bool = False


class DraftState(BaseModel):
    radiant_picks: list[str] = Field(default_factory=list)
    dire_picks: list[str] = Field(default_factory=list)
    radiant_bans: list[str] = Field(default_factory=list)
    dire_bans: list[str] = Field(default_factory=list)


class LiveEvent(BaseModel):
    event_type: str
    summary: str
    clock_time: int = 0
    details: dict[str, Any] = Field(default_factory=dict)
    timestamp: float = 0.0


class LiveMatchState(BaseModel):
    active: bool = False
    game_state: str = ""
    clock_time: int = 0
    clock_display: str = "00:00"
    daytime: bool = True
    roshan_state: str = ""
    team_name: str = ""
    hero_internal: str = ""
    hero_name: str = ""
    level: int = 1
    ability_points: int = 0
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
    abilities: list[AbilityState] = Field(default_factory=list)
    draft: DraftState = Field(default_factory=DraftState)
    enemy_heroes: list[str] = Field(default_factory=list)
    xpos: Optional[int] = None
    ypos: Optional[int] = None
    map_zone: str = ""
    overextended: bool = False
    role: str = ""
    lane: str = ""
    game_mode: str = "all_pick"
    alerts: list[str] = Field(default_factory=list)
    updated_at: float = 0.0


def _format_clock(seconds: int) -> str:
    sign = "-" if seconds < 0 else ""
    s = abs(int(seconds))
    return f"{sign}{s // 60:02d}:{s % 60:02d}"


def _classify_map_zone(
    xpos: Optional[int],
    ypos: Optional[int],
    team_name: str,
) -> tuple[str, bool]:
    """Classify Dota 2 world coordinates (~[-8200, 8200]) into map zone & overextension."""
    if xpos is None or ypos is None:
        return "", False
    diag = xpos + ypos
    if xpos < -4400 and ypos < -4400:
        zone = "Radiant Base"
    elif xpos > 4400 and ypos > 4400:
        zone = "Dire Base"
    elif abs(diag) <= 1400:
        zone = "River / Mid"
    elif diag < -1400:
        zone = "Radiant Side"
    else:
        zone = "Dire Side"

    team = team_name.lower()
    overextended = False
    if team == "radiant" and zone in {"Dire Side", "Dire Base"}:
        overextended = True
    elif team == "dire" and zone in {"Radiant Side", "Radiant Base"}:
        overextended = True
    return zone, overextended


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
    if t >= 150 and (t % 180) >= 165:
        alerts.append("Healing Lotus spawns soon (every 3:00).")
    if t >= 360 and (t % 120) >= 105:
        alerts.append("Power Rune spawns at the next even minute.")
    if t >= 300 and (t % 420) >= 400:
        alerts.append("Wisdom Rune/Shrine window approaching (every 7:00).")
    if t >= 270 and (t % 300) >= 285:
        next_phase = "Night" if state.daytime else "Day"
        alerts.append(f"{next_phase}time transition in <15s (vision shift).")
    if 870 <= t < 900:
        alerts.append("Tormentor spawns at 15:00 — prepare to take Shard.")
    for tier, unlock_sec in ((1, 420), (2, 1020), (3, 1620), (4, 2220), (5, 3600)):
        if unlock_sec <= t <= unlock_sec + 25:
            alerts.append(f"Tier {tier} Neutral Items unlocked — farm/craft a neutral.")
            break
    if state.gold >= state.buyback_cost > 0 and state.buyback_cooldown == 0:
        alerts.append(f"Buyback ready (cost: {state.buyback_cost}g).")
    elif state.buyback_cost > state.gold and t >= 1200:
        alerts.append(f"Need {state.buyback_cost - state.gold}g more for Buyback ({state.buyback_cost}g).")
    return alerts


_IGNORED_ABILITIES = {"generic_hidden", "plus_high_five", "plus_guild_banner"}
GOLD_MILESTONES = (1400, 2200, 3200, 4200, 5500)


def _parse_abilities(abilities_data: Any) -> list[AbilityState]:
    if not isinstance(abilities_data, dict):
        return []
    parsed: list[AbilityState] = []
    for slot_name in sorted(abilities_data.keys()):
        if not slot_name.startswith("ability"):
            continue
        slot_val = abilities_data.get(slot_name)
        if not isinstance(slot_val, dict):
            continue
        raw_name = str(slot_val.get("name") or "")
        if not raw_name or raw_name in _IGNORED_ABILITIES:
            continue
        parsed.append(
            AbilityState(
                slot=slot_name,
                name=_clean_entity_name(raw_name),
                internal_name=raw_name,
                level=int(slot_val.get("level") or 0),
                can_cast=bool(slot_val.get("can_cast", False)),
                passive=bool(slot_val.get("passive", False)),
                cooldown=int(slot_val.get("cooldown") or 0),
                ultimate=bool(slot_val.get("ultimate", False)),
            )
        )
    return parsed


def _extract_team_draft(team_block: Any) -> tuple[list[str], list[str]]:
    if not isinstance(team_block, dict):
        return [], []
    picks: list[str] = []
    bans: list[str] = []
    for key in sorted(team_block.keys()):
        val = str(team_block.get(key) or "")
        if not val:
            continue
        if key.startswith("pick") and key.endswith("_class"):
            picks.append(_clean_entity_name(val))
        elif key.startswith("ban") and key.endswith("_class"):
            bans.append(_clean_entity_name(val))
    return picks, bans


def _parse_draft(draft_data: Any) -> DraftState:
    if not isinstance(draft_data, dict):
        return DraftState()
    radiant_block = draft_data.get("team2") or draft_data.get("radiant")
    dire_block = draft_data.get("team3") or draft_data.get("dire")
    rad_picks, rad_bans = _extract_team_draft(radiant_block)
    dire_picks, dire_bans = _extract_team_draft(dire_block)
    return DraftState(
        radiant_picks=rad_picks,
        dire_picks=dire_picks,
        radiant_bans=rad_bans,
        dire_bans=dire_bans,
    )


def parse_gsi_payload(payload: dict[str, Any]) -> LiveMatchState:
    """Parse Valve Dota 2 GSI JSON POST payload into LiveMatchState."""
    map_data = payload.get("map") or {}
    player_data = payload.get("player") or {}
    hero_data = payload.get("hero") or {}
    items_data = payload.get("items") or {}
    abilities_data = payload.get("abilities") or {}
    draft_data = payload.get("draft") or {}

    clock_time = int(map_data.get("clock_time") or 0)
    team_name = str(player_data.get("team_name") or "").lower()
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

    abilities = _parse_abilities(abilities_data)
    draft = _parse_draft(draft_data)
    enemy_heroes: list[str] = []
    if team_name == "radiant" and draft.dire_picks:
        enemy_heroes = list(draft.dire_picks)
    elif team_name == "dire" and draft.radiant_picks:
        enemy_heroes = list(draft.radiant_picks)

    xpos = int(hero_data["xpos"]) if hero_data.get("xpos") is not None else None
    ypos = int(hero_data["ypos"]) if hero_data.get("ypos") is not None else None
    map_zone, overextended = _classify_map_zone(xpos, ypos, team_name)

    state = LiveMatchState(
        active=bool(map_data or hero_data),
        game_state=str(map_data.get("game_state") or ""),
        clock_time=clock_time,
        clock_display=_format_clock(clock_time),
        daytime=bool(map_data.get("daytime", True)),
        roshan_state=str(map_data.get("roshan_state") or ""),
        team_name=team_name,
        hero_internal=hero_internal,
        hero_name=_clean_entity_name(hero_internal),
        level=int(hero_data.get("level") or 1),
        ability_points=int(hero_data.get("ability_points") or 0),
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
        abilities=abilities,
        draft=draft,
        enemy_heroes=enemy_heroes,
        xpos=xpos,
        ypos=ypos,
        map_zone=map_zone,
        overextended=overextended,
        updated_at=time.time(),
    )
    state.alerts = compute_live_alerts(state)
    return state


def detect_state_events(
    prev: Optional[LiveMatchState],
    curr: LiveMatchState,
    last_gold_milestone: int = 0,
) -> tuple[list[LiveEvent], int]:
    """Detect meaningful state transitions between consecutive GSI payloads."""
    if not curr.active:
        return [], 0

    now = curr.updated_at or time.time()
    events: list[LiveEvent] = []

    if prev is None or not prev.active or (curr.hero_name and prev.hero_name and curr.hero_name != prev.hero_name):
        events.append(
            LiveEvent(
                event_type="match_start",
                summary=f"Match tracking active for {curr.hero_name or 'Hero'} (Lv {curr.level}).",
                clock_time=curr.clock_time,
                details={"hero": curr.hero_name, "level": curr.level},
                timestamp=now,
            )
        )
        return events, 0

    if curr.level > prev.level:
        events.append(
            LiveEvent(
                event_type="level_up",
                summary=f"Leveled up to {curr.level} (unspent points: {curr.ability_points}).",
                clock_time=curr.clock_time,
                details={"old_level": prev.level, "new_level": curr.level, "ability_points": curr.ability_points},
                timestamp=now,
            )
        )

    prev_ab_levels = {a.internal_name or a.name: a.level for a in prev.abilities}
    for ab in curr.abilities:
        key = ab.internal_name or ab.name
        old_lv = prev_ab_levels.get(key, 0)
        if ab.level > old_lv:
            events.append(
                LiveEvent(
                    event_type="ability_leveled",
                    summary=f"Skilled {ab.name} to Lv {ab.level}.",
                    clock_time=curr.clock_time,
                    details={"ability": ab.name, "old_level": old_lv, "new_level": ab.level},
                    timestamp=now,
                )
            )

    prev_items_set = set(prev.items)
    new_items = [item for item in curr.items if item not in prev_items_set]
    if new_items:
        events.append(
            LiveEvent(
                event_type="item_purchased",
                summary=f"Acquired item(s): {', '.join(new_items)}.",
                clock_time=curr.clock_time,
                details={"items": new_items},
                timestamp=now,
            )
        )

    if curr.deaths > prev.deaths or (prev.alive and not curr.alive):
        events.append(
            LiveEvent(
                event_type="death",
                summary=f"Hero died (K/D/A {curr.kills}/{curr.deaths}/{curr.assists} at {curr.clock_display}).",
                clock_time=curr.clock_time,
                details={"deaths": curr.deaths, "gold": curr.gold},
                timestamp=now,
            )
        )
    elif not prev.alive and curr.alive:
        events.append(
            LiveEvent(
                event_type="respawn",
                summary=f"Hero respawned at {curr.clock_display}.",
                clock_time=curr.clock_time,
                timestamp=now,
            )
        )

    if curr.roshan_state and prev.roshan_state and curr.roshan_state != prev.roshan_state:
        events.append(
            LiveEvent(
                event_type="roshan_change",
                summary=f"Roshan state changed: {prev.roshan_state} -> {curr.roshan_state}.",
                clock_time=curr.clock_time,
                details={"old": prev.roshan_state, "new": curr.roshan_state},
                timestamp=now,
            )
        )

    new_milestone = last_gold_milestone
    if curr.gold < 1000:
        new_milestone = 0
    else:
        crossed = [m for m in GOLD_MILESTONES if curr.gold >= m > last_gold_milestone]
        if crossed:
            highest = max(crossed)
            new_milestone = highest
            events.append(
                LiveEvent(
                    event_type="gold_threshold",
                    summary=f"Unspent gold reached {curr.gold}g (crossed {highest}g).",
                    clock_time=curr.clock_time,
                    details={"gold": curr.gold, "milestone": highest},
                    timestamp=now,
                )
            )

    if curr.alive and curr.overextended and not prev.overextended and curr.clock_time >= 360:
        events.append(
            LiveEvent(
                event_type="overextended",
                summary=f"Entered enemy territory ({curr.map_zone}) at {curr.clock_display} ({'Day' if curr.daytime else 'Night'}).",
                clock_time=curr.clock_time,
                details={"map_zone": curr.map_zone, "daytime": curr.daytime},
                timestamp=now,
            )
        )

    return events, new_milestone


class GSIManager:
    """In-memory store for the latest live match state and state-diff events."""

    def __init__(self, stale_after_seconds: float = 120.0, max_event_history: int = 50):
        self.stale_after_seconds = stale_after_seconds
        self.max_event_history = max_event_history
        self._state: LiveMatchState = LiveMatchState()
        self._previous_state: Optional[LiveMatchState] = None
        self._manual_enemy_heroes: list[str] = []
        self._role: str = ""
        self._lane: str = ""
        self._game_mode: str = "all_pick"
        self._last_events: list[LiveEvent] = []
        self._event_history: list[LiveEvent] = []
        self._gold_milestone: int = 0

    def set_player_context(
        self,
        role: Optional[str] = None,
        lane: Optional[str] = None,
        game_mode: Optional[str] = None,
    ) -> dict[str, str]:
        """Set player role, lane, and game mode (all_pick or turbo)."""
        if role is not None:
            self._role = role.strip()
        if lane is not None:
            self._lane = lane.strip()
        if game_mode is not None:
            gm = game_mode.strip().lower()
            if gm in {"all_pick", "turbo"}:
                self._game_mode = gm
        if self._state.active:
            self._state.role = self._role
            self._state.lane = self._lane
            self._state.game_mode = self._game_mode
        return {"role": self._role, "lane": self._lane, "game_mode": self._game_mode}

    def set_enemy_heroes(self, heroes: list[str]) -> list[str]:
        """Set or update the 5-hero enemy lineup manually (when GSI draft is unavailable)."""
        cleaned: list[str] = []
        for h in heroes:
            name = _clean_entity_name(h.strip()) if "npc_dota_hero_" in h else h.strip().title()
            if name and name not in cleaned:
                cleaned.append(name)
        self._manual_enemy_heroes = cleaned[:5]
        if self._state.active:
            self._state.enemy_heroes = list(self._manual_enemy_heroes)
        return list(self._manual_enemy_heroes)

    def update(self, payload: dict[str, Any]) -> LiveMatchState:
        new_state = parse_gsi_payload(payload)
        if not new_state.enemy_heroes and self._manual_enemy_heroes:
            new_state.enemy_heroes = list(self._manual_enemy_heroes)
        elif new_state.enemy_heroes:
            self._manual_enemy_heroes = list(new_state.enemy_heroes)

        new_state.role = self._role
        new_state.lane = self._lane
        new_state.game_mode = self._game_mode

        events, self._gold_milestone = detect_state_events(
            self._previous_state, new_state, self._gold_milestone
        )
        self._last_events = events
        if events:
            self._event_history.extend(events)
            if len(self._event_history) > self.max_event_history:
                self._event_history = self._event_history[-self.max_event_history :]

        self._previous_state = new_state
        self._state = new_state
        return self._state

    def get_state(self) -> LiveMatchState:
        if not self._state.active:
            return LiveMatchState(active=False)
        if (time.time() - self._state.updated_at) > self.stale_after_seconds:
            return LiveMatchState(active=False)
        return self._state

    def get_last_events(self) -> list[LiveEvent]:
        return list(self._last_events)

    def get_event_history(self) -> list[LiveEvent]:
        return list(self._event_history)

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
        if s.ability_points > 0:
            lines.append(f"- Unspent Skill Points: {s.ability_points}")
        leveled = [f"{a.name} (Lv {a.level})" for a in s.abilities if a.level > 0]
        if leveled:
            lines.append(f"- Abilities: {', '.join(leveled)}")
        if s.items:
            lines.append(f"- Current Inventory: {', '.join(s.items)}")
        if s.enemy_heroes:
            lines.append(f"- Enemy Lineup: {', '.join(s.enemy_heroes)}")
        if s.role or s.lane or s.game_mode:
            lines.append(f"- Mode/Role/Lane: {s.game_mode} | Role: {s.role or 'Unset'} | Lane: {s.lane or 'Unset'}")
        if s.map_zone:
            lines.append(f"- Map Zone: {s.map_zone}{' (Deep in Enemy Side)' if s.overextended else ''}")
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
        '        "draft"        "1"\n'
        "    }\n"
        "}\n"
    )
