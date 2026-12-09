"""The HTTP shell: FastAPI routes for contract v1 (contracts/gateway-v1.openapi.json).

All rules live in ``aiplatform.service``. This module only validates input, authenticates the caller, calls the
platform and shapes the response.

This module does not use ``from __future__ import annotations``: FastAPI reads the route annotations at run time,
and some of them (the tenant dependency) are defined inside ``create_app``.
"""

import re
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import UTC, datetime
from email.utils import format_datetime
from typing import Annotated, Any, Literal

import anyio.to_thread
from fastapi import Depends, FastAPI, Header, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from opentelemetry import propagate
from pydantic import BaseModel, ConfigDict, Field

from aiplatform.errors import GatewayError
from aiplatform.providers.base import Message
from aiplatform.service import ChatRequest, Platform
from aiplatform.tenants import Tenant, require_admin
from aiplatform.tracestore import TraceStore, summarize

API_VERSION = "1"
VERSION_HEADER = "X-Gateway-Api-Version"
MAX_CONTENT_CHARS = 20_000
MAX_MESSAGES = 50
MAX_TOKENS_CEILING = 4096
TRACE_ID_HEADER = "X-Trace-Id"
REQUEST_ID_HEADER = "X-Request-Id"
REQUEST_ID_PATTERN = r"^[A-Za-z0-9_.:-]{1,64}$"
END_USER_HEADER = "X-End-User"
QUEUE_WAIT_HEADER = "X-Queue-Wait-Ms"
# Sync handlers run in AnyIO's worker threads (40 by default). The admission queue holds up to in-flight + queued
# requests in threads, so the pool must be larger, or requests would wait for a thread invisibly, outside the
# queue's limits and timings (Stage 17 decision 9).
THREADS_PER_SLOT_MARGIN = 16


