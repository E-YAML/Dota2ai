import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from src.ingestion.opendota import OpenDotaClient
from src.knowledge.game_state_db import GameStateDB
from src.knowledge.vector_store import VectorStore
from src.query.context_assembler import ContextAssembler
from src.query.retriever import KnowledgeRetriever


class TestPhase10MatchAnalyzer(unittest.TestCase):
    @patch("src.ingestion.opendota.httpx.Client")
    def test_fetch_match_evidence_and_context(self, mock_client_cls):
        mock_client = MagicMock()
        mock_client_cls.return_value.__enter__.return_value = mock_client

        match_resp = MagicMock()
        match_resp.json.return_value = {
            "match_id": 8123456789,
            "duration": 2145,
            "radiant_win": False,
            "radiant_score": 28,
            "dire_score": 41,
            "radiant_gold_adv": [0, 500, 1800, -1200, -8500],
            "objectives": [
                {"type": "CHAT_MESSAGE_ROSHAN_KILL", "time": 1520},
            ],
            "players": [
                {
                    "player_slot": 0,
                    "hero_id": 104,
                    "kills": 6,
                    "deaths": 8,
                    "assists": 9,
                    "gold_per_min": 460,
                    "xp_per_min": 520,
                    "net_worth": 15800,
                    "hero_damage": 21000,
                    "tower_damage": 1200,
                    "item_0": 50,
                    "item_1": 1,
                    "item_2": 127,
                    "purchase_log": [
                        {"key": "blink", "time": 720},
                        {"key": "blade_mail", "time": 1050},
                    ],
                },
                {
                    "player_slot": 128,
                    "hero_id": 50,
                    "kills": 3,
                    "deaths": 4,
                    "assists": 22,
                    "gold_per_min": 390,
                    "xp_per_min": 480,
                    "net_worth": 13500,
                    "hero_damage": 11000,
                    "tower_damage": 900,
                    "item_0": 108,
                    "purchase_log": [],
                },
            ],
        }
        mock_client.get.return_value = match_resp

        client = OpenDotaClient(api_key=None)
        ev = client.fetch_match_evidence(
            8123456789,
            hero_id_map={"104": "Legion Commander", "50": "Dazzle"},
            item_id_map={"50": "Phase Boots", "1": "Blink Dagger", "127": "Blade Mail", "108": "Aghanim's Scepter"},
        )
        self.assertIsNotNone(ev)
        self.assertEqual(ev["winner"], "Dire")
        self.assertEqual(ev["duration"], "35:45")
        self.assertTrue(ev["parsed"])
        self.assertIn("Blink@12:00", ev["players"][0]["key_timings"])
        self.assertIn("Peak Radiant lead: +1800g at 2:00", ev["turning_points"])

        # Verify KnowledgeRetriever & ContextAssembler wire match_evidence cleanly
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            db = GameStateDB(Path(tmp) / "m.db")
            vs = VectorStore(Path(tmp) / "chroma")
            db.set_current_patch("7.42a")

            with patch("src.ingestion.opendota.OpenDotaClient.fetch_match_evidence", return_value=ev):
                res = KnowledgeRetriever(db, vs).retrieve("Analyze match 8123456789 why did Radiant lose?")
                self.assertIsNotNone(res.match_evidence)
                self.assertEqual(res.confidence, "high")
                ctx = ContextAssembler().assemble(res, "Analyze match 8123456789")
                self.assertIn("Post-Match Evidence (OpenDota Match 8123456789)", ctx)
                self.assertIn("Blink@12:00", ctx)


if __name__ == "__main__":
    unittest.main()
