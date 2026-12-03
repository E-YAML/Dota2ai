"""API-based embedding provider for cloud-friendly, zero-RAM vector indexing.

Uses Google Gemini Embedding API (`gemini-embedding-001` / `text-embedding-004`)
with Matryoshka dimensionality reduction (default 768) so free-tier cloud hosts
(Vercel, Streamlit Cloud, GCP e2-micro) don't load local ONNX models into RAM.
"""

from __future__ import annotations

import os
from typing import Iterable

from src.config import settings
from src.utils.logging import get_logger

logger = get_logger(__name__)


def _is_valid_key(key: str | None) -> bool:
    if not key:
        return False
    k = key.strip()
    return bool(k and not k.startswith("your_") and not k.startswith("optional_"))


class EmbeddingProvider:
    """Generates vector embeddings via Google Gemini API."""

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        dimensions: int | None = None,
        client=None,
    ):
        raw_key = api_key if api_key is not None else (
            getattr(settings, "gemini_api_key", None) or os.getenv("GEMINI_API_KEY")
        )
        self.api_key = raw_key.strip() if _is_valid_key(raw_key) else None
        self.model = model or getattr(settings, "embedding_model", "gemini-embedding-001")
        self.dimensions = dimensions or int(getattr(settings, "embedding_dim", 768))
        self.client = client

        if self.client is None and self.api_key:
            try:
                from google import genai
                self.client = genai.Client(api_key=self.api_key)
            except Exception as e:
                logger.warning(f"Failed to initialize Gemini embedding client: {e}")
                self.client = None

    @property
    def is_available(self) -> bool:
        return self.client is not None

    def embed_texts(
        self,
        texts: list[str],
        task_type: str = "RETRIEVAL_DOCUMENT",
        batch_size: int = 100,
    ) -> list[list[float]]:
        """Embed a batch of texts, returning one vector per input text."""
        if not texts:
            return []
        if not self.client:
            raise RuntimeError(
                "Embedding client is not configured. Set GEMINI_API_KEY to generate embeddings."
            )

        from google.genai import types

        vectors: list[list[float]] = []
        config = types.EmbedContentConfig(
            task_type=task_type,
            output_dimensionality=self.dimensions,
        )

        for i in range(0, len(texts), batch_size):
            batch = [t if t.strip() else " " for t in texts[i : i + batch_size]]
            for attempt in range(4):
                try:
                    response = self.client.models.embed_content(
                        model=self.model,
                        contents=batch,
                        config=config,
                    )
                    for emb in response.embeddings:
                        vectors.append(list(emb.values))
                    break
                except Exception as e:
                    err_str = str(e)
                    if attempt < 3 and ("429" in err_str or "RESOURCE_EXHAUSTED" in err_str):
                        import re
                        import time
                        m = re.search(r"retry in (\d+(?:\.\d+)?)s", err_str, re.IGNORECASE)
                        wait_s = float(m.group(1)) + 2.0 if m else 20.0 * (attempt + 1)
                        logger.warning(f"Embedding rate limit hit; sleeping {wait_s:.1f}s before retry...")
                        time.sleep(min(wait_s, 70.0))
                    else:
                        raise

        return vectors

    def embed_query(self, query: str) -> list[float]:
        """Embed a single user query optimized for retrieval."""
        vectors = self.embed_texts([query], task_type="RETRIEVAL_QUERY", batch_size=1)
        return vectors[0]

    def embed_iter(
        self,
        texts: Iterable[str],
        task_type: str = "RETRIEVAL_DOCUMENT",
        batch_size: int = 100,
    ) -> list[list[float]]:
        return self.embed_texts(list(texts), task_type=task_type, batch_size=batch_size)
