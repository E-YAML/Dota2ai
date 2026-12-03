"""Neo4j Cypher GraphRAG store with a lightweight local fallback.

When NEO4J_URI and NEO4J_PASSWORD are configured (e.g., Neo4j AuraDB Free),
all graph writes and multi-hop traversals execute via Cypher. When unconfigured,
LocalGraphStore serves the same interface from structured DB records and curated
mechanic rules so local development and tests work seamlessly.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Optional

from src.config import BASE_DIR, settings
from src.knowledge.graph_rules import (
    CORE_MECHANICS,
    CURATED_INTERACTIONS,
    CURATED_MECHANIC_EDGES,
    extract_deterministic_edges,
)
from src.knowledge.models import HeroData, ItemData, PatchNote
from src.utils.logging import get_logger

logger = get_logger(__name__)


def is_valid_neo4j_config(uri: str | None, password: str | None) -> bool:
    if not uri or not password:
        return False
    u = uri.strip()
    p = password.strip()
    if not (u.startswith("neo4j") or u.startswith("bolt")):
        return False
    placeholders = ("your_instance", "your_neo4j_password_here", "password_here")
    return not any(ph in u or ph in p for ph in placeholders)


class Neo4jGraphStore:
    """GraphRAG store backed by Neo4j AuraDB (Cypher)."""

    def __init__(
        self,
        uri: Optional[str] = None,
        username: Optional[str] = None,
        password: Optional[str] = None,
        database: Optional[str] = None,
        driver: Any = None,
    ):
        self.uri = uri or getattr(settings, "neo4j_uri", None) or os.getenv("NEO4J_URI")
        self.username = username or getattr(settings, "neo4j_username", None) or os.getenv("NEO4J_USERNAME") or "neo4j"
        self.password = password or getattr(settings, "neo4j_password", None) or os.getenv("NEO4J_PASSWORD")
        self.database = database or getattr(settings, "neo4j_database", None) or os.getenv("NEO4J_DATABASE")
        self._driver = driver

    def _open_session(self):
        driver = self._get_driver()
        if self.database:
            try:
                return driver.session(database=self.database)
            except TypeError:
                return driver.session()
        return driver.session()

    @property
    def is_available(self) -> bool:
        return self._driver is not None or is_valid_neo4j_config(self.uri, self.password)

    def _get_driver(self):
        if self._driver is None:
            if not is_valid_neo4j_config(self.uri, self.password):
                raise RuntimeError("Neo4j URI/password not configured.")
            try:
                import truststore
                truststore.inject_into_ssl()
            except Exception:
                pass
            from neo4j import GraphDatabase

            self._driver = GraphDatabase.driver(self.uri, auth=(self.username, self.password))
        return self._driver

    def close(self):
        if self._driver is not None and hasattr(self._driver, "close"):
            self._driver.close()
            self._driver = None

    def run_cypher(self, cypher: str, params: Optional[dict] = None) -> list[dict]:
        with self._open_session() as session:
            result = session.run(cypher, params or {})
            return [dict(record) for record in result]

    def ensure_schema(self, schema_path: Optional[Path] = None):
        path = schema_path or (BASE_DIR / "sql" / "neo4j_schema.cypher")
        raw = path.read_text(encoding="utf-8")
        statements = [
            line.strip()
            for stmt in raw.split(";")
            for line in ["\n".join(l for l in stmt.splitlines() if not l.strip().startswith("//"))]
            if line.strip()
        ]
        with self._open_session() as session:
            for stmt in statements:
                session.run(stmt)
        logger.info(f"Neo4j schema ensured ({len(statements)} statements).")

    def sync_game_state(
        self,
        heroes: list[HeroData],
        items: list[ItemData],
        patch_notes: list[PatchNote],
        current_patch: str,
    ):
        """Batch-upsert heroes, abilities, items, recipes, Aghs upgrades, and mechanic edges."""
        driver = self._get_driver()
        extracted = extract_deterministic_edges(heroes, items, current_patch)

        hero_rows = [
            {
                "internal_name": h.internal_name,
                "name": h.name,
                "primary_attribute": h.primary_attribute,
                "attack_type": h.attack_type,
                "roles": h.roles,
                "patch_version": h.patch_version or current_patch,
            }
            for h in heroes
        ]

        ability_rows = [
            {
                "internal_name": ab.internal_name,
                "name": ab.name,
                "hero": h.internal_name,
                "damage_type": ab.damage_type,
                "pierces_spell_immunity": ab.pierces_spell_immunity,
                "dispellable": ab.dispellable,
                "patch_version": h.patch_version or current_patch,
            }
            for h in heroes
            for ab in h.abilities
        ]

        item_rows = [
            {
                "internal_name": it.internal_name,
                "name": it.name,
                "cost": it.cost,
                "category": it.category,
                "patch_version": it.patch_version or current_patch,
            }
            for it in items
        ]

        mechanic_rows = [{"name": name, "description": desc} for name, desc in CORE_MECHANICS]
        for am in extracted["ability_mechanics"]:
            if not any(m["name"] == am["mechanic"] for m in mechanic_rows):
                mechanic_rows.append({"name": am["mechanic"], "description": am["detail"]})

        with self._open_session() as session:
            # 1. Patch node
            session.run("MERGE (p:Patch {version: $version})", {"version": current_patch})

            # 2. Heroes & Abilities
            session.run(
                """
                UNWIND $rows AS row
                MERGE (h:Hero {internal_name: row.internal_name})
                SET h.name = row.name,
                    h.primary_attribute = row.primary_attribute,
                    h.attack_type = row.attack_type,
                    h.roles = row.roles,
                    h.patch_version = row.patch_version
                """,
                {"rows": hero_rows},
            )
            session.run(
                """
                UNWIND $rows AS row
                MERGE (a:Ability {internal_name: row.internal_name})
                SET a.name = row.name,
                    a.hero = row.hero,
                    a.damage_type = row.damage_type,
                    a.pierces_spell_immunity = row.pierces_spell_immunity,
                    a.dispellable = row.dispellable,
                    a.patch_version = row.patch_version
                WITH a, row
                MATCH (h:Hero {internal_name: row.hero})
                MERGE (h)-[:HAS_ABILITY]->(a)
                """,
                {"rows": ability_rows},
            )

            # 3. Items & Component trees
            session.run(
                """
                UNWIND $rows AS row
                MERGE (i:Item {internal_name: row.internal_name})
                SET i.name = row.name,
                    i.cost = row.cost,
                    i.category = row.category,
                    i.patch_version = row.patch_version
                """,
                {"rows": item_rows},
            )
            if extracted["item_components"]:
                session.run(
                    """
                    UNWIND $rows AS row
                    MATCH (parent:Item {internal_name: row.parent})
                    MATCH (comp:Item {internal_name: row.component})
                    MERGE (parent)-[:BUILDS_FROM]->(comp)
                    """,
                    {"rows": extracted["item_components"]},
                )

            # 4. Mechanics
            session.run(
                """
                UNWIND $rows AS row
                MERGE (m:Mechanic {name: row.name})
                SET m.description = row.description
                """,
                {"rows": mechanic_rows},
            )

            # 5. Deterministic Ability -> Mechanic edges (Debuff Immunity piercing & Damage Type)
            pierce_rows = [r for r in extracted["ability_mechanics"] if r["rel"] == "PIERCES"]
            if pierce_rows:
                session.run(
                    """
                    UNWIND $rows AS row
                    MATCH (a:Ability {internal_name: row.ability})
                    MATCH (m:Mechanic {name: row.mechanic})
                    MERGE (a)-[r:PIERCES]->(m)
                    SET r.detail = row.detail, r.patch_version = row.patch_version
                    """,
                    {"rows": pierce_rows},
                )

            dmg_rows = [r for r in extracted["ability_mechanics"] if r["rel"] == "HAS_DAMAGE_TYPE"]
            if dmg_rows:
                session.run(
                    """
                    UNWIND $rows AS row
                    MATCH (a:Ability {internal_name: row.ability})
                    MATCH (m:Mechanic {name: row.mechanic})
                    MERGE (a)-[r:HAS_DAMAGE_TYPE]->(m)
                    SET r.detail = row.detail, r.patch_version = row.patch_version
                    """,
                    {"rows": dmg_rows},
                )

            # 6. Aghanim's Scepter / Shard upgrades
            if extracted["aghs_upgrades"]:
                session.run(
                    """
                    UNWIND $rows AS row
                    MATCH (h:Hero {internal_name: row.hero})
                    MATCH (a:Ability {internal_name: row.ability})
                    MATCH (i:Item {internal_name: row.item})
                    MERGE (i)-[u:UPGRADES {upgrade_type: row.upgrade_type}]->(a)
                    SET u.description = row.description, u.patch_version = row.patch_version
                    MERGE (h)-[uh:UPGRADED_BY {upgrade_type: row.upgrade_type, skill_name: row.ability_name}]->(i)
                    SET uh.description = row.description, uh.patch_version = row.patch_version
                    """,
                    {"rows": extracted["aghs_upgrades"]},
                )

            # 7. Curated mechanic & synergy & removed edges
            for edge in CURATED_MECHANIC_EDGES:
                src_key = current_patch if edge.source_type == "Patch" and edge.source_key == "CURRENT" else edge.source_key
                src_prop = "version" if edge.source_type == "Patch" else ("name" if edge.source_type == "Mechanic" else "internal_name")
                tgt_prop = "name" if edge.target_type == "Mechanic" else "internal_name"
                cypher = (
                    f"MATCH (s:{edge.source_type} {{{src_prop}: $src_key}}) "
                    f"MATCH (t:{edge.target_type} {{{tgt_prop}: $tgt_key}}) "
                    f"MERGE (s)-[r:{edge.rel_type}]->(t) "
                    f"SET r.detail = $detail, r.patch_version = $patch_version"
                )
                session.run(
                    cypher,
                    {
                        "src_key": src_key,
                        "tgt_key": edge.target_key,
                        "detail": edge.detail,
                        "patch_version": current_patch,
                    },
                )

            # 8. Curated direct Ability <-> Ability interaction edges
            session.run(
                """
                UNWIND $rows AS row
                MATCH (a:Ability {internal_name: row.source_ability})
                MATCH (b:Ability {internal_name: row.target_ability})
                MERGE (a)-[r:INTERACTS_WITH]->(b)
                SET r.outcome = row.outcome, r.rule = row.rule, r.patch_version = $patch_version
                """,
                {
                    "rows": [
                        {
                            "source_ability": it.source_ability,
                            "target_ability": it.target_ability,
                            "outcome": it.outcome,
                            "rule": it.rule,
                        }
                        for it in CURATED_INTERACTIONS
                    ],
                    "patch_version": current_patch,
                },
            )

            # 9. Latest patch hero/item change edges
            patch_target_rows = [
                {
                    "version": p.patch_version,
                    "target": p.target,
                    "summary": "; ".join(p.changes[:5]),
                }
                for p in patch_notes
                if p.patch_version == current_patch and p.target
            ]
            if patch_target_rows:
                session.run(
                    """
                    UNWIND $rows AS row
                    MATCH (p:Patch {version: row.version})
                    OPTIONAL MATCH (h:Hero) WHERE lower(h.name) = lower(row.target) OR lower(h.internal_name) = lower(row.target)
                    OPTIONAL MATCH (i:Item) WHERE lower(i.name) = lower(row.target) OR lower(i.internal_name) = lower(row.target)
                    FOREACH (_ IN CASE WHEN h IS NOT NULL THEN [1] ELSE [] END |
                        MERGE (p)-[r:MODIFIED]->(h) SET r.summary = row.summary
                    )
                    FOREACH (_ IN CASE WHEN i IS NOT NULL THEN [1] ELSE [] END |
                        MERGE (p)-[r:MODIFIED]->(i) SET r.summary = row.summary
                    )
                    """,
                    {"rows": patch_target_rows},
                )

        logger.info(
            f"Neo4j graph synced: {len(hero_rows)} heroes, {len(ability_rows)} abilities, "
            f"{len(item_rows)} items (patch {current_patch})."
        )

    def get_entity_interactions(
        self,
        hero_names: list[str],
        ability_names: list[str],
        item_names: list[str],
    ) -> list[str]:
        """Run multi-hop Cypher traversals across mentioned heroes, abilities, and items."""
        facts: list[str] = []
        seen: set[str] = set()

        def _add(fact: str):
            if fact and fact not in seen:
                seen.add(fact)
                facts.append(fact)

        all_abilities = list(ability_names)

        # Expand hero -> abilities for pair interaction checks
        if hero_names:
            rows = self.run_cypher(
                """
                MATCH (h:Hero)-[:HAS_ABILITY]->(a:Ability)
                WHERE h.name IN $heroes
                RETURN a.name AS ability_name
                """,
                {"heroes": hero_names},
            )
            for r in rows:
                if r.get("ability_name") and r["ability_name"] not in all_abilities:
                    all_abilities.append(r["ability_name"])

        # 1. Direct Ability <-> Ability INTERACTS_WITH edges
        if len(all_abilities) >= 2:
            rows = self.run_cypher(
                """
                MATCH (a:Ability)-[r:INTERACTS_WITH]-(b:Ability)
                WHERE a.name IN $abilities AND b.name IN $abilities AND elementId(a) < elementId(b)
                RETURN a.name AS a_name, b.name AS b_name, r.outcome AS outcome, r.rule AS rule
                """,
                {"abilities": all_abilities},
            )
            for r in rows:
                _add(f"Interaction [{r['a_name']} <-> {r['b_name']}] ({r.get('outcome', 'rule')}): {r['rule']}")

        # 2. Shared Mechanic hops & Ability -> Mechanic edges
        if all_abilities:
            rows = self.run_cypher(
                """
                MATCH (a:Ability)-[r]->(m:Mechanic)
                WHERE a.name IN $abilities
                RETURN a.name AS ability, type(r) AS rel, m.name AS mechanic, coalesce(r.detail, m.description, '') AS detail
                """,
                {"abilities": all_abilities},
            )
            for r in rows:
                _add(f"Mechanic [{r['ability']} --{r['rel']}--> {r['mechanic']}]: {r['detail']}")

        # 3. Aghanim's Scepter / Shard upgrades for mentioned heroes/items
        if hero_names:
            rows = self.run_cypher(
                """
                MATCH (h:Hero)-[r:UPGRADED_BY]->(i:Item)
                WHERE h.name IN $heroes
                  AND ($items_empty = true OR i.name IN $items)
                RETURN h.name AS hero, i.name AS item, r.upgrade_type AS upgrade_type,
                       r.skill_name AS skill_name, r.description AS description
                """,
                {"heroes": hero_names, "items": item_names, "items_empty": len(item_names) == 0},
            )
            for r in rows:
                _add(
                    f"Upgrade [{r['hero']} + {r['item']} -> {r['skill_name']}]: {r['description']}"
                )

            # Item <-> Hero synergies
            syn_rows = self.run_cypher(
                """
                MATCH (i:Item)-[r:SYNERGIZES_WITH|COUNTERS]->(h:Hero)
                WHERE h.name IN $heroes
                  AND ($items_empty = true OR i.name IN $items)
                RETURN i.name AS item, type(r) AS rel, h.name AS hero, coalesce(r.detail, '') AS detail
                """,
                {"heroes": hero_names, "items": item_names, "items_empty": len(item_names) == 0},
            )
            for r in syn_rows:
                _add(f"Item Synergy [{r['item']} --{r['rel']}--> {r['hero']}]: {r['detail']}")

        # 4. Item recipe tree (BUILDS_FROM & reverse upgrades_into)
        if item_names:
            recipe_rows = self.run_cypher(
                """
                MATCH (i:Item)-[:BUILDS_FROM]->(c:Item)
                WHERE i.name IN $items
                RETURN i.name AS item, collect(c.name) AS components
                """,
                {"items": item_names},
            )
            for r in recipe_rows:
                if r.get("components"):
                    _add(f"Recipe [{r['item']}]: builds from {', '.join(r['components'])}")

            upgrade_rows = self.run_cypher(
                """
                MATCH (u:Item)-[:BUILDS_FROM]->(i:Item)
                WHERE i.name IN $items
                RETURN i.name AS item, collect(u.name) AS upgrades_into
                """,
                {"items": item_names},
            )
            for r in upgrade_rows:
                if r.get("upgrades_into"):
                    _add(f"Item Upgrades [{r['item']}]: can be upgraded into {', '.join(r['upgrades_into'])}")

        # 5. Removed mechanics check
        for rem in self.get_removed_mechanics():
            _add(rem)

        return facts

    def get_removed_mechanics(self) -> list[str]:
        rows = self.run_cypher(
            """
            MATCH (p:Patch)-[r:REMOVED]->(m:Mechanic)
            RETURN p.version AS version, m.name AS mechanic, coalesce(r.detail, m.description, '') AS detail
            """
        )
        return [
            f"Removed Mechanic (as of Patch {r['version']}): {r['mechanic']} — {r['detail']}"
            for r in rows
        ]

    def get_stats(self) -> dict:
        rows = self.run_cypher(
            """
            MATCH (n)
            WITH count(n) AS nodes
            OPTIONAL MATCH ()-[r]->()
            RETURN nodes, count(r) AS relationships
            """
        )
        if rows:
            return {"nodes": rows[0].get("nodes", 0), "relationships": rows[0].get("relationships", 0), "backend": "neo4j"}
        return {"nodes": 0, "relationships": 0, "backend": "neo4j"}


class LocalGraphStore:
    """Zero-setup local fallback mirroring Neo4jGraphStore queries from DB + curated rules."""

    def __init__(self, db):
        self.db = db

    @property
    def is_available(self) -> bool:
        return True

    def get_entity_interactions(
        self,
        hero_names: list[str],
        ability_names: list[str],
        item_names: list[str],
    ) -> list[str]:
        facts: list[str] = []
        seen: set[str] = set()

        def _add(fact: str):
            if fact and fact not in seen:
                seen.add(fact)
                facts.append(fact)

        heroes = [self.db.get_hero(h) for h in hero_names]
        heroes = [h for h in heroes if h is not None]
        hero_internal_to_name = {h.internal_name: h.name for h in heroes}

        all_abilities = {}
        for h in heroes:
            for ab in self.db.get_hero_abilities(h.name):
                all_abilities[ab.internal_name] = ab
        for a_name in ability_names:
            ab = self.db.get_ability(a_name)
            if ab:
                all_abilities[ab.internal_name] = ab

        # 1. Direct curated Ability <-> Ability interactions
        ab_keys = set(all_abilities.keys())
        for edge in CURATED_INTERACTIONS:
            if edge.source_ability in ab_keys and edge.target_ability in ab_keys:
                src_name = all_abilities[edge.source_ability].name
                tgt_name = all_abilities[edge.target_ability].name
                _add(f"Interaction [{src_name} <-> {tgt_name}] ({edge.outcome}): {edge.rule}")

        # 2. Ability mechanic rules (curated + deterministic pierces/damage_type)
        for edge in CURATED_MECHANIC_EDGES:
            if edge.source_type == "Ability" and edge.source_key in ab_keys:
                _add(f"Mechanic [{all_abilities[edge.source_key].name} --{edge.rel_type}--> {edge.target_key}]: {edge.detail}")
            if edge.source_type == "Item" and edge.target_type == "Hero" and edge.target_key in hero_internal_to_name:
                item_obj = self.db.get_item(edge.source_key)
                item_label = item_obj.name if item_obj else edge.source_key
                if not item_names or item_label in item_names:
                    _add(f"Item Synergy [{item_label} --{edge.rel_type}--> {hero_internal_to_name[edge.target_key]}]: {edge.detail}")

        # 3. Aghanim's Scepter / Shard upgrades
        want_scepter = not item_names or any("scepter" in i.lower() for i in item_names)
        want_shard = not item_names or any("shard" in i.lower() for i in item_names)
        for h in heroes:
            for ab in self.db.get_hero_abilities(h.name):
                if want_scepter and ab.aghanims_scepter:
                    _add(f"Upgrade [{h.name} + Aghanim's Scepter -> {ab.name}]: {ab.aghanims_scepter}")
                if want_shard and ab.aghanims_shard:
                    _add(f"Upgrade [{h.name} + Aghanim's Shard -> {ab.name}]: {ab.aghanims_shard}")

        # 4. Removed mechanics
        for rem in self.get_removed_mechanics():
            _add(rem)

        return facts

    def get_removed_mechanics(self) -> list[str]:
        patch = self.db.get_current_patch() if hasattr(self.db, "get_current_patch") else "current"
        return [
            f"Removed Mechanic (as of Patch {patch or 'current'}): {edge.target_key} — {edge.detail}"
            for edge in CURATED_MECHANIC_EDGES
            if edge.rel_type == "REMOVED"
        ]
