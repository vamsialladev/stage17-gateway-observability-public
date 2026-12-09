"""The gateway's core: one request through auth results, quotas, cache, routing, cost and traces.

No HTTP here. ``Platform.chat`` takes an authenticated tenant and a request and returns a result or raises a
``GatewayError``. The order of checks is the order in ADR 0003: nothing reaches a provider before the tenant's
limits and budget have been checked and the worst-case cost reserved.
"""

from __future__ import annotations

import hashlib
import threading
import time
import uuid
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, replace
from typing import Protocol

from opentelemetry.context import Context
from opentelemetry.trace import Span, Status, StatusCode, Tracer, TracerProvider

from aiplatform import alerts as al
from aiplatform import guardrails as g
from aiplatform import telemetry as t
from aiplatform.breaker import CircuitBreaker
from aiplatform.cache import AnswerCache, CachedAnswer, exact_key, semantic_namespace, user_text
from aiplatform.clock import Clock, utc_date
from aiplatform.cost import PLATFORM_TEAM, CostLedger, LedgerEntry, cost_micro_usd, worst_case_micro_usd
from aiplatform.errors import GatewayError, forbidden, retired
from aiplatform.providers.base import CONTENT_FILTER, Message, Provider, ProviderError, ProviderRequest
from aiplatform.quota import QuotaManager, UsageSnapshot
from aiplatform.registry import DEPRECATED, RETIRED, Choice, ModelRegistry, ModelSpec
from aiplatform.router import SKIPPED_OPEN, RouteFailed, Router
from aiplatform.tenants import Tenant, TenantDirectory
from aiplatform.tokens import count_all
from aiplatform.traffic import QUEUE_FULL, AdmissionQueue, UserRateLimiter

CACHE_OFF = "off"
CACHE_EXACT = "exact"
CACHE_SEMANTIC = "semantic"
CACHE_MODES = (CACHE_OFF, CACHE_EXACT, CACHE_SEMANTIC)

STATUS_MISS = "miss"
STATUS_HIT_EXACT = "hit_exact"
STATUS_HIT_SEMANTIC = "hit_semantic"
STATUS_BYPASS = "bypass"
STATUS_OFF = "off"

SHADOW_TENANT = "platform-shadow"

# A finished answer: the mock says "stop", Anthropic's API says "end_turn". Only finished answers are cached (Stage
# 17 found the live adapter's "end_turn" would never have been cached).
COMPLETE_FINISH = frozenset({"stop", "end_turn"})


@dataclass(frozen=True)
class ChatRequest:
    model: str
    messages: tuple[Message, ...]
    max_tokens: int
    prompt_version: str
    cache_mode: str = CACHE_OFF
    request_id: str | None = None
    # Stage 17: an opaque end-user ID from the app (X-End-User), for per-user rate limits. Never a name or email.
    end_user: str | None = None
    # Stage 17, Part C. Lever 1: ask the provider to cache the system prompt. Lever 2: the answer cache's key also
    # holds the hotel property and the document-set fingerprint; a new fingerprint drops the older entries.
    prompt_cache: bool = False
    cache_property: str | None = None
    cache_documents: str | None = None


@dataclass(frozen=True)
class ChatResult:
    id: str
    requested_model: str
    model: str
    model_version: str
    provider: str
    content: str
    finish_reason: str
    input_tokens: int
    cached_input_tokens: int
    output_tokens: int
    cost_micro_usd: int
    cache_status: str
    attempts: int
    failover: bool
    warnings: tuple[str, ...]
    deprecation_date: str | None = None
    retirement_date: str | None = None
    # Set when the alias has a guardrail policy (ADR 0013). On a fallback, ``content`` is the policy's fixed answer.
    guardrail: g.Verdict | None = None
    # Stage 17: the trace that recorded this request (32 hex characters), returned to the caller as X-Trace-Id.
    trace_id: str = ""
    # Stage 17: seconds this request waited in the admission queue, returned as X-Queue-Wait-Ms.
    queue_wait_s: float = 0.0


