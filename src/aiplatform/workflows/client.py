"""The app's side of the gateway: one HTTP call, with the current trace context attached.

Apps never hold a provider key: they send their own gateway key. ``traceparent`` (W3C) is injected from the active
span, so the gateway's spans join the app's trace. The end user is sent as an opaque ID for per-user limits
(Part B); it is never a name or an email.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from opentelemetry import propagate

CHAT_PATH = "/v1/chat/completions"
END_USER_HEADER = "X-End-User"


class HttpClient(Protocol):
    """``httpx.Client`` (a real gateway over the network) or FastAPI's ``TestClient`` (in process)."""

    def post(self, url: str, *, json: Any, headers: dict[str, str]) -> Any: ...


@dataclass(frozen=True)
class GatewayReply:
    status: int
    body: dict[str, Any]
    trace_id: str | None
    request_id: str | None
    retry_after: int | None
    headers: dict[str, str] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.status == 200

    @property
    def content(self) -> str:
        return str(self.body.get("content", "")) if self.ok else ""

    @property
    def usage(self) -> dict[str, int]:
        usage = self.body.get("usage") or {}
        return {key: int(value) for key, value in usage.items()} if self.ok else {}

    @property
    def error_code(self) -> str | None:
        if self.ok:
            return None
        error = self.body.get("error") or {}
        return str(error.get("code")) if error.get("code") else "unknown_error"

    @property
    def error_message(self) -> str | None:
        if self.ok:
            return None
        error = self.body.get("error") or {}
        return str(error.get("message", ""))


class GatewayClient:
    def __init__(self, http: HttpClient, api_key: str) -> None:
        self._http = http
        self._api_key = api_key

    def chat(
        self,
        model: str,
        messages: Sequence[tuple[str, str]],
        max_tokens: int,
        prompt_version: str,
        cache_mode: str = "off",
        user: str | None = None,
        request_id: str | None = None,
        extra: dict[str, Any] | None = None,
        cache: dict[str, Any] | None = None,
    ) -> GatewayReply:
        """``cache`` adds Part C cache fields (``prompt``, ``property``, ``documents``) to ``{"mode": cache_mode}``."""
        headers: dict[str, str] = {"Authorization": f"Bearer {self._api_key}"}
        propagate.inject(headers)
        if user:
            headers[END_USER_HEADER] = user
        body: dict[str, Any] = {
            "model": model,
            "messages": [{"role": role, "content": content} for role, content in messages],
            "max_tokens": max_tokens,
            "prompt_version": prompt_version,
            "cache": {"mode": cache_mode, **(cache or {})},
            **(extra or {}),
        }
        if request_id:
            body["request_id"] = request_id
        response = self._http.post(CHAT_PATH, json=body, headers=headers)
        try:
            parsed = response.json()
        except ValueError:
            parsed = {"error": {"code": "bad_response", "message": "The gateway did not return JSON."}}
        retry = response.headers.get("Retry-After")
        return GatewayReply(
            status=response.status_code,
            body=parsed if isinstance(parsed, dict) else {},
            trace_id=response.headers.get("X-Trace-Id"),
            request_id=response.headers.get("X-Request-Id"),
            retry_after=int(retry) if retry and retry.isdigit() else None,
            headers=dict(response.headers),
        )
