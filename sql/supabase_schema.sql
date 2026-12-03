-- Dota 2 AI Assistant (V2) — Supabase PostgreSQL + pgvector + Full-Text Search Schema
-- Run this once in the Supabase SQL Editor (or via supabase_store.ensure_schema()).

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS heroes (
    internal_name TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    data JSONB NOT NULL,
    patch_version TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS abilities (
    internal_name TEXT PRIMARY KEY,
    hero TEXT NOT NULL,
    name TEXT NOT NULL,
    data JSONB NOT NULL,
    patch_version TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS items (
    internal_name TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    data JSONB NOT NULL,
    patch_version TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS patch_notes (
    id BIGSERIAL PRIMARY KEY,
    patch_version TEXT NOT NULL,
    category TEXT NOT NULL,
    target TEXT,
    note_hash TEXT NOT NULL UNIQUE,
    data JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS entity_aliases (
    alias TEXT PRIMARY KEY,
    entity_type TEXT NOT NULL, -- 'hero' | 'ability' | 'item' | 'mechanic'
    canonical_name TEXT NOT NULL,
    internal_name TEXT
);

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS knowledge_chunks (
    id TEXT PRIMARY KEY,
    collection TEXT NOT NULL, -- 'mechanics' | 'patch_history' | 'guides'
    content TEXT NOT NULL,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    patch_version TEXT,
    embedding vector(768),
    fts tsvector GENERATED ALWAYS AS (to_tsvector('english', content)) STORED,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS query_cache (
    cache_key TEXT PRIMARY KEY,
    patch_version TEXT NOT NULL,
    question TEXT NOT NULL,
    answer TEXT NOT NULL,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS feedback (
    id BIGSERIAL PRIMARY KEY,
    question TEXT NOT NULL,
    answer TEXT NOT NULL,
    patch_version TEXT,
    rating SMALLINT NOT NULL, -- 1 (up) or -1 (down)
    comment TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS chat_logs (
    id BIGSERIAL PRIMARY KEY,
    session_id TEXT,
    question TEXT NOT NULL,
    rewritten_question TEXT,
    answer TEXT NOT NULL,
    patch_version TEXT,
    confidence TEXT,
    provider TEXT,
    from_cache BOOLEAN NOT NULL DEFAULT FALSE,
    latency_ms INTEGER,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_chat_logs_created_at ON chat_logs (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_chat_logs_session ON chat_logs (session_id);

CREATE TABLE IF NOT EXISTS hero_meta (
    internal_name TEXT PRIMARY KEY,
    hero_id INTEGER,
    name TEXT NOT NULL,
    data JSONB NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_hero_meta_name_lower ON hero_meta (lower(name));

-- Lookup & Hybrid Search Indexes
CREATE INDEX IF NOT EXISTS idx_heroes_name_lower ON heroes (lower(name));
CREATE INDEX IF NOT EXISTS idx_abilities_name_lower ON abilities (lower(name));
CREATE INDEX IF NOT EXISTS idx_abilities_hero ON abilities (hero);
CREATE INDEX IF NOT EXISTS idx_items_name_lower ON items (lower(name));
CREATE INDEX IF NOT EXISTS idx_patch_notes_version ON patch_notes (patch_version);
CREATE INDEX IF NOT EXISTS idx_aliases_canonical ON entity_aliases (lower(canonical_name));
CREATE INDEX IF NOT EXISTS idx_chunks_collection_patch ON knowledge_chunks (collection, patch_version);
CREATE INDEX IF NOT EXISTS idx_chunks_fts ON knowledge_chunks USING GIN (fts);
CREATE INDEX IF NOT EXISTS idx_chunks_embedding ON knowledge_chunks USING hnsw (embedding vector_cosine_ops);
