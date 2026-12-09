"""Project 1's keyword search over the hotel documents in ``corpus/raw`` (vendored, keyword-only mode).

The index is built on first use and rebuilt when a document changes (the fingerprint covers every file's bytes).
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from aiplatform.vendor.policy import ingest, retrieve


@lru_cache(maxsize=1)
def _retriever(fingerprint: str) -> retrieve.Retriever:
    if not ingest.index_is_current(False):
        ingest.build_index(use_embeddings=False)
    return retrieve.Retriever(use_embeddings=False)


def fingerprint() -> str:
    """Changes whenever a document is added, removed or edited."""
    return ingest.docs_fingerprint(False)


def search(question: str, prop: str, k: int) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = _retriever(fingerprint()).search(question, prop, k)
    return found
