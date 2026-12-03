import sqlite3
import json
import hashlib
from pathlib import Path
from typing import Optional

from src.config import settings
from src.knowledge.aliases import AliasEntry, DEFAULT_ALIASES
from src.knowledge.models import HeroData, ItemData, PatchNote, AbilityData


class GameStateDB:
    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = db_path or settings.db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def _init_db(self):
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS heroes (
                    id INTEGER PRIMARY KEY,
                    internal_name TEXT UNIQUE,
                    name TEXT,
                    data JSON,
                    patch_version TEXT,
                    updated_at TEXT
                )
            ''')
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS abilities (
                    id INTEGER PRIMARY KEY,
                    internal_name TEXT UNIQUE,
                    hero TEXT,
                    name TEXT,
                    data JSON,
                    patch_version TEXT,
                    updated_at TEXT
                )
            ''')
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS items (
                    id INTEGER PRIMARY KEY,
                    internal_name TEXT UNIQUE,
                    name TEXT,
                    data JSON,
                    patch_version TEXT,
                    updated_at TEXT
                )
            ''')
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS patch_notes (
                    id INTEGER PRIMARY KEY,
                    patch_version TEXT,
                    note_hash TEXT,
                    data JSON
                )
            ''')
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS entity_aliases (
                    alias TEXT PRIMARY KEY,
                    entity_type TEXT NOT NULL,
                    canonical_name TEXT NOT NULL,
                    internal_name TEXT
                )
            ''')
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS query_cache (
                    cache_key TEXT PRIMARY KEY,
                    patch_version TEXT NOT NULL,
                    question TEXT NOT NULL,
                    answer TEXT NOT NULL,
                    metadata JSON,
                    created_at TEXT
                )
            ''')
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS feedback (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    question TEXT NOT NULL,
                    answer TEXT NOT NULL,
                    patch_version TEXT,
                    rating INTEGER NOT NULL,
                    comment TEXT,
                    created_at TEXT
                )
            ''')
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS chat_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT,
                    question TEXT NOT NULL,
                    rewritten_question TEXT,
                    answer TEXT NOT NULL,
                    patch_version TEXT,
                    confidence TEXT,
                    provider TEXT,
                    from_cache INTEGER NOT NULL DEFAULT 0,
                    latency_ms INTEGER,
                    metadata JSON,
                    created_at TEXT
                )
            ''')
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS hero_meta (
                    internal_name TEXT PRIMARY KEY,
                    hero_id INTEGER,
                    name TEXT NOT NULL,
                    data JSON,
                    updated_at TEXT
                )
            ''')
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT
                )
            ''')
            # Ensure note_hash column exists if upgrading from an older V1 database
            cursor.execute("PRAGMA table_info(patch_notes)")
            cols = {row[1] for row in cursor.fetchall()}
            if "note_hash" not in cols:
                cursor.execute("ALTER TABLE patch_notes ADD COLUMN note_hash TEXT")
            conn.commit()

    def upsert_heroes(self, heroes: list[HeroData]):
        with self._connect() as conn:
            cursor = conn.cursor()
            for hero in heroes:
                hero_json = hero.model_dump_json()
                patch_version = getattr(hero, 'patch_version', '')
                cursor.execute('''
                    INSERT OR REPLACE INTO heroes (internal_name, name, data, patch_version, updated_at)
                    VALUES (?, ?, ?, ?, datetime('now'))
                ''', (hero.internal_name, hero.name, hero_json, patch_version))

                if hasattr(hero, 'abilities') and hero.abilities:
                    for ability in hero.abilities:
                        ability_json = ability.model_dump_json()
                        ab_patch = getattr(ability, 'patch_version', patch_version)
                        cursor.execute('''
                            INSERT OR REPLACE INTO abilities (internal_name, hero, name, data, patch_version, updated_at)
                            VALUES (?, ?, ?, ?, ?, datetime('now'))
                        ''', (ability.internal_name, hero.internal_name, ability.name, ability_json, ab_patch))
            conn.commit()

    def upsert_items(self, items: list[ItemData]):
        with self._connect() as conn:
            cursor = conn.cursor()
            for item in items:
                cursor.execute('''
                    INSERT OR REPLACE INTO items (internal_name, name, data, patch_version, updated_at)
                    VALUES (?, ?, ?, ?, datetime('now'))
                ''', (item.internal_name, item.name, item.model_dump_json(), getattr(item, 'patch_version', '')))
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
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute('DELETE FROM patch_notes')
            seen_hashes: set[str] = set()
            for patch in patches:
                note_hash = self._patch_note_hash(patch)
                if note_hash in seen_hashes:
                    continue
                seen_hashes.add(note_hash)
                cursor.execute('''
                    INSERT INTO patch_notes (patch_version, note_hash, data)
                    VALUES (?, ?, ?)
                ''', (patch.patch_version, note_hash, patch.model_dump_json()))
            conn.commit()

    def seed_aliases(self, aliases: Optional[list[AliasEntry]] = None) -> int:
        entries = aliases if aliases is not None else DEFAULT_ALIASES
        with self._connect() as conn:
            cursor = conn.cursor()
            for entry in entries:
                cursor.execute('''
                    INSERT OR REPLACE INTO entity_aliases (alias, entity_type, canonical_name, internal_name)
                    VALUES (?, ?, ?, ?)
                ''', (entry.alias.lower(), entry.entity_type, entry.canonical_name, entry.internal_name))
            conn.commit()
        return len(entries)

    def resolve_alias(self, term: str) -> Optional[AliasEntry]:
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                SELECT alias, entity_type, canonical_name, internal_name
                FROM entity_aliases
                WHERE alias = ?
            ''', (term.strip().lower(),))
            row = cursor.fetchone()
            if row:
                return AliasEntry(alias=row[0], entity_type=row[1], canonical_name=row[2], internal_name=row[3])
        return None

    def get_aliases_map(self) -> dict[str, AliasEntry]:
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute('SELECT alias, entity_type, canonical_name, internal_name FROM entity_aliases')
            rows = cursor.fetchall()
            return {
                row[0]: AliasEntry(alias=row[0], entity_type=row[1], canonical_name=row[2], internal_name=row[3])
                for row in rows
            }

    def get_hero(self, name: str) -> Optional[HeroData]:
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                SELECT data FROM heroes
                WHERE lower(name) = ? OR lower(internal_name) = ?
            ''', (name.lower(), name.lower()))
            row = cursor.fetchone()
            if row:
                return HeroData.model_validate_json(row[0])
        return None

    def get_ability(self, name: str) -> Optional[AbilityData]:
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                SELECT data FROM abilities
                WHERE lower(name) = ? OR lower(internal_name) = ?
            ''', (name.lower(), name.lower()))
            row = cursor.fetchone()
            if row:
                return AbilityData.model_validate_json(row[0])
        return None

    def get_item(self, name: str) -> Optional[ItemData]:
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                SELECT data FROM items
                WHERE lower(name) = ? OR lower(internal_name) = ?
            ''', (name.lower(), name.lower()))
            row = cursor.fetchone()
            if row:
                return ItemData.model_validate_json(row[0])
        return None

    def get_hero_abilities(self, hero_name: str) -> list[AbilityData]:
        hero = self.get_hero(hero_name)
        if not hero:
            return []

        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                SELECT data FROM abilities WHERE hero = ?
            ''', (hero.internal_name,))
            rows = cursor.fetchall()
            return [AbilityData.model_validate_json(row[0]) for row in rows]

    def search_heroes(self, query: str) -> list[HeroData]:
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                SELECT data FROM heroes
                WHERE name LIKE ? OR internal_name LIKE ?
            ''', (f'%{query}%', f'%{query}%'))
            rows = cursor.fetchall()
            return [HeroData.model_validate_json(row[0]) for row in rows]

    def search_items(self, query: str) -> list[ItemData]:
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                SELECT data FROM items
                WHERE name LIKE ? OR internal_name LIKE ?
            ''', (f'%{query}%', f'%{query}%'))
            rows = cursor.fetchall()
            return [ItemData.model_validate_json(row[0]) for row in rows]

    def get_patch_notes(self, version: Optional[str] = None) -> list[PatchNote]:
        with self._connect() as conn:
            cursor = conn.cursor()
            if version:
                cursor.execute('SELECT data FROM patch_notes WHERE patch_version = ?', (version,))
            else:
                cursor.execute('SELECT data FROM patch_notes')
            rows = cursor.fetchall()
            return [PatchNote.model_validate_json(row[0]) for row in rows]

    def get_current_patch(self) -> str:
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute('SELECT value FROM meta WHERE key = "current_patch"')
            row = cursor.fetchone()
            return row[0] if row else ""

    def set_current_patch(self, version: str):
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute('INSERT OR REPLACE INTO meta (key, value) VALUES ("current_patch", ?)', (version,))
            conn.commit()

    def get_hero_patch_changes(self, hero_name: str) -> list[PatchNote]:
        hero = self.get_hero(hero_name)
        if not hero:
            return []

        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                SELECT data FROM patch_notes 
                WHERE data LIKE ? OR data LIKE ?
            ''', (f'%"{hero.name}"%', f'%"{hero.internal_name}"%'))
            rows = cursor.fetchall()
            return [PatchNote.model_validate_json(row[0]) for row in rows]

    def get_item_patch_changes(self, item_name: str) -> list[PatchNote]:
        item = self.get_item(item_name)
        if not item:
            return []

        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                SELECT data FROM patch_notes
                WHERE data LIKE ? OR data LIKE ?
            ''', (f'%"{item.name}"%', f'%"{item.internal_name}"%'))
            rows = cursor.fetchall()
            return [PatchNote.model_validate_json(row[0]) for row in rows]

    def get_all_hero_names(self) -> list[str]:
        """Get all hero display names for entity matching."""
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute('SELECT DISTINCT name FROM heroes WHERE name IS NOT NULL AND name != ""')
            return [row[0] for row in cursor.fetchall()]

    def get_all_ability_names(self) -> list[str]:
        """Get all ability display names for entity matching."""
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute('SELECT DISTINCT name FROM abilities WHERE name IS NOT NULL AND name != ""')
            return [row[0] for row in cursor.fetchall()]

    def get_all_item_names(self) -> list[str]:
        """Get all item display names for entity matching."""
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute('SELECT DISTINCT name FROM items WHERE name IS NOT NULL AND name != ""')
            return [row[0] for row in cursor.fetchall()]

    # --- Query cache & feedback (shared contract with SupabaseGameStore) ---
    @staticmethod
    def build_cache_key(question: str, patch_version: str) -> str:
        normalized = " ".join(question.strip().lower().split())
        return hashlib.sha256(f"{patch_version}::{normalized}".encode("utf-8")).hexdigest()

    def get_cached_answer(self, question: str, patch_version: str) -> Optional[dict]:
        key = self.build_cache_key(question, patch_version)
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute(
                'SELECT answer, metadata, created_at FROM query_cache WHERE cache_key = ? AND patch_version = ?',
                (key, patch_version),
            )
            row = cursor.fetchone()
            if row:
                return {
                    "answer": row[0],
                    "metadata": json.loads(row[1]) if row[1] else {},
                    "created_at": row[2],
                }
        return None

    def set_cached_answer(self, question: str, patch_version: str, answer: str, metadata: Optional[dict] = None):
        key = self.build_cache_key(question, patch_version)
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                INSERT OR REPLACE INTO query_cache (cache_key, patch_version, question, answer, metadata, created_at)
                VALUES (?, ?, ?, ?, ?, datetime('now'))
            ''', (key, patch_version, question, answer, json.dumps(metadata or {})))
            conn.commit()

    def save_feedback(self, question: str, answer: str, rating: int, patch_version: str = "", comment: str = ""):
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                INSERT INTO feedback (question, answer, patch_version, rating, comment, created_at)
                VALUES (?, ?, ?, ?, ?, datetime('now'))
            ''', (question, answer, patch_version, rating, comment))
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
            cursor = conn.cursor()
            cursor.execute('''
                INSERT INTO chat_logs (
                    session_id, question, rewritten_question, answer, patch_version,
                    confidence, provider, from_cache, latency_ms, metadata, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
            ''', (
                session_id,
                question,
                rewritten_question,
                answer,
                patch_version,
                confidence,
                provider,
                1 if from_cache else 0,
                latency_ms,
                json.dumps(metadata or {}),
            ))
            conn.commit()

    def get_recent_chat_logs(self, limit: int = 50) -> list[dict]:
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                SELECT id, session_id, question, rewritten_question, answer, patch_version,
                       confidence, provider, from_cache, latency_ms, created_at
                FROM chat_logs
                ORDER BY id DESC
                LIMIT ?
            ''', (limit,))
            cols = ["id", "session_id", "question", "rewritten_question", "answer",
                    "patch_version", "confidence", "provider", "from_cache", "latency_ms", "created_at"]
            return [dict(zip(cols, row)) for row in cursor.fetchall()]

    def upsert_hero_meta(self, meta_entries: list[dict]):
        if not meta_entries:
            return
        with self._connect() as conn:
            cursor = conn.cursor()
            for entry in meta_entries:
                cursor.execute('''
                    INSERT OR REPLACE INTO hero_meta (internal_name, hero_id, name, data, updated_at)
                    VALUES (?, ?, ?, ?, datetime('now'))
                ''', (
                    entry["internal_name"],
                    entry.get("hero_id"),
                    entry["name"],
                    json.dumps(entry),
                ))
            conn.commit()

    def get_hero_meta(self, name: str) -> Optional[dict]:
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                SELECT data FROM hero_meta
                WHERE lower(name) = ? OR lower(internal_name) = ?
                LIMIT 1
            ''', (name.lower(), name.lower()))
            row = cursor.fetchone()
            if row:
                return json.loads(row[0]) if isinstance(row[0], str) else row[0]
        return None

    def get_stats(self) -> dict:
        """Get database statistics."""
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute('SELECT COUNT(*) FROM heroes')
            heroes = cursor.fetchone()[0]
            cursor.execute('SELECT COUNT(*) FROM items')
            items = cursor.fetchone()[0]
            cursor.execute('SELECT COUNT(*) FROM abilities')
            abilities = cursor.fetchone()[0]
            cursor.execute('SELECT COUNT(*) FROM patch_notes')
            patches = cursor.fetchone()[0]
            cursor.execute('SELECT COUNT(*) FROM entity_aliases')
            aliases = cursor.fetchone()[0]
            return {
                'heroes': heroes,
                'items': items,
                'abilities': abilities,
                'patch_notes': patches,
                'aliases': aliases,
                'current_patch': self.get_current_patch(),
                'backend': 'sqlite',
            }
