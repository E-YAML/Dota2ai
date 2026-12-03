"""Factory for selecting between Supabase (cloud) and local SQLite + ChromaDB."""

from __future__ import annotations

import os
from typing import Tuple

from src.config import settings
from src.knowledge.game_state_db import GameStateDB
from src.knowledge.vector_store import VectorStore
from src.utils.logging import get_logger

logger = get_logger(__name__)


def is_valid_database_url(url: str | None) -> bool:
    if not url:
        return False
    cleaned = url.strip()
    if not (cleaned.startswith("postgresql://") or cleaned.startswith("postgres://")):
        return False
    placeholders = ("your_password", "your_project_ref", "user:password@")
    return not any(p in cleaned for p in placeholders)


def should_use_supabase() -> bool:
    mode = (getattr(settings, "storage_backend", None) or os.getenv("STORAGE_BACKEND") or "auto").strip().lower()
    db_url = getattr(settings, "database_url", None) or os.getenv("DATABASE_URL")

    if mode == "sqlite":
        return False
    if mode == "supabase":
        if not is_valid_database_url(db_url):
            raise ValueError("STORAGE_BACKEND=supabase requires a valid DATABASE_URL.")
        return True
    # "auto": use Supabase whenever DATABASE_URL is validly configured
    return is_valid_database_url(db_url)


def create_stores() -> Tuple[object, object]:
    """Return `(game_db, vector_store)` using the configured backend."""
    if should_use_supabase():
        from src.knowledge.supabase_store import SupabaseGameStore

        logger.info("Using Supabase PostgreSQL + pgvector backend.")
        store = SupabaseGameStore()
        return store, store

    logger.info("Using local SQLite + ChromaDB backend.")
    return GameStateDB(), VectorStore()


def create_graph_store(db=None):
    """Return `Neo4jGraphStore` if configured, otherwise `LocalGraphStore`."""
    from src.knowledge.graph_store import LocalGraphStore, Neo4jGraphStore

    neo4j_store = Neo4jGraphStore()
    if neo4j_store.is_available:
        logger.info("Using Neo4j AuraDB GraphRAG backend.")
        return neo4j_store

    logger.info("Neo4j not configured; using LocalGraphStore fallback.")
    return LocalGraphStore(db or GameStateDB())
