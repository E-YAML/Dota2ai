"""Event-driven real-time Dota 2 coaching engine with confidence gating & trust calibration."""

from __future__ import annotations

import json
import re
import time
import uuid
from typing import Any, Optional

from pydantic import BaseModel, Field

from src.interfaces.gsi import LiveEvent, LiveMatchState
from src.utils.logging import get_logger

logger = get_logger(__name__)

_COACH_SYSTEM_PROMPT = (
    "You are a concise real-time Dota 2 coach. Given the player's live state, recent event, "
    "and enemy lineup/graph facts, output ONE actionable decision in strict JSON:\n"
    '{"title": "<3-6 word imperative action>", "reason": "<1 short sentence>", '
    '"target_entity": "<exact item or ability name if applicable, else empty string>"}\n'
    "Rules: Never hallucinate enemy positions or enemy cooldowns. Be specific to the hero and enemy draft."
)


class CoachingSuggestion(BaseModel):
    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:8])
    category: str  # "item" | "skill" | "threat" | "objective" | "economy"
    title: str
    reason: str
    confidence: float = 0.5
    priority: str = "normal"  # "critical" | "high" | "normal"
    trigger_event: str = ""
    target_entity: str = ""
    status: str = "active"  # "active" | "followed" | "ignored" | "suppressed" | "expired"
    clock_time: int = 0
    created_at: float = Field(default_factory=time.time)
    baseline_level: int = 0


class CoachDecision(BaseModel):
    silent: bool = True
    silence_reason: str = ""
    suggestions: list[CoachingSuggestion] = Field(default_factory=list)
    active_alerts: list[str] = Field(default_factory=list)
    compliance_stats: dict[str, Any] = Field(default_factory=dict)


def _extract_json_obj(raw: str) -> Optional[dict[str, Any]]:
    if not raw:
        return None
    text = raw.strip()
    # Strip markdown fences if present
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE | re.DOTALL).strip()
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        match = re.search(r"\{.*\}", text, flags=re.DOTALL)
        if not match:
            return None
        try:
            parsed = json.loads(match.group(0))
            return parsed if isinstance(parsed, dict) else None
        except Exception:
            return None


