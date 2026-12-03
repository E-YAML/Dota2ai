"""Respectful Liquipedia Dota 2 mechanics scraper & local cache.

Extracts structured interaction rules (Dispel, Debuff Immunity, Death Prevention,
Break, Damage Types) into clean chunks for the `mechanics` vector index.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Optional

import httpx
from bs4 import BeautifulSoup

from src.config import settings
from src.utils.logging import get_logger

logger = get_logger(__name__)

DEFAULT_MECHANIC_TOPICS: list[tuple[str, str]] = [
    ("Dispel", "https://liquipedia.net/dota2/Dispel"),
    ("Debuff_Immunity", "https://liquipedia.net/dota2/Debuff_Immunity"),
    ("Break", "https://liquipedia.net/dota2/Break"),
    ("Damage_Types", "https://liquipedia.net/dota2/Damage_Types"),
    ("Death", "https://liquipedia.net/dota2/Death"),
]

_WS_RE = re.compile(r"\s+")


def parse_liquipedia_html(html: str, topic: str, max_chunks: int = 12) -> list[dict]:
    """Parse MediaWiki HTML into clean mechanic documents."""
    soup = BeautifulSoup(html, "lxml")

    # Remove non-content elements
    for tag in soup.select("script, style, .mw-editsection, .navbox, .toc, table.infobox"):
        tag.decompose()

    content_root = soup.select_one(".mw-parser-output") or soup.body or soup
    chunks: list[dict] = []
    current_heading = topic.replace("_", " ")
    buffer: list[str] = []

    def _flush():
        nonlocal buffer
        if not buffer:
            return
        text = " ".join(buffer).strip()
        text = _WS_RE.sub(" ", text)
        if len(text) >= 40:
            chunks.append(
                {
                    "title": f"{topic.replace('_', ' ')} — {current_heading}",
                    "content": f"{topic.replace('_', ' ')} ({current_heading}): {text[:1400]}",
                    "category": "mechanics",
                    "metadata": {
                        "source": "liquipedia",
                        "topic": topic,
                        "section": current_heading,
                    },
                }
            )
        buffer = []

    for elem in content_root.find_all(["h2", "h3", "p", "ul"], recursive=True):
        if len(chunks) >= max_chunks:
            break
        if elem.name in ("h2", "h3"):
            _flush()
            heading_text = _WS_RE.sub(" ", elem.get_text(" ", strip=True)).strip()
            if heading_text and heading_text.lower() not in ("contents", "navigation menu", "references"):
                current_heading = heading_text
        elif elem.name == "p":
            txt = _WS_RE.sub(" ", elem.get_text(" ", strip=True)).strip()
            if txt:
                buffer.append(txt)
        elif elem.name == "ul" and not elem.find_parent("ul"):
            items = [_WS_RE.sub(" ", li.get_text(" ", strip=True)).strip() for li in elem.find_all("li", recursive=False)]
            items = [i for i in items if i]
            if items:
                buffer.append(" | ".join(items[:10]))

    _flush()
    return chunks[:max_chunks]


def fetch_liquipedia_mechanics(
    topics: Optional[list[tuple[str, str]]] = None,
    cache_path: Optional[Path] = None,
    timeout: float = 15.0,
) -> list[dict]:
    """Fetch and parse Liquipedia mechanics pages, falling back to cache on error."""
    target_topics = topics or DEFAULT_MECHANIC_TOPICS
    cache = cache_path or (settings.raw_data_dir / "liquipedia_mechanics.json")
    headers = {"User-Agent": "Dota2AIAssistant/2.0 (Educational Dota 2 Mechanics RAG)"}

    all_docs: list[dict] = []
    try:
        with httpx.Client(timeout=timeout, headers=headers, follow_redirects=True) as client:
            for topic, url in target_topics:
                try:
                    resp = client.get(url)
                    resp.raise_for_status()
                    docs = parse_liquipedia_html(resp.text, topic)
                    all_docs.extend(docs)
                    logger.info(f"Fetched {len(docs)} mechanics chunks from Liquipedia: {topic}")
                except Exception as e:
                    logger.warning(f"Liquipedia fetch skipped for {topic}: {e}")
    except Exception as e:
        logger.warning(f"Liquipedia client failed: {e}")

    if all_docs:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(all_docs, indent=2), encoding="utf-8")
        return all_docs

    if cache.exists():
        logger.info(f"Loaded cached Liquipedia mechanics from {cache}")
        return json.loads(cache.read_text(encoding="utf-8"))

    return []
