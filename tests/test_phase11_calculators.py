import tempfile
import unittest
from pathlib import Path

from src.knowledge.game_state_db import GameStateDB
from src.knowledge.vector_store import VectorStore
from src.query.calculators import (
    calculate_armor_multiplier,
    calculate_buyback_cost,
    calculate_physical_ehp,
    evaluate_query_calculations,
)
from src.query.context_assembler import ContextAssembler
from src.query.retriever import KnowledgeRetriever


class TestPhase11Calculators(unittest.TestCase):
    def test_armor_ehp_and_buyback_math(self):
        mult = calculate_armor_multiplier(15)
        self.assertAlmostEqual(mult, 1.0 - (0.9 / 1.9), places=4)
        ehp = calculate_physical_ehp(2000, 15)
        self.assertGreater(ehp, 3700)
        self.assertEqual(calculate_buyback_cost(13000), 1200)

    def test_evaluate_query_calculations_and_retriever(self):
        facts = evaluate_query_calculations("What is my physical ehp with 2000 hp and 15 armor, and buyback at 13000 net worth?")
        self.assertTrue(any("Buyback Cost at 13,000 Net Worth = 1,200 gold" in f for f in facts))
        self.assertTrue(any("Physical Mitigation at 15 Armor" in f for f in facts))

        xp_facts = evaluate_query_calculations("How much xp from level 10 to level 25?")
        self.assertTrue(any("XP from Level 10" in f for f in xp_facts))

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            db = GameStateDB(Path(tmp) / "calc.db")
            vs = VectorStore(Path(tmp) / "chroma")
            db.set_current_patch("7.42a")
            res = KnowledgeRetriever(db, vs).retrieve("What is my buyback cost at 13000 net worth?")
            self.assertEqual(res.confidence, "high")
            ctx = ContextAssembler().assemble(res, "What is my buyback cost at 13000 net worth?")
            self.assertIn("Deterministic Calculations (Verified Math)", ctx)
            self.assertIn("1,200 gold", ctx)


if __name__ == "__main__":
    unittest.main()
