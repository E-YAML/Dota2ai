import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

from src.ingestion.opendota import OpenDotaClient
from src.knowledge.game_state_db import GameStateDB
from src.knowledge.models import HeroData
from src.knowledge.vector_store import VectorStore
from src.query.context_assembler import ContextAssembler
from src.query.retriever import KnowledgeRetriever


class TestPhase7OpenDotaMeta(unittest.TestCase):
    @patch("src.ingestion.opendota.httpx.Client")
    def test_fetch_hero_stats_and_details(self, mock_client_cls):
        mock_client = MagicMock()
        mock_client_cls.return_value.__enter__.return_value = mock_client

        stats_resp = MagicMock()
        stats_resp.json.return_value = [
            {
                "id": 104,
                "name": "npc_dota_hero_legion_commander",
                "localized_name": "Legion Commander",
                "pub_pick": 1000,
                "pub_win": 530,
                "8_pick": 200,
                "8_win": 104,
                "pro_pick": 20,
                "pro_ban": 10,
                "pro_win": 11,
            }
        ]
        pop_resp = MagicMock()
        pop_resp.json.return_value = {
            "early_game_items": {"50": 400, "1": 350},
            "mid_game_items": {"127": 300, "116": 250},
        }
        matchup_resp = MagicMock()
        matchup_resp.json.return_value = [
            {"hero_id": 2, "games_played": 100, "wins": 58},
            {"hero_id": 50, "games_played": 100, "wins": 41},
        ]
        mock_client.get.side_effect = [stats_resp, pop_resp, matchup_resp]

        client = OpenDotaClient(api_key=None)
        stats = client.fetch_hero_stats()
        self.assertEqual(len(stats), 1)
        self.assertEqual(stats[0]["pub_win_rate"], 53.0)
        self.assertEqual(stats[0]["immortal_win_rate"], 52.0)

        details = client.fetch_hero_details(
            104,
            item_id_map={"50": "Phase Boots", "1": "Blink Dagger", "127": "Blade Mail", "116": "Black King Bar"},
            hero_id_map={"2": "Axe", "50": "Dazzle"},
        )
        self.assertIn("Phase Boots", details["popular_items"]["early_game_items"])
        self.assertEqual(details["best_against"][0]["hero"], "Axe")
        self.assertEqual(details["worst_against"][0]["hero"], "Dazzle")

    def test_hero_meta_db_and_context_assembler(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            db = GameStateDB(Path(tmp) / "meta.db")
            vs = VectorStore(Path(tmp) / "chroma")
            db.set_current_patch("7.42a")

            now = datetime.now(timezone.utc)
            lc = HeroData(
                name="Legion Commander",
                internal_name="npc_dota_hero_legion_commander",
                primary_attribute="str",
                attack_type="Melee",
                roles=["Carry"],
                abilities=[],
                patch_version="7.42a",
                last_updated=now,
            )
            db.upsert_heroes([lc])
            db.upsert_hero_meta(
                [
                    {
                        "hero_id": 104,
                        "internal_name": "npc_dota_hero_legion_commander",
                        "name": "Legion Commander",
                        "pub_pick": 1000,
                        "pub_win_rate": 53.0,
                        "immortal_win_rate": 52.0,
                        "popular_items": {
                            "early_game_items": ["Phase Boots", "Blink Dagger"],
                            "mid_game_items": ["Blade Mail", "Black King Bar"],
                        },
                        "best_against": [{"hero": "Anti-Mage", "win_rate": 56.5, "games": 200}],
                        "worst_against": [{"hero": "Dazzle", "win_rate": 43.2, "games": 150}],
                    }
                ]
            )

            retriever = KnowledgeRetriever(db, vs)
            res = retriever.retrieve("What should I buy on Legion Commander?")
            self.assertEqual(len(res.hero_meta), 1)
            ctx = ContextAssembler().assemble(res, "What should I buy on Legion Commander?")
            self.assertIn("Live Meta, Popular Builds & Matchups (OpenDota)", ctx)
            self.assertIn("Pub Win Rate: 53.0%", ctx)
            self.assertIn("Blade Mail", ctx)
            self.assertIn("Dazzle (43.2%)", ctx)


if __name__ == "__main__":
    unittest.main()
