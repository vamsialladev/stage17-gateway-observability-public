"""The provider port: what the gateway needs from any model provider."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

RATE_LIMITED = "rate_limited"
TIMEOUT = "timeout"
SERVER_ERROR = "server_error"
UNAVAILABLE = "unavailable"
AUTH = "auth"
BAD_REQUEST = "bad_request"
CONTENT_FILTER = "content_filter"

# Failures where another target may succeed. A bad request or a content refusal would fail everywhere, and
# failing over would only hide it. An auth failure is the gateway's own credential, so failover is right.
RETRYABLE = frozenset({RATE_LIMITED, TIMEOUT, SERVER_ERROR, UNAVAILABLE, AUTH})


@dataclass(frozen=True)
class Message:
    role: str
    content: str


@dataclass(frozen=True)
class ProviderRequest:
    model: str
    messages: tuple[Message, ...]
    max_tokens: int
    # Scope for provider-side prompt caching. The gateway sets it per tenant so cached prefixes are never shared.
    cache_scope: str
    # Stage 17, Part C lever 1: ask the provider to cache the system prompt (a cache_control marker). Off by default.
    prompt_cache: bool = False


@dataclass(frozen=True)
class ProviderResponse:
    content: str
    finish_reason: str
    input_tokens: int
    cached_input_tokens: int
    output_tokens: int
    latency_ms: float
    # Stage 17: input tokens written to the provider's prompt cache on this call (billed at a premium). Included in
    # input_tokens, like cached_input_tokens.
    cache_write_input_tokens: int = 0


class ProviderError(Exception):
    def __init__(self, kind: str, latency_ms: float = 0.0) -> None:
        super().__init__(kind)
        self.kind = kind
        self.latency_ms = latency_ms

    @property
    def retryable(self) -> bool:
        return self.kind in RETRYABLE


class Provider(Protocol):
    name: str

    def complete(self, request: ProviderRequest) -> ProviderResponse: ...
