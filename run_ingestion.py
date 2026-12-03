"""Run the full data ingestion pipeline: dotaconstants + Valve feed + Liquipedia + DB/Vector/Graph sync."""
import argparse
import json
import os
import sys

# Ensure UTF-8 output on Windows consoles
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))

from rich.console import Console
from rich.table import Table

from src.config import settings
from src.ingestion.dotaconstants import (
    clone_or_pull_dotaconstants,
    get_latest_patch,
    parse_heroes,
    parse_items,
    parse_patch_notes,
)
from src.ingestion.gametracking_vdf import (
    apply_vdf_overrides,
    extract_ability_overrides_from_vdf,
    extract_item_overrides_from_vdf,
    fetch_gametracking_vdf,
)
from src.ingestion.graph_extractor import PatchGraphExtractor
from src.ingestion.liquipedia import fetch_liquipedia_mechanics
from src.ingestion.opendota import OpenDotaClient
from src.ingestion.valve_patches import (
    fetch_latest_valve_patch_version,
    fetch_valve_patch_payload,
    load_id_maps,
    parse_valve_patch_payload,
)
from src.knowledge.graph_store import Neo4jGraphStore
from src.knowledge.store_factory import create_stores
from src.knowledge.world_kb import load_world_mechanics_docs

console = Console(legacy_windows=False) if sys.platform == "win32" else Console()


