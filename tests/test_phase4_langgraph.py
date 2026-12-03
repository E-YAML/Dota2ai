import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

from src.knowledge.game_state_db import GameStateDB
from src.knowledge.models import AbilityData, HeroData, ItemData, PatchNote
from src.knowledge.vector_store import VectorStore
from src.query.context_assembler import ContextAssembler
from src.query.engine import QueryEngine
from src.query.graph_engine import LangGraphQueryRunner, classify_intent
from src.query.llm_chain import DotaLLM
from src.query.retriever import KnowledgeRetriever, RetrievalResult


class TestPhase4LangGraphEngine(unittest.TestCase):
    def test_intent_classification(self):
        self.assertEqual(classify_intent("What happened to facets?"), "removed_feature")
        self.assertEqual(classify_intent("What changed in patch 7.42?"), "patch_diff")
        self.assertEqual(classify_intent("What happens when lc purchases agahnim now?"), "item_purpose")
        self.assertEqual(classify_intent("What happens when axe ults a dazzle on grave?"), "interaction")
        self.assertEqual(classify_intent("Tell me about Axe"), "general")

    def test_langgraph_retry_on_low_grounding(self):
        mock_retriever = MagicMock()
        mock_retriever.db = MagicMock()
        low_result = RetrievalResult(confidence="low", current_patch="7.41")
        med_result = RetrievalResult(
            confidence="medium",
            mechanic_docs=["Debuff Immunity blocks non-piercing spells."],
            current_patch="7.41",
        )
        mock_retriever.retrieve.side_effect = [low_result, med_result]

        mock_llm = MagicMock()
        mock_llm.active_provider_name = "Groq"
        mock_llm.ask.return_value = "Grounded answer"

        runner = LangGraphQueryRunner(mock_retriever, ContextAssembler(), mock_llm)
        state = runner.run("How does debuff immunity work?")

        self.assertEqual(mock_retriever.retrieve.call_count, 2)
        self.assertEqual(state["retry_count"], 1)
        self.assertEqual(state["answer"], "Grounded answer")
        self.assertTrue(any("triggering broadened retry" in t for t in state["trace"]))

    @patch("src.query.llm_chain.httpx.Client")
    def test_groq_multi_key_rotation(self, mock_client_cls):
        mock_ok = MagicMock()
        mock_ok.status_code = 200
        mock_ok.raise_for_status.return_value = None
        mock_ok.json.return_value = {"choices": [{"message": {"content": "Key 2 succeeded"}}]}

        mock_client = MagicMock()
        # First key fails on 3 models, second key succeeds on first model
        mock_client.post.side_effect = [
            Exception("429 key1"),
            Exception("429 key1"),
            Exception("429 key1"),
            mock_ok,
        ]
        mock_client_cls.return_value.__enter__.return_value = mock_client

        llm = DotaLLM(groq_api_key="gsk_key1,gsk_key2", load_defaults=False)
        self.assertEqual(len(llm.groq_api_keys), 2)
        ans = llm.ask("Question", "Context")
        self.assertEqual(ans, "Key 2 succeeded")

    def test_query_engine_with_langgraph_and_cache(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            db = GameStateDB(Path(tmp) / "lg.db")
            vs = VectorStore(Path(tmp) / "chroma")
            db.seed_aliases()
            db.set_current_patch("7.41")

            now = datetime.now(timezone.utc)
            lc = HeroData(
                name="Legion Commander",
                internal_name="npc_dota_hero_legion_commander",
                primary_attribute="str",
                attack_type="Melee",
                roles=["Carry"],
                abilities=[
                    AbilityData(
                        name="Duel",
                        internal_name="legion_commander_duel",
                        hero="npc_dota_hero_legion_commander",
                        ability_type="Unit Target",
                        aghanims_scepter="Winning Duel casts Press the Attack around LC.",
                    )
                ],
                patch_version="7.41",
                last_updated=now,
            )
            aghs = ItemData(
                name="Aghanim's Scepter",
                internal_name="item_ultimate_scepter",
                cost=4200,
                patch_version="7.41",
                last_updated=now,
            )
            db.upsert_heroes([lc])
            db.upsert_items([aghs])
            db.upsert_patch_notes([PatchNote(patch_version="7.41", category="hero", target="Legion Commander", changes=["+1 armor"])])

            mock_llm = MagicMock()
            mock_llm.is_available = True
            mock_llm.active_provider_name = "Groq"
            mock_llm.ask.return_value = "Winning Duel triggers Press the Attack around LC. (Patch 7.41)"

            engine = QueryEngine(db=db, vectors=vs, llm=mock_llm)
            ans1, ctx1, res1 = engine.query_with_details("What happens when lc buys aghs?")
            self.assertIn("Press the Attack", ans1)
            self.assertIn("Legion Commander", ctx1)
            self.assertIsNotNone(res1)
            self.assertGreaterEqual(len(engine.last_trace), 5)

            # Second identical query should hit cache without calling LLM again
            ans2, _, _ = engine.query_with_details("what happens when lc buys aghs?")
            self.assertEqual(ans2, ans1)
            self.assertEqual(mock_llm.ask.call_count, 1)

    def test_follow_up_history_carries_forward_hero(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            db = GameStateDB(Path(tmp) / "hist.db")
            vs = VectorStore(Path(tmp) / "chroma")
            db.set_current_patch("7.42a")

            now = datetime.now(timezone.utc)
            wd = HeroData(
                name="Witch Doctor",
                internal_name="npc_dota_hero_witch_doctor",
                primary_attribute="int",
                attack_type="Ranged",
                roles=["Support"],
                abilities=[],
                patch_version="7.42a",
                last_updated=now,
            )
            db.upsert_heroes([wd])

            mock_llm = MagicMock()
            mock_llm.is_available = False
            mock_llm.active_provider_name = "Offline"
            mock_llm.ask.return_value = "Witch Doctor Level 25 talents"

            engine = QueryEngine(db=db, vectors=vs, llm=mock_llm)
            history = [
                {"role": "user", "content": "best choice for witch doctor level 30 talent now"},
                {"role": "assistant", "content": "At level 30 Witch Doctor unlocks all remaining talents."},
            ]
            _, ctx, res = engine.query_with_details("what about level 25", use_cache=False, history=history)
            self.assertIn("Witch Doctor", [h.name for h in res.heroes])
            self.assertIn("**Witch Doctor**", ctx)


if __name__ == "__main__":
    unittest.main()
