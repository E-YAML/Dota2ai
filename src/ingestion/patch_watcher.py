"""Automated patch-day watcher and weekly sync scheduler."""

from __future__ import annotations

from typing import Callable, Optional

from src.ingestion.valve_patches import fetch_latest_valve_patch_version
from src.knowledge.store_factory import create_stores
from src.utils.logging import get_logger

logger = get_logger(__name__)


def check_for_new_patch(
    current_patch: str,
    valve_fetcher: Callable[[], Optional[str]] = fetch_latest_valve_patch_version,
) -> Optional[str]:
    """Return the new patch version string if Valve reports a newer/different patch, else None."""
    latest = valve_fetcher()
    if not latest:
        return None
    if latest.strip() != (current_patch or "").strip():
        return latest.strip()
    return None


def sync_if_needed(
    force: bool = False,
    with_valve: bool = True,
    with_liquipedia: bool = False,
    extract_graph: bool = False,
    pipeline_fn: Optional[Callable[..., None]] = None,
    valve_fetcher: Callable[[], Optional[str]] = fetch_latest_valve_patch_version,
    db=None,
) -> dict:
    """Check stored patch against Valve's live feed and trigger ingestion only when needed."""
    if db is None:
        db, _ = create_stores()
    stored_patch = db.get_current_patch() if hasattr(db, "get_current_patch") else ""

    new_patch = check_for_new_patch(stored_patch, valve_fetcher=valve_fetcher) if with_valve else None

    if not force and not new_patch:
        logger.info(f"No new patch detected (current={stored_patch or 'none'}). Skipping ingestion.")
        return {"updated": False, "stored_patch": stored_patch, "detected_patch": stored_patch}

    target_patch = new_patch or stored_patch
    logger.info(f"Triggering ingestion sync (stored={stored_patch!r}, target={target_patch!r}, force={force})")

    if pipeline_fn is None:
        from run_ingestion import run_pipeline
        pipeline_fn = run_pipeline

    pipeline_fn(
        with_valve=with_valve,
        with_liquipedia=with_liquipedia,
        extract_graph=extract_graph,
    )
    return {"updated": True, "stored_patch": stored_patch, "detected_patch": target_patch}


def run_scheduler(poll_minutes: int = 30):
    """Run APScheduler daemon: 30-min patch-day check + weekly Sunday full refresh."""
    from apscheduler.schedulers.blocking import BlockingScheduler

    scheduler = BlockingScheduler(timezone="UTC")
    scheduler.add_job(
        lambda: sync_if_needed(force=False, with_valve=True, with_liquipedia=False, extract_graph=True),
        "interval",
        minutes=poll_minutes,
        id="patch_day_poll",
    )
    scheduler.add_job(
        lambda: sync_if_needed(force=True, with_valve=True, with_liquipedia=True, extract_graph=True),
        "cron",
        day_of_week="sun",
        hour=3,
        minute=0,
        id="weekly_full_refresh",
    )
    logger.info(f"Starting APScheduler (patch poll every {poll_minutes}m + weekly Sunday 03:00 UTC full sync)...")
    scheduler.start()