class MessageModel(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: str = Field(max_length=MAX_CONTENT_CHARS)


class CacheRequestModel(BaseModel):
    mode: Literal["off", "exact", "semantic"] = "off"
    # Stage 17, Part C. prompt: ask the provider to cache the system prompt (lever 1). property + documents: the
    # answer cache's partition (lever 2); a new documents fingerprint drops the older entries for that property.
    prompt: bool = False
    property: str | None = Field(default=None, pattern=r"^[a-z0-9][a-z0-9-]{0,63}$")
    documents: str | None = Field(default=None, pattern=r"^[0-9a-f]{8,64}$")


class CacheStatsModel(BaseModel):
    tenant_id: str
    hits: int
    misses: int
    hit_rate: float | None
    stored: int
    invalidated: int


class CacheStatsListModel(BaseModel):
    data: list[CacheStatsModel]


class ChatRequestModel(BaseModel):
    model: str = Field(min_length=1, max_length=100)
    messages: list[MessageModel] = Field(min_length=1, max_length=MAX_MESSAGES)
    max_tokens: int = Field(ge=1, le=MAX_TOKENS_CEILING)
    prompt_version: str = Field(min_length=1, max_length=64)
    cache: CacheRequestModel = Field(default_factory=CacheRequestModel)
    request_id: str | None = Field(default=None, min_length=1, max_length=64)


class UsageInfoModel(BaseModel):
    input_tokens: int
    cached_input_tokens: int
    output_tokens: int
    cost_micro_usd: int


class CacheInfoModel(BaseModel):
    status: str


class RouteInfoModel(BaseModel):
    attempts: int
    failover: bool


class GuardrailInfoModel(BaseModel):
    """Present only on an alias with a guardrail policy (ADR 0013)."""

    outcome: str
    reason: str
    human_handoff: bool
    # The crisis-resources text to show the guest, whenever a person has been called for a safety case.
    guest_message: str | None


class ChatResponseModel(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    id: str
    requested_model: str
    model: str
    model_version: str
    provider: str
    content: str
    finish_reason: str
    usage: UsageInfoModel
    cache: CacheInfoModel
    route: RouteInfoModel
    warnings: list[str]
    guardrail: GuardrailInfoModel | None = None


class ErrorBodyModel(BaseModel):
    code: str
    message: str
    request_id: str
    # Stage 17: the trace that recorded the failed request, when it got far enough to be traced (after auth).
    trace_id: str | None = None


class ErrorResponseModel(BaseModel):
    error: ErrorBodyModel


class ModelInfoModel(BaseModel):
    id: str
    provider: str
    version: str
    status: str
    deprecation_date: str | None
    retirement_date: str | None
    aliases: list[str]


class ModelListModel(BaseModel):
    data: list[ModelInfoModel]


class UsageModel(BaseModel):
    tenant: str
    team: str
    requests_this_minute: int
    tokens_today: int
    spend_month_micro_usd: int
    budget_month_micro_usd: int
    remaining_month_micro_usd: int


class ModelCostModel(BaseModel):
    model: str
    requests: int
    cost_micro_usd: int


class TeamCostModel(BaseModel):
    team: str
    requests: int
    input_tokens: int
    cached_input_tokens: int
    output_tokens: int
    cost_micro_usd: int
    by_model: list[ModelCostModel]


class CostReportModel(BaseModel):
    teams: list[TeamCostModel]
    total_micro_usd: int


class HealthModel(BaseModel):
    status: str
    api_version: str


def _error_response(
    status: int,
    code: str,
    message: str,
    retry_after: int | None = None,
    request_id: str | None = None,
    trace_id: str | None = None,
) -> JSONResponse:
    headers = {VERSION_HEADER: API_VERSION}
    if retry_after is not None:
        headers["Retry-After"] = str(retry_after)
    request_id = request_id or uuid.uuid4().hex
    headers[REQUEST_ID_HEADER] = request_id
    error: dict[str, Any] = {"code": code, "message": message, "request_id": request_id}
    if trace_id:
        headers[TRACE_ID_HEADER] = trace_id
        error["trace_id"] = trace_id
    return JSONResponse(status_code=status, content={"error": error}, headers=headers)


def _errors(*statuses: int) -> dict[int | str, dict[str, Any]]:
    return {status: {"model": ErrorResponseModel} for status in statuses}


class SpanModel(BaseModel):
    trace_id: str
    span_id: str
    parent_span_id: str | None
    name: str
    start: str
    duration_ms: float
    status: str
    attributes: dict[str, Any]


class TraceSummaryModel(BaseModel):
    trace_id: str
    request_ids: tuple[str, ...]
    root: str
    start: str
    spans: int
    outcome: str
    error_types: tuple[str, ...]


class TraceModel(BaseModel):
    summary: TraceSummaryModel
    spans: list[SpanModel]


class TraceListModel(BaseModel):
    data: list[TraceSummaryModel]


class AlertModel(BaseModel):
    app: str
    kind: str
    day: str
    at: str
    message: str


class AlertListModel(BaseModel):
    data: list[AlertModel]
    suppressed_repeats: int


class AdmissionModel(BaseModel):
    max_in_flight: int
    max_queue: int
    max_wait_s: float
    admitted: int
    queued: int
    rejected_full: int
    rejected_timeout: int
    max_observed_wait_s: float
    in_flight: int
    waiting: int


def worker_threads_needed(platform: Platform) -> int:
    if platform.admission is None:
        return 40
    settings = platform.admission.settings
    return max(40, settings.max_in_flight + settings.max_queue + THREADS_PER_SLOT_MARGIN)


def create_app(platform: Platform, traces: TraceStore | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        limiter = anyio.to_thread.current_default_thread_limiter()
        limiter.total_tokens = max(limiter.total_tokens, worker_threads_needed(platform))
        yield

    app = FastAPI(title="Hotel Group AI Platform Gateway", version="1.3.0", lifespan=lifespan)

    @app.middleware("http")
    async def _version_header(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        response = await call_next(request)
        response.headers[VERSION_HEADER] = API_VERSION
        return response

    @app.exception_handler(GatewayError)
    async def _gateway_error(request: Request, exc: GatewayError) -> JSONResponse:
        return _error_response(exc.status, exc.code, exc.message, exc.retry_after, exc.request_id, exc.trace_id)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        # Name the fields only. The rejected values are not echoed back: they may hold prompt text.
        fields = sorted({".".join(str(part) for part in error["loc"]) for error in exc.errors()})
        return _error_response(400, "invalid_request", "Invalid or missing field(s): " + ", ".join(fields))

    def current_tenant(authorization: Annotated[str | None, Header()] = None) -> Tenant:
        return platform.tenants.authenticate(authorization)

    CurrentTenant = Annotated[Tenant, Depends(current_tenant)]

    @app.get("/healthz", response_model=HealthModel)
    def healthz() -> HealthModel:
        return HealthModel(status="ok", api_version=API_VERSION)

    @app.post(
        "/v1/chat/completions",
        response_model=ChatResponseModel,
        responses=_errors(400, 401, 403, 404, 410, 429, 502, 503),
    )
    def chat(body: ChatRequestModel, request: Request, response: Response, tenant: CurrentTenant) -> ChatResponseModel:
        # The caller's trace (W3C traceparent) is joined, so app spans and gateway spans form one trace.
        parent = propagate.extract(dict(request.headers))
        header_id = request.headers.get(REQUEST_ID_HEADER)
        if header_id is not None and not re.fullmatch(REQUEST_ID_PATTERN, header_id):
            header_id = None  # not echoed back: an odd value may be an injection attempt into logs
        end_user = request.headers.get(END_USER_HEADER)
        if end_user is not None and not re.fullmatch(REQUEST_ID_PATTERN, end_user):
            raise GatewayError(400, "invalid_end_user", f"{END_USER_HEADER} must be an opaque ID of 1-64 letters, "
                               "digits or _.:- (never a name or an email).")  # fmt: skip
        result = platform.chat(
            tenant,
            ChatRequest(
                model=body.model,
                messages=tuple(Message(m.role, m.content) for m in body.messages),
                max_tokens=body.max_tokens,
                prompt_version=body.prompt_version,
                cache_mode=body.cache.mode,
                request_id=body.request_id or header_id,
                end_user=end_user,
                prompt_cache=body.cache.prompt,
                cache_property=body.cache.property,
                cache_documents=body.cache.documents,
            ),
            parent=parent,
        )
        response.headers[TRACE_ID_HEADER] = result.trace_id
        response.headers[REQUEST_ID_HEADER] = result.id
        response.headers[QUEUE_WAIT_HEADER] = f"{result.queue_wait_s * 1000.0:.1f}"
        if any("deprecated" in warning for warning in result.warnings):
            response.headers["Deprecation"] = "true"
            if result.retirement_date is not None:
                sunset = datetime.fromisoformat(result.retirement_date).replace(tzinfo=UTC)
                response.headers["Sunset"] = format_datetime(sunset, usegmt=True)
        return ChatResponseModel(
            id=result.id,
            requested_model=result.requested_model,
            model=result.model,
            model_version=result.model_version,
            provider=result.provider,
            content=result.content,
            finish_reason=result.finish_reason,
            usage=UsageInfoModel(
                input_tokens=result.input_tokens,
                cached_input_tokens=result.cached_input_tokens,
                output_tokens=result.output_tokens,
                cost_micro_usd=result.cost_micro_usd,
            ),
            cache=CacheInfoModel(status=result.cache_status),
            route=RouteInfoModel(attempts=result.attempts, failover=result.failover),
            warnings=list(result.warnings),
            guardrail=(
                None
                if result.guardrail is None
                else GuardrailInfoModel(
                    outcome=result.guardrail.outcome,
                    reason=result.guardrail.reason,
                    human_handoff=result.guardrail.human_handoff,
                    guest_message=result.guardrail.crisis_resources,
                )
            ),
        )

    @app.get("/v1/models", response_model=ModelListModel, responses=_errors(401))
    def models(tenant: CurrentTenant) -> ModelListModel:
        today = datetime.fromtimestamp(platform.clock.now(), tz=UTC).date()
        return ModelListModel(
            data=[
                ModelInfoModel(
                    id=spec.id,
                    provider=spec.provider,
                    version=spec.version,
                    status=spec.status_on(today),
                    deprecation_date=spec.deprecation_date.isoformat() if spec.deprecation_date else None,
                    retirement_date=spec.retirement_date.isoformat() if spec.retirement_date else None,
                    aliases=list(aliases),
                )
                for spec, aliases in platform.visible_models(tenant)
            ]
        )

    @app.get("/v1/usage", response_model=UsageModel, responses=_errors(401))
    def usage(tenant: CurrentTenant) -> UsageModel:
        # Always the caller's own tenant. There is no parameter to ask for another one.
        snapshot = platform.usage(tenant)
        return UsageModel(
            tenant=tenant.id,
            team=tenant.team,
            requests_this_minute=snapshot.requests_this_minute,
            tokens_today=snapshot.tokens_today,
            spend_month_micro_usd=snapshot.spend_month_micro_usd,
            budget_month_micro_usd=snapshot.budget_month_micro_usd,
            remaining_month_micro_usd=snapshot.remaining_month_micro_usd,
        )

    @app.get("/v1/admin/costs", response_model=CostReportModel, responses=_errors(401, 403))
    def admin_costs(tenant: CurrentTenant) -> CostReportModel:
        require_admin(tenant)
        return CostReportModel(
            teams=[
                TeamCostModel(
                    team=team.team,
                    requests=team.requests,
                    input_tokens=team.input_tokens,
                    cached_input_tokens=team.cached_input_tokens,
                    output_tokens=team.output_tokens,
                    cost_micro_usd=team.cost_micro_usd,
                    by_model=[
                        ModelCostModel(model=m.model, requests=m.requests, cost_micro_usd=m.cost_micro_usd)
                        for m in sorted(team.by_model.values(), key=lambda item: item.model)
                    ],
                )
                for team in platform.ledger.by_team()
            ],
            total_micro_usd=platform.ledger.total_micro_usd(),
        )

    # --- Stage 17: find a request by its trace ID (operations team, admin key only) ---------------------------

    def _store() -> TraceStore:
        if traces is None:
            raise GatewayError(404, "tracing_off", "No trace store is configured on this gateway.")
        return traces

    @app.get("/v1/admin/traces", response_model=TraceListModel, responses=_errors(401, 403, 404))
    def list_traces(tenant: CurrentTenant, failed: bool = False, limit: int = 50) -> TraceListModel:
        require_admin(tenant)
        summaries = _store().summaries(failed_only=failed, limit=max(1, min(limit, 500)))
        return TraceListModel(data=[TraceSummaryModel(**asdict(s)) for s in summaries])

    @app.get("/v1/admin/traces/{trace_id}", response_model=TraceModel, responses=_errors(400, 401, 403, 404))
    def get_trace(trace_id: str, tenant: CurrentTenant) -> TraceModel:
        require_admin(tenant)
        if not re.fullmatch(r"[0-9a-fA-F]{32}", trace_id):
            raise GatewayError(400, "invalid_trace_id", "A trace ID is 32 hexadecimal characters.")
        spans = _store().trace(trace_id)
        if not spans:
            raise GatewayError(404, "trace_not_found", "No trace with this ID is kept (unknown or expired).")
        return TraceModel(
            summary=TraceSummaryModel(**asdict(summarize(trace_id.lower(), spans))),
            spans=[SpanModel(**span.as_dict()) for span in spans],
        )

    @app.get("/v1/admin/requests/{request_id}/trace", response_model=TraceModel, responses=_errors(400, 401, 403, 404))
    def trace_for_request(request_id: str, tenant: CurrentTenant) -> TraceModel:
        require_admin(tenant)
        if not re.fullmatch(REQUEST_ID_PATTERN, request_id):
            raise GatewayError(400, "invalid_request_id", "Not a valid request ID.")
        trace_id = _store().trace_for_request(request_id)
        if trace_id is None:
            raise GatewayError(404, "trace_not_found", "No trace is kept for this request ID.")
        return get_trace(trace_id, tenant)

    # --- Stage 17, Part B: alerts and the admission queue (admin key only) ------------------------------------

    @app.get("/v1/admin/alerts", response_model=AlertListModel, responses=_errors(401, 403))
    def list_alerts(tenant: CurrentTenant) -> AlertListModel:
        require_admin(tenant)
        return AlertListModel(
            data=[AlertModel(**asdict(alert)) for alert in platform.alerts.all()],
            suppressed_repeats=platform.alerts.suppressed,
        )

    @app.get("/v1/admin/admission", response_model=AdmissionModel, responses=_errors(401, 403, 404))
    def admission(tenant: CurrentTenant) -> AdmissionModel:
        require_admin(tenant)
        if platform.admission is None:
            raise GatewayError(404, "admission_off", "No admission queue is configured on this gateway.")
        s, stats = platform.admission.settings, platform.admission.stats()
        return AdmissionModel(
            max_in_flight=s.max_in_flight,
            max_queue=s.max_queue,
            max_wait_s=s.max_wait_s,
            admitted=stats.admitted,
            queued=stats.queued,
            rejected_full=stats.rejected_full,
            rejected_timeout=stats.rejected_timeout,
            max_observed_wait_s=stats.max_wait_s,
            in_flight=stats.in_flight,
            waiting=stats.waiting,
        )

    # --- Stage 17, Part C: the answer cache's counters (admin key only) ----------------------------------------

    @app.get("/v1/admin/cache", response_model=CacheStatsListModel, responses=_errors(401, 403))
    def cache_stats(tenant: CurrentTenant) -> CacheStatsListModel:
        require_admin(tenant)
        return CacheStatsListModel(
            data=[
                CacheStatsModel.model_validate({"tenant_id": name, **values})
                for name, values in platform.cache.stats().items()
            ]
        )

    return app
