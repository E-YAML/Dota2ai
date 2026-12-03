import unittest
import tempfile
from pathlib import Path
from datetime import datetime, timezone

from src.knowledge.game_state_db import GameStateDB
from src.knowledge.models import HeroData, AbilityData, ItemData, PatchNote


class TestGameStateDB(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = Path(self.temp_dir.name) / "test_dota2.db"
        self.db = GameStateDB(self.db_path)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_upsert_and_get_hero(self):
        now = datetime.now(timezone.utc)
        ab = AbilityData(
            name="Culling Blade",
            internal_name="axe_culling_blade",
            hero="npc_dota_hero_axe",
            ability_type="Target",
            damage_type="Pure"
        )
        hero = HeroData(
            name="Axe",
            internal_name="npc_dota_hero_axe",
            primary_attribute="str",
            attack_type="Melee",
            roles=["Initiator", "Durable"],
            abilities=[ab],
            patch_version="7.41",
            last_updated=now
        )

        self.db.upsert_heroes([hero])
        fetched = self.db.get_hero("Axe")
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched.name, "Axe")
        self.assertEqual(fetched.internal_name, "npc_dota_hero_axe")

        # Test case-insensitive lookup
        fetched_lower = self.db.get_hero("axe")
        self.assertIsNotNone(fetched_lower)

        # Test ability lookup
        fetched_ab = self.db.get_ability("Culling Blade")
        self.assertIsNotNone(fetched_ab)
        self.assertEqual(fetched_ab.hero, "npc_dota_hero_axe")

        # Test hero abilities
        hero_abs = self.db.get_hero_abilities("Axe")
        self.assertEqual(len(hero_abs), 1)
        self.assertEqual(hero_abs[0].name, "Culling Blade")

    def test_upsert_and_get_item(self):
        now = datetime.now(timezone.utc)
        item = ItemData(
            name="Blink Dagger",
            internal_name="item_blink",
            cost=2250,
            description="Teleport",
            patch_version="7.41",
            last_updated=now
        )
        self.db.upsert_items([item])

        fetched = self.db.get_item("Blink Dagger")
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched.cost, 2250)

        # Search items
        results = self.db.search_items("Blink")
        self.assertEqual(len(results), 1)

    def test_patch_notes_deduplication(self):
        p1 = PatchNote(patch_version="7.41", category="general", target="general", changes=["Map updated"])
        p2 = PatchNote(patch_version="7.41", category="hero", target="Axe", changes=["Armor increased"])

        # Insert twice to test deduplication
        self.db.upsert_patch_notes([p1, p2])
        self.db.upsert_patch_notes([p1, p2])

        notes = self.db.get_patch_notes("7.41")
        self.assertEqual(len(notes), 2)

    def test_current_patch(self):
        self.db.set_current_patch("7.41")
        self.assertEqual(self.db.get_current_patch(), "7.41")


if __name__ == "__main__":
    unittest.main()
