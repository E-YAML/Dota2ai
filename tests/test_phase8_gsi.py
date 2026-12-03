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


if __name__ == "__main__":
    unittest.main()
