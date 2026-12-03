"""Valve official Dota 2 patch-notes feed client and parser.

Provides zero-lag patch detection and structured PatchNote extraction directly
from Valve's official datafeed on patch day, even before dotaconstants updates.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import httpx

from src.knowledge.models import PatchNote
from src.utils.logging import get_logger

logger = get_logger(__name__)

VALVE_PATCH_LIST_URL = "https://www.dota2.com/datafeed/patchnoteslist?language=english"
VALVE_PATCH_NOTES_URL = "https://www.dota2.com/datafeed/patchnotes"

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def _clean_text(raw: str) -> str:
    text = _TAG_RE.sub(" ", raw or "")
    return _WS_RE.sub(" ", text).strip()


def _extract_note_lines(entries: Any) -> list[str]:
    lines: list[str] = []
    if not isinstance(entries, list):
        return lines
    for item in entries:
        if isinstance(item, str):
            cleaned = _clean_text(item)
            if cleaned:
                lines.append(cleaned)
        elif isinstance(item, dict):
            note = _clean_text(str(item.get("note") or item.get("text") or ""))
            if note:
                lines.append(note)
            if isinstance(item.get("sub_notes"), list):
                lines.extend(_extract_note_lines(item["sub_notes"]))
    return lines


def fetch_latest_valve_patch_version(timeout: float = 10.0) -> Optional[str]:
    """Fetch the latest patch version string from Valve's official patch list."""
    try:
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            resp = client.get(VALVE_PATCH_LIST_URL)
            resp.raise_for_status()
            data = resp.json()
    except Exception as e:
        logger.warning(f"Could not fetch Valve patch list: {e}")
        return None

    patches = data.get("patches") if isinstance(data, dict) else data
    if isinstance(patches, list) and patches:
        # Valve returns patches oldest->newest or newest->oldest depending on endpoint update;
        # check patch_number / patch_timestamp when present.
        best = max(
            (p for p in patches if isinstance(p, dict) and p.get("patch_number")),
            key=lambda p: int(p.get("patch_timestamp") or 0),
            default=None,
        )
        if best:
            return str(best["patch_number"])
    return None


def fetch_valve_patch_payload(version: str, timeout: float = 15.0) -> Optional[dict]:
    """Fetch raw patch-notes JSON payload for a specific version from Valve."""
    try:
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            resp = client.get(VALVE_PATCH_NOTES_URL, params={"version": version, "language": "english"})
            resp.raise_for_status()
            data = resp.json()
            return data if isinstance(data, dict) else None
    except Exception as e:
        logger.warning(f"Could not fetch Valve patch notes for {version}: {e}")
        return None


def load_id_maps(dotaconstants_dir: Path) -> dict[str, dict[str, str]]:
    """Build hero_id, item_id, and ability_id -> display name maps from dotaconstants."""
    maps: dict[str, dict[str, str]] = {"heroes": {}, "items": {}, "abilities": {}}
    base = dotaconstants_dir / "build"
    if not base.exists():
        base = dotaconstants_dir / "json"

    def _read(name: str):
        p = base / f"{name}.json"
        if not p.exists():
            return {}
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return {}

    heroes_raw = _read("heroes")
    if isinstance(heroes_raw, dict):
        for hid, hdata in heroes_raw.items():
            if isinstance(hdata, dict) and hdata.get("localized_name"):
                maps["heroes"][str(hid)] = str(hdata["localized_name"])

    items_raw = _read("items")
    item_ids_raw = _read("item_ids")
    if isinstance(item_ids_raw, dict):
        for iid, internal in item_ids_raw.items():
            dname = (items_raw.get(internal, {}) if isinstance(items_raw, dict) else {}).get("dname")
            maps["items"][str(iid)] = str(dname or internal.replace("_", " ").title())

    abilities_raw = _read("abilities")
    ability_ids_raw = _read("ability_ids")
    if isinstance(ability_ids_raw, dict):
        for aid, internal in ability_ids_raw.items():
            dname = (abilities_raw.get(internal, {}) if isinstance(abilities_raw, dict) else {}).get("dname")
            maps["abilities"][str(aid)] = str(dname or internal.replace("_", " ").title())

    return maps


def parse_valve_patch_payload(
    payload: dict,
    version: Optional[str] = None,
    id_maps: Optional[dict[str, dict[str, str]]] = None,
) -> list[PatchNote]:
    """Convert Valve's patchnotes JSON payload into PatchNote models."""
    patch_ver = str(version or payload.get("patch_number") or "unknown")
    ts = payload.get("patch_timestamp")
    patch_date = datetime.fromtimestamp(int(ts), tz=timezone.utc) if ts else None
    results: list[PatchNote] = []

    hero_map = (id_maps or {}).get("heroes", {})
    item_map = (id_maps or {}).get("items", {})
    ability_map = (id_maps or {}).get("abilities", {})

    # 1. General notes
    general_notes = _extract_note_lines(payload.get("general_notes"))
    if general_notes:
        results.append(
            PatchNote(
                patch_version=patch_ver,
                date=patch_date,
                category="general",
                target="general",
                changes=general_notes,
            )
        )

    # 2. Items (items + neutral_items)
    for section_key, cat_name in (("items", "item"), ("neutral_items", "neutral_item")):
        items_list = payload.get(section_key)
        if not isinstance(items_list, list):
            continue
        for entry in items_list:
            if not isinstance(entry, dict):
                continue
            aid = str(entry.get("ability_id", ""))
            resolved = item_map.get(aid) or ability_map.get(aid)
            target = str(entry.get("ability_name") or entry.get("name") or resolved or f"item_{aid or 'unknown'}")
            changes = _extract_note_lines(entry.get("ability_notes"))
            if changes:
                results.append(
                    PatchNote(
                        patch_version=patch_ver,
                        date=patch_date,
                        category=cat_name,
                        target=target,
                        changes=changes,
                    )
                )

    # 3. Heroes (hero general notes, ability_notes, talent_notes)
    heroes_list = payload.get("heroes")
    if isinstance(heroes_list, list):
        for hero_entry in heroes_list:
            if not isinstance(hero_entry, dict):
                continue
            hid = str(hero_entry.get("hero_id", ""))
            resolved_hero = hero_map.get(hid)
            target = str(hero_entry.get("hero_name") or hero_entry.get("name") or resolved_hero or f"hero_{hid or 'unknown'}")
            changes: list[str] = []
            changes.extend(_extract_note_lines(hero_entry.get("hero_notes")))
            changes.extend(_extract_note_lines(hero_entry.get("talent_notes")))

            abilities = hero_entry.get("abilities")
            if isinstance(abilities, list):
                for ab in abilities:
                    if not isinstance(ab, dict):
                        continue
                    aid = str(ab.get("ability_id", ""))
                    ab_name = ab.get("ability_name") or ab.get("name") or ability_map.get(aid) or (f"ability_{aid}" if aid else "ability")
                    for line in _extract_note_lines(ab.get("ability_notes")):
                        changes.append(f"[{ab_name}] {line}")

            if changes:
                results.append(
                    PatchNote(
                        patch_version=patch_ver,
                        date=patch_date,
                        category="hero",
                        target=target,
                        changes=changes,
                    )
                )

    return results
