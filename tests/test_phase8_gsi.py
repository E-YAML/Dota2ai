import unittest
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from src.interfaces.api import create_app
from src.interfaces.gsi import GSIManager, generate_gsi_cfg, parse_gsi_payload
from src.query.retriever import RetrievalResult


class TestPhase8GSI(unittest.TestCase):
    def test_parse_gsi_payload_and_alerts(self):
        payload = {
            "map": {"clock_time": 890, "daytime": False, "roshan_state": "alive", "game_state": "DOTA_GAMERULES_STATE_GAME_IN_PROGRESS"},
            "player": {"gold": 1950, "net_worth": 14200, "gpm": 540, "xpm": 610, "kills": 7, "deaths": 2, "assists": 9, "last_hits": 160, "denies": 14},
            "hero": {
                "name": "npc_dota_hero_legion_commander",
                "level": 16,
                "health": 1800,
                "max_health": 2000,
                "mana": 500,
                "max_mana": 700,
                "alive": True,
                "buyback_cost": 1300,
                "buyback_cooldown": 0,
                "aghanims_scepter": False,
                "aghanims_shard": True,
            },
            "items": {
                "slot0": {"name": "item_phase_boots"},
                "slot1": {"name": "item_blink"},
                "slot2": {"name": "item_blade_mail"},
                "slot3": {"name": "empty"},
                "neutral0": {"name": "item_vambrace"},
            },
        }
        state = parse_gsi_payload(payload)
        self.assertTrue(state.active)
        self.assertEqual(state.hero_name, "Legion Commander")
        self.assertEqual(state.clock_display, "14:50")
        self.assertIn("Blade Mail", state.items)
        self.assertIn("Vambrace", state.items)
        self.assertTrue(any("Tormentor spawns at 15:00" in a for a in state.alerts))
        self.assertTrue(any("Stack window" in a for a in state.alerts))
        self.assertTrue(any("Buyback ready" in a for a in state.alerts))

    def test_gsi_manager_and_cfg_generator(self):
        cfg = generate_gsi_cfg("http://127.0.0.1:8000/gsi", token="my_secret")
        self.assertIn('"uri"       "http://127.0.0.1:8000/gsi"', cfg)
        self.assertIn('"token" "my_secret"', cfg)

        mgr = GSIManager(stale_after_seconds=60.0)
        self.assertFalse(mgr.get_state().active)
        mgr.update({"map": {"clock_time": 120}, "hero": {"name": "npc_dota_hero_axe", "level": 4}, "player": {"gold": 600}})
        ctx = mgr.format_context()
        self.assertIn("Axe (Level 4", ctx)
        self.assertIn("02:00", ctx)

    def test_fastapi_gsi_endpoints_inject_live_context(self):
        mock_engine = MagicMock()
        mock_engine.active_provider = "Groq"
        mock_engine.is_ready.return_value = True
        mock_engine.last_trace = []
        mock_engine.get_stats.return_value = {"current_patch": "7.42a"}
        mock_engine.query_with_details.return_value = (
            "Buy Black King Bar next.",
            "ctx",
            RetrievalResult(current_patch="7.42a", confidence="high"),
        )

        app = create_app(engine=mock_engine, access_key="secret123", rate_limit_per_min=20)
        client = TestClient(app)

        # Invalid GSI token -> 401
        r_bad = client.post("/gsi", json={"auth": {"token": "wrong"}, "map": {"clock_time": 600}})
        self.assertEqual(r_bad.status_code, 401)

        # Valid GSI push -> 200
        r_ok = client.post(
            "/gsi",
            json={
                "auth": {"token": "secret123"},
                "map": {"clock_time": 900},
                "hero": {"name": "npc_dota_hero_axe", "level": 12},
                "player": {"gold": 2500, "net_worth": 9800},
            },
        )
        self.assertEqual(r_ok.status_code, 200)
        self.assertEqual(r_ok.json()["hero"], "Axe")

        # GET /gsi returns live state
        self.assertEqual(client.get("/gsi").json()["clock_display"], "15:00")

        # GET /gsi/config returns Valve .cfg text
        r_cfg = client.get("/gsi/config")
        self.assertEqual(r_cfg.status_code, 200)
        self.assertIn("Dota 2 AI Assistant Integration", r_cfg.text)

        # POST /chat passes live_context to QueryEngine
        r_chat = client.post(
            "/chat",
            json={"question": "What should I buy next?"},
            headers={"X-API-Key": "secret123"},
        )
        self.assertEqual(r_chat.status_code, 200)
        called_kwargs = mock_engine.query_with_details.call_args.kwargs
        self.assertIn("Axe (Level 12", called_kwargs["live_context"])

    def test_abilities_draft_and_state_diff_events(self):
        cfg = generate_gsi_cfg("http://127.0.0.1:8000/gsi")
        self.assertIn('"draft"        "1"', cfg)

        mgr = GSIManager(stale_after_seconds=60.0)
        # 1. Initial tick -> match_start + abilities + draft enemy resolution
        p1 = {
            "map": {"clock_time": 300, "roshan_state": "alive"},
            "player": {"team_name": "radiant", "gold": 800, "deaths": 0},
            "hero": {"name": "npc_dota_hero_axe", "level": 5, "ability_points": 0, "alive": True},
            "abilities": {
                "ability0": {"name": "axe_berserkers_call", "level": 2, "can_cast": True},
                "ability1": {"name": "axe_battle_hunger", "level": 1, "can_cast": True},
                "ability2": {"name": "axe_counter_helix", "level": 2, "passive": True},
                "ability3": {"name": "generic_hidden", "level": 0},
            },
            "items": {"slot0": {"name": "item_phase_boots"}},
            "draft": {
                "team2": {"pick0_class": "npc_dota_hero_axe"},
                "team3": {"pick0_class": "npc_dota_hero_lion", "pick1_class": "npc_dota_hero_juggernaut"},
            },
        }
        s1 = mgr.update(p1)
        self.assertEqual(len(s1.abilities), 3)
        self.assertEqual(s1.abilities[0].name, "Axe Berserkers Call")
        self.assertEqual(s1.enemy_heroes, ["Lion", "Juggernaut"])
        self.assertEqual([e.event_type for e in mgr.get_last_events()], ["match_start"])

        # 2. Level up + skill leveled + item purchased + gold threshold
        p2 = {
            "map": {"clock_time": 420, "roshan_state": "alive"},
            "player": {"team_name": "radiant", "gold": 2250, "deaths": 0},
            "hero": {"name": "npc_dota_hero_axe", "level": 6, "ability_points": 0, "alive": True},
            "abilities": {
                "ability0": {"name": "axe_berserkers_call", "level": 2, "can_cast": True},
                "ability1": {"name": "axe_battle_hunger", "level": 1, "can_cast": True},
                "ability2": {"name": "axe_counter_helix", "level": 2, "passive": True},
                "ability5": {"name": "axe_culling_blade", "level": 1, "ultimate": True},
            },
            "items": {"slot0": {"name": "item_phase_boots"}, "slot1": {"name": "item_blink"}},
        }
        s2 = mgr.update(p2)
        # Manual/prior enemy lineup preserved when draft omitted in later ticks
        self.assertEqual(s2.enemy_heroes, ["Lion", "Juggernaut"])
        event_types = [e.event_type for e in mgr.get_last_events()]
        self.assertIn("level_up", event_types)
        self.assertIn("ability_leveled", event_types)
        self.assertIn("item_purchased", event_types)
        self.assertIn("gold_threshold", event_types)

        # 3. Death + respawn + manual enemy override
        mgr.set_enemy_heroes(["npc_dota_hero_lion", "Slark", "Puck"])
        p3 = {
            "map": {"clock_time": 460, "roshan_state": "respawn_base"},
            "player": {"team_name": "radiant", "gold": 1900, "deaths": 1},
            "hero": {"name": "npc_dota_hero_axe", "level": 6, "alive": False},
            "items": {"slot0": {"name": "item_phase_boots"}, "slot1": {"name": "item_blink"}},
        }
        s3 = mgr.update(p3)
        self.assertEqual(s3.enemy_heroes, ["Lion", "Slark", "Puck"])
        ev3 = [e.event_type for e in mgr.get_last_events()]
        self.assertIn("death", ev3)
        self.assertIn("roshan_change", ev3)
        self.assertNotIn("gold_threshold", ev3)  # already crossed 2200g milestone

        ctx = mgr.format_context()
        self.assertIn("Enemy Lineup: Lion, Slark, Puck", ctx)

    def test_lotus_neutral_alerts_and_live_coach_api_endpoints(self):
        mock_engine = MagicMock()
        mock_engine.active_provider = "Groq"
        mock_engine.is_ready.return_value = True
        mock_engine.last_trace = []
        mock_engine.llm = None
        mock_engine.graph = None
        mock_engine.get_stats.return_value = {"current_patch": "7.42a"}

        app = create_app(engine=mock_engine, access_key="secret123", rate_limit_per_min=30)
        client = TestClient(app)

        # Set manual 5-hero enemy lineup via /gsi/matchup
        r_m = client.post("/gsi/matchup", json={"enemy_heroes": ["Lion", "Puck", "Axe"]})
        self.assertEqual(r_m.status_code, 200)
        self.assertEqual(r_m.json()["enemy_heroes"], ["Lion", "Puck", "Axe"])

        # Tick 1: match start at 17:05 (Tier 2 Neutral + Healing Lotus at 17:45? Let's test 17:05 for Neutral Tier 2)
        r1 = client.post(
            "/gsi",
            json={
                "auth": {"token": "secret123"},
                "map": {"clock_time": 1025, "daytime": True},
                "hero": {"name": "npc_dota_hero_legion_commander", "level": 11, "alive": True},
                "player": {"gold": 900, "net_worth": 8500},
                "items": {"slot0": {"name": "item_phase_boots"}},
            },
        )
        self.assertEqual(r1.status_code, 200)
        gsi_state = client.get("/gsi").json()
        self.assertTrue(any("Tier 2 Neutral Items unlocked" in a for a in gsi_state["alerts"]))

        # Tick 2: cross 1400g gold threshold -> deterministic BKB suggestion surfaces via /gsi/suggestions
        r2 = client.post(
            "/gsi",
            json={
                "auth": {"token": "secret123"},
                "map": {"clock_time": 1068, "daytime": True},
                "hero": {"name": "npc_dota_hero_legion_commander", "level": 11, "alive": True},
                "player": {"gold": 2300, "net_worth": 9900},
                "items": {"slot0": {"name": "item_phase_boots"}},
            },
        )
        self.assertEqual(r2.status_code, 200)
        self.assertFalse(r2.json()["silent"])
        self.assertGreaterEqual(r2.json()["suggestions_count"], 1)

        sugg = client.get("/gsi/suggestions").json()
        self.assertFalse(sugg["silent"])
        self.assertEqual(sugg["suggestions"][0]["target_entity"], "Black King Bar")

        summary = client.get("/gsi/summary").json()
        self.assertGreaterEqual(summary["surfaced"], 1)

        coach_page = client.get("/coach")
        self.assertEqual(coach_page.status_code, 200)
        self.assertIn('new EventSource("/gsi/stream")', coach_page.text)
        self.assertIn("speechSynthesis", coach_page.text)
        self.assertIn("/gsi/review", coach_page.text)

    def test_map_zone_role_lane_turbo_and_post_match_review(self):
        mock_engine = MagicMock()
        mock_engine.active_provider = "Groq"
        mock_engine.is_ready.return_value = True
        mock_engine.last_trace = []
        mock_engine.llm = None
        mock_engine.graph = None
        mock_engine.get_stats.return_value = {"current_patch": "7.42a"}

        app = create_app(engine=mock_engine, access_key="secret123", rate_limit_per_min=30)
        client = TestClient(app)

        r_ctx = client.post(
            "/gsi/matchup",
            json={
                "enemy_heroes": ["Lion", "Axe"],
                "role": "Pos 1 Carry",
                "lane": "Safelane",
                "game_mode": "turbo",
            },
        )
        self.assertEqual(r_ctx.status_code, 200)
        self.assertEqual(r_ctx.json()["player_context"]["game_mode"], "turbo")

        # Tick with xpos/ypos on Dire side as Radiant -> overextended=True
        r_gsi = client.post(
            "/gsi",
            json={
                "auth": {"token": "secret123"},
                "map": {"clock_time": 420, "daytime": False},
                "player": {"team_name": "radiant", "gold": 1200},
                "hero": {"name": "npc_dota_hero_juggernaut", "level": 8, "alive": True, "xpos": 3200, "ypos": 2500},
            },
        )
        self.assertEqual(r_gsi.status_code, 200)
        st = client.get("/gsi").json()
        self.assertEqual(st["map_zone"], "Dire Side")
        self.assertTrue(st["overextended"])
        self.assertEqual(st["role"], "Pos 1 Carry")
        self.assertEqual(st["game_mode"], "turbo")

        # Post-match review endpoint (with mocked OpenDotaClient)
        from unittest.mock import patch
        with patch("src.interfaces.api.OpenDotaClient.fetch_match_evidence", return_value="Match 123456: Radiant Win"):
            r_rev = client.post("/gsi/review", json={"match_id": 123456})
        self.assertEqual(r_rev.status_code, 200)
        self.assertEqual(r_rev.json()["match_id"], 123456)
        self.assertIn("Match 123456", r_rev.json()["match_evidence"])


if __name__ == "__main__":
    unittest.main()
