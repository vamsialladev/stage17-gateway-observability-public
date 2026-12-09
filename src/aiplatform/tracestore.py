"""A trace store the operations team can query: every finished span, kept by trace ID (Stage 17, Part A).

It is an OpenTelemetry span exporter. Spans are reduced to an allowlist of attributes before they are kept, so a
span that carries message text by mistake still does not store it: anything not named in ``aiplatform.telemetry``
is dropped and counted, and every string value goes through personal-data redaction (``aiplatform.pii``).

In memory (bounded) and, optionally, appended to a JSONL file. A production deployment would export the same spans
over OTLP to a tracing backend instead (docs/tracing.md); the lookups below are what that backend's search does.
"""

from __future__ import annotations

import json
import threading
from collections import OrderedDict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult
from opentelemetry.trace import StatusCode

from aiplatform import telemetry as t
from aiplatform.pii import scrub_text

PREVIEW_MAX_CHARS = 120

# Opt-In content attributes in the GenAI conventions. Never stored, whatever the settings.
NEVER_STORED = frozenset(
    {
        "gen_ai.input.messages",
        "gen_ai.output.messages",
        "gen_ai.system_instructions",
        "gen_ai.tool.definitions",
        "gen_ai.tool.call.arguments",
        "gen_ai.tool.call.result",
        "gen_ai.retrieval.query.text",
        "gen_ai.retrieval.documents",
    }
)


def _allowed_names() -> frozenset[str]:
    names = {
        value
        for name, value in vars(t).items()
        if name.isupper() and isinstance(value, str) and value.startswith(("gen_ai.", "aip.", "error."))
    }
    return frozenset(names - NEVER_STORED - {t.AIP_CONTENT_PREVIEW})


ALLOWED = _allowed_names()


@dataclass(frozen=True)
class StoredSpan:
    trace_id: str
    span_id: str
    parent_span_id: str | None
    name: str
    start: str
    duration_ms: float
    status: str
    attributes: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "trace_id": self.trace_id,
            "span_id": self.span_id,
            "parent_span_id": self.parent_span_id,
            "name": self.name,
            "start": self.start,
            "duration_ms": round(self.duration_ms, 3),
            "status": self.status,
            "attributes": self.attributes,
        }


@dataclass(frozen=True)
class TraceSummary:
    trace_id: str
    request_ids: tuple[str, ...]
    root: str
    start: str
    spans: int
    outcome: str
    error_types: tuple[str, ...]


def _hex(value: int, width: int) -> str:
    return format(value, f"0{width}x")


def _clean(value: Any) -> Any:
    if isinstance(value, str):
        return scrub_text(value)
    if isinstance(value, list | tuple):
        return [_clean(item) for item in value]
    return value


class TraceStore(SpanExporter):
    """Keeps the last ``max_traces`` traces. ``record_content`` is "off" (default) or "redacted"."""

    def __init__(self, max_traces: int = 5000, path: Path | None = None, record_content: str = "off") -> None:
        if record_content not in ("off", "redacted"):
            raise ValueError("record_content must be 'off' or 'redacted'")
        self._max = max_traces
        self._path = path
        self._record_content = record_content
        self._lock = threading.Lock()
        self._traces: OrderedDict[str, list[StoredSpan]] = OrderedDict()
        self._by_request: dict[str, str] = {}
        self.dropped_attributes = 0

    # --- the exporter port -------------------------------------------------------------------------------

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        kept = [span for span in spans if span.context is not None]
        stored = [self._reduce(span) for span in kept]
        with self._lock:
            for raw, item in zip(kept, stored, strict=True):
                bucket = self._traces.setdefault(item.trace_id, [])
                bucket.append(item)
                self._traces.move_to_end(item.trace_id)
                # Indexed by the ID as the caller sent it (memory only), so a lookup works even when redaction
                # changed the stored copy (a request ID that looks like a phone number is stored as "[phone]").
                request_id = (raw.attributes or {}).get(t.AIP_REQUEST_ID)
                if isinstance(request_id, str):
                    self._by_request[request_id] = item.trace_id
            while len(self._traces) > self._max:
                old_id, _ = self._traces.popitem(last=False)
                for rid in [rid for rid, trace_id in self._by_request.items() if trace_id == old_id]:
                    del self._by_request[rid]
            if self._path is not None and stored:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                with self._path.open("a", encoding="utf-8") as handle:
                    for item in stored:
                        handle.write(json.dumps(item.as_dict(), ensure_ascii=False, sort_keys=True) + "\n")
        return SpanExportResult.SUCCESS

    def shutdown(self) -> None:
        return None

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return True

    def _reduce(self, span: ReadableSpan) -> StoredSpan:
        context = span.context
        if context is None:  # filtered by the caller; kept for the type checker
            raise ValueError("a span without a context cannot be stored")
        kept: dict[str, Any] = {}
        for key, value in (span.attributes or {}).items():
            if key == t.AIP_CONTENT_PREVIEW and self._record_content == "redacted" and isinstance(value, str):
                kept[key] = scrub_text(value)[:PREVIEW_MAX_CHARS]
            elif key in ALLOWED:
                kept[key] = _clean(value)
            else:
                self.dropped_attributes += 1
        start_ns = span.start_time or 0
        end_ns = span.end_time or start_ns
        status = span.status.status_code
        return StoredSpan(
            trace_id=_hex(context.trace_id, 32),
            span_id=_hex(context.span_id, 16),
            parent_span_id=_hex(span.parent.span_id, 16) if span.parent is not None else None,
            name=span.name,
            start=datetime.fromtimestamp(start_ns / 1e9, tz=UTC).isoformat(timespec="milliseconds"),
            duration_ms=(end_ns - start_ns) / 1e6,
            status="error" if status == StatusCode.ERROR else ("ok" if status == StatusCode.OK else "unset"),
            attributes=kept,
        )

    # --- lookups -----------------------------------------------------------------------------------------

    def trace(self, trace_id: str) -> list[StoredSpan]:
        """Every span of one trace, oldest first. Empty if unknown or expired."""
        with self._lock:
            return sorted(self._traces.get(trace_id.lower(), []), key=lambda span: span.start)

    def trace_for_request(self, request_id: str) -> str | None:
        with self._lock:
            return self._by_request.get(request_id)

    def summaries(self, failed_only: bool = False, limit: int = 50) -> list[TraceSummary]:
        """Newest first. A trace failed if any span has error status or a refused/error outcome."""
        with self._lock:
            items = list(self._traces.items())
        out: list[TraceSummary] = []
        for trace_id, spans in reversed(items):
            summary = summarize(trace_id, spans)
            if failed_only and summary.outcome == t.OUTCOME_OK:
                continue
            out.append(summary)
            if len(out) >= limit:
                break
        return out

    def all_spans(self) -> list[StoredSpan]:
        with self._lock:
            return [span for spans in self._traces.values() for span in spans]


