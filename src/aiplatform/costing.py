"""Part C: where the tokens go, and what each cost lever would save (offline, from recorded Stage 3 runs).

Totals are measured: the input and output tokens the provider reported in the Stage 3 release runs. The split of
the input between parts of the prompt is **estimated** from character counts of each part, scaled so the parts add
up to the recorded total (registration 001, Part C).

Prices: Claude Haiku 5.5 list prices, as recorded with the runs ($0.10 / $0.50 per million input / output tokens);
prompt-cache reads 0.1x input ($0.01), 5-minute cache writes 1.25x input ($0.125).
"""

from __future__ import annotations

import json
import math
import statistics
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from aiplatform.workflows import p1_prompt

PRICE_IN = 0.10  # $ per million tokens
PRICE_OUT = 0.50
PRICE_CACHE_READ = 0.01
PRICE_CACHE_WRITE = 0.125
MIN_CACHEABLE_TOKENS = 512  # Claude Haiku 5.5 (Claude API reference; a live run confirms it)

PARTS = ("system", "context", "history", "question", "output")


@dataclass
class Split:
    """Tokens of one request (or one email's calls added up), by part of the prompt. Floats: the split is scaled."""

    system: float = 0.0
    context: float = 0.0
    history: float = 0.0
    question: float = 0.0
    output: float = 0.0
    calls: int = 0
    app: str = ""
    case_id: str = ""
    prop: str = ""  # hotel property ("property" would hide the decorator below)
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def input(self) -> float:
        return self.system + self.context + self.history + self.question

    def cost_usd(self) -> float:
        return (self.input * PRICE_IN + self.output * PRICE_OUT) / 1_000_000

    def as_dict(self) -> dict[str, Any]:
        return {
            "app": self.app,
            "case_id": self.case_id,
            "property": self.prop,
            "calls": self.calls,
            **{part: round(getattr(self, part), 1) for part in PARTS},
            "cost_usd": round(self.cost_usd(), 8),
        }


def scale(chars: Mapping[str, float], total_tokens: float) -> dict[str, float]:
    """Share ``total_tokens`` between the parts in proportion to their characters."""
    total_chars = sum(chars.values())
    if total_chars <= 0:
        return {key: 0.0 for key in chars}
    return {key: total_tokens * value / total_chars for key, value in chars.items()}


def property_of(source: str) -> str:
    return source.split("/", 1)[0] if "/" in source else "shared"


def p1_split(record: Mapping[str, Any], question: str, prop: str, chars_per_token: float | None = None) -> Split:
    """One Project 1 request: system prompt, the numbered sources, the question. No history (single turn).

    The Stage 3 visitor runs did not record the passages sent (``retrieved`` is None) although the model got them.
    Scaling by characters would then count the passages as system prompt. For those records, give
    ``chars_per_token`` (the median of the records that did record their passages): the system prompt and question
    are estimated at that rate and the rest of the recorded input is counted as context (``extra["context"]`` says
    which method was used)."""
    split = Split(app="knowledge-assistant", case_id=str(record["case_id"]), prop=prop)
    split.calls = int(record.get("api_calls") or 0)
    if split.calls == 0:
        return split  # answered or refused before any model call: no tokens
    recorded = record.get("retrieved")
    chunks = [{**c, "property": property_of(str(c["source"]))} for c in recorded or []]
    chars = {
        "system": float(len(p1_prompt.system_prompt(prop))),
        "context": float(len("Sources:\n" + p1_prompt.format_sources(chunks))),
        "question": float(len("\n\nQuestion: " + p1_prompt.question_text(question))),
    }
    tokens_in = float(record["tokens_in"])
    if recorded is None and chars_per_token:
        system = min(tokens_in, chars["system"] / chars_per_token)
        asked = min(tokens_in - system, chars["question"] / chars_per_token)
        tokens = {"system": system, "question": asked, "context": tokens_in - system - asked}
        method = "residual"
    else:
        tokens = scale(chars, tokens_in)
        method = "scaled" if recorded is not None else "scaled-unrecorded"
    split.system, split.context, split.question = tokens["system"], tokens["context"], tokens["question"]
    split.output = float(record["tokens_out"])
    split.extra = {
        "system_chars": chars["system"],
        "chars_per_token": sum(chars.values()) / tokens_in,
        "context": method,
    }
    return split


def recorded_chars_per_token(splits: Iterable[Split]) -> float:
    """Median characters per input token over the Project 1 records whose passages were recorded."""
    rates = [float(s.extra["chars_per_token"]) for s in splits if s.calls and s.extra.get("context") == "scaled"]
    if not rates:
        raise ValueError("no record with recorded passages")
    return float(statistics.median(rates))


