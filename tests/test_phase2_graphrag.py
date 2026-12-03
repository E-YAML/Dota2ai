import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from src.config import settings
from src.ingestion.dotaconstants import parse_heroes
from src.knowledge.graph_rules import extract_deterministic_edges
from src.knowledge.graph_store import LocalGraphStore, Neo4jGraphStore, is_valid_neo4j_config
from src.knowledge.game_state_db import GameStateDB
from src.knowledge.models import AbilityData, HeroData, ItemData, PatchNote
from src.knowledge.vector_store import VectorStore
from src.query.context_assembler import ContextAssembler
from src.query.retriever import KnowledgeRetriever


class _FakeNeo4jSession:
    def __init__(self, canned_responses=None):
        self.queries: list[tuple[str, dict]] = []
        self._canned = list(canned_responses or [])

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def run(self, cypher: str, params: dict | None = None):
        self.queries.append((cypher, params or {}))
        if self._canned:
            return self._canned.pop(0)
        return []


class _FakeNeo4jDriver:
    def __init__(self, session: _FakeNeo4jSession):
        self._session = session
        self.closed = False

    def session(self):
        return self._session

    def close(self):
        self.closed = True


class TestPhase2GraphRAG(unittest.TestCase):
    def test_neo4j_config_validation(self):
        self.assertFalse(is_valid_neo4j_config(None, None))
        self.assertFalse(is_valid_neo4j_config("neo4j+s://your_instance.databases.neo4j.io", "your_neo4j_password_here"))
        self.assertTrue(is_valid_neo4j_config("neo4j+s://abc123.databases.neo4j.io", "real-secret"))

    def test_dotaconstants_parses_aghs_and_bkb_pierce(self):
        heroes = parse_heroes(settings.dotaconstants_dir)
        by_name = {h.name: h for h in heroes}
        self.assertIn("Axe", by_name)
        self.assertIn("Legion Commander", by_name)

        axe_cull = next(a for a in by_name["Axe"].abilities if a.name == "Culling Blade")
        self.assertTrue(axe_cull.pierces_spell_immunity)
        self.assertEqual(axe_cull.damage_type, "Pure")

        lc_duel = next(a for a in by_name["Legion Commander"].abilities if a.name == "Duel")
        self.assertIsNotNone(lc_duel.aghanims_scepter)
        self.assertIn("Press the Attack", lc_duel.aghanims_scepter)

    def test_extract_deterministic_edges(self):
        now = datetime.now(timezone.utc)
        cull = AbilityData(
            name="Culling Blade",
            internal_name="axe_culling_blade",
            hero="npc_dota_hero_axe",
            ability_type="Unit Target",
            damage_type="Pure",
            pierces_spell_immunity=True,
        )
        duel = AbilityData(
            name="Duel",
            internal_name="legion_commander_duel",
            hero="npc_dota_hero_legion_commander",
            ability_type="Unit Target",
            aghanims_scepter="Triggers Press the Attack on Duel win.",
        )
        heroes = [
            HeroData(
                name="Axe",
                internal_name="npc_dota_hero_axe",
                primary_attribute="str",
                attack_type="Melee",
                roles=["Initiator"],
                abilities=[cull],
                patch_version="7.41",
                last_updated=now,
            ),
            HeroData(
                name="Legion Commander",
                internal_name="npc_dota_hero_legion_commander",
                primary_attribute="str",
                attack_type="Melee",
                roles=["Carry"],
                abilities=[duel],
                patch_version="7.41",
                last_updated=now,
            ),
        ]
        items = [
            ItemData(
                name="Blade Mail",
                internal_name="item_blade_mail",
                cost=2100,
                components=["broadsword", "chainmail"],
                patch_version="7.41",
                last_updated=now,
            ),
            ItemData(name="Broadsword", internal_name="item_broadsword", cost=1000, patch_version="7.41", last_updated=now),
            ItemData(name="Chainmail", internal_name="item_chainmail", cost=550, patch_version="7.41", last_updated=now),
        ]

        edges = extract_deterministic_edges(heroes, items, "7.41")
        self.assertTrue(any(e["rel"] == "PIERCES" and e["ability"] == "axe_culling_blade" for e in edges["ability_mechanics"]))
        self.assertTrue(any(e["upgrade_type"] == "scepter" and e["ability"] == "legion_commander_duel" for e in edges["aghs_upgrades"]))
        self.assertEqual(len(edges["item_components"]), 2)

    def test_neo4j_sync_and_cypher_queries_mocked(self):
        session = _FakeNeo4jSession()
        driver = _FakeNeo4jDriver(session)
        graph = Neo4jGraphStore(driver=driver)
        self.assertTrue(graph.is_available)

        graph.ensure_schema()
        self.assertGreaterEqual(len(session.queries), 6)

        now = datetime.now(timezone.utc)
        axe = HeroData(
            name="Axe",
            internal_name="npc_dota_hero_axe",
            primary_attribute="str",
            attack_type="Melee",
            roles=["Initiator"],
            abilities=[
                AbilityData(
                    name="Culling Blade",
                    internal_name="axe_culling_blade",
                    hero="npc_dota_hero_axe",
                    ability_type="Unit Target",
                    damage_type="Pure",
                    pierces_spell_immunity=True,
                )
            ],
            patch_version="7.41",
            last_updated=now,
        )
        scepter = ItemData(
            name="Aghanim's Scepter",
            internal_name="item_ultimate_scepter",
            cost=4200,
            patch_version="7.41",
            last_updated=now,
        )
        patch_note = PatchNote(patch_version="7.41", category="hero", target="Axe", changes=["+1 armor"])

        session.queries.clear()
        graph.sync_game_state([axe], [scepter], [patch_note], "7.41")
        joined_cypher = "\n".join(q for q, _ in session.queries)
        self.assertIn("MERGE (p:Patch", joined_cypher)
        self.assertIn("MERGE (h:Hero", joined_cypher)
        self.assertIn("MERGE (a)-[r:INTERACTS_WITH]->(b)", joined_cypher)

        # Verify Cypher interaction retrieval formats returned records cleanly
        read_session = _FakeNeo4jSession(
            canned_responses=[
                [{"ability_name": "Culling Blade"}, {"ability_name": "Shallow Grave"}],
                [{"a_name": "Culling Blade", "b_name": "Shallow Grave", "outcome": "does_not_kill", "rule": "Shallow Grave keeps target at 1 HP."}],
                [{"ability": "Culling Blade", "rel": "PIERCES", "mechanic": "Debuff Immunity", "detail": "Pierces Debuff Immunity"}],
                [],  # aghs upgrades
                [],  # item synergies
                [],  # removed mechanics
            ]
        )
        read_graph = Neo4jGraphStore(driver=_FakeNeo4jDriver(read_session))
        facts = read_graph.get_entity_interactions(["Axe", "Dazzle"], [], [])
        self.assertTrue(any("Culling Blade <-> Shallow Grave" in f for f in facts))
        self.assertTrue(any("PIERCES" in f for f in facts))

    def test_local_graph_and_context_assembler_end_to_end(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            db = GameStateDB(Path(tmp) / "g.db")
            vs = VectorStore(Path(tmp) / "chroma")
            db.seed_aliases()
            db.set_current_patch("7.41")

            now = datetime.now(timezone.utc)
            axe = HeroData(
                name="Axe",
                internal_name="npc_dota_hero_axe",
                primary_attribute="str",
                attack_type="Melee",
                roles=["Initiator"],
                abilities=[
                    AbilityData(
                        name="Culling Blade",
                        internal_name="axe_culling_blade",
                        hero="npc_dota_hero_axe",
                        ability_type="Unit Target",
                        damage_type="Pure",
                        pierces_spell_immunity=True,
                    )
                ],
                patch_version="7.41",
                last_updated=now,
            )
            dazzle = HeroData(
                name="Dazzle",
                internal_name="npc_dota_hero_dazzle",
                primary_attribute="all",
                attack_type="Ranged",
                roles=["Support"],
                abilities=[
                    AbilityData(
                        name="Shallow Grave",
                        internal_name="dazzle_shallow_grave",
                        hero="npc_dota_hero_dazzle",
                        ability_type="Unit Target",
                    )
                ],
                patch_version="7.41",
                last_updated=now,
            )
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
            db.upsert_heroes([axe, dazzle, lc])
            db.upsert_items([aghs])

            retriever = KnowledgeRetriever(db, vs, graph=LocalGraphStore(db))
            assembler = ContextAssembler()

            res_grave = retriever.retrieve("What happens when axe ults a dazzle on grave?")
            self.assertTrue(any("does_not_kill" in f for f in res_grave.graph_facts))
            ctx_grave = assembler.assemble(res_grave, "What happens when axe ults a dazzle on grave?")
            self.assertIn("Knowledge Graph Facts", ctx_grave)

            res_lc = retriever.retrieve("What happens when lc purchases agahnim now?")
            self.assertTrue(any("Aghanim's Scepter -> Duel" in f for f in res_lc.graph_facts))


if __name__ == "__main__":
    unittest.main()
