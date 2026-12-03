import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock

from src.knowledge.aliases import resolve_aliases_in_text
from src.knowledge.embeddings import EmbeddingProvider
from src.knowledge.game_state_db import GameStateDB
from src.knowledge.models import AbilityData, HeroData, ItemData, PatchNote
from src.knowledge.store_factory import is_valid_database_url
from src.knowledge.supabase_store import SupabaseGameStore
from src.knowledge.vector_store import VectorStore
from src.query.retriever import KnowledgeRetriever


class _FakeCursor:
    def __init__(self, fetchone_values=None, fetchall_values=None):
        self.executed = []
        self._fetchone_values = list(fetchone_values or [])
        self._fetchall_values = list(fetchall_values or [])

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, sql, params=None):
        self.executed.append((sql, params))

    def executemany(self, sql, params_seq):
        for params in params_seq:
            self.executed.append((sql, params))

    def fetchone(self):
        if self._fetchone_values:
            return self._fetchone_values.pop(0)
        return None

    def fetchall(self):
        if self._fetchall_values:
            return self._fetchall_values.pop(0)
        return []


class _FakeConn:
    def __init__(self, cursor: _FakeCursor):
        self._cursor = cursor
        self.committed = False
        self.closed = False

    def cursor(self):
        return self._cursor

    def commit(self):
        self.committed = True

    def close(self):
        self.closed = True


