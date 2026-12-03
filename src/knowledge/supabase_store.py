"""Supabase PostgreSQL + pgvector + Full-Text Search store for V2 production."""

from __future__ import annotations

import hashlib
import json
import os
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Optional

from src.config import BASE_DIR, settings
from src.knowledge.aliases import AliasEntry, DEFAULT_ALIASES
from src.knowledge.embeddings import EmbeddingProvider
from src.knowledge.models import AbilityData, HeroData, ItemData, PatchNote
from src.utils.logging import get_logger

logger = get_logger(__name__)


def _validate_model(model_cls, raw: Any):
    if isinstance(raw, dict):
        return model_cls.model_validate(raw)
    return model_cls.model_validate_json(raw)


def _format_vector_literal(vec: list[float]) -> str:
    return "[" + ",".join(f"{x:.8f}" for x in vec) + "]"


class SupabaseGameStore:
    """Unified structured + hybrid vector/FTS store backed by Supabase PostgreSQL."""

    def __init__(
        self,
        database_url: Optional[str] = None,
        embedder: Optional[EmbeddingProvider] = None,
        conn_factory: Optional[Callable[[], Any]] = None,
    ):
        self.database_url = database_url or getattr(settings, "database_url", None) or os.getenv("DATABASE_URL")
        if not self.database_url and conn_factory is None:
            raise ValueError("DATABASE_URL must be configured to use SupabaseGameStore.")
        self.embedder = embedder or EmbeddingProvider()
        self._conn_factory = conn_factory

    @contextmanager
    def _connect(self):
        if self._conn_factory is not None:
            conn = self._conn_factory()
            try:
                yield conn
            finally:
                close_fn = getattr(conn, "close", None)
                if callable(close_fn):
                    close_fn()
            return

        import psycopg

        conn = psycopg.connect(self.database_url)
        try:
            try:
                from pgvector.psycopg import register_vector
                register_vector(conn)
            except Exception:
                # Extension might not exist prior to ensure_schema()
                pass
            yield conn
        finally:
            conn.close()

    def ensure_schema(self, schema_path: Optional[Path] = None):
        """Apply sql/supabase_schema.sql idempotently."""
        path = schema_path or (BASE_DIR / "sql" / "supabase_schema.sql")
        sql_text = path.read_text(encoding="utf-8")
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(sql_text)
            conn.commit()
        logger.info(f"Supabase schema verified from {path}")

    # ------------------------------------------------------------------
    # Structured Game State CRUD (compatible with GameStateDB)
    # ------------------------------------------------------------------
    def upsert_heroes(self, heroes: list[HeroData]):
        hero_rows = [
            (hero.internal_name, hero.name, hero.model_dump_json(), getattr(hero, "patch_version", ""))
            for hero in heroes
        ]
        ability_rows = [
            (
                ability.internal_name,
                hero.internal_name,
                ability.name,
                ability.model_dump_json(),
                getattr(ability, "patch_version", getattr(hero, "patch_version", "")),
            )
            for hero in heroes
            for ability in (getattr(hero, "abilities", None) or [])
        ]
        with self._connect() as conn:
            with conn.cursor() as cur:
                if hero_rows:
                    cur.executemany(
                        """
                        INSERT INTO heroes (internal_name, name, data, patch_version, updated_at)
                        VALUES (%s, %s, %s::jsonb, %s, NOW())
                        ON CONFLICT (internal_name) DO UPDATE SET
                            name = EXCLUDED.name,
                            data = EXCLUDED.data,
                            patch_version = EXCLUDED.patch_version,
                            updated_at = NOW()
                        """,
                        hero_rows,
                    )
                if ability_rows:
                    cur.executemany(
                        """
                        INSERT INTO abilities (internal_name, hero, name, data, patch_version, updated_at)
                        VALUES (%s, %s, %s, %s::jsonb, %s, NOW())
                        ON CONFLICT (internal_name) DO UPDATE SET
                            hero = EXCLUDED.hero,
                            name = EXCLUDED.name,
                            data = EXCLUDED.data,
                            patch_version = EXCLUDED.patch_version,
                            updated_at = NOW()
                        """,
                        ability_rows,
                    )
            conn.commit()

    def upsert_items(self, items: list[ItemData]):
        item_rows = [
            (
                item.internal_name,
                item.name,
                item.model_dump_json(),
                getattr(item, "patch_version", ""),
            )
            for item in items
        ]
        if not item_rows:
            return
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.executemany(
                    """
                    INSERT INTO items (internal_name, name, data, patch_version, updated_at)
                    VALUES (%s, %s, %s::jsonb, %s, NOW())
                    ON CONFLICT (internal_name) DO UPDATE SET
                        name = EXCLUDED.name,
                        data = EXCLUDED.data,
                        patch_version = EXCLUDED.patch_version,
                        updated_at = NOW()
                    """,
                    item_rows,
                )
            conn.commit()

    @staticmethod
    def _patch_note_hash(patch: PatchNote) -> str:
        payload = json.dumps(
            {
                "patch_version": patch.patch_version,
                "category": patch.category,
                "target": patch.target or "",
                "changes": patch.changes,
            },
            sort_keys=True,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def upsert_patch_notes(self, patches: list[PatchNote]):
        seen_hashes: set[str] = set()
        rows = []
        for patch in patches:
            note_hash = self._patch_note_hash(patch)
            if note_hash in seen_hashes:
                continue
            seen_hashes.add(note_hash)
            rows.append(
                (
                    patch.patch_version,
                    patch.category,
                    patch.target,
                    note_hash,
                    patch.model_dump_json(),
                )
            )
        if not rows:
            return
        with self._connect() as conn:
            with conn.cursor() as cur:
                for i in range(0, len(rows), 500):
                    cur.executemany(
                        """
                        INSERT INTO patch_notes (patch_version, category, target, note_hash, data)
                        VALUES (%s, %s, %s, %s, %s::jsonb)
                        ON CONFLICT (note_hash) DO UPDATE SET
                            data = EXCLUDED.data
                        """,
                        rows[i : i + 500],
                    )
            conn.commit()

    def seed_aliases(self, aliases: Optional[list[AliasEntry]] = None) -> int:
        entries = aliases if aliases is not None else DEFAULT_ALIASES
        rows = [
            (entry.alias.lower(), entry.entity_type, entry.canonical_name, entry.internal_name)
            for entry in entries
        ]
        if rows:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.executemany(
                        """
                        INSERT INTO entity_aliases (alias, entity_type, canonical_name, internal_name)
                        VALUES (%s, %s, %s, %s)
                        ON CONFLICT (alias) DO UPDATE SET
                            entity_type = EXCLUDED.entity_type,
                            canonical_name = EXCLUDED.canonical_name,
                            internal_name = EXCLUDED.internal_name
                        """,
                        rows,
                    )
                conn.commit()
        return len(entries)

    def resolve_alias(self, term: str) -> Optional[AliasEntry]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT alias, entity_type, canonical_name, internal_name
                    FROM entity_aliases
                    WHERE alias = %s
                    """,
                    (term.strip().lower(),),
                )
                row = cur.fetchone()
                if row:
                    return AliasEntry(
                        alias=row[0],
                        entity_type=row[1],
                        canonical_name=row[2],
                        internal_name=row[3],
                    )
        return None

    def get_aliases_map(self) -> dict[str, AliasEntry]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT alias, entity_type, canonical_name, internal_name FROM entity_aliases")
                rows = cur.fetchall()
                return {
                    row[0]: AliasEntry(
                        alias=row[0],
                        entity_type=row[1],
                        canonical_name=row[2],
                        internal_name=row[3],
                    )
                    for row in rows
                }

    def get_hero(self, name: str) -> Optional[HeroData]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT data FROM heroes
                    WHERE lower(name) = %s OR lower(internal_name) = %s
                    LIMIT 1
                    """,
                    (name.lower(), name.lower()),
                )
                row = cur.fetchone()
                if row:
                    return _validate_model(HeroData, row[0])
        return None

    def get_ability(self, name: str) -> Optional[AbilityData]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT data FROM abilities
                    WHERE lower(name) = %s OR lower(internal_name) = %s
                    LIMIT 1
                    """,
                    (name.lower(), name.lower()),
                )
                row = cur.fetchone()
                if row:
                    return _validate_model(AbilityData, row[0])
        return None

    def get_item(self, name: str) -> Optional[ItemData]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT data FROM items
                    WHERE lower(name) = %s OR lower(internal_name) = %s
                    LIMIT 1
                    """,
                    (name.lower(), name.lower()),
                )
                row = cur.fetchone()
                if row:
                    return _validate_model(ItemData, row[0])
        return None

    def get_hero_abilities(self, hero_name: str) -> list[AbilityData]:
        hero = self.get_hero(hero_name)
        if not hero:
            return []
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT data FROM abilities WHERE hero = %s", (hero.internal_name,))
                rows = cur.fetchall()
                return [_validate_model(AbilityData, row[0]) for row in rows]

    def search_heroes(self, query: str) -> list[HeroData]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT data FROM heroes WHERE name ILIKE %s OR internal_name ILIKE %s",
                    (f"%{query}%", f"%{query}%"),
                )
                return [_validate_model(HeroData, row[0]) for row in cur.fetchall()]

    def search_items(self, query: str) -> list[ItemData]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT data FROM items WHERE name ILIKE %s OR internal_name ILIKE %s",
                    (f"%{query}%", f"%{query}%"),
                )
                return [_validate_model(ItemData, row[0]) for row in cur.fetchall()]

    def get_patch_notes(self, version: Optional[str] = None) -> list[PatchNote]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                if version:
                    cur.execute("SELECT data FROM patch_notes WHERE patch_version = %s", (version,))
                else:
                    cur.execute("SELECT data FROM patch_notes")
                return [_validate_model(PatchNote, row[0]) for row in cur.fetchall()]

    def get_current_patch(self) -> str:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT value FROM meta WHERE key = 'current_patch'")
                row = cur.fetchone()
                return row[0] if row else ""

    def set_current_patch(self, version: str):
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO meta (key, value, updated_at)
                    VALUES ('current_patch', %s, NOW())
                    ON CONFLICT (key) DO UPDATE SET
                        value = EXCLUDED.value,
                        updated_at = NOW()
                    """,
                    (version,),
                )
            conn.commit()

    def get_hero_patch_changes(self, hero_name: str) -> list[PatchNote]:
        hero = self.get_hero(hero_name)
        if not hero:
            return []
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT data FROM patch_notes
                    WHERE lower(coalesce(target, '')) = %s
                       OR lower(coalesce(target, '')) = %s
                       OR data::text ILIKE %s
                    """,
                    (hero.name.lower(), hero.internal_name.lower(), f"%{hero.name}%"),
                )
                return [_validate_model(PatchNote, row[0]) for row in cur.fetchall()]

    def get_item_patch_changes(self, item_name: str) -> list[PatchNote]:
        item = self.get_item(item_name)
        if not item:
            return []
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT data FROM patch_notes
                    WHERE lower(coalesce(target, '')) = %s
                       OR lower(coalesce(target, '')) = %s
                       OR data::text ILIKE %s
                    """,
                    (item.name.lower(), item.internal_name.lower(), f"%{item.name}%"),
                )
                return [_validate_model(PatchNote, row[0]) for row in cur.fetchall()]

    def get_all_hero_names(self) -> list[str]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT DISTINCT name FROM heroes WHERE name IS NOT NULL AND name != ''")
                return [row[0] for row in cur.fetchall()]

    def get_all_ability_names(self) -> list[str]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT DISTINCT name FROM abilities WHERE name IS NOT NULL AND name != ''")
                return [row[0] for row in cur.fetchall()]

    def get_all_item_names(self) -> list[str]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT DISTINCT name FROM items WHERE name IS NOT NULL AND name != ''")
                return [row[0] for row in cur.fetchall()]

    # ------------------------------------------------------------------
    # Query Cache & Feedback
    # ------------------------------------------------------------------
    @staticmethod
    def build_cache_key(question: str, patch_version: str) -> str:
        normalized = " ".join(question.strip().lower().split())
        return hashlib.sha256(f"{patch_version}::{normalized}".encode("utf-8")).hexdigest()

    def get_cached_answer(self, question: str, patch_version: str) -> Optional[dict]:
        key = self.build_cache_key(question, patch_version)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT answer, metadata, created_at FROM query_cache WHERE cache_key = %s AND patch_version = %s",
                    (key, patch_version),
                )
                row = cur.fetchone()
                if row:
                    meta = row[1] if isinstance(row[1], dict) else (json.loads(row[1]) if row[1] else {})
                    return {"answer": row[0], "metadata": meta, "created_at": str(row[2])}
        return None

    def set_cached_answer(self, question: str, patch_version: str, answer: str, metadata: Optional[dict] = None):
        key = self.build_cache_key(question, patch_version)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO query_cache (cache_key, patch_version, question, answer, metadata, created_at)
                    VALUES (%s, %s, %s, %s, %s::jsonb, NOW())
                    ON CONFLICT (cache_key) DO UPDATE SET
                        answer = EXCLUDED.answer,
                        metadata = EXCLUDED.metadata,
                        created_at = NOW()
                    """,
                    (key, patch_version, question, answer, json.dumps(metadata or {})),
                )
            conn.commit()

    def save_feedback(self, question: str, answer: str, rating: int, patch_version: str = "", comment: str = ""):
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO feedback (question, answer, patch_version, rating, comment)
                    VALUES (%s, %s, %s, %s, %s)
                    """,
                    (question, answer, patch_version, rating, comment),
                )
            conn.commit()

    def log_chat(
        self,
        question: str,
        answer: str,
        patch_version: str = "",
        session_id: Optional[str] = None,
        rewritten_question: Optional[str] = None,
        confidence: str = "",
        provider: str = "",
        from_cache: bool = False,
        latency_ms: Optional[int] = None,
        metadata: Optional[dict] = None,
    ):
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO chat_logs (
                        session_id, question, rewritten_question, answer, patch_version,
                        confidence, provider, from_cache, latency_ms, metadata
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)
                    """,
                    (
                        session_id,
                        question,
                        rewritten_question,
                        answer,
                        patch_version,
                        confidence,
                        provider,
                        from_cache,
                        latency_ms,
                        json.dumps(metadata or {}),
                    ),
                )
            conn.commit()

    def get_recent_chat_logs(self, limit: int = 50) -> list[dict]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, session_id, question, rewritten_question, answer, patch_version,
                           confidence, provider, from_cache, latency_ms, created_at
                    FROM chat_logs
                    ORDER BY id DESC
                    LIMIT %s
                    """,
                    (limit,),
                )
                cols = ["id", "session_id", "question", "rewritten_question", "answer",
                        "patch_version", "confidence", "provider", "from_cache", "latency_ms", "created_at"]
                return [dict(zip(cols, row)) for row in cur.fetchall()]

    def upsert_hero_meta(self, meta_entries: list[dict]):
        if not meta_entries:
            return
        rows = [
            (entry["internal_name"], entry.get("hero_id"), entry["name"], json.dumps(entry))
            for entry in meta_entries
        ]
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.executemany(
                    """
                    INSERT INTO hero_meta (internal_name, hero_id, name, data, updated_at)
                    VALUES (%s, %s, %s, %s::jsonb, NOW())
                    ON CONFLICT (internal_name) DO UPDATE SET
                        hero_id = EXCLUDED.hero_id,
                        name = EXCLUDED.name,
                        data = EXCLUDED.data,
                        updated_at = NOW()
                    """,
                    rows,
                )
            conn.commit()

    def get_hero_meta(self, name: str) -> Optional[dict]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT data FROM hero_meta
                    WHERE lower(name) = %s OR lower(internal_name) = %s
                    LIMIT 1
                    """,
                    (name.lower(), name.lower()),
                )
                row = cur.fetchone()
                if row:
                    return row[0] if isinstance(row[0], dict) else json.loads(row[0])
        return None

    def get_stats(self) -> dict:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) FROM heroes")
                heroes = cur.fetchone()[0]
                cur.execute("SELECT COUNT(*) FROM items")
                items = cur.fetchone()[0]
                cur.execute("SELECT COUNT(*) FROM abilities")
                abilities = cur.fetchone()[0]
                cur.execute("SELECT COUNT(*) FROM patch_notes")
                patches = cur.fetchone()[0]
                cur.execute("SELECT COUNT(*) FROM entity_aliases")
                aliases = cur.fetchone()[0]
                return {
                    "heroes": heroes,
                    "items": items,
                    "abilities": abilities,
                    "patch_notes": patches,
                    "aliases": aliases,
                    "current_patch": self.get_current_patch(),
                    "backend": "supabase",
                }

    # ------------------------------------------------------------------
    # Hybrid Vector + Full-Text Search (pgvector + PostgreSQL FTS)
    # ------------------------------------------------------------------
    def add_documents(
        self,
        collection_name: str,
        documents: list[str],
        metadatas: Optional[list[dict]] = None,
        ids: Optional[list[str]] = None,
        batch_size: int = 80,
        embed_limit: Optional[int] = None,
    ):
        if not documents:
            return
        if ids is None:
            ids = [
                hashlib.sha256(f"{collection_name}:{i}:{doc}".encode("utf-8")).hexdigest()[:32]
                for i, doc in enumerate(documents)
            ]
        metas = metadatas or [{} for _ in documents]

        embeddings: list[Optional[list[float]]] = [None] * len(documents)
        if self.embedder and self.embedder.is_available:
            to_embed = documents if embed_limit is None else documents[:embed_limit]
            if to_embed:
                vecs = self.embedder.embed_texts(to_embed, task_type="RETRIEVAL_DOCUMENT", batch_size=batch_size)
                for idx, vec in enumerate(vecs):
                    embeddings[idx] = vec
        else:
            logger.warning("GEMINI_API_KEY not configured; indexing chunks for Full-Text Search only (no embeddings).")

        rows = []
        for idx, (doc_id, content, meta) in enumerate(zip(ids, documents, metas)):
            patch_version = meta.get("version") or meta.get("patch_version")
            vec_literal = _format_vector_literal(embeddings[idx]) if embeddings[idx] is not None else None
            rows.append((doc_id, collection_name, content, json.dumps(meta), patch_version, vec_literal))

        with self._connect() as conn:
            with conn.cursor() as cur:
                for i in range(0, len(rows), 250):
                    cur.executemany(
                        """
                        INSERT INTO knowledge_chunks (id, collection, content, metadata, patch_version, embedding, updated_at)
                        VALUES (%s, %s, %s, %s::jsonb, %s, %s::vector, NOW())
                        ON CONFLICT (id) DO UPDATE SET
                            collection = EXCLUDED.collection,
                            content = EXCLUDED.content,
                            metadata = EXCLUDED.metadata,
                            patch_version = EXCLUDED.patch_version,
                            embedding = COALESCE(EXCLUDED.embedding, knowledge_chunks.embedding),
                            updated_at = NOW()
                        """,
                        rows[i : i + 250],
                    )
            conn.commit()

    def search(
        self,
        collection_name: str,
        query: str,
        n_results: int = 5,
        patch_version: Optional[str] = None,
    ) -> list[dict]:
        """Hybrid search combining pgvector cosine similarity and PostgreSQL FTS via RRF."""
        query_vec_literal: Optional[str] = None
        if self.embedder and self.embedder.is_available:
            try:
                query_vec_literal = _format_vector_literal(self.embedder.embed_query(query))
            except Exception as e:
                logger.warning(f"Query embedding failed; falling back to FTS: {e}")

        with self._connect() as conn:
            with conn.cursor() as cur:
                if query_vec_literal is not None:
                    # Reciprocal Rank Fusion (k=60) over vector rank & FTS rank
                    cur.execute(
                        """
                        WITH vec AS (
                            SELECT id, content, metadata,
                                   ROW_NUMBER() OVER (ORDER BY embedding <=> %s::vector) AS r_vec,
                                   (embedding <=> %s::vector) AS distance
                            FROM knowledge_chunks
                            WHERE collection = %s
                              AND embedding IS NOT NULL
                              AND (%s::text IS NULL OR patch_version = %s::text)
                            ORDER BY embedding <=> %s::vector
                            LIMIT %s
                        ),
                        kw AS (
                            SELECT id, content, metadata,
                                   ROW_NUMBER() OVER (ORDER BY ts_rank_cd(fts, websearch_to_tsquery('english', %s)) DESC) AS r_kw
                            FROM knowledge_chunks
                            WHERE collection = %s
                              AND fts @@ websearch_to_tsquery('english', %s)
                              AND (%s::text IS NULL OR patch_version = %s::text)
                            LIMIT %s
                        ),
                        fused AS (
                            SELECT COALESCE(vec.id, kw.id) AS id,
                                   COALESCE(vec.content, kw.content) AS content,
                                   COALESCE(vec.metadata, kw.metadata) AS metadata,
                                   COALESCE(vec.distance, 1.0) AS distance,
                                   (COALESCE(1.0 / (60 + vec.r_vec), 0.0) + COALESCE(1.0 / (60 + kw.r_kw), 0.0)) AS rrf_score
                            FROM vec
                            FULL OUTER JOIN kw ON vec.id = kw.id
                        )
                        SELECT content, metadata, distance, rrf_score
                        FROM fused
                        ORDER BY rrf_score DESC
                        LIMIT %s
                        """,
                        (
                            query_vec_literal,
                            query_vec_literal,
                            collection_name,
                            patch_version,
                            patch_version,
                            query_vec_literal,
                            n_results * 3,
                            query,
                            collection_name,
                            query,
                            patch_version,
                            patch_version,
                            n_results * 3,
                            n_results,
                        ),
                    )
                else:
                    cur.execute(
                        """
                        SELECT content, metadata,
                               1.0 - LEAST(ts_rank_cd(fts, websearch_to_tsquery('english', %s)), 1.0) AS distance,
                               ts_rank_cd(fts, websearch_to_tsquery('english', %s)) AS rrf_score
                        FROM knowledge_chunks
                        WHERE collection = %s
                          AND fts @@ websearch_to_tsquery('english', %s)
                          AND (%s::text IS NULL OR patch_version = %s::text)
                        ORDER BY rrf_score DESC
                        LIMIT %s
                        """,
                        (query, query, collection_name, query, patch_version, patch_version, n_results),
                    )

                rows = cur.fetchall()
                results = []
                for row in rows:
                    meta = row[1] if isinstance(row[1], dict) else (json.loads(row[1]) if row[1] else {})
                    results.append(
                        {
                            "document": row[0],
                            "metadata": meta,
                            "distance": float(row[2]) if row[2] is not None else 0.0,
                            "score": float(row[3]) if len(row) > 3 and row[3] is not None else 0.0,
                        }
                    )
                return results

    def clear_collection(self, collection_name: str):
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM knowledge_chunks WHERE collection = %s", (collection_name,))
            conn.commit()

    def index_patch_notes(self, patch_notes: list[PatchNote], embed_recent_limit: int = 80):
        # Put newest patch notes first so recent patches get vector embeddings within free-tier RPM limits,
        # while all historical patch notes remain searchable via PostgreSQL Full-Text Search (FTS).
        ordered = list(reversed(patch_notes))
        documents = []
        metadatas = []
        ids = []
        for i, patch in enumerate(ordered):
            version = patch.patch_version
            target = patch.target or "general"
            clean_target = target.replace("npc_dota_hero_", "").replace("item_", "").replace("_", " ")
            changes_text = "; ".join(patch.changes) if patch.changes else ""
            doc_str = f"Patch {version} - {patch.category} - {clean_target}: {changes_text}"
            documents.append(doc_str)
            metadatas.append({"version": version, "category": patch.category, "target": target})
            ids.append(f"patch_{version}_{patch.category}_{target}_{i}")

        if documents:
            self.add_documents(
                "patch_history",
                documents,
                metadatas,
                ids,
                embed_limit=embed_recent_limit,
            )

    def index_mechanics(self, documents: list[dict]):
        docs = []
        metadatas = []
        ids = []
        for i, item in enumerate(documents):
            content = item.get("content", "")
            meta = dict(item.get("metadata", {}))
            if item.get("category") and "category" not in meta:
                meta["category"] = item["category"]
            if item.get("title") and "title" not in meta:
                meta["title"] = item["title"]
            docs.append(content)
            metadatas.append(meta)
            ids.append(f"mech_{i}_{hashlib.sha256(content.encode('utf-8')).hexdigest()[:12]}")

        if docs:
            self.add_documents("mechanics", docs, metadatas, ids)

    def get_collection_count(self, collection_name: str) -> int:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) FROM knowledge_chunks WHERE collection = %s", (collection_name,))
                return int(cur.fetchone()[0])
