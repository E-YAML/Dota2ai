"""Knowledge retriever — fetches relevant context for user questions."""
import difflib
import re
from typing import List
from pydantic import BaseModel, Field

from src.knowledge.aliases import resolve_aliases_in_text
from src.knowledge.models import HeroData, AbilityData, ItemData
from src.utils.logging import get_logger

logger = get_logger(__name__)


class RetrievalResult(BaseModel):
    """Result of a knowledge retrieval operation."""
    heroes: List[HeroData] = Field(default_factory=list)
    abilities: List[AbilityData] = Field(default_factory=list)
    items: List[ItemData] = Field(default_factory=list)
    hero_meta: List[dict] = Field(default_factory=list)
    match_evidence: dict | None = None
    calculated_facts: List[str] = Field(default_factory=list)
    graph_facts: List[str] = Field(default_factory=list)
    mechanic_docs: List[str] = Field(default_factory=list)
    patch_docs: List[str] = Field(default_factory=list)
    current_patch: str = ""
    confidence: str = "low"


class KnowledgeRetriever:
    def __init__(self, db, vectors, graph=None):
        self.db = db
        self.vectors = vectors
        if graph is not None:
            self.graph = graph
        else:
            from src.knowledge.graph_store import LocalGraphStore
            self.graph = LocalGraphStore(db)

    def retrieve(self, question: str) -> RetrievalResult:
        result = RetrievalResult()
        question_lower = question.lower()

        # 1. Get current patch
        try:
            result.current_patch = self.db.get_current_patch()
        except Exception:
            result.current_patch = "unknown"

        heroes_found: List[HeroData] = []
        abilities_found: List[AbilityData] = []
        items_found: List[ItemData] = []
        seen_heroes: set[str] = set()
        seen_abilities: set[str] = set()
        seen_items: set[str] = set()

        # 2. Resolve community aliases & shorthand (e.g., "lc", "agahnim", "grave", "bkb")
        try:
            db_aliases = self.db.get_aliases_map() if hasattr(self.db, "get_aliases_map") else None
            alias_matches = resolve_aliases_in_text(question, custom_aliases=db_aliases or None)
            for match in alias_matches:
                if match.entity_type == "hero":
                    h_data = self.db.get_hero(match.canonical_name)
                    if h_data and h_data.internal_name not in seen_heroes:
                        seen_heroes.add(h_data.internal_name)
                        heroes_found.append(h_data)
                elif match.entity_type == "ability":
                    a_data = self.db.get_ability(match.canonical_name)
                    if a_data and a_data.internal_name not in seen_abilities:
                        seen_abilities.add(a_data.internal_name)
                        abilities_found.append(a_data)
                elif match.entity_type == "item":
                    i_data = self.db.get_item(match.canonical_name)
                    if i_data and i_data.internal_name not in seen_items:
                        seen_items.add(i_data.internal_name)
                        items_found.append(i_data)
        except Exception as e:
            logger.debug(f"Alias resolution skipped: {e}")

        # 3. Exact word-boundary match hero names from DB (longer names first)
        try:
            hero_names = sorted(self.db.get_all_hero_names(), key=len, reverse=True)
            for h_name in hero_names:
                pattern = r'\b' + re.escape(h_name.lower()) + r'\b'
                if re.search(pattern, question_lower):
                    h_data = self.db.get_hero(h_name)
                    if h_data and h_data.internal_name not in seen_heroes:
                        seen_heroes.add(h_data.internal_name)
                        heroes_found.append(h_data)
        except Exception as e:
            logger.debug(f"Hero name matching skipped: {e}")

        # 4. Exact word-boundary match ability names (longer names first)
        try:
            ability_names = sorted(self.db.get_all_ability_names(), key=len, reverse=True)
            for a_name in ability_names:
                pattern = r'\b' + re.escape(a_name.lower()) + r'\b'
                if re.search(pattern, question_lower):
                    a_data = self.db.get_ability(a_name)
                    if a_data and a_data.internal_name not in seen_abilities:
                        seen_abilities.add(a_data.internal_name)
                        abilities_found.append(a_data)
        except Exception as e:
            logger.debug(f"Ability name matching skipped: {e}")

        # 5. Exact word-boundary match item names (longer names first)
        try:
            item_names = sorted(self.db.get_all_item_names(), key=len, reverse=True)
            for i_name in item_names:
                pattern = r'\b' + re.escape(i_name.lower()) + r'\b'
                if re.search(pattern, question_lower):
                    i_data = self.db.get_item(i_name)
                    if i_data and i_data.internal_name not in seen_items:
                        seen_items.add(i_data.internal_name)
                        items_found.append(i_data)

            # 5b. Fuzzy typo & apostrophe-insensitive matching (unigrams, bigrams, trigrams)
            cleaned_q = re.sub(r"[^a-z0-9\s]", "", question_lower)
            words = cleaned_q.split()
            ngrams: list[str] = []
            for n in (3, 2, 1):
                for idx in range(len(words) - n + 1):
                    phrase = " ".join(words[idx : idx + n])
                    if len(phrase) >= 5:
                        ngrams.append(phrase)

            if ngrams:
                def _norm_key(s: str) -> str:
                    return re.sub(r"[^a-z0-9\s]", "", s.lower()).strip()

                hero_map_norm = {_norm_key(h): h for h in self.db.get_all_hero_names()}
                item_map_norm = {_norm_key(i): i for i in item_names}
                for gram in ngrams:
                    if len(gram.split()) >= 1:
                        h_matches = difflib.get_close_matches(gram, list(hero_map_norm.keys()), n=1, cutoff=0.82)
                        if h_matches:
                            h_data = self.db.get_hero(hero_map_norm[h_matches[0]])
                            if h_data and h_data.internal_name not in seen_heroes:
                                seen_heroes.add(h_data.internal_name)
                                heroes_found.append(h_data)
                    i_matches = difflib.get_close_matches(gram, list(item_map_norm.keys()), n=1, cutoff=0.80)
                    if i_matches:
                        i_data = self.db.get_item(item_map_norm[i_matches[0]])
                        if i_data and i_data.internal_name not in seen_items:
                            seen_items.add(i_data.internal_name)
                            items_found.append(i_data)

            # If user asks what to buy/build on a hero, enrich with core items
            if len(items_found) == 0 and heroes_found and any(
                k in question_lower for k in ["buy", "build", "item", "items", "purchase", "equip"]
            ):
                candidates = [
                    "Blink Dagger", "Blade Mail", "Black King Bar", "Desolator",
                    "Assault Cuirass", "Phase Boots", "Power Treads", "Aghanim's Shard",
                ]
                for c_name in candidates:
                    c_item = self.db.get_item(c_name)
                    if c_item and c_item.internal_name not in seen_items:
                        seen_items.add(c_item.internal_name)
                        items_found.append(c_item)
        except Exception as e:
            logger.debug(f"Item name matching skipped: {e}")

        result.heroes = heroes_found
        result.abilities = abilities_found
        result.items = items_found

        # 6. Enrich matched heroes with their abilities
        for hero in heroes_found:
            try:
                hero_abilities = self.db.get_hero_abilities(hero.name)
                for ab in hero_abilities:
                    if ab.internal_name not in seen_abilities:
                        seen_abilities.add(ab.internal_name)
                        result.abilities.append(ab)
            except Exception:
                pass

        # 6b. Enrich matched heroes with live OpenDota meta (win rate, popular items, counters)
        if hasattr(self.db, "get_hero_meta"):
            for hero in result.heroes[:2]:
                try:
                    meta = self.db.get_hero_meta(hero.name)
                    if meta and not meta.get("popular_items") and meta.get("hero_id"):
                        from src.ingestion.opendota import OpenDotaClient
                        details = OpenDotaClient(timeout=4.0).fetch_hero_details(int(meta["hero_id"]))
                        if details.get("popular_items") or details.get("best_against"):
                            meta.update(details)
                            if hasattr(self.db, "upsert_hero_meta"):
                                self.db.upsert_hero_meta([meta])
                    if meta:
                        result.hero_meta.append(meta)
                except Exception as e:
                    logger.debug(f"Hero meta enrichment skipped for {hero.name}: {e}")

        # 6c. Post-match evidence lookup when user provides a Dota 2 Match ID (8-12 digits)
        match_id_m = re.search(r"\b(\d{8,12})\b", question)
        if match_id_m:
            try:
                from src.ingestion.opendota import OpenDotaClient
                ev = OpenDotaClient(timeout=6.0).fetch_match_evidence(match_id_m.group(1))
                if ev:
                    result.match_evidence = ev
            except Exception as e:
                logger.debug(f"Match evidence lookup skipped: {e}")

        # 6d. Deterministic combat, economy, and XP calculations
        try:
            from src.query.calculators import evaluate_query_calculations
            result.calculated_facts = evaluate_query_calculations(question)
        except Exception:
            pass

        # 7. GraphRAG traversal (Cypher or LocalGraphStore)
        try:
            if self.graph and getattr(self.graph, "is_available", True):
                result.graph_facts = self.graph.get_entity_interactions(
                    hero_names=[h.name for h in result.heroes],
                    ability_names=[a.name for a in result.abilities],
                    item_names=[i.name for i in result.items],
                )
        except Exception as e:
            logger.debug(f"GraphRAG traversal skipped: {e}")

        # 8. Vector / hybrid search
        try:
            mechanics_results = self.vectors.search("mechanics", question, n_results=3)
            result.mechanic_docs = [r["document"] for r in mechanics_results if r.get("document")]
        except Exception as e:
            logger.debug(f"Mechanics vector search skipped: {e}")

        try:
            patch_results = self.vectors.search("patch_history", question, n_results=5)
            result.patch_docs = [r["document"] for r in patch_results if r.get("document")]
        except Exception as e:
            logger.debug(f"Patch vector search skipped: {e}")

        # 8b. Direct DB patch history for matched heroes & items
        if hasattr(self.db, "get_hero_patch_changes"):
            for hero in result.heroes[:2]:
                try:
                    h_patches = self.db.get_hero_patch_changes(hero.name)
                    for p in reversed(h_patches[-5:]):
                        line = f"Patch {p.patch_version} - {p.target or hero.name}: {'; '.join(p.changes[:4])}"
                        if line not in result.patch_docs:
                            result.patch_docs.insert(0, line)
                except Exception:
                    pass

        if hasattr(self.db, "get_item_patch_changes"):
            for item in result.items[:2]:
                try:
                    i_patches = self.db.get_item_patch_changes(item.name)
                    for p in reversed(i_patches[-5:]):
                        line = f"Patch {p.patch_version} - {p.target or item.name}: {'; '.join(p.changes[:4])}"
                        if line not in result.patch_docs:
                            result.patch_docs.insert(0, line)
                except Exception:
                    pass

        # 9. Determine confidence
        has_structured = (
            len(result.heroes) > 0
            or len(result.abilities) > 0
            or len(result.items) > 0
            or len(result.graph_facts) > 0
            or result.match_evidence is not None
            or len(result.calculated_facts) > 0
        )
        has_vectors = len(result.mechanic_docs) > 0 or len(result.patch_docs) > 0

        if has_structured:
            result.confidence = "high"
        elif has_vectors:
            result.confidence = "medium"
        else:
            result.confidence = "low"

        logger.info(
            f"Retrieved: {len(result.heroes)} heroes, {len(result.abilities)} abilities, "
            f"{len(result.items)} items, {len(result.graph_facts)} graph facts, "
            f"{len(result.mechanic_docs)} mechanic docs, "
            f"{len(result.patch_docs)} patch docs — confidence: {result.confidence}"
        )
        return result