@dataclass(frozen=True)
class Handoff:
    """One case sent to a person. It names the request; it never holds the message or the answer."""

    request_id: str
    tenant_id: str
    alias: str
    reason: str
    label: str
    crisis_resources_included: bool


@dataclass(frozen=True)
class ServedEvent:
    """What the model-change pipeline needs to know about one served (or failed) request on an alias."""

    alias: str
    model: str
    is_canary: bool
    primary_ok: bool
    latency_ms: float
    content: str | None


@dataclass(frozen=True)
class ShadowEvent:
    alias: str
    candidate: str
    incumbent_content: str
    candidate_content: str | None
    candidate_error: str | None
    candidate_latency_ms: float


class Observer(Protocol):
    def on_served(self, event: ServedEvent) -> None: ...

    def on_shadow(self, event: ShadowEvent) -> None: ...


class NoObserver:
    def on_served(self, event: ServedEvent) -> None:
        return None

    def on_shadow(self, event: ShadowEvent) -> None:
        return None


class Platform:
    def __init__(
        self,
        tenants: TenantDirectory,
        registry: ModelRegistry,
        providers: Mapping[str, Provider],
        clock: Clock,
        tracer_provider: TracerProvider | None = None,
        platform_cap_micro_usd: int | None = None,
        cache: AnswerCache | None = None,
        estimate_tokens: Callable[[Iterable[str]], int] = count_all,
        live: bool = False,
        guardrails: Mapping[str, g.GuardrailPolicy] | None = None,
        text_aliases: Iterable[str] | None = None,
        admission: AdmissionQueue | None = None,
        user_limiter: UserRateLimiter | None = None,
        budget_downgrade_at: float | None = None,
        downgrade_max_tokens: int = 300,
    ) -> None:
        # Stage 17, Part B. All off by default, so Stage 12's stored scenario results do not change; the HTTP app
        # turns them on (aiplatform.app).
        self.admission = admission
        self.user_limiter = user_limiter
        if budget_downgrade_at is not None and not 0 < budget_downgrade_at < 1:
            raise ValueError("budget_downgrade_at must be between 0 and 1")
        self.budget_downgrade_at = budget_downgrade_at
        self.downgrade_max_tokens = downgrade_max_tokens
        self.alerts = al.AlertSink()
        # Output guardrails per alias (ADR 0013). An alias without a policy is served as before.
        self.guardrails = dict(guardrails or {})
        # Registration 008, "no policy, no service": a platform built with guardrails serves only aliases that have
        # a policy. A platform built without them (the mock scenario runs, the stored results) is unchanged.
        self.require_policy = guardrails is not None
        # Stage 17: free-text aliases registered in config/text_aliases.toml. Served without an output contract;
        # a bare model id is still refused on a guarded platform.
        self.text_aliases = frozenset(text_aliases or ())
        # (alias, rule name) -> requests on which that input rule matched.
        self.rule_matches: Counter[tuple[str, str]] = Counter()
        # (alias, reason) -> requests. Refusals have their own reasons, so they are counted on their own line.
        self.guardrail_counts: Counter[tuple[str, str]] = Counter()
        # The queue a person works from. In this stage it is a list in memory; paging someone is Roadmap.
        self.handoffs: list[Handoff] = []
        self._guardrail_lock = threading.Lock()
        # True only when real providers are wired in (aiplatform.live). The pipeline refuses drills on it.
        self.live = live
        self.tenants = tenants
        self.registry = registry
        self.providers = dict(providers)
        self.clock = clock
        self.quota = QuotaManager(clock, platform_cap_micro_usd)
        self.breaker = CircuitBreaker(clock)
        self._tracer: Tracer = t.get_tracer(tracer_provider)
        self.router = Router(self.providers, self.breaker, self._tracer)
        self.cache = cache if cache is not None else AnswerCache(clock)
        self.ledger = CostLedger()
        self.observer: Observer = NoObserver()
        # Input-token estimate for the worst-case reservation before a call. Live mode passes a high bound.
        self.estimate_tokens = estimate_tokens

    # --- read-only views ---------------------------------------------------------------------------------

    def usage(self, tenant: Tenant) -> UsageSnapshot:
        return self.quota.snapshot(tenant)

    def visible_models(self, tenant: Tenant) -> list[tuple[ModelSpec, tuple[str, ...]]]:
        """Models this tenant may call, each with the aliases it may call them by."""
        out: list[tuple[ModelSpec, tuple[str, ...]]] = []
        for spec in self.registry.models():
            aliases = tuple(a for a in self.registry.aliases_for(spec.id) if tenant.may_use(a))
            if tenant.may_use(spec.id) or aliases:
                out.append((spec, aliases))
        return out

    # --- the request path --------------------------------------------------------------------------------

    def chat(self, tenant: Tenant, request: ChatRequest, parent: Context | None = None) -> ChatResult:
        """``parent`` is the caller's trace context (from a ``traceparent`` header): the gateway span joins it."""
        request_id = request.request_id or uuid.uuid4().hex
        # Status and attributes are set by hand below: a refusal (4xx) is not an error, and exception text is
        # never recorded on a span.
        with self._tracer.start_as_current_span(
            t.GATEWAY_SPAN, context=parent, record_exception=False, set_status_on_exception=False
        ) as span:
            trace_id = format(span.get_span_context().trace_id, "032x")
            span.set_attribute(t.AIP_REQUEST_ID, request_id)
            span.set_attribute(t.AIP_TENANT_ID, tenant.id)
            span.set_attribute(t.AIP_TEAM, tenant.team)
            span.set_attribute(t.AIP_REQUESTED_MODEL, request.model)
            span.set_attribute(t.AIP_PROMPT_VERSION, request.prompt_version)
            span.set_attribute(t.GEN_AI_OPERATION_NAME, t.OPERATION_CHAT)
            span.set_attribute(t.GEN_AI_REQUEST_MAX_TOKENS, request.max_tokens)
            if request.end_user:
                # A short hash: enough to group one user's requests, not the app's own user ID.
                span.set_attribute(t.AIP_END_USER_HASH, _short_hash(f"{tenant.id}:{request.end_user}"))
            started = time.perf_counter()
            waited = 0.0
            try:
                if self.user_limiter is not None:
                    self.user_limiter.check(tenant.id, request.end_user)
                with self._admitted() as waited:
                    span.set_attribute(t.AIP_QUEUE_WAIT_MS, waited * 1000.0)
                    result = self._chat(tenant, request, request_id, span)
            except GatewayError as exc:
                exc.request_id, exc.trace_id = request_id, trace_id
                self._alert_on(tenant, exc)
                span.set_attribute(t.AIP_HTTP_STATUS, exc.status)
                span.set_attribute(t.ERROR_TYPE, exc.code)
                span.set_attribute(t.AIP_OUTCOME, t.OUTCOME_ERROR if exc.status >= 500 else t.OUTCOME_REFUSED)
                span.set_attribute(t.AIP_LATENCY_MS, (time.perf_counter() - started) * 1000.0)
                if exc.status >= 500:
                    span.set_status(Status(StatusCode.ERROR, exc.code))
                raise
            span.set_attribute(t.AIP_HTTP_STATUS, 200)
            span.set_attribute(t.AIP_CACHE_STATUS, result.cache_status)
            span.set_attribute(t.AIP_ROUTE_ATTEMPTS, result.attempts)
            span.set_attribute(t.AIP_ROUTE_FAILOVER, result.failover)
            span.set_attribute(t.AIP_COST_MICRO_USD, result.cost_micro_usd)
            span.set_attribute(t.GEN_AI_RESPONSE_MODEL, result.model)
            span.set_attribute(t.GEN_AI_USAGE_INPUT_TOKENS, result.input_tokens)
            span.set_attribute(t.GEN_AI_USAGE_OUTPUT_TOKENS, result.output_tokens)
            span.set_attribute(t.GEN_AI_USAGE_CACHE_READ_INPUT_TOKENS, result.cached_input_tokens)
            span.set_attribute(t.AIP_LATENCY_MS, (time.perf_counter() - started) * 1000.0)
            hit = result.cache_status in (STATUS_HIT_EXACT, STATUS_HIT_SEMANTIC)
            span.set_attribute(t.AIP_OUTCOME, t.OUTCOME_CACHE_HIT if hit else t.OUTCOME_OK)
            result = replace(result, trace_id=trace_id, queue_wait_s=waited)
            if result.guardrail is not None:
                # Names of outcomes only. The answer, the message and the text for the guest are never recorded.
                span.set_attribute(t.AIP_GUARDRAIL_OUTCOME, result.guardrail.outcome)
                span.set_attribute(t.AIP_GUARDRAIL_REASON, result.guardrail.reason)
                span.set_attribute(t.AIP_GUARDRAIL_HANDOFF, result.guardrail.human_handoff)
            return result

    @contextmanager
    def _admitted(self) -> Iterator[float]:
        if self.admission is None:
            yield 0.0
            return
        with self.admission.slot() as waited:
            yield waited

    def _alert_on(self, tenant: Tenant, exc: GatewayError) -> None:
        day, at = utc_date(self.clock).isoformat(), _iso_now(self.clock)
        if exc.code in ("quota_exceeded", "budget_exceeded"):
            self.alerts.raise_once(
                tenant.id, al.BUDGET_BLOCK, day, at, f"Blocked: {exc.code} ({tenant.team}). Requests get 429."
            )
        elif exc.code == QUEUE_FULL:
            self.alerts.raise_once(
                "gateway", al.QUEUE_PRESSURE, day, at, "The admission queue was full; requests were refused."
            )

    def _budget(self, tenant: Tenant, request: ChatRequest, warnings: list[str], span: Span) -> ChatRequest:
        """Part B: cap ``max_tokens`` (and say so) at ``budget_downgrade_at`` of the daily token quota, or earlier
        if only the capped request still fits. The quota blocks only a request that does not fit even capped."""
        if self.budget_downgrade_at is None:
            return request
        held = self.quota.day_tokens_held(tenant)
        limit = max(1, tenant.tokens_per_day)
        share = held / limit
        input_estimate = self.estimate_tokens(message.content for message in request.messages)
        overflows = held + input_estimate + request.max_tokens > limit
        past_line = share >= self.budget_downgrade_at or overflows
        if not past_line or request.max_tokens <= self.downgrade_max_tokens:
            span.set_attribute(t.AIP_BUDGET_STATE, "downgraded" if past_line else "normal")
            return request
        span.set_attribute(t.AIP_BUDGET_STATE, "downgraded")
        span.set_attribute(t.GEN_AI_REQUEST_MAX_TOKENS, self.downgrade_max_tokens)
        why = (
            f"This app has used {share:.0%} of its daily token budget"
            if share >= self.budget_downgrade_at
            else "Too little of this app's daily token budget is left for a full-length reply"
        )
        warnings.append(f"{why}: replies are capped at {self.downgrade_max_tokens} tokens until midnight UTC.")
        self.alerts.raise_once(
            tenant.id,
            al.BUDGET_DOWNGRADE,
            utc_date(self.clock).isoformat(),
            _iso_now(self.clock),
            f"Downgraded at {share:.0%} of the daily token budget ({tenant.team}): max_tokens capped.",
        )
        return replace(request, max_tokens=self.downgrade_max_tokens)

    def _chat(self, tenant: Tenant, request: ChatRequest, request_id: str, span: Span) -> ChatResult:
        today = utc_date(self.clock)
        choice = self.registry.choose(request.model, request_id)
        spec = choice.serve
        span.set_attribute(t.AIP_CANARY, choice.is_canary)

        if not tenant.may_use(request.model):
            raise forbidden("model_not_allowed", "This tenant may not use this model.")
        status = spec.status_on(today)
        if status == RETIRED:
            raise retired("This model is retired. Ask the platform team which model replaces it.")
        warnings: list[str] = []
        if status == DEPRECATED:
            when = spec.retirement_date.isoformat() if spec.retirement_date else "a date to be announced"
            warnings.append(f"Model {spec.id} is deprecated and will be retired on {when}.")

        policy = self.guardrails.get(choice.alias) if choice.alias is not None else None
        if self.require_policy and policy is None and choice.alias not in self.text_aliases:
            # Registration 008: on a guarded platform an alias without a policy, or a bare model id, is not served.
            raise forbidden("no_guardrail_policy", "This model or alias has no guardrail policy and is not served.")
        self.quota.admit(tenant)
        request_text = user_text(request.messages)

        cache_status, cache_key, namespace = self._cache_plan(tenant, request, spec, warnings)
        cached = self._cache_lookup(tenant, request, cache_status, cache_key, namespace)
        if cached is not None:
            answer, hit_status = cached
            self.ledger.record(
                LedgerEntry(request_id, tenant.id, tenant.team, answer.provider, answer.model, 0, 0, 0, 0, "cache_hit")
            )
            # Only answers that passed are cached, but a cached "safety" still goes to a person, every time.
            verdict = self._judge(policy, answer.content, answer.finish_reason, request_text, request_id, tenant)
            if verdict is not None and verdict.outcome != g.PASS:
                # Only passing answers are cached, but the rules may have changed since: check again.
                answer = CachedAnswer(
                    verdict.content, g.finish_for(verdict), answer.model, answer.model_version, answer.provider
                )
            return self._result(request_id, request, spec, answer, 0, 0, 0, 0, hit_status, 0, False, warnings, verdict)

        route = self.registry.route(spec, today)
        request = self._budget(tenant, request, warnings, span)
        input_estimate = self.estimate_tokens(message.content for message in request.messages)
        reservation = self.quota.reserve(
            tenant,
            input_estimate + request.max_tokens,
            worst_case_micro_usd(route, input_estimate, request.max_tokens),
        )
        scope = f"tenant:{tenant.id}"
        try:
            routed = self.router.call(route, lambda target: self._provider_request(target, request, scope))
        except RouteFailed as failed:
            self.quota.release(reservation)
            if choice.alias is not None:
                self.observer.on_served(ServedEvent(choice.alias, spec.id, choice.is_canary, False, 0.0, None))
            refused = bool(failed.attempts) and failed.attempts[-1].error == CONTENT_FILTER
            if policy is not None and refused:
                # The provider's content filter stopped the request. On a guarded alias that is a refusal, not an
                # error for the app to handle: the case goes to a person. Nothing was billed.
                stop = g.apply_rules(policy, g.fallback(policy, g.PROVIDER_REFUSAL), request_text)
                verdict = self._record(policy, stop, request_id, tenant)
                stopped = CachedAnswer(verdict.content, g.finish_for(verdict), spec.id, spec.version, spec.provider)
                calls = sum(1 for attempt in failed.attempts if attempt.error != SKIPPED_OPEN)
                return self._result(
                    request_id, request, spec, stopped, 0, 0, 0, 0, STATUS_OFF, calls, False, warnings, verdict
                )
            raise failed.error from None

        response = routed.response
        served = routed.spec
        cost = cost_micro_usd(
            served,
            response.input_tokens,
            response.cached_input_tokens,
            response.output_tokens,
            response.cache_write_input_tokens,
        )
        self.quota.settle(reservation, response.input_tokens + response.output_tokens, cost)
        self.ledger.record(
            LedgerEntry(
                request_id,
                tenant.id,
                tenant.team,
                served.provider,
                served.id,
                response.input_tokens,
                response.cached_input_tokens,
                response.output_tokens,
                cost,
            )
        )
        if routed.failover:
            warnings.append(f"Served by fallback {served.id} because {spec.id} was unavailable.")

        answer = CachedAnswer(response.content, response.finish_reason, served.id, served.version, served.provider)
        verdict = self._judge(policy, response.content, response.finish_reason, request_text, request_id, tenant)
        if verdict is not None and verdict.outcome != g.PASS:
            # A fallback or a rule override: the app gets the guardrail's answer. The pipeline's observer below
            # still sees what the model really wrote, so a guardrail cannot hide a model that got worse.
            answer = CachedAnswer(verdict.content, g.finish_for(verdict), served.id, served.version, served.provider)
        usable = verdict is None or verdict.outcome == g.PASS
        if usable and response.finish_reason in COMPLETE_FINISH and not routed.failover:
            if cache_status == CACHE_EXACT and cache_key is not None:
                group = (
                    (tenant.id, request.cache_property, request.cache_documents)
                    if request.cache_property and request.cache_documents
                    else None
                )
                self.cache.put_exact(cache_key, answer, group=group)
            elif cache_status == CACHE_SEMANTIC and namespace is not None:
                self.cache.put_semantic(namespace, user_text(request.messages), answer)

        if choice.alias is not None:
            primary_ok = routed.attempts[0].error is None
            latency = sum(attempt.latency_ms for attempt in routed.attempts)
            self.observer.on_served(
                ServedEvent(choice.alias, spec.id, choice.is_canary, primary_ok, latency, response.content)
            )
            if choice.shadow is not None:
                self._shadow(choice, request, request_id, response.content)

        reported = STATUS_MISS if cache_status in (CACHE_EXACT, CACHE_SEMANTIC) else cache_status
        return self._result(
            request_id,
            request,
            spec,
            answer,
            response.input_tokens,
            response.cached_input_tokens,
            response.output_tokens,
            cost,
            reported,
            routed.calls_made,
            routed.failover,
            warnings,
            verdict,
        )

    # --- guardrails (ADR 0013) ---------------------------------------------------------------------------

    def _judge(
        self,
        policy: g.GuardrailPolicy | None,
        content: str | None,
        finish_reason: str | None,
        request_text: str,
        request_id: str,
        tenant: Tenant,
    ) -> g.Verdict | None:
        if policy is None:
            return None
        return self._record(policy, g.judge(policy, content, finish_reason, request_text), request_id, tenant)

    def _record(self, policy: g.GuardrailPolicy, verdict: g.Verdict, request_id: str, tenant: Tenant) -> g.Verdict:
        """Count the outcome and, when a person is needed, put the case on the handoff queue."""
        with self._guardrail_lock:
            self.guardrail_counts[(policy.alias, verdict.reason)] += 1
            for rule in verdict.rules_matched:
                self.rule_matches[(policy.alias, rule)] += 1
            if verdict.human_handoff:
                self.handoffs.append(
                    Handoff(
                        request_id,
                        tenant.id,
                        policy.alias,
                        verdict.reason,
                        verdict.label,
                        verdict.crisis_resources is not None,
                    )
                )
        return verdict

    def guardrail_summary(self, alias: str) -> dict[str, int]:
        """Requests on one guarded alias by reason, with refusals and handoffs on their own lines."""
        with self._guardrail_lock:
            by_reason = {reason: self.guardrail_counts[(alias, reason)] for reason in g.REASONS}
            handoffs = sum(1 for handoff in self.handoffs if handoff.alias == alias)
            matches = sum(count for (name, _), count in self.rule_matches.items() if name == alias)
        return {
            **by_reason,
            "refusals": sum(by_reason[reason] for reason in g.REFUSAL_REASONS),
            "fallbacks": sum(count for reason, count in by_reason.items() if reason not in (g.VALID, g.RULE_SAFETY)),
            "rule_overrides": by_reason[g.RULE_SAFETY],
            "rule_matches": matches,
            "human_handoffs": handoffs,
        }

    # --- helpers -----------------------------------------------------------------------------------------

    @staticmethod
    def _provider_request(spec: ModelSpec, request: ChatRequest, scope: str) -> ProviderRequest:
        return ProviderRequest(spec.id, request.messages, request.max_tokens, scope, request.prompt_cache)

    def _cache_plan(
        self, tenant: Tenant, request: ChatRequest, spec: ModelSpec, warnings: list[str]
    ) -> tuple[str, str | None, str | None]:
        """Decide the cache mode for this request and build its key or namespace."""
        mode = request.cache_mode
        if mode == CACHE_OFF:
            return STATUS_OFF, None, None
        allowed = tenant.allow_exact_cache if mode == CACHE_EXACT else tenant.allow_semantic_cache
        if not allowed:
            warnings.append(f"Cache mode '{mode}' is not enabled for this tenant; the request was not cached.")
            return STATUS_BYPASS, None, None
        scope = (tenant.id, spec.id, spec.version, request.prompt_version, request.max_tokens, request.messages)
        partition = (request.cache_property or "", request.cache_documents or "")
        if request.cache_property and request.cache_documents:
            # A new document set for this tenant and property makes every older entry unreachable (its key holds
            # the old fingerprint); dropping them here also frees the memory and counts the invalidation.
            self.cache.use_documents(tenant.id, request.cache_property, request.cache_documents)
        if mode == CACHE_EXACT:
            return CACHE_EXACT, exact_key(*scope, partition=partition), None
        return CACHE_SEMANTIC, None, semantic_namespace(*scope, partition=partition)

    def _cache_lookup(
        self, tenant: Tenant, request: ChatRequest, mode: str, key: str | None, namespace: str | None
    ) -> tuple[CachedAnswer, str] | None:
        if mode == CACHE_EXACT and key is not None:
            hit = self.cache.get_exact(key, tenant=tenant.id)
            return (hit, STATUS_HIT_EXACT) if hit is not None else None
        if mode == CACHE_SEMANTIC and namespace is not None:
            hit = self.cache.get_semantic(namespace, user_text(request.messages), tenant.semantic_threshold)
            return (hit, STATUS_HIT_SEMANTIC) if hit is not None else None
        return None

    def _shadow(self, choice: Choice, request: ChatRequest, request_id: str, incumbent_content: str) -> None:
        """Send a copy to the shadow model. Its answer is recorded and never returned. Billed to the platform."""
        candidate = choice.shadow
        if candidate is None or choice.alias is None:
            return
        provider = self.providers.get(candidate.provider)
        if provider is None:
            return
        input_estimate = self.estimate_tokens(message.content for message in request.messages)
        worst = cost_micro_usd(candidate, input_estimate, 0, request.max_tokens)
        if not self.quota.platform_can_spend(worst):
            return
        content: str | None = None
        error: str | None = None
        latency = 0.0
        try:
            response = provider.complete(self._provider_request(candidate, request, "platform:shadow"))
        except ProviderError as exc:
            error, latency = exc.kind, exc.latency_ms
        else:
            content, latency = response.content, response.latency_ms
            cost = cost_micro_usd(
                candidate, response.input_tokens, response.cached_input_tokens, response.output_tokens
            )
            self.quota.charge_platform(cost)
            self.ledger.record(
                LedgerEntry(
                    request_id,
                    SHADOW_TENANT,
                    PLATFORM_TEAM,
                    candidate.provider,
                    candidate.id,
                    response.input_tokens,
                    response.cached_input_tokens,
                    response.output_tokens,
                    cost,
                    "shadow",
                )
            )
        self.observer.on_shadow(ShadowEvent(choice.alias, candidate.id, incumbent_content, content, error, latency))

    @staticmethod
    def _result(
        request_id: str,
        request: ChatRequest,
        requested_spec: ModelSpec,
        answer: CachedAnswer,
        input_tokens: int,
        cached_input_tokens: int,
        output_tokens: int,
        cost: int,
        cache_status: str,
        attempts: int,
        failover: bool,
        warnings: list[str],
        guardrail: g.Verdict | None = None,
    ) -> ChatResult:
        return ChatResult(
            id=request_id,
            requested_model=request.model,
            model=answer.model,
            model_version=answer.model_version,
            provider=answer.provider,
            content=answer.content,
            finish_reason=answer.finish_reason,
            input_tokens=input_tokens,
            cached_input_tokens=cached_input_tokens,
            output_tokens=output_tokens,
            cost_micro_usd=cost,
            cache_status=cache_status,
            attempts=attempts,
            failover=failover,
            warnings=tuple(warnings),
            deprecation_date=requested_spec.deprecation_date.isoformat() if requested_spec.deprecation_date else None,
            retirement_date=requested_spec.retirement_date.isoformat() if requested_spec.retirement_date else None,
            guardrail=guardrail,
        )


def _short_hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:12]


def _iso_now(clock: Clock) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(clock.now()))