class TestPhase1AliasesAndStores(unittest.TestCase):
    def test_alias_resolution_shorthand(self):
        matches = resolve_aliases_in_text("What happens when lc purchases agahnim now?")
        canonical = {(m.entity_type, m.canonical_name) for m in matches}
        self.assertIn(("hero", "Legion Commander"), canonical)
        self.assertIn(("item", "Aghanim's Scepter"), canonical)

        matches_grave = resolve_aliases_in_text("what happens when axe ults a dazzle on grave")
        canonical_grave = {(m.entity_type, m.canonical_name) for m in matches_grave}
        self.assertIn(("ability", "Shallow Grave"), canonical_grave)

    def test_sqlite_aliases_cache_and_feedback(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            db = GameStateDB(Path(tmp) / "v2_test.db")
            count = db.seed_aliases()
            self.assertGreater(count, 40)

            lc_entry = db.resolve_alias("LC")
            self.assertIsNotNone(lc_entry)
            self.assertEqual(lc_entry.canonical_name, "Legion Commander")

            db.set_cached_answer(
                "What does Axe do?",
                "7.41",
                "Axe executes targets below threshold.",
                metadata={"confidence": "high"},
            )
            cached = db.get_cached_answer("  what does axe do? ", "7.41")
            self.assertIsNotNone(cached)
            self.assertEqual(cached["answer"], "Axe executes targets below threshold.")
            self.assertIsNone(db.get_cached_answer("What does Axe do?", "7.42"))

            db.save_feedback("What does Axe do?", "Axe executes...", rating=1, patch_version="7.41", comment="Accurate")
            db.log_chat(
                question="What does Axe do?",
                answer="Axe executes...",
                patch_version="7.41",
                session_id="sess123",
                rewritten_question="What does Axe do?",
                confidence="high",
                provider="Groq",
                from_cache=False,
                latency_ms=120,
            )
            logs = db.get_recent_chat_logs(limit=5)
            self.assertEqual(len(logs), 1)
            self.assertEqual(logs[0]["session_id"], "sess123")
            self.assertEqual(logs[0]["latency_ms"], 120)

            stats = db.get_stats()
            self.assertEqual(stats["backend"], "sqlite")
            self.assertEqual(stats["aliases"], count)

    def test_retriever_resolves_aliases(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            db = GameStateDB(Path(tmp) / "ret.db")
            vs = VectorStore(Path(tmp) / "chroma")
            db.seed_aliases()
            db.set_current_patch("7.41")

            now = datetime.now(timezone.utc)
            duel = AbilityData(
                name="Duel",
                internal_name="legion_commander_duel",
                hero="npc_dota_hero_legion_commander",
                ability_type="Unit Target",
            )
            lc = HeroData(
                name="Legion Commander",
                internal_name="npc_dota_hero_legion_commander",
                primary_attribute="str",
                attack_type="Melee",
                roles=["Initiator", "Carry"],
                abilities=[duel],
                patch_version="7.41",
                last_updated=now,
            )
            aghs = ItemData(
                name="Aghanim's Scepter",
                internal_name="item_ultimate_scepter",
                cost=4200,
                description="Upgrades abilities.",
                patch_version="7.41",
                last_updated=now,
            )
            db.upsert_heroes([lc])
            db.upsert_items([aghs])

            retriever = KnowledgeRetriever(db, vs)
            res = retriever.retrieve("What happens when lc buys agahnim now?")
            self.assertIn("Legion Commander", [h.name for h in res.heroes])
            self.assertIn("Aghanim's Scepter", [i.name for i in res.items])
            self.assertIn("Duel", [a.name for a in res.abilities])
            self.assertEqual(res.confidence, "high")

    def test_database_url_validation(self):
        self.assertFalse(is_valid_database_url(None))
        self.assertFalse(is_valid_database_url(""))
        self.assertFalse(
            is_valid_database_url("postgresql://postgres:your_password@db.your_project_ref.supabase.co:5432/postgres")
        )
        self.assertTrue(
            is_valid_database_url("postgresql://postgres:secret123@db.abcdefg.supabase.co:5432/postgres")
        )

    def test_embedding_provider_batching(self):
        mock_client = MagicMock()
        emb_obj_1 = MagicMock(values=[0.1] * 768)
        emb_obj_2 = MagicMock(values=[0.2] * 768)
        mock_client.models.embed_content.return_value = MagicMock(embeddings=[emb_obj_1, emb_obj_2])

        provider = EmbeddingProvider(api_key="test-key", dimensions=768, client=mock_client)
        self.assertTrue(provider.is_available)
        vecs = provider.embed_texts(["Axe", "Dazzle"], batch_size=10)
        self.assertEqual(len(vecs), 2)
        self.assertEqual(len(vecs[0]), 768)

    def test_supabase_store_sql_and_hybrid_search(self):
        now = datetime.now(timezone.utc)
        hero = HeroData(
            name="Axe",
            internal_name="npc_dota_hero_axe",
            primary_attribute="str",
            attack_type="Melee",
            roles=["Initiator"],
            abilities=[],
            patch_version="7.41",
            last_updated=now,
        )
        # First query: get_hero returns JSONB dict; second query: hybrid search returns row
        cur = _FakeCursor(
            fetchone_values=[(hero.model_dump(mode="json"),)],
            fetchall_values=[[("Culling Blade deals Pure damage.", {"category": "mechanics"}, 0.12, 0.03)]],
        )
        fake_conn = _FakeConn(cur)

        mock_embedder = MagicMock()
        mock_embedder.is_available = True
        mock_embedder.embed_query.return_value = [0.05] * 768
        mock_embedder.embed_texts.return_value = [[0.05] * 768]

        store = SupabaseGameStore(
            database_url="postgresql://postgres:realpass@db.proj.supabase.co:5432/postgres",
            embedder=mock_embedder,
            conn_factory=lambda: fake_conn,
        )

        fetched = store.get_hero("Axe")
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched.name, "Axe")

        hits = store.search("mechanics", "Culling Blade Shallow Grave", n_results=3, patch_version="7.41")
        self.assertEqual(len(hits), 1)
        self.assertIn("Pure damage", hits[0]["document"])
        self.assertTrue(any("FULL OUTER JOIN kw" in sql for sql, _ in cur.executed))

        # Verify patch deduplication skips duplicate patch note within one batch
        p = PatchNote(patch_version="7.41", category="hero", target="Axe", changes=["+1 armor"])
        cur_dedup = _FakeCursor()
        store_dedup = SupabaseGameStore(
            database_url="postgresql://postgres:realpass@db.proj.supabase.co:5432/postgres",
            embedder=mock_embedder,
            conn_factory=lambda: _FakeConn(cur_dedup),
        )
        store_dedup.upsert_patch_notes([p, p])
        self.assertEqual(len(cur_dedup.executed), 1)


if __name__ == "__main__":
    unittest.main()
