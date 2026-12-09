"""Answer caches and their keys (ADR 0005).

Every key and every semantic namespace includes the tenant, the resolved model id, the model version, the
prompt version and ``max_tokens``. A change in any of them is a miss, so a tenant can never receive another
tenant's answer, and a model or prompt change can never serve an old answer.

The semantic cache here uses a bag-of-words vector. It stands in for a real embedding model, which is a paid
dependency and waits for the owner's approval.

Stage 17, Part C (lever 2): a key can also carry a partition, the hotel property and the document-set fingerprint.
Entries stored under a (tenant, property) remember their fingerprint; when a request arrives with a new fingerprint
for that tenant and property, the older entries are dropped (they were already unreachable: their keys hold the
old fingerprint). Hits, misses, stores and invalidations are counted per tenant (``GET /v1/admin/cache``).
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import threading
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from aiplatform.clock import Clock
from aiplatform.providers.base import Message

DEFAULT_TTL_S = 900.0
WORD = re.compile(r"[a-z0-9]+")


@dataclass(frozen=True)
class CachedAnswer:
    content: str
    finish_reason: str
    model: str
    model_version: str
    provider: str


def _digest(parts: Sequence[object]) -> str:
    payload = json.dumps(list(parts), ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def cache_scope(
    tenant_id: str, model_id: str, model_version: str, prompt_version: str, max_tokens: int
) -> list[object]:
    """The fields every cache key and namespace starts with. Dropping any one of them is a leak or a stale answer."""
    return [tenant_id, model_id, model_version, prompt_version, max_tokens]


def exact_key(
    tenant_id: str,
    model_id: str,
    model_version: str,
    prompt_version: str,
    max_tokens: int,
    messages: Sequence[Message],
    partition: Sequence[str] = (),
) -> str:
    """The exact-cache key: scope fields, the partition (property, document fingerprint) and the full messages."""
    scope = cache_scope(tenant_id, model_id, model_version, prompt_version, max_tokens)
    if partition:
        scope = [*scope, list(partition)]
    return _digest(["exact", scope, [[message.role, message.content] for message in messages]])


def semantic_namespace(
    tenant_id: str,
    model_id: str,
    model_version: str,
    prompt_version: str,
    max_tokens: int,
    messages: Sequence[Message],
    partition: Sequence[str] = (),
) -> str:
    """The semantic-cache namespace: scope fields, the partition, and every non-user message."""
    scope = cache_scope(tenant_id, model_id, model_version, prompt_version, max_tokens)
    if partition:
        scope = [*scope, list(partition)]
    others = [[message.role, message.content] for message in messages if message.role != "user"]
    return _digest(["semantic", scope, others])


@dataclass
class CacheStats:
    hits: int = 0
    misses: int = 0
    stored: int = 0
    invalidated: int = 0

    @property
    def hit_rate(self) -> float | None:
        looked = self.hits + self.misses
        return self.hits / looked if looked else None

    def as_dict(self) -> dict[str, float | int | None]:
        return {
            "hits": self.hits,
            "misses": self.misses,
            "hit_rate": self.hit_rate,
            "stored": self.stored,
            "invalidated": self.invalidated,
        }


def user_text(messages: Sequence[Message]) -> str:
    return "\n".join(message.content for message in messages if message.role == "user")


def embed(text: str) -> dict[str, float]:
    counts = Counter(WORD.findall(text.lower()))
    norm = math.sqrt(sum(value * value for value in counts.values()))
    if norm == 0:
        return {}
    return {word: value / norm for word, value in counts.items()}


def cosine(left: dict[str, float], right: dict[str, float]) -> float:
    if len(left) > len(right):
        left, right = right, left
    return sum(value * right.get(word, 0.0) for word, value in left.items())


class AnswerCache:
    def __init__(self, clock: Clock, ttl_s: float = DEFAULT_TTL_S, max_entries: int = 10_000) -> None:
        self._clock = clock
        self._ttl_s = ttl_s
        self._max_entries = max_entries
        self._lock = threading.Lock()
        self._exact: dict[str, tuple[float, CachedAnswer]] = {}
        self._semantic: dict[str, list[tuple[float, dict[str, float], CachedAnswer]]] = {}
        # (tenant, property) -> (document fingerprint, keys stored under it)
        self._groups: dict[tuple[str, str], tuple[str, set[str]]] = {}
        self._stats: dict[str, CacheStats] = {}

    def _stat(self, tenant: str) -> CacheStats:
        return self._stats.setdefault(tenant, CacheStats())

    def get_exact(self, key: str, tenant: str | None = None) -> CachedAnswer | None:
        with self._lock:
            entry = self._exact.get(key)
            if entry is not None and self._clock.now() >= entry[0]:
                del self._exact[key]
                entry = None
            if tenant is not None:
                stat = self._stat(tenant)
                if entry is None:
                    stat.misses += 1
                else:
                    stat.hits += 1
            return None if entry is None else entry[1]

    def put_exact(self, key: str, answer: CachedAnswer, group: tuple[str, str, str] | None = None) -> None:
        with self._lock:
            if len(self._exact) >= self._max_entries:
                self._exact.pop(next(iter(self._exact)))
            self._exact[key] = (self._clock.now() + self._ttl_s, answer)
            if group is not None:
                tenant, prop, documents = group
                current = self._groups.get((tenant, prop))
                if current is None or current[0] != documents:
                    current = (documents, set())
                    self._groups[(tenant, prop)] = current
                current[1].add(key)
                self._stat(tenant).stored += 1

    def use_documents(self, tenant: str, prop: str, documents: str) -> int:
        """Called before every partitioned lookup. A new fingerprint for this tenant and property drops every entry
        stored under the old one; returns how many were dropped."""
        with self._lock:
            current = self._groups.get((tenant, prop))
            if current is None or current[0] == documents:
                return 0
            dropped = 0
            for key in current[1]:
                if self._exact.pop(key, None) is not None:
                    dropped += 1
            self._groups[(tenant, prop)] = (documents, set())
            self._stat(tenant).invalidated += dropped
            return dropped

    def stats(self) -> dict[str, dict[str, float | int | None]]:
        with self._lock:
            return {tenant: stat.as_dict() for tenant, stat in sorted(self._stats.items())}

    def get_semantic(self, namespace: str, text: str, threshold: float) -> CachedAnswer | None:
        vector = embed(text)
        if not vector:
            return None
        now = self._clock.now()
        with self._lock:
            entries = [entry for entry in self._semantic.get(namespace, []) if now < entry[0]]
            if namespace in self._semantic:
                self._semantic[namespace] = entries
            best: CachedAnswer | None = None
            best_score = threshold
            for _, stored, answer in entries:
                score = cosine(vector, stored)
                if score >= best_score:
                    best, best_score = answer, score
            return best

    def put_semantic(self, namespace: str, text: str, answer: CachedAnswer) -> None:
        vector = embed(text)
        if not vector:
            return
        with self._lock:
            entries = self._semantic.setdefault(namespace, [])
            if len(entries) >= self._max_entries:
                entries.pop(0)
            entries.append((self._clock.now() + self._ttl_s, vector, answer))
