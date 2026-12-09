"""A MOCK free-text assistant for the app workflows. No model, no network: deterministic text from the prompt.

It exists so tracing, traffic control and the golden path can be tested without spend. Every quality number in
this repository comes from the Stage 3 recorded runs or from a live run, never from this mock.
"""

from __future__ import annotations

import json
import re

from aiplatform.workflows.p1_prompt import NOT_FOUND

PLAN_TASK = "TASK: PLAN"
DRAFT_TASK = "TASK: DRAFT"

_TOOL_WORDS = {
    "find_booking": ("booking", "reservation", "my stay", "confirmation"),
    "check_availability": ("available", "availability", "extra night", "extend", "another night"),
    "search_policy": ("pet", "dog", "parking", "fee", "breakfast", "check-out", "checkout", "pool", "late"),
}
_SOURCE = re.compile(r"^\[1\] \([^)]*\)\n(?P<text>.+?)(?:\n\n\[\d+\]|\n\nQuestion:)", re.S | re.M)


def plan(text: str) -> str:
    lower = text.lower()
    tools = [name for name, words in _TOOL_WORDS.items() if any(word in lower for word in words)]
    return json.dumps({"tools": tools})


def draft(text: str) -> str:
    return (
        "Dear guest, thank you for your email. We have looked into your request and a member of our team will "
        "confirm the details with you shortly. Warm regards, Guest Services"
    )


def knowledge_answer(text: str) -> str:
    match = _SOURCE.search(text)
    if match is None:
        return NOT_FOUND
    first = match.group("text").strip().split(". ")[0].rstrip(".")
    return f"{first} [1]."


def assistant(text: str) -> str:
    """The mock model: picks a behaviour from the task marker at the start of the user message."""
    if text.startswith(PLAN_TASK):
        return plan(text)
    if text.startswith(DRAFT_TASK):
        return draft(text)
    if text.startswith("Sources:"):
        return knowledge_answer(text)
    # Part D: a golden-path use case's own mock responder (usecases/<name>/mock.py), picked by its task line.
    from aiplatform.golden.mocks import responder

    found = responder(text)
    return found(text) if found is not None else NOT_FOUND
