"""Settings for the copied Project 1 retrieval modules (retrieve.py, ingest.py import these names).

Copied in Stage 17 from guest-request-agent commit 9d64447 (src/policy/), which copied them from
hotel-ops-assistant v1.5.0 (commit 7b711aa; hashes in SOURCE.json). Only the import lines of retrieve.py and
ingest.py are rewritten (src.policy -> aiplatform.vendor.policy); this file points at this repository's corpus.

Keyword-only (BM25), like the live Project 1 demo. The documents are Project 1's synthetic hotel documents in
corpus/raw; the index is built on first use into corpus/index (git-ignored) and rebuilt when a document changes.
"""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
RAW_DIR = Path(os.getenv("AIP_CORPUS_DIR", ROOT / "corpus" / "raw"))
INDEX_DIR = Path(os.getenv("AIP_INDEX_DIR", ROOT / "corpus" / "index"))
EMBED_MODEL = "sentence-transformers/all-MiniLM-L6-v2"  # unused: embeddings are off
USE_EMBEDDINGS = False
TOP_K = int(os.getenv("AIP_TOP_K", "5"))
SHARED = "shared"
