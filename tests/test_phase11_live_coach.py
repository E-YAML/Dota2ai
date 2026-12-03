import unittest
from unittest.mock import MagicMock

from src.interfaces.gsi import AbilityState, LiveEvent, LiveMatchState
from src.query.live_coach import LiveCoach


class TestPhase11LiveCoach(unittest.TestCase):
    def test_intentional_silence_when_no_events_or_low_confidence(self):
        coach = LiveCoach(confidence_threshold=0.75)
        state = LiveMatchState(active=True, hero_name="Axe", level=5, gold=1500, clock_time=360)

        # No events -> silent
        d1 = coach.evaluate(state, events=[], now=100.0)
        self.assertTrue(d1.silent)
        self.assertEqual(d1.silence_reason, "no_trigger_events")

        # Event without enemy lineup or LLM -> confidence 0.65 < 0.75 -> suppressed
        ev = LiveEvent(event_type="gold_threshold", summary="Unspent gold reached 2200g", clock_time=360)
        state.gold = 2200
        d2 = coach.evaluate(state, events=[ev], now=110.0)
        self.assertTrue(d2.silent)
        self.assertEqual(d2.silence_reason, "confidence_below_threshold")
        self.assertEqual(coach.get_compliance_stats()["suppressed"], 1)

    def test_llm_suggestion_and_compliance_followed(self):
        mock_llm = MagicMock()
        mock_llm.is_available = True
        mock_llm.ask_fast.return_value = (
            '{"title": "Buy Black King Bar", '
            '"reason": "Enemy Lion and Puck chain-stun you in fights.", '
            '"target_entity": "Black King Bar"}'
        )
        mock_graph = MagicMock()
        mock_graph.get_entity_interactions.return_value = ["Black King Bar blocks Hex and Dream Coil."]

        coach = LiveCoach(llm=mock_llm, graph=mock_graph, confidence_threshold=0.65)
        state = LiveMatchState(
            active=True,
            hero_name="Axe",
            level=11,
            gold=2300,
            clock_time=960,
            clock_display="16:00",
            items=["Phase Boots", "Blink Dagger"],
            enemy_heroes=["Lion", "Puck"],
            abilities=[AbilityState(slot="ability0", name="Axe Berserkers Call", level=4)],
        )
        ev = LiveEvent(event_type="gold_threshold", summary="Unspent gold reached 2300g", clock_time=960)
        d1 = coach.evaluate(state, events=[ev], now=200.0)
        self.assertFalse(d1.silent)
        self.assertEqual(len(d1.suggestions), 1)
        self.assertEqual(d1.suggestions[0].title, "Buy Black King Bar")
        self.assertGreaterEqual(d1.suggestions[0].confidence, 0.90)

        # Next tick: player buys Black King Bar -> compliance detected as followed!
        state.items.append("Black King Bar")
        d2 = coach.evaluate(state, events=[], now=260.0)
        self.assertTrue(d2.silent)
        stats = coach.get_compliance_stats()
        self.assertEqual(stats["followed"], 1)
        self.assertEqual(stats["compliance_rate"], 1.0)

    def test_ignored_suggestion_raises_penalty_and_critical_breaks_through(self):
        coach = LiveCoach(confidence_threshold=0.65, suggestion_ttl_seconds=120.0, category_cooldown_seconds=30.0)
        state = LiveMatchState(
            active=True,
            hero_name="Legion Commander",
            level=12,
            gold=2300,
            clock_time=800,
            clock_display="13:20",
            items=["Phase Boots", "Blink Dagger"],
            enemy_heroes=["Lion", "Axe"],
        )
        ev = LiveEvent(event_type="gold_threshold", summary="Unspent gold reached 2300g", clock_time=800)
        d1 = coach.evaluate(state, events=[ev], now=100.0)
        self.assertFalse(d1.silent)

        # Fast-forward past TTL without buying BKB -> marked ignored + penalty applied
        d2 = coach.evaluate(state, events=[], now=250.0)
        self.assertTrue(d2.silent)
        stats = coach.get_compliance_stats()
        self.assertEqual(stats["ignored"], 1)
        self.assertGreater(stats["category_penalties"]["item"], 0.0)

        # Over-silencing protection: 15:00 Tormentor window breaks through as critical
        state.clock_time = 880
        state.clock_display = "14:40"
        d3 = coach.evaluate(state, events=[], now=260.0)
        self.assertFalse(d3.silent)
        self.assertEqual(d3.suggestions[0].priority, "critical")
        self.assertIn("Tormentor", d3.suggestions[0].title)

        summary = coach.get_post_game_summary()
        self.assertEqual(len(summary["critical_moments"]), 1)

    def test_overextended_night_warning_and_auto_opendota_meta(self):
        mock_od = MagicMock()
        mock_od.fetch_hero_details.return_value = {
            "popular_items": {"early_game_items": ["Power Treads", "Battle Fury"]},
            "best_against": [],
            "worst_against": [],
        }
        coach = LiveCoach(opendota=mock_od, confidence_threshold=0.65)
        with unittest.mock.patch.object(coach, "_resolve_hero_id", return_value=2):
            state = LiveMatchState(
                active=True,
                hero_name="Axe",
                level=8,
                clock_time=450,
                clock_display="07:30",
                daytime=False,
                map_zone="Dire Side",
                overextended=True,
                enemy_heroes=["Lion", "Puck"],
                game_mode="turbo",
            )
            ev_start = LiveEvent(event_type="match_start", summary="Match tracking active", clock_time=450)
            ev_over = LiveEvent(event_type="overextended", summary="Entered enemy territory", clock_time=450)
            decision = coach.evaluate(state, events=[ev_start, ev_over], now=300.0)
            self.assertFalse(decision.silent)
            self.assertEqual(decision.suggestions[0].title, "Watch Nighttime Ganks")
            mock_od.fetch_hero_details.assert_called_once_with(2)


if __name__ == "__main__":
    unittest.main()
