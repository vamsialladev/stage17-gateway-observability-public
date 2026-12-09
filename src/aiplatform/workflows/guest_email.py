"""The guest request agent's path (Project 2, simplified) through the gateway: plan, tools, draft. Traced.

    invoke_workflow guest-email
    ├── gateway.request  (plan: which tools to call)      └── chat <model>
    ├── execute_tool find_booking
    ├── execute_tool check_availability
    ├── execute_tool search_policy
    │   └── retrieval hotel-policy-docs
    └── gateway.request  (draft the reply)                 └── chat <model>

The draft always ends as "needs staff approval": nothing is sent to a guest from here. Tool arguments and results
never go on a span (only the tool's name, call ID, outcome and latency). The model sees what it needs: booking
dates, room type and policy passages, never the guest's email address.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from opentelemetry.trace import Tracer

from aiplatform import telemetry as t
from aiplatform.workflows import mock
from aiplatform.workflows.client import GatewayClient
from aiplatform.workflows.knowledge import DATA_SOURCE
from aiplatform.workflows.spans import step

WORKFLOW = "guest-email"
KNOWN_TOOLS = ("find_booking", "check_availability", "search_policy")
NEEDS_APPROVAL = "needs staff approval"

# Synthetic bookings (fictional guests, example.com addresses).
BOOKINGS: tuple[dict[str, str], ...] = (
    {"id": "BR-1042", "email": "guest1042@example.com", "property": "beach-resort", "room": "King Ocean View",
     "arrive": "2026-11-06", "depart": "2026-11-09"},
    {"id": "ML-2207", "email": "guest2207@example.com", "property": "mountain-lodge", "room": "Queen Lodge Room",
     "arrive": "2026-11-12", "depart": "2026-11-14"},
)  # fmt: skip


@dataclass(frozen=True)
class EmailResult:
    status: str
    draft: str
    tools_called: list[str] = field(default_factory=list)
    trace_id: str | None = None
    request_ids: list[str] = field(default_factory=list)
    error_code: str | None = None
    usage: dict[str, int] = field(default_factory=dict)


def find_booking(sender: str) -> dict[str, str] | None:
    """Only the sender's own booking (Project 2's rule: lookups are scoped to the sender)."""
    for booking in BOOKINGS:
        if booking["email"].lower() == sender.lower():
            return {k: v for k, v in booking.items() if k != "email"}
    return None


def check_availability(prop: str) -> dict[str, Any]:
    return {"property": prop, "extra_night_available": prop == "beach-resort"}


class GuestEmailWorkflow:
    def __init__(
        self,
        client: GatewayClient,
        search: Callable[[str, str, int], Sequence[Mapping[str, Any]]],
        tracer: Tracer,
        model: str = "assistant-default",
        max_tokens: int = 600,
    ) -> None:
        self.client = client
        self.search = search
        self.tracer = tracer
        self.model = model
        self.max_tokens = max_tokens

    def _tool(self, name: str, run: Callable[[], Any]) -> Any:
        with step(
            self.tracer,
            f"{t.OPERATION_EXECUTE_TOOL} {name}",
            t.OPERATION_EXECUTE_TOOL,
            {t.GEN_AI_TOOL_NAME: name, t.GEN_AI_TOOL_CALL_ID: uuid.uuid4().hex[:12], t.GEN_AI_TOOL_TYPE: "function"},
        ):
            return run()

    def _search_policy(self, email: str, prop: str) -> list[dict[str, Any]]:
        with step(
            self.tracer,
            f"{t.OPERATION_RETRIEVAL} {DATA_SOURCE}",
            t.OPERATION_RETRIEVAL,
            {t.GEN_AI_DATA_SOURCE_ID: DATA_SOURCE, t.GEN_AI_RETRIEVAL_TOP_K: 3, t.AIP_PROPERTY: prop},
        ) as span:
            chunks = [dict(c) for c in self.search(email, prop, 3)]
            span.set_attribute(t.AIP_RETRIEVAL_RESULTS, len(chunks))
            return chunks

    def run(self, sender: str, email: str, prop: str, user: str | None = None) -> EmailResult:
        with step(
            self.tracer,
            f"{t.OPERATION_INVOKE_WORKFLOW} {WORKFLOW}",
            t.OPERATION_INVOKE_WORKFLOW,
            {t.AIP_WORKFLOW: WORKFLOW, t.AIP_PROPERTY: prop},
        ) as root:
            plan = self.client.chat(
                self.model, [("user", f"{mock.PLAN_TASK}\nEmail:\n{email}")], 200, "guest-email-plan@1", user=user
            )
            request_ids = [plan.request_id or ""]
            if not plan.ok:
                root.set_attribute(t.AIP_OUTCOME, t.OUTCOME_ERROR if plan.status >= 500 else t.OUTCOME_REFUSED)
                root.set_attribute(t.ERROR_TYPE, plan.error_code or "unknown_error")
                return EmailResult("not drafted", "", [], plan.trace_id, request_ids, plan.error_code)
            try:
                wanted = [name for name in json.loads(plan.content).get("tools", []) if name in KNOWN_TOOLS]
            except (ValueError, AttributeError):
                wanted = []  # an unreadable plan calls no tool; the draft still goes to staff
            facts: dict[str, Any] = {}
            for name in wanted:
                if name == "find_booking":
                    facts[name] = self._tool(name, lambda: find_booking(sender))
                elif name == "check_availability":
                    facts[name] = self._tool(name, lambda: check_availability(prop))
                else:
                    passages = self._tool(name, lambda: self._search_policy(email, prop))
                    facts[name] = [p["text"] for p in passages]
            draft = self.client.chat(
                self.model,
                [("user", f"{mock.DRAFT_TASK}\nEmail:\n{email}\n\nFacts:\n{json.dumps(facts, sort_keys=True)}")],
                self.max_tokens,
                "guest-email-draft@1",
                user=user,
            )
            request_ids.append(draft.request_id or "")
            if not draft.ok:
                root.set_attribute(t.AIP_OUTCOME, t.OUTCOME_ERROR if draft.status >= 500 else t.OUTCOME_REFUSED)
                root.set_attribute(t.ERROR_TYPE, draft.error_code or "unknown_error")
                return EmailResult("not drafted", "", wanted, draft.trace_id, request_ids, draft.error_code)
            usage = {k: plan.usage.get(k, 0) + draft.usage.get(k, 0) for k in set(plan.usage) | set(draft.usage)}
            return EmailResult(NEEDS_APPROVAL, draft.content, wanted, draft.trace_id, request_ids, None, usage)
