"""App factory for running the gateway locally against the mock providers.

    uvicorn aiplatform.app:create --factory --app-dir src

Tenant keys come from the environment (``AIP_KEY_<TENANT_ID>``). The HTTP app serves mock providers only: live
mode fails at start-up, with or without a spend cap. The live provider is reached from ``aiplatform.live``.

Stage 17: every request is traced into an in-memory trace store (allowlisted attributes, personal data scrubbed, no
prompt text). ``AIP_TRACE_FILE`` also appends finished spans to a JSONL file; ``AIP_TRACE_CONTENT=redacted`` keeps a
short redacted preview of the reply on the model span (off by default).

Stage 17, Part B (traffic control), all on in the HTTP app:

| Variable | Default | Meaning |
|---|---|---|
| ``AIP_MAX_IN_FLIGHT`` | 16 | provider calls at once |
| ``AIP_MAX_QUEUE`` | 20 | requests waiting; one more gets 503 ``queue_full`` (registration 002) |
| ``AIP_MAX_QUEUE_WAIT_S`` | 2.0 | longest wait; then 503 ``queue_timeout`` |
| ``AIP_USER_PER_MINUTE`` / ``AIP_USER_BURST`` | 30 / 10 | per end user (``X-End-User``) token bucket |
| ``AIP_BUDGET_DOWNGRADE_AT`` | 0.8 | share of the daily token quota where replies are capped |
| ``AIP_DOWNGRADE_MAX_TOKENS`` | 300 | the cap |
| ``AIP_MOCK_SLEEP`` | off | ``1`` makes the mock providers sleep their simulated latency (load test) |
| ``AIP_TENANTS_FILE`` | config/tenants.toml | another tenants file (the load test's) |

Stage 17, Part D: every golden-path use case under ``usecases/`` (or ``AIP_USECASES_DIR``) is also a tenant; its
key is ``AIP_KEY_<NAME>``.
"""

from __future__ import annotations

import os
import time
from collections.abc import Mapping
from pathlib import Path

from fastapi import FastAPI
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor

from aiplatform.clock import SystemClock
from aiplatform.demo import GUARDRAILS_TOML, TENANTS_TOML, build_platform, load_text_aliases
from aiplatform.gateway import create_app
from aiplatform.golden import mocks as golden_mocks
from aiplatform.golden.spec import USECASES
from aiplatform.golden.spec import load_all as load_usecases
from aiplatform.golden.spec import tenant as golden_tenant
from aiplatform.guardrails import load_policies
from aiplatform.quota import require_cap_for_live
from aiplatform.tenants import TenantDirectory, load_tenants
from aiplatform.tracestore import TraceStore
from aiplatform.traffic import AdmissionQueue, AdmissionSettings, UserLimit, UserRateLimiter


def tracing(env: Mapping[str, str]) -> tuple[TracerProvider, TraceStore]:
    trace_file = env.get("AIP_TRACE_FILE")
    store = TraceStore(
        path=Path(trace_file) if trace_file else None,
        record_content=env.get("AIP_TRACE_CONTENT", "off"),
    )
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(store))
    return provider, store


def admission_settings(env: Mapping[str, str]) -> AdmissionSettings:
    """Defaults: 16 in flight, 2.0 s maximum wait (registration 001) and a queue of 20 (chosen by registration 002's
    rule: R2, queue 20, beat R1, queue 32, on the strict error rate at 3x peak at the same throughput)."""
    return AdmissionSettings(
        max_in_flight=int(env.get("AIP_MAX_IN_FLIGHT", "16")),
        max_queue=int(env.get("AIP_MAX_QUEUE", "20")),
        max_wait_s=float(env.get("AIP_MAX_QUEUE_WAIT_S", "2.0")),
    )


def create(env: Mapping[str, str] | None = None) -> FastAPI:
    env = os.environ if env is None else env
    mode = env.get("AIP_PROVIDER_MODE", "mock")
    cap = require_cap_for_live(mode, env.get("AIP_SPEND_CAP_USD"))
    if mode == "live":
        raise RuntimeError(
            "The HTTP app in live mode is not built yet (M7c). Live calls run only from scripts/live_smoke.py."
        )
    provider, store = tracing(env)
    tenants_file = Path(env["AIP_TENANTS_FILE"]) if env.get("AIP_TENANTS_FILE") else TENANTS_TOML
    text_aliases = load_text_aliases()
    # Part D: every golden-path use case (usecases/<name>/usecase.toml) is a tenant with its own quota, daily token
    # budget and spend cap, without an edit to config/tenants.toml. A duplicate id stops start-up.
    usecases_dir = Path(env["AIP_USECASES_DIR"]) if env.get("AIP_USECASES_DIR") else USECASES
    golden_mocks.add_root(usecases_dir)
    usecase_tenants = [golden_tenant(spec, env) for spec in load_usecases(text_aliases, usecases_dir)]
    platform, providers = build_platform(
        SystemClock(),
        tenants=TenantDirectory([*load_tenants(tenants_file, env).all(), *usecase_tenants]),
        tracer_provider=provider,
        platform_cap_micro_usd=cap,
        # Mock latency is simulated (recorded, not waited) unless AIP_MOCK_SLEEP=1: the load test sleeps.
        sleep=time.sleep if env.get("AIP_MOCK_SLEEP") == "1" else None,
        # A missing or broken policy file stops the app at start-up: a triage alias is not served unguarded.
        guardrails=load_policies(GUARDRAILS_TOML),
        text_aliases=text_aliases,
        admission=AdmissionQueue(admission_settings(env)),
        user_limiter=UserRateLimiter(
            UserLimit(int(env.get("AIP_USER_PER_MINUTE", "30")), int(env.get("AIP_USER_BURST", "10")))
        ),
        budget_downgrade_at=float(env.get("AIP_BUDGET_DOWNGRADE_AT", "0.8")),
        downgrade_max_tokens=int(env.get("AIP_DOWNGRADE_MAX_TOKENS", "300")),
    )
    app = create_app(platform, traces=store)
    # For in-process callers (tests, the example-trace script, the load test): the apps' spans go to the same
    # store, and a script can take a mock provider down to show a failed request.
    app.state.traces = store
    app.state.tracer_provider = provider
    app.state.providers = providers
    app.state.platform = platform
    return app
