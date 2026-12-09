"""One helper for every app-side span: operation name, outcome, latency, and no exception text."""

from __future__ import annotations

import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager

from opentelemetry.trace import Span, Status, StatusCode, Tracer
from opentelemetry.util.types import AttributeValue

from aiplatform import telemetry as t


@contextmanager
def step(
    tracer: Tracer, name: str, operation: str, attributes: Mapping[str, AttributeValue] | None = None
) -> Iterator[Span]:
    """A span named ``name`` with ``gen_ai.operation.name`` = ``operation``. The caller may set ``aip.outcome``;
    otherwise it is "ok", or "error" with the exception's type name (never its message) if one escapes."""
    started = time.perf_counter()
    with tracer.start_as_current_span(name, record_exception=False, set_status_on_exception=False) as span:
        span.set_attribute(t.GEN_AI_OPERATION_NAME, operation)
        for key, value in (attributes or {}).items():
            span.set_attribute(key, value)
        try:
            yield span
        except Exception as exc:
            span.set_attribute(t.ERROR_TYPE, type(exc).__name__)
            span.set_attribute(t.AIP_OUTCOME, t.OUTCOME_ERROR)
            span.set_status(Status(StatusCode.ERROR, type(exc).__name__))
            raise
        finally:
            span.set_attribute(t.AIP_LATENCY_MS, (time.perf_counter() - started) * 1000.0)
        current = getattr(span, "attributes", None) or {}
        if t.AIP_OUTCOME not in current:
            span.set_attribute(t.AIP_OUTCOME, t.OUTCOME_OK)
