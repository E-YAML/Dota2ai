import unittest
import tempfile
from pathlib import Path
from datetime import datetime, timezone

from src.knowledge.game_state_db import GameStateDB
from src.knowledge.vector_store import VectorStore
from src.knowledge.models import HeroData, AbilityData, ItemData, PatchNote
from src.query.retriever import KnowledgeRetriever
from src.query.context_assembler import ContextAssembler


class TestRetrieverAssembler(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = Path(self.temp_dir.name) / "test_dota.db"
        self.chroma_path = Path(self.temp_dir.name) / "chroma"
        
        self.db = GameStateDB(self.db_path)
        self.vs = VectorStore(self.chroma_path)
        self.retriever = KnowledgeRetriever(self.db, self.vs)
        self.assembler = ContextAssembler()

        # Seed test data
        now = datetime.now(timezone.utc)
        self.db.set_current_patch("7.41")

        ab_culling = AbilityData(
            name="Culling Blade",
            internal_name="axe_culling_blade",
            hero="npc_dota_hero_axe",
            description="Deals pure damage and executes enemies under threshold.",
            ability_type="Unit Target",
            damage_type="Pure",
            pierces_spell_immunity=True
        )
        ab_call = AbilityData(
            name="Berserker's Call",
            internal_name="axe_berserkers_call",
            hero="npc_dota_hero_axe",
            ability_type="No Target"
        )
        axe = HeroData(
            name="Axe",
            internal_name="npc_dota_hero_axe",
            primary_attribute="str",
            attack_type="Melee",
            roles=["Initiator", "Durable"],
            abilities=[ab_culling, ab_call],
            patch_version="7.41",
            last_updated=now
        )

        ab_tether = AbilityData(
            name="Tether",
            internal_name="wisp_tether",
            hero="npc_dota_hero_wisp",
            ability_type="Target"
        )
        io = HeroData(
            name="Io",
            internal_name="npc_dota_hero_wisp",
            primary_attribute="all",
            attack_type="Ranged",
            roles=["Support"],
            abilities=[ab_tether],
            patch_version="7.41",
            last_updated=now
        )

        ab_duel = AbilityData(
            name="Duel",
            internal_name="legion_commander_duel",
            hero="npc_dota_hero_legion_commander",
            ability_type="Target"
        )
        lc = HeroData(
            name="Legion Commander",
            internal_name="npc_dota_hero_legion_commander",
            primary_attribute="str",
            attack_type="Melee",
            roles=["Initiator", "Durable", "Carry"],
            abilities=[ab_duel],
            patch_version="7.41",
            last_updated=now
        )

        blink = ItemData(
            name="Blink Dagger",
            internal_name="item_blink",
            cost=2250,
            description="Teleport up to 1200 units.",
            patch_version="7.41",
            last_updated=now
        )

        self.db.upsert_heroes([axe, io, lc])
        self.db.upsert_items([blink])

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_hero_and_ability_retrieval(self):
        result = self.retriever.retrieve("What does Axe Culling Blade do?")
        hero_names = [h.name for h in result.heroes]
        ability_names = [a.name for a in result.abilities]

        self.assertIn("Axe", hero_names)
        self.assertIn("Culling Blade", ability_names)
        self.assertIn("Berserker's Call", ability_names)  # Enriched
        self.assertEqual(result.confidence, "high")

    def test_no_false_substring_match(self):
        # "Io" should NOT match "Legion Commander"
        result = self.retriever.retrieve("What should I buy on Legion Commander?")
        hero_names = [h.name for h in result.heroes]

        self.assertIn("Legion Commander", hero_names)
        self.assertNotIn("Io", hero_names)

    def test_item_retrieval(self):
        result = self.retriever.retrieve("How much does Blink Dagger cost?")
        item_names = [i.name for i in result.items]
        self.assertIn("Blink Dagger", item_names)

    def test_context_assembler(self):
        result = self.retriever.retrieve("What does Axe do?")
        context = self.assembler.assemble(result, "What does Axe do?")

        self.assertIn("Current Patch: 7.41", context)
        self.assertIn("**Axe**", context)
        self.assertIn("Hero Facets have been REMOVED", context)
        self.assertIn("Confidence Level: high", context)


if __name__ == "__main__":
    unittest.main()
