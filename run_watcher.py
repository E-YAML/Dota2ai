"""Run the automated patch watcher once (for cron / GitHub Actions) or as a daemon."""
import argparse
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))

from src.ingestion.patch_watcher import run_scheduler, sync_if_needed


def main():
    parser = argparse.ArgumentParser(description="Dota 2 AI Assistant patch watcher.")
    parser.add_argument("--once", action="store_true", help="Check once and exit (used by GitHub Actions).")
    parser.add_argument("--force", action="store_true", help="Force full ingestion even if patch unchanged.")
    parser.add_argument("--full", action="store_true", help="Include Liquipedia + LLM graph extraction on update.")
    parser.add_argument("--poll-minutes", type=int, default=30, help="Polling interval in daemon mode.")
    args = parser.parse_args()

    if args.once or args.force:
        result = sync_if_needed(
            force=args.force,
            with_valve=True,
            with_liquipedia=args.full,
            extract_graph=args.full,
        )
        print(f"Sync result: {result}")
    else:
        run_scheduler(poll_minutes=args.poll_minutes)


if __name__ == "__main__":
    main()
