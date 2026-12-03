import unittest
from unittest.mock import MagicMock

from src.ingestion.patch_watcher import check_for_new_patch, sync_if_needed
from src.knowledge.graph_store import LocalGraphStore
from src.knowledge.store_factory import create_stores
from src.query.context_assembler import ContextAssembler
from src.query.graph_engine import LangGraphQueryRunner
from src.query.retriever import KnowledgeRetriever


class TestPhase6PatchWatcherAndGoldenEvals(unittest.TestCase):
    def test_patch_watcher_skips_when_unchanged_and_runs_on_new_patch(self):
        mock_db = MagicMock()
        mock_db.get_current_patch.return_value = "7.41"
        mock_pipeline = MagicMock()

        # Case 1: Valve still on 7.41 -> skip
        self.assertIsNone(check_for_new_patch("7.41", valve_fetcher=lambda: "7.41"))
        res_skip = sync_if_needed(
            force=False,
            pipeline_fn=mock_pipeline,
            valve_fetcher=lambda: "7.41",
            db=mock_db,
        )
        self.assertFalse(res_skip["updated"])
        mock_pipeline.assert_not_called()

        # Case 2: Valve releases 7.42 -> trigger pipeline
        self.assertEqual(check_for_new_patch("7.41", valve_fetcher=lambda: "7.42"), "7.42")
        res_run = sync_if_needed(
            force=False,
            pipeline_fn=mock_pipeline,
            valve_fetcher=lambda: "7.42",
            db=mock_db,
        )
        self.assertTrue(res_run["updated"])
        self.assertEqual(res_run["detected_patch"], "7.42")
        mock_pipeline.assert_called_once()

    def test_golden_benchmark_questions_grounding(self):
        """Verify all core user benchmark questions retrieve exact, patch-grounded facts."""
        db, vs = create_stores()
        stats = db.get_stats()
        if stats.get("heroes", 0) == 0:
            self.skipTest("Local DB not populated; run run_ingestion.py first.")

        graph = LocalGraphStore(db)
        retriever = KnowledgeRetriever(db, vs, graph=graph)
        assembler = ContextAssembler()

        mock_llm = MagicMock()
        mock_llm.active_provider_name = "MockEval"
        mock_llm.ask.side_effect = lambda q, ctx: ctx

        runner = LangGraphQueryRunner(retriever, assembler, mock_llm)

        # 1. Axe ult vs Dazzle Shallow Grave
        s1 = runner.run("what happens when axe ult a dazzle on grave")
        ctx1 = s1["context"]
        self.assertIn("**Axe**", ctx1)
        self.assertIn("**Dazzle**", ctx1)
        self.assertIn("Culling Blade", ctx1)
        self.assertIn("Shallow Grave", ctx1)
        self.assertIn("does_not_kill", ctx1)

        # 2. LC Aghanim's Scepter upgrade
        s2 = runner.run("what happens when lc purchase agahnim now")
        ctx2 = s2["context"]
        self.assertIn("**Legion Commander**", ctx2)
        self.assertIn("Aghanim's Scepter", ctx2)
        self.assertIn("Duel", ctx2)
        self.assertIn("Press the Attack", ctx2)

        # 3. Purpose of buying Blink Dagger on Axe
        s3 = runner.run("what is the purpose of buying blink dagger for axe")
        ctx3 = s3["context"]
        self.assertIn("**Axe**", ctx3)
        self.assertIn("**Blink Dagger**", ctx3)
        self.assertIn("SYNERGIZES_WITH", ctx3)

        # 4. Removed facets check
        s4 = runner.run("are facets still in the game?")
        ctx4 = s4["context"]
        self.assertIn("REMOVED", ctx4)


if __name__ == "__main__":
    unittest.main()