class LiveCoach:
    """Confidence-gated, compliance-calibrated live coaching engine."""

    def __init__(
        self,
        llm: Optional[Any] = None,
        graph: Optional[Any] = None,
        opendota: Optional[Any] = None,
        confidence_threshold: float = 0.65,
        category_cooldown_seconds: float = 60.0,
        suggestion_ttl_seconds: float = 180.0,
        max_active_suggestions: int = 2,
    ):
        self.llm = llm
        self.graph = graph
        self.opendota = opendota
        self.confidence_threshold = confidence_threshold
        self.category_cooldown_seconds = category_cooldown_seconds
        self.suggestion_ttl_seconds = suggestion_ttl_seconds
        self.max_active_suggestions = max_active_suggestions

        self._active: list[CoachingSuggestion] = []
        self._audit_log: list[CoachingSuggestion] = []
        self._last_category_ts: dict[str, float] = {}
        self._category_penalty: dict[str, float] = {}
        self._last_critical_key: str = ""
        self._hero_meta_cache: dict[str, dict[str, Any]] = {}

    def reset_match(self) -> None:
        self._active.clear()
        self._audit_log.clear()
        self._last_category_ts.clear()
        self._category_penalty.clear()
        self._last_critical_key = ""

    def _resolve_hero_id(self, hero_name: str) -> Optional[int]:
        try:
            from src.config import settings
            from src.ingestion.valve_patches import load_id_maps

            hero_map = load_id_maps(settings.dotaconstants_dir).get("heroes", {})
            target = hero_name.strip().lower()
            for hid, name in hero_map.items():
                if str(name).strip().lower() == target:
                    return int(hid)
        except Exception:
            pass
        return None

    def warm_hero_meta(self, hero_name: str, hero_id: Optional[int] = None) -> dict[str, Any]:
        """Cache OpenDota popular items & matchups once per hero for live grounding."""
        if not hero_name:
            return {}
        key = hero_name.lower()
        if key in self._hero_meta_cache:
            return self._hero_meta_cache[key]
        if not self.opendota:
            return {}
        if hero_id is None:
            hero_id = self._resolve_hero_id(hero_name)
        if hero_id is None:
            return {}
        try:
            details = self.opendota.fetch_hero_details(hero_id)
            if isinstance(details, dict):
                self._hero_meta_cache[key] = details
                return details
        except Exception as e:
            logger.debug(f"OpenDota warm_hero_meta failed for {hero_name}: {e}")
        return {}

    def get_active_suggestions(self) -> list[CoachingSuggestion]:
        return [s for s in self._active if s.status == "active"]

    def get_compliance_stats(self) -> dict[str, Any]:
        followed = sum(1 for s in self._audit_log if s.status == "followed")
        ignored = sum(1 for s in self._audit_log if s.status == "ignored")
        suppressed = sum(1 for s in self._audit_log if s.status == "suppressed")
        surfaced = sum(1 for s in self._audit_log if s.status != "suppressed")
        decided = followed + ignored
        return {
            "surfaced": surfaced,
            "suppressed": suppressed,
            "followed": followed,
            "ignored": ignored,
            "compliance_rate": round(followed / decided, 2) if decided > 0 else None,
            "category_penalties": dict(self._category_penalty),
        }

    def get_post_game_summary(self) -> dict[str, Any]:
        stats = self.get_compliance_stats()
        critical_items = [
            {"title": s.title, "reason": s.reason, "status": s.status, "clock_time": s.clock_time}
            for s in self._audit_log
            if s.priority == "critical"
        ]
        return {
            **stats,
            "critical_moments": critical_items,
            "recent_history": [
                {"category": s.category, "title": s.title, "status": s.status, "confidence": s.confidence}
                for s in self._audit_log[-10:]
            ],
        }

    def _effective_threshold(self, category: str) -> float:
        penalty = self._category_penalty.get(category, 0.0)
        return min(0.90, self.confidence_threshold + penalty)

    def _update_compliance(self, state: LiveMatchState, now: float) -> None:
        items_lower = {i.lower() for i in state.items}
        ability_levels = {a.name.lower(): a.level for a in state.abilities}
        still_active: list[CoachingSuggestion] = []

        for s in self._active:
            if s.status != "active":
                continue

            target = s.target_entity.strip().lower()
            followed = False
            if s.category == "item" and target and any(target in it for it in items_lower):
                followed = True
            elif s.category == "skill" and target:
                for ab_name, lv in ability_levels.items():
                    if target in ab_name and lv > s.baseline_level:
                        followed = True
                        break

            if followed:
                s.status = "followed"
                # Reward trust: decay category penalty
                if s.category in self._category_penalty:
                    self._category_penalty[s.category] = max(0.0, self._category_penalty[s.category] - 0.05)
                continue

            if (now - s.created_at) >= self.suggestion_ttl_seconds:
                s.status = "ignored"
                prev_pen = self._category_penalty.get(s.category, 0.0)
                self._category_penalty[s.category] = min(0.25, prev_pen + 0.08)
                continue

            still_active.append(s)

        self._active = still_active

    def _on_cooldown(self, category: str, now: float) -> bool:
        last_ts = self._last_category_ts.get(category, 0.0)
        return (now - last_ts) < self.category_cooldown_seconds

    def _compute_confidence(
        self,
        state: LiveMatchState,
        has_graph_facts: bool,
        has_llm_output: bool,
        base: float = 0.50,
    ) -> float:
        score = base
        if state.hero_name:
            score += 0.15
        if state.enemy_heroes:
            score += 0.20
        if has_graph_facts:
            score += 0.10
        if has_llm_output:
            score += 0.10
        return round(min(1.0, max(0.0, score)), 2)

    def _fetch_graph_facts(self, state: LiveMatchState) -> list[str]:
        if not self.graph:
            return []
        try:
            heroes = [h for h in [state.hero_name, *state.enemy_heroes] if h]
            abilities = [a.name for a in state.abilities if a.level > 0][:6]
            return self.graph.get_entity_interactions(
                hero_names=heroes,
                ability_names=abilities,
                item_names=state.items[:6],
            )[:6]
        except Exception as e:
            logger.debug(f"LiveCoach graph lookup skipped: {e}")
            return []

    def _ask_llm_suggestion(
        self,
        state: LiveMatchState,
        event: LiveEvent,
        category: str,
        graph_facts: list[str],
    ) -> Optional[dict[str, str]]:
        if not self.llm or not getattr(self.llm, "is_available", True):
            return None
        if not hasattr(self.llm, "ask_fast"):
            return None

        abilities_str = ", ".join(f"{a.name} (Lv {a.level})" for a in state.abilities if a.level > 0) or "Unknown"
        ults = [a for a in state.abilities if a.ultimate and a.level > 0]
        ult_status = "Ready" if any(a.can_cast and a.cooldown == 0 for a in ults) else ("On CD/OOM" if ults else "Unleveled")
        items_str = ", ".join(state.items) or "None"
        enemies_str = ", ".join(state.enemy_heroes) or "Unknown"
        facts_str = "\n".join(f"- {f}" for f in graph_facts) if graph_facts else "None"

        meta = self._hero_meta_cache.get(state.hero_name.lower(), {})
        pop_items = meta.get("popular_items", {})
        early_end, mid_end = (480, 960) if state.game_mode == "turbo" else (900, 1800)
        phase_key = (
            "early_game_items"
            if state.clock_time < early_end
            else ("mid_game_items" if state.clock_time < mid_end else "late_game_items")
        )
        pop_phase = ", ".join(pop_items.get(phase_key, [])[:5]) or "None"
        role_str = state.role or "Unset"
        lane_str = state.lane or "Unset"
        zone_str = f"{state.map_zone}{' (Deep Enemy Side)' if state.overextended else ''}" if state.map_zone else "Unknown"

        prompt = (
            f"Category: {category}\n"
            f"Event: {event.summary}\n"
            f"Mode: {state.game_mode} | Role: {role_str} | Lane: {lane_str}\n"
            f"Hero: {state.hero_name} Lv {state.level} | HP: {state.health_pct}% | Mana: {state.mana_pct}% | Ult: {ult_status} | Clock: {state.clock_display} ({'Day' if state.daytime else 'Night'}) | Gold: {state.gold}g\n"
            f"Map Zone: {zone_str}\n"
            f"Abilities: {abilities_str}\n"
            f"Items: {items_str}\n"
            f"Popular {phase_key}: {pop_phase}\n"
            f"Enemy Lineup: {enemies_str}\n"
            f"Graph Facts:\n{facts_str}"
        )
        try:
            raw = self.llm.ask_fast(_COACH_SYSTEM_PROMPT, prompt, max_tokens=180)
            parsed = _extract_json_obj(raw)
            if parsed and parsed.get("title") and parsed.get("reason"):
                return {
                    "title": str(parsed["title"]).strip()[:80],
                    "reason": str(parsed["reason"]).strip()[:180],
                    "target_entity": str(parsed.get("target_entity") or "").strip()[:60],
                }
        except Exception as e:
            logger.warning(f"LiveCoach ask_fast failed: {e}")
        return None

    def _deterministic_fallback(
        self,
        state: LiveMatchState,
        event: LiveEvent,
        category: str,
    ) -> Optional[tuple[str, str, str]]:
        """Generate grounded rule-based advice when LLM is unavailable."""
        enemies_lower = {e.lower() for e in state.enemy_heroes}
        items_lower = {i.lower() for i in state.items}

        if category == "item":
            heavy_disable = enemies_lower & {"lion", "shadow shaman", "axe", "puck", "invoker", "crystal maiden"}
            if heavy_disable and not any("black king bar" in it for it in items_lower) and state.gold >= 1400:
                names = ", ".join(sorted(h.title() for h in heavy_disable)[:2])
                return (
                    "Build Black King Bar",
                    f"Enemy draft has heavy control ({names}); prioritize BKB before overextending.",
                    "Black King Bar",
                )
            if state.gold >= 2200:
                return (
                    "Spend Unspent Gold",
                    f"You are holding {state.gold}g at {state.clock_display}; convert gold into your next component.",
                    "",
                )
        elif category == "skill" and state.ability_points > 0:
            non_ult = [a for a in state.abilities if not a.ultimate and a.level < 4]
            if non_ult:
                best = max(non_ult, key=lambda a: a.level)
                return (
                    f"Skill {best.name}",
                    f"You have {state.ability_points} unspent point(s); advancing {best.name} spikes your impact.",
                    best.name,
                )
        elif category == "threat" and event.event_type == "overextended":
            if not state.daytime and state.enemy_heroes:
                return (
                    "Watch Nighttime Ganks",
                    f"Deep in {state.map_zone} during night vs. {', '.join(state.enemy_heroes[:2])} — keep vision or back up.",
                    "",
                )
        elif category == "threat" and event.event_type == "death":
            early_cutoff = 600 if state.game_mode == "turbo" else 1200
            if state.deaths >= 2 and state.clock_time < early_cutoff and not any("magic stick" in it or "magic wand" in it or "infused raindrops" in it for it in items_lower):
                return (
                    "Add Early Survivability",
                    f"{state.deaths} deaths before 20:00 — consider Wand, Raindrops, or Bracer/Cloak.",
                    "Magic Wand",
                )
        return None

    def _check_over_silencing_critical(self, state: LiveMatchState, now: float) -> Optional[CoachingSuggestion]:
        """Critical windows that always break through regardless of verbosity penalties."""
        if state.clock_time >= 1500 and state.buyback_cost > state.gold and state.buyback_cooldown == 0:
            deficit = state.buyback_cost - state.gold
            if deficit <= 600:
                key = f"bb_{state.clock_time // 120}"
                if key != self._last_critical_key:
                    self._last_critical_key = key
                    return CoachingSuggestion(
                        category="economy",
                        title="Hold Gold for Buyback",
                        reason=f"Only {deficit}g short of late-game buyback ({state.buyback_cost}g) at {state.clock_display}.",
                        confidence=0.92,
                        priority="critical",
                        trigger_event="buyback_window",
                        clock_time=state.clock_time,
                        created_at=now,
                    )
        if 870 <= state.clock_time < 900:
            key = "tormentor_15"
            if key != self._last_critical_key:
                self._last_critical_key = key
                return CoachingSuggestion(
                    category="objective",
                    title="Prepare for 15:00 Tormentor",
                    reason="Tormentor spawns in <30s — group for a free Aghanim's Shard.",
                    confidence=0.90,
                    priority="critical",
                    trigger_event="tormentor_window",
                    clock_time=state.clock_time,
                    created_at=now,
                )
        return None

    def _record_and_gate(
        self,
        candidate: CoachingSuggestion,
        now: float,
    ) -> Optional[CoachingSuggestion]:
        threshold = self._effective_threshold(candidate.category)
        if candidate.priority != "critical" and candidate.confidence < threshold:
            candidate.status = "suppressed"
            self._audit_log.append(candidate)
            return None

        candidate.status = "active"
        self._last_category_ts[candidate.category] = now
        self._active.append(candidate)
        if len(self._active) > self.max_active_suggestions:
            expired = self._active.pop(0)
            if expired.status == "active":
                expired.status = "expired"
        self._audit_log.append(candidate)
        return candidate

    def evaluate(
        self,
        state: LiveMatchState,
        events: Optional[list[LiveEvent]] = None,
        now: Optional[float] = None,
    ) -> CoachDecision:
        """Evaluate live state + state-diff events into gated suggestions or intentional silence."""
        ts = now if now is not None else time.time()
        if not state.active:
            return CoachDecision(
                silent=True,
                silence_reason="match_inactive",
                compliance_stats=self.get_compliance_stats(),
            )

        self._update_compliance(state, ts)
        events = events or []

        # 1. Over-silencing protection: critical deterministic windows
        crit = self._check_over_silencing_critical(state, ts)
        if crit is not None:
            surfaced = self._record_and_gate(crit, ts)
            if surfaced:
                return CoachDecision(
                    silent=False,
                    suggestions=self.get_active_suggestions(),
                    active_alerts=state.alerts,
                    compliance_stats=self.get_compliance_stats(),
                )

        if not events:
            return CoachDecision(
                silent=not bool(self.get_active_suggestions()),
                silence_reason="no_trigger_events" if not self.get_active_suggestions() else "",
                suggestions=self.get_active_suggestions(),
                active_alerts=state.alerts,
                compliance_stats=self.get_compliance_stats(),
            )

        if any(e.event_type == "match_start" for e in events) and state.hero_name:
            self.warm_hero_meta(state.hero_name)

        event_to_category = {
            "level_up": "skill",
            "gold_threshold": "item",
            "item_purchased": "item",
            "death": "threat",
            "overextended": "threat",
        }

        graph_facts = self._fetch_graph_facts(state)
        surfaced_any = False
        suppressed_reason = ""

        for ev in events:
            category = event_to_category.get(ev.event_type)
            if not category:
                continue
            if self._on_cooldown(category, ts):
                suppressed_reason = "cooldown_active"
                continue

            llm_out = self._ask_llm_suggestion(state, ev, category, graph_facts)
            if llm_out:
                title, reason, target = llm_out["title"], llm_out["reason"], llm_out["target_entity"]
                conf = self._compute_confidence(state, bool(graph_facts), True, base=0.55)
            else:
                fb = self._deterministic_fallback(state, ev, category)
                if not fb:
                    continue
                title, reason, target = fb
                conf = self._compute_confidence(state, bool(graph_facts), False, base=0.50)

            baseline_lv = 0
            if category == "skill" and target:
                for ab in state.abilities:
                    if target.lower() in ab.name.lower():
                        baseline_lv = ab.level
                        break

            priority = "critical" if (ev.event_type == "death" and state.deaths >= 3 and state.clock_time < 1200) else "normal"
            cand = CoachingSuggestion(
                category=category,
                title=title,
                reason=reason,
                confidence=conf,
                priority=priority,
                trigger_event=ev.event_type,
                target_entity=target,
                clock_time=state.clock_time,
                created_at=ts,
                baseline_level=baseline_lv,
            )
            if self._record_and_gate(cand, ts) is not None:
                surfaced_any = True
            else:
                suppressed_reason = "confidence_below_threshold"

        active = self.get_active_suggestions()
        return CoachDecision(
            silent=not surfaced_any and not active,
            silence_reason="" if (surfaced_any or active) else (suppressed_reason or "intentional_silence"),
            suggestions=active,
            active_alerts=state.alerts,
            compliance_stats=self.get_compliance_stats(),
        )