def summarize(trace_id: str, spans: Iterable[StoredSpan]) -> TraceSummary:
    ordered = sorted(spans, key=lambda span: span.start)
    roots = [span for span in ordered if span.parent_span_id is None] or ordered[:1]
    errors = tuple(sorted({str(span.attributes[t.ERROR_TYPE]) for span in ordered if t.ERROR_TYPE in span.attributes}))
    outcomes = {span.attributes.get(t.AIP_OUTCOME) for span in ordered}
    if any(span.status == "error" for span in ordered) or t.OUTCOME_ERROR in outcomes:
        outcome = t.OUTCOME_ERROR
    elif t.OUTCOME_REFUSED in outcomes:
        outcome = t.OUTCOME_REFUSED
    else:
        outcome = t.OUTCOME_OK
    request_ids = tuple(
        sorted({str(span.attributes[t.AIP_REQUEST_ID]) for span in ordered if t.AIP_REQUEST_ID in span.attributes})
    )
    return TraceSummary(
        trace_id=trace_id,
        request_ids=request_ids,
        root=roots[0].name if roots else "",
        start=ordered[0].start if ordered else "",
        spans=len(ordered),
        outcome=outcome,
        error_types=errors,
    )


def render_markdown(spans: Sequence[StoredSpan]) -> str:
    """One trace as an indented table: span, duration, status and the attributes that matter to operations."""
    children: dict[str | None, list[StoredSpan]] = {}
    ids = {span.span_id for span in spans}
    for span in sorted(spans, key=lambda item: item.start):
        parent = span.parent_span_id if span.parent_span_id in ids else None
        children.setdefault(parent, []).append(span)
    keys = (
        t.GEN_AI_OPERATION_NAME,
        t.GEN_AI_REQUEST_MODEL,
        t.GEN_AI_TOOL_NAME,
        t.GEN_AI_USAGE_INPUT_TOKENS,
        t.GEN_AI_USAGE_CACHE_READ_INPUT_TOKENS,
        t.GEN_AI_USAGE_OUTPUT_TOKENS,
        t.AIP_COST_MICRO_USD,
        t.AIP_RETRIEVAL_RESULTS,
        t.AIP_CACHE_STATUS,
        t.AIP_TENANT_ID,
        t.AIP_USECASE,
        t.AIP_INPUT_REDACTIONS,
        t.AIP_CHECKS_FAILED,
        t.AIP_REVIEW,
        t.AIP_OUTCOME,
        t.ERROR_TYPE,
    )
    # Latency is the span's recorded aip.latency_ms (for a provider attempt: the provider's reported time, which
    # for a mock is simulated), else the span's wall-clock duration.
    lines = ["| Span | Latency ms | Status | Recorded |", "|---|---:|---|---|"]

    def walk(parent: str | None, depth: int) -> None:
        for span in children.get(parent, []):
            shown = ", ".join(f"`{k}`={span.attributes[k]}" for k in keys if k in span.attributes)
            prefix = "&nbsp;&nbsp;&nbsp;&nbsp;" * depth
            latency = span.attributes.get(t.AIP_LATENCY_MS, span.duration_ms)
            lines.append(f"| {prefix}{span.name} | {float(latency):.1f} | {span.status} | {shown} |")
            walk(span.span_id, depth + 1)

    walk(None, 0)
    return "\n".join(lines)
