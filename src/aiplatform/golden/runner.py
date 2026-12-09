"""Run one request of a golden-path use case. What every use case gets without writing it:

    invoke_workflow <use case>          aip.usecase, aip.input.redactions, aip.checks.failed, aip.review, outcome
    └── gateway.request                 (joined through traceparent: tenant quota, daily token budget, spend cap)
        └── chat <model>                (tokens, cached tokens, cost, latency)

1. Input rules: every declared field present, total size under ``max_chars``, the data marks removed.
2. Redaction: emails, phones, cards, booking IDs and names are replaced before the model sees the text.
3. Escalation: keywords in the input send the draft to a manager, whatever the model wrote.
4. Gateway: the use case's own tenant key and alias; errors come back with the trace ID and Retry-After.
5. Checks: deterministic output checks; a draft that fails one is withheld and staff write the reply.
6. Approval: nothing is ever sent. The best outcome is a draft waiting for staff approval.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from opentelemetry.trace import Tracer

from aiplatform import telemetry as t
from aiplatform.golden.checks import CheckResult, escalation_hits, failed, redaction_count, run_checks
from aiplatform.golden.spec import DATA_CLOSE, DATA_OPEN, UseCaseSpec
from aiplatform.pii import scrub_text
from aiplatform.workflows.client import GatewayClient
from aiplatform.workflows.spans import step

DRAFT = "draft_for_staff"
MANAGER = "needs_manager"
WITHHELD = "withheld_failed_checks"
REJECTED = "rejected_input"
ERROR = "gateway_error"
STATUSES = (DRAFT, MANAGER, WITHHELD, REJECTED, ERROR)


@dataclass(frozen=True)
class UseCaseResult:
    status: str
    text: str = ""
    checks: list[CheckResult] = field(default_factory=list)
    escalation: list[str] = field(default_factory=list)
    redactions: int = 0
    trace_id: str | None = None
    request_id: str | None = None
    usage: dict[str, int] = field(default_factory=dict)
    message: str = ""
    error_code: str | None = None
    retry_after: int | None = None

    @property
    def failed_checks(self) -> list[str]:
        return failed(self.checks)


def clean_field(value: str) -> str:
    return value.replace(DATA_OPEN, "").replace(DATA_CLOSE, "").strip()


def render(spec: UseCaseSpec, fields: Mapping[str, str]) -> tuple[str, int]:
    """The user message (task line first) with every field cleaned and redacted, and how many items were redacted."""
    cleaned = {name: clean_field(str(fields[name])) for name in spec.fields}
    redacted = {name: scrub_text(value) for name, value in cleaned.items()}
    count = sum(redaction_count(cleaned[name], redacted[name]) for name in spec.fields)
    return spec.task_line + "\n" + spec.user_template.format(**redacted), count


class UseCaseRunner:
    def __init__(self, spec: UseCaseSpec, client: GatewayClient, tracer: Tracer) -> None:
        self.spec = spec
        self.client = client
        self.tracer = tracer

    def run(self, fields: Mapping[str, str], user: str | None = None) -> UseCaseResult:
        spec = self.spec
        attributes: dict[str, str] = {t.AIP_WORKFLOW: spec.name, t.AIP_USECASE: spec.name}
        if spec.property_field and fields.get(spec.property_field):
            attributes[t.AIP_PROPERTY] = str(fields[spec.property_field])[:40]
        with step(
            self.tracer, f"{t.OPERATION_INVOKE_WORKFLOW} {spec.name}", t.OPERATION_INVOKE_WORKFLOW, attributes
        ) as root:
            missing = [name for name in spec.fields if not str(fields.get(name, "")).strip()]
            size = sum(len(str(fields.get(name, ""))) for name in spec.fields)
            if missing or size > spec.max_chars:
                root.set_attribute(t.AIP_OUTCOME, t.OUTCOME_REFUSED)
                root.set_attribute(t.ERROR_TYPE, "missing_field" if missing else "input_too_long")
                why = f"Missing: {', '.join(missing)}." if missing else f"Input is over {spec.max_chars} characters."
                return UseCaseResult(status=REJECTED, message=why + " Nothing was sent to the model.")

            message, redactions = render(spec, fields)
            root.set_attribute(t.AIP_INPUT_REDACTIONS, redactions)
            # On the redacted text: a keyword is never personal data, and the raw text is not kept anywhere.
            hits = escalation_hits(spec.escalation_keywords, message)
            reply = self.client.chat(
                spec.model,
                [("system", spec.system_prompt), ("user", message)],
                spec.max_tokens,
                spec.prompt_version,
                user=user,
            )
            if not reply.ok:
                root.set_attribute(t.AIP_OUTCOME, t.OUTCOME_ERROR if reply.status >= 500 else t.OUTCOME_REFUSED)
                root.set_attribute(t.ERROR_TYPE, reply.error_code or "unknown_error")
                root.set_attribute(t.AIP_REVIEW, "staff")
                retry = f" Try again in {reply.retry_after} s." if reply.retry_after else ""
                return UseCaseResult(
                    status=ERROR,
                    escalation=hits,
                    redactions=redactions,
                    trace_id=reply.trace_id,
                    request_id=reply.request_id,
                    message=(
                        f"No draft: {(reply.error_message or reply.error_code or 'gateway error').rstrip('.')}."
                        f"{retry} Trace {reply.trace_id}."
                    ),
                    error_code=reply.error_code,
                    retry_after=reply.retry_after,
                )
            text = reply.content.strip()
            checks = run_checks(spec.checks, text, message)
            bad = failed(checks)
            # A failed check withholds the draft; an escalation keyword makes a manager the reviewer. Both can hold.
            if bad:
                status, note = WITHHELD, "The draft failed a check and is withheld; a person writes the reply."
                root.set_attribute(t.AIP_CHECKS_FAILED, ",".join(bad))
            elif hits:
                status, note = MANAGER, "A manager reviews this one before anything is sent."
            else:
                status, note = DRAFT, "Draft ready for staff approval. Nothing is sent automatically."
            root.set_attribute(t.AIP_REVIEW, "manager" if hits else "staff")
            return UseCaseResult(
                status=status,
                text=text,
                checks=checks,
                escalation=hits,
                redactions=redactions,
                trace_id=reply.trace_id,
                request_id=reply.request_id,
                usage=reply.usage,
                message=note,
            )
