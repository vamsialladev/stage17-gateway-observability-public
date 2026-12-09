"""OpenTelemetry GenAI traces (ADR 0007).

All attribute names live here, because the GenAI semantic conventions are still marked as in development.
Spans never carry message content, API keys or key hashes.
"""

from __future__ import annotations

from opentelemetry import trace
from opentelemetry.trace import Tracer, TracerProvider

# OpenTelemetry GenAI semantic conventions (development status when written, 2026-11).
GEN_AI_OPERATION_NAME = "gen_ai.operation.name"
GEN_AI_PROVIDER_NAME = "gen_ai.provider.name"
GEN_AI_REQUEST_MODEL = "gen_ai.request.model"
GEN_AI_REQUEST_MAX_TOKENS = "gen_ai.request.max_tokens"
GEN_AI_RESPONSE_MODEL = "gen_ai.response.model"
GEN_AI_RESPONSE_FINISH_REASONS = "gen_ai.response.finish_reasons"
GEN_AI_USAGE_INPUT_TOKENS = "gen_ai.usage.input_tokens"
GEN_AI_USAGE_OUTPUT_TOKENS = "gen_ai.usage.output_tokens"
ERROR_TYPE = "error.type"

# Added in Stage 17. Names from open-telemetry/semantic-conventions-genai, model/gen-ai/registry.yaml, read
# 2026-12-07 (still Development status). Cache counts are also included in GEN_AI_USAGE_INPUT_TOKENS.
GEN_AI_USAGE_CACHE_READ_INPUT_TOKENS = "gen_ai.usage.cache_read.input_tokens"
GEN_AI_USAGE_CACHE_WRITE_INPUT_TOKENS = "gen_ai.usage.cache_write.input_tokens"
GEN_AI_TOOL_NAME = "gen_ai.tool.name"
GEN_AI_TOOL_CALL_ID = "gen_ai.tool.call.id"
GEN_AI_TOOL_TYPE = "gen_ai.tool.type"
GEN_AI_DATA_SOURCE_ID = "gen_ai.data_source.id"
GEN_AI_RETRIEVAL_TOP_K = "gen_ai.retrieval.top_k"
# Never recorded by default (Opt-In in the conventions): gen_ai.input.messages, gen_ai.output.messages,
# gen_ai.system_instructions, gen_ai.retrieval.query.text, gen_ai.retrieval.documents.
OPERATION_RETRIEVAL = "retrieval"
OPERATION_EXECUTE_TOOL = "execute_tool"
OPERATION_INVOKE_WORKFLOW = "invoke_workflow"

# The gateway's own attributes.
AIP_REQUEST_ID = "aip.request.id"
AIP_TENANT_ID = "aip.tenant.id"
AIP_TEAM = "aip.team"
AIP_REQUESTED_MODEL = "aip.requested_model"
AIP_PROMPT_VERSION = "aip.prompt.version"
AIP_CACHE_STATUS = "aip.cache.status"
AIP_ROUTE_ATTEMPTS = "aip.route.attempts"
AIP_ROUTE_FAILOVER = "aip.route.failover"
AIP_COST_MICRO_USD = "aip.cost.micro_usd"
AIP_CACHED_INPUT_TOKENS = "aip.usage.cached_input_tokens"
AIP_PROVIDER_LATENCY_MS = "aip.provider.latency_ms"
AIP_CANARY = "aip.rollout.canary"
AIP_HTTP_STATUS = "aip.http.status"
# Guardrail outcome names only (ADR 0013). Never the answer, the message or the text for the guest.
AIP_GUARDRAIL_OUTCOME = "aip.guardrail.outcome"
AIP_GUARDRAIL_REASON = "aip.guardrail.reason"
AIP_GUARDRAIL_HANDOFF = "aip.guardrail.human_handoff"
# Stage 17: every span says how it ended and how long it took, and carries its cost where it has one.
AIP_OUTCOME = "aip.outcome"
AIP_LATENCY_MS = "aip.latency_ms"
AIP_WORKFLOW = "aip.workflow"
AIP_PROPERTY = "aip.property"
AIP_RETRIEVAL_RESULTS = "aip.retrieval.results"
AIP_DOCS_FINGERPRINT = "aip.docs.fingerprint"
# Stage 17, Part B: traffic control.
AIP_QUEUE_WAIT_MS = "aip.queue.wait_ms"
AIP_END_USER_HASH = "aip.end_user.hash"
AIP_BUDGET_STATE = "aip.budget.state"
# Stage 17, Part D: golden-path use cases. Check names and counts only, never the text that was checked.
AIP_USECASE = "aip.usecase"
AIP_CHECKS_FAILED = "aip.checks.failed"
AIP_INPUT_REDACTIONS = "aip.input.redactions"
AIP_REVIEW = "aip.review"
# A short, redacted preview of the user text. Off by default; only when a trace store is built with
# record_content="redacted" for debugging. Full prompts and answers are never recorded.
AIP_CONTENT_PREVIEW = "aip.content.preview_redacted"

# Outcomes (aip.outcome).
OUTCOME_OK = "ok"
OUTCOME_ERROR = "error"
OUTCOME_REFUSED = "refused"
OUTCOME_CACHE_HIT = "cache_hit"

OPERATION_CHAT = "chat"
GATEWAY_SPAN = "gateway.request"
TRACER_NAME = "aiplatform.gateway"


def get_tracer(provider: TracerProvider | None = None) -> Tracer:
    """A tracer from the given provider, or from the global one (a no-op unless the host configures it)."""
    if provider is not None:
        return provider.get_tracer(TRACER_NAME)
    return trace.get_tracer(TRACER_NAME)


def attempt_span_name(model: str) -> str:
    return f"{OPERATION_CHAT} {model}"