def p2_split(record: Mapping[str, Any], stable_prefix_chars: int) -> Split:
    """One Project 2 email, every model call added up. Each call re-sends the system prompt and tool definitions
    (``stable_prefix_chars``), the email, and everything returned so far: policy passages count as context, other
    tool results and the model's earlier tool calls as history."""
    native = record.get("native") or {}
    split = Split(app="guest-request-agent", case_id=str(record["case_id"]), prop=str(native.get("property", "")))
    split.calls = int(record.get("api_calls") or 0)
    if split.calls == 0:
        return split
    email = native.get("email") or {}
    email_chars = len(f"From: {email.get('name', '')} <{email.get('from', '')}>\nSubject: {email.get('subject', '')}")
    email_chars += len(str(email.get("body", ""))) + len("<guest_email></guest_email>")
    sources = list(native.get("sources") or [])
    steps = list(native.get("steps") or [])
    context = history = 0.0
    totals = {"system": 0.0, "context": 0.0, "history": 0.0, "question": 0.0}
    tool_index = 0
    for step in steps:
        kind = step.get("kind")
        if kind == "tool":
            result = sources[tool_index] if tool_index < len(sources) else ""
            tool_index += 1
            if step.get("tool") == "search_policy":
                context += len(result)
            else:
                history += len(result)
            history += len(json.dumps(step.get("args") or {}))  # the model's own tool call, sent back next turn
        elif kind == "model":
            totals["system"] += stable_prefix_chars
            totals["question"] += email_chars
            totals["context"] += context
            totals["history"] += history
    calls_seen = sum(1 for step in steps if step.get("kind") == "model")
    for _ in range(max(0, split.calls - calls_seen)):  # a retry call not listed as a step: same prompt again
        totals["system"] += stable_prefix_chars
        totals["question"] += email_chars
        totals["context"] += context
        totals["history"] += history
    tokens = scale(totals, float(record["tokens_in"]))
    split.system, split.context, split.history, split.question = (
        tokens["system"],
        tokens["context"],
        tokens["history"],
        tokens["question"],
    )
    split.output = float(record["tokens_out"])
    per_call_prefix = stable_prefix_chars * (float(record["tokens_in"]) / sum(totals.values()))
    split.extra = {"stable_prefix_tokens_per_call": per_call_prefix}
    return split


def select_requests(p1: Sequence[Split], p2: Sequence[Split], total: int = 200) -> tuple[list[Split], list[Split], int]:
    """Registration 001: all Project 1 cases, then Project 2 emails in file order until the model calls reach
    ``total``. Returns the Project 1 rows, the Project 2 rows and the number of model calls."""
    calls = sum(s.calls for s in p1)
    chosen: list[Split] = []
    for email in p2:
        if calls >= total:
            break
        chosen.append(email)
        calls += email.calls
    return list(p1), chosen, calls


@dataclass(frozen=True)
class Breakdown:
    requests: int  # model calls
    tokens: dict[str, float]  # average per request (model call)
    cost_per_1000_usd: float


def breakdown(rows: Iterable[Split]) -> Breakdown:
    rows = list(rows)
    calls = sum(s.calls for s in rows)
    if calls == 0:
        return Breakdown(0, {part: 0.0 for part in PARTS}, 0.0)
    tokens = {part: sum(getattr(s, part) for s in rows) / calls for part in PARTS}
    cost = sum(s.cost_usd() for s in rows) / calls * 1000
    return Breakdown(calls, tokens, cost)


# --- levers (offline estimates) --------------------------------------------------------------------------------


def cache_hit_probability(requests_per_hour: float, ttl_minutes: float = 5.0) -> float:
    """Chance a request finds a warm prompt cache: another request with the same prefix in the last TTL minutes
    (Poisson arrivals). Each read refreshes the 5-minute TTL."""
    return 1.0 - math.exp(-requests_per_hour * ttl_minutes / 60.0)


def prompt_cache_saving_usd(prefix_tokens: float, hit: float) -> float:
    """Saving per call: hits read the prefix at 0.1x; misses write it at 1.25x. Zero below the minimum length."""
    if prefix_tokens < MIN_CACHEABLE_TOKENS:
        return 0.0
    per_token = hit * (PRICE_IN - PRICE_CACHE_READ) - (1 - hit) * (PRICE_CACHE_WRITE - PRICE_IN)
    return prefix_tokens * per_token / 1_000_000


def answer_cache_saving_share(repeat_rate: float) -> float:
    """An exact-match hit costs nothing at the model, so the saving share equals the share of requests that hit."""
    return max(0.0, min(1.0, repeat_rate))


def trim_retrieved(
    retrieved: Sequence[Mapping[str, Any]], k: int | None = None, max_chars: int | None = None
) -> list[dict[str, Any]]:
    """Context trimming: keep the first ``k`` passages, and/or cut each passage to ``max_chars``."""
    kept = [dict(passage) for passage in (retrieved[:k] if k is not None else retrieved)]
    if max_chars is not None:
        for passage in kept:
            passage["text"] = str(passage.get("text", ""))[:max_chars]
    return kept


def context_chars(retrieved: Sequence[Mapping[str, Any]]) -> int:
    chunks = [{**c, "property": property_of(str(c["source"]))} for c in retrieved]
    return len("Sources:\n" + p1_prompt.format_sources(chunks))