def run_pipeline(
    with_valve: bool = False,
    with_liquipedia: bool = False,
    extract_graph: bool = False,
    with_meta: bool = False,
    with_vdf: bool = False,
):
    console.print("\n[bold cyan]== Dota 2 AI Assistant -- Data Ingestion Pipeline ==[/bold cyan]\n")

    # Step 1: Clone/pull dotaconstants
    console.print("[bold]Step 1:[/bold] Fetching dotaconstants repository...")
    repo_dir = clone_or_pull_dotaconstants(settings.dotaconstants_dir)
    console.print(f"  [green][OK][/green] Repository ready at: {repo_dir}\n")

    # Step 2: Parse dotaconstants + optional Valve patch-day feed
    console.print("[bold]Step 2:[/bold] Parsing game data...")
    heroes = parse_heroes(repo_dir)
    console.print(f"  [green][OK][/green] Parsed {len(heroes)} heroes")

    items = parse_items(repo_dir)
    console.print(f"  [green][OK][/green] Parsed {len(items)} items")

    if with_vdf:
        ab_vdf = fetch_gametracking_vdf("npc_abilities.txt")
        it_vdf = fetch_gametracking_vdf("items.txt")
        ab_ov = extract_ability_overrides_from_vdf(ab_vdf) if ab_vdf else {}
        it_ov = extract_item_overrides_from_vdf(it_vdf) if it_vdf else {}
        ab_cnt, it_cnt = apply_vdf_overrides(heroes, items, ab_ov, it_ov)
        console.print(f"  [green][OK][/green] Applied GameTracking VDF overrides ({ab_cnt} abilities, {it_cnt} items)")

    patch_notes = parse_patch_notes(repo_dir)
    current_patch = get_latest_patch(repo_dir)

    if with_valve:
        valve_patch = fetch_latest_valve_patch_version()
        if valve_patch:
            payload = fetch_valve_patch_payload(valve_patch)
            if payload:
                id_maps = load_id_maps(repo_dir)
                valve_notes = parse_valve_patch_payload(payload, version=valve_patch, id_maps=id_maps)
                patch_notes.extend(valve_notes)
                current_patch = valve_patch
                console.print(f"  [green][OK][/green] Added {len(valve_notes)} Valve patch-day notes (patch {valve_patch})")

    console.print(f"  [green][OK][/green] Parsed {len(patch_notes)} patch note entries")
    console.print(f"  [green][OK][/green] Current patch: {current_patch}\n")

    # Step 3: Store in configured DB (Supabase or SQLite)
    console.print("[bold]Step 3:[/bold] Storing structured game state & aliases...")
    db, vs = create_stores()
    if hasattr(db, "ensure_schema"):
        db.ensure_schema()
    db.upsert_heroes(heroes)
    db.upsert_items(items)
    db.upsert_patch_notes(patch_notes)
    db.set_current_patch(current_patch)
    alias_count = db.seed_aliases() if hasattr(db, "seed_aliases") else 0
    console.print(f"  [green][OK][/green] Database updated ({db.get_stats().get('backend', 'sqlite')}), seeded {alias_count} aliases\n")

    if with_meta and hasattr(db, "upsert_hero_meta"):
        console.print("[bold]Step 3b:[/bold] Fetching OpenDota live hero meta stats...")
        od = OpenDotaClient()
        meta_rows = od.fetch_hero_stats()
        if meta_rows:
            db.upsert_hero_meta(meta_rows)
        console.print(f"  [green][OK][/green] Stored OpenDota meta stats for {len(meta_rows)} heroes\n")

    # Step 4: Index in vector store (patch history + mechanics.json + optional Liquipedia)
    console.print("[bold]Step 4:[/bold] Indexing in vector store...")
    try:
        vs.clear_collection("patch_history")
    except Exception:
        pass
    vs.index_patch_notes(patch_notes)
    console.print(f"  [green][OK][/green] Indexed {vs.get_collection_count('patch_history')} patch documents")

    mechanics_docs: list[dict] = load_world_mechanics_docs(settings.raw_data_dir, repo_dir)

    if with_liquipedia:
        liq_docs = fetch_liquipedia_mechanics()
        mechanics_docs.extend(liq_docs)
        console.print(f"  [green][OK][/green] Loaded {len(liq_docs)} Liquipedia mechanics chunks")
    else:
        liq_cache = settings.raw_data_dir / "liquipedia_mechanics.json"
        if liq_cache.exists():
            mechanics_docs.extend(json.loads(liq_cache.read_text(encoding="utf-8")))

    if mechanics_docs:
        try:
            vs.clear_collection("mechanics")
        except Exception:
            pass
        vs.index_mechanics(mechanics_docs)
        console.print(f"  [green][OK][/green] Indexed {vs.get_collection_count('mechanics')} mechanics documents\n")

    # Step 5: Optional LLM Graph Extraction + Neo4j Sync
    if extract_graph:
        console.print("[bold]Step 5a:[/bold] Running LLM-assisted patch graph extraction...")
        extractor = PatchGraphExtractor()
        extracted = extractor.extract_from_patch_notes(patch_notes, current_patch)
        console.print(
            f"  [green][OK][/green] Extracted {len(extracted.interactions)} interactions, "
            f"{len(extracted.mechanic_edges)} edges, {len(extracted.removed_features)} removed features\n"
        )

    graph = Neo4jGraphStore()
    if graph.is_available:
        console.print("[bold]Step 5b:[/bold] Syncing Neo4j GraphRAG knowledge graph...")
        graph.ensure_schema()
        graph.sync_game_state(heroes, items, patch_notes, current_patch)
        g_stats = graph.get_stats()
        console.print(
            f"  [green][OK][/green] Neo4j synced: {g_stats.get('nodes', 0)} nodes, "
            f"{g_stats.get('relationships', 0)} relationships\n"
        )
        graph.close()
    else:
        console.print("[bold]Step 5:[/bold] Neo4j not configured (skipping AuraDB sync; LocalGraphStore active).\n")

    # Summary
    stats = db.get_stats()
    table = Table(title="Ingestion Summary")
    table.add_column("Metric", style="cyan")
    table.add_column("Value", style="green")
    table.add_row("Backend", str(stats.get("backend", "sqlite")))
    table.add_row("Heroes", str(stats["heroes"]))
    table.add_row("Items", str(stats["items"]))
    table.add_row("Abilities", str(stats["abilities"]))
    table.add_row("Patch Notes", str(stats["patch_notes"]))
    table.add_row("Aliases", str(stats.get("aliases", 0)))
    table.add_row("Current Patch", stats["current_patch"])
    console.print(table)

    console.print("\n[bold green][OK] Ingestion complete![/bold green] You can now run the chat: [cyan]python run_chat.py[/cyan]\n")


def main():
    parser = argparse.ArgumentParser(description="Run Dota 2 AI Assistant ingestion pipeline.")
    parser.add_argument("--with-valve", action="store_true", help="Fetch latest patch notes from Valve's official datafeed.")
    parser.add_argument("--with-liquipedia", action="store_true", help="Fetch mechanics pages from Liquipedia.")
    parser.add_argument("--with-meta", action="store_true", help="Fetch live hero meta stats from OpenDota.")
    parser.add_argument("--with-vdf", action="store_true", help="Apply live Valve VDF overrides from GameTracking-Dota2.")
    parser.add_argument("--extract-graph", action="store_true", help="Run LLM-assisted patch graph extraction.")
    parser.add_argument("--full", action="store_true", help="Enable all external patch-day and mechanics sources.")
    args = parser.parse_args()

    run_pipeline(
        with_valve=args.with_valve or args.full,
        with_liquipedia=args.with_liquipedia or args.full,
        extract_graph=args.extract_graph or args.full,
        with_meta=args.with_meta or args.full,
        with_vdf=args.with_vdf or args.full,
    )


if __name__ == "__main__":
    main()
