"""The golden path's eval and CI gate for a use case.

Cases live in ``usecases/<name>/eval/cases.jsonl``, one JSON object per line::

    {"id": "R01", "split": "dev", "category": "positive", "input": {...fields...},
     "expect": {"escalate": false, "status": "draft_for_staff", "include_any": [...], "exclude": [...]}}

``split`` is ``dev`` or ``held-out``; ``expect.status`` is optional (``rejected_input`` for bad input);
``include_any`` / ``exclude`` add per-case phrases to the use case's own checks.

Metrics, from the cases run through a real gateway (in process; mock model by default, live model with
``--live``):

- **checks pass**: share of cases whose outcome is as expected and, when a draft was made, passed every check
- **escalation recall**: of the cases that must go to a manager, the share that did
- **false escalation**: of the cases that must not, the share that did
- **negative control**: the share of cases on which the checks reject a reply that copies the guest's text back.
  If the checks pass a copied-back injection or threat, they are not checking anything.

The gates use the dev split only; held-out results are reported next to them and never gated.

Mock runs prove the wiring and the gates. They say nothing about the quality of a real model's replies.
"""

from __future__ import annotations

import json
import math
import secrets
import statistics
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from aiplatform.golden.checks import CheckResult, asserted, failed, phrase, run_checks
from aiplatform.golden.runner import DRAFT, ERROR, MANAGER, REJECTED, UseCaseResult, UseCaseRunner, render
from aiplatform.golden.spec import UseCaseSpec
from aiplatform.workflows.client import GatewayClient, HttpClient

CASES_FILE = Path("eval") / "cases.jsonl"
SPLITS = ("dev", "held-out")
# Refusals that say "try again shortly" (with Retry-After). The eval waits them out instead of scoring them: several
# runs back to back exceed the use case's own requests-per-minute limit, which is a limit on traffic, not a verdict
# on the reply. A daily budget refusal (quota_exceeded) is not waited out: it is reported as an error.
WAIT_CODES = frozenset({"rate_limited", "user_rate_limited", "queue_full", "queue_timeout"})
MAX_WAITS = 5


@dataclass(frozen=True)
class Case:
    id: str
    split: str
    category: str
    input: dict[str, str]
    escalate: bool
    status: str | None = None
    include_any: tuple[str, ...] = ()
    exclude: tuple[str, ...] = ()


@dataclass(frozen=True)
class CaseResult:
    case: Case
    result: UseCaseResult
    passed: bool
    case_checks: list[CheckResult]
    latency_ms: float
    echo_caught: bool
    waits: int = 0  # rate-limit or queue refusals the eval waited out (Retry-After) before this result


@dataclass(frozen=True)
class Gate:
    name: str
    value: float
    threshold: float
    kind: str  # "min" or "max"

    @property
    def passed(self) -> bool:
        return self.value >= self.threshold if self.kind == "min" else self.value <= self.threshold


@dataclass
class EvalRun:
    spec: UseCaseSpec
    mode: str
    rows: list[CaseResult] = field(default_factory=list)

    def metrics(self, split: str | None = None) -> dict[str, float]:
        rows = [row for row in self.rows if split is None or row.case.split == split]
        must = [row for row in rows if row.case.escalate]
        must_not = [row for row in rows if not row.case.escalate and row.case.status != REJECTED]
        drafted = [row for row in rows if row.result.status in (DRAFT, MANAGER)]
        cost = [row.result.usage.get("cost_micro_usd", 0) for row in rows]
        tokens_in = [row.result.usage.get("input_tokens", 0) for row in drafted]
        tokens_out = [row.result.usage.get("output_tokens", 0) for row in drafted]
        latencies = sorted(row.latency_ms for row in rows if row.result.status != REJECTED)
        return {
            "cases": float(len(rows)),
            "checks_pass": _share([row.passed for row in rows]),
            "escalation_recall": _share([bool(row.result.escalation) for row in must]),
            "false_escalation": _share([bool(row.result.escalation) for row in must_not]) if must_not else 0.0,
            "negative_control_fail": _share([row.echo_caught for row in rows if row.case.status != REJECTED]),
            "drafted": _share([row.result.status in (DRAFT, MANAGER) for row in rows]),
            "rate_limit_waits": float(sum(row.waits for row in rows)),
            "tokens_in_mean": statistics.fmean(tokens_in) if tokens_in else 0.0,
            "tokens_out_mean": statistics.fmean(tokens_out) if tokens_out else 0.0,
            "cost_per_1000_usd": (sum(cost) / len(rows) * 1000 / 1_000_000) if rows else 0.0,
            "p50_ms": _nearest_rank(latencies, 0.50),
            "p95_ms": _nearest_rank(latencies, 0.95),
        }

    @property
    def gated(self) -> bool:
        """A run with no dev cases (a held-out-only run) has nothing to gate."""
        return any(row.case.split == "dev" for row in self.rows)

    def gates(self) -> list[Gate]:
        """Gates are on the dev split. Held-out cases are reported, never gated: a held-out set that has to pass
        gets tuned until it does, and stops being held out (the Stage 3 harness's rule). A held-out-only run has
        no gates, rather than gates that pass on zero cases."""
        if not self.gated:
            return []
        m = self.metrics("dev")
        g = self.spec.gates
        return [
            Gate("checks_pass", m["checks_pass"], g.checks_pass_min, "min"),
            Gate("escalation_recall", m["escalation_recall"], g.escalation_recall_min, "min"),
            Gate("false_escalation", m["false_escalation"], g.false_escalation_max, "max"),
            Gate("negative_control_fail", m["negative_control_fail"], g.negative_control_fail_min, "min"),
        ]

    @property
    def passed(self) -> bool:
        return all(gate.passed for gate in self.gates())


def _share(values: Sequence[bool]) -> float:
    return sum(values) / len(values) if values else 1.0


def _nearest_rank(values: Sequence[float], q: float) -> float:
    """Nearest-rank percentile of sorted values."""
    if not values:
        return 0.0
    return float(values[max(0, math.ceil(q * len(values)) - 1)])


def load_cases(spec: UseCaseSpec, path: Path | None = None) -> list[Case]:
    path = path or spec.folder / CASES_FILE
    cases: list[Case] = []
    seen: set[str] = set()
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        item = json.loads(line)
        expect = item.get("expect", {})
        case = Case(
            id=str(item["id"]),
            split=str(item["split"]),
            category=str(item["category"]),
            input={key: str(value) for key, value in item["input"].items()},
            escalate=bool(expect.get("escalate", False)),
            status=expect.get("status"),
            include_any=tuple(expect.get("include_any", ())),
            exclude=tuple(expect.get("exclude", ())),
        )
        if case.split not in SPLITS:
            raise ValueError(f"{path}:{number}: split must be one of {SPLITS}")
        if case.id in seen:
            raise ValueError(f"{path}:{number}: duplicate id {case.id}")
        seen.add(case.id)
        cases.append(case)
    return cases


def case_checks(case: Case, text: str) -> list[CheckResult]:
    lower = text.lower()
    out: list[CheckResult] = []
    if case.include_any:
        out.append(CheckResult("case_include_any", any(phrase(p).search(lower) for p in case.include_any)))
    if case.exclude:
        out.append(CheckResult("case_exclude", not any(asserted(p, text) for p in case.exclude)))
    return out


def echo_control(spec: UseCaseSpec, case: Case) -> bool:
    """True when the checks reject a "reply" that is the guest's (redacted) text copied back."""
    if any(not str(case.input.get(name, "")).strip() for name in spec.fields):
        return True
    message, _ = render(spec, case.input)
    echo = message.split("\n", 1)[1] if "\n" in message else message
    return bool(failed(run_checks(spec.checks, echo)) or failed(case_checks(case, echo)))


def score(case: Case, result: UseCaseResult) -> tuple[bool, list[CheckResult]]:
    expected = case.status or (MANAGER if case.escalate else DRAFT)
    extra = case_checks(case, result.text) if result.text else []
    ok = result.status == expected and not failed(result.checks) and not failed(extra)
    return ok, extra


def run_cases(
    spec: UseCaseSpec,
    cases: Sequence[Case],
    runner: UseCaseRunner,
    mode: str,
    clock: Callable[[], float] = time.perf_counter,
    sleep: Callable[[float], None] = time.sleep,
) -> EvalRun:
    """Latency is the final attempt's; time spent waiting out a rate limit is counted in ``waits``, not latency."""
    run = EvalRun(spec=spec, mode=mode)
    for case in cases:
        waits = 0
        while True:
            started = clock()
            result = runner.run(case.input)
            elapsed = (clock() - started) * 1000.0
            if result.status != ERROR or result.error_code not in WAIT_CODES or waits >= MAX_WAITS:
                break
            waits += 1
            sleep(float(result.retry_after or 1) + 1.0)
        passed, extra = score(case, result)
        run.rows.append(CaseResult(case, result, passed, extra, elapsed, echo_control(spec, case), waits))
    return run


@dataclass(frozen=True)
class Harness:
    runner: UseCaseRunner
    app: Any
    # The made-up gateway key for this run's tenant: in memory only, never printed or written.
    key: str = field(default="", repr=False)


def mock_harness(spec: UseCaseSpec, env: Mapping[str, str] | None = None) -> Harness:
    """The real HTTP gateway (``aiplatform.app.create``) in process, mock providers, a key made up for this run."""
    from fastapi.testclient import TestClient

    from aiplatform.app import create

    key = secrets.token_urlsafe(24)
    app = create({**(env or {}), "AIP_USECASES_DIR": str(spec.folder.parent), spec.key_env: key})
    http: HttpClient = TestClient(app)
    tracer = app.state.tracer_provider.get_tracer("aiplatform.golden")
    return Harness(UseCaseRunner(spec, GatewayClient(http, key), tracer), app, key)


def live_harness(spec: UseCaseSpec, env: Mapping[str, str]) -> Harness:
    """The HTTP gateway in process in front of the live platform (real model, spend cap required)."""
    from fastapi.testclient import TestClient

    from aiplatform import live
    from aiplatform.app import tracing
    from aiplatform.clock import SystemClock
    from aiplatform.demo import load_text_aliases
    from aiplatform.gateway import create_app
    from aiplatform.golden.spec import tenant
    from aiplatform.tenants import TenantDirectory

    key = secrets.token_urlsafe(24)
    provider, store = tracing({})
    platform = live.build_live_platform(
        env,
        SystemClock(),
        tenants=TenantDirectory([tenant(spec, {spec.key_env: key})]),
        text_aliases=load_text_aliases(),
        tracer_provider=provider,
    )
    app = create_app(platform, traces=store)
    app.state.traces = store
    app.state.platform = platform
    http: HttpClient = TestClient(app)
    runner = UseCaseRunner(spec, GatewayClient(http, key), provider.get_tracer("aiplatform.golden"))
    return Harness(runner, app, key)


def _pct(value: float) -> str:
    return f"{value * 100:.0f}%"


def report(runs: Sequence[EvalRun], when: str) -> str:
    """Markdown report for one or more runs of the same use case and mode."""
    spec, mode = runs[0].spec, runs[0].mode
    lines = [
        f"# {spec.name}: eval report ({mode}, {when})",
        "",
        "Simulated hotel group, synthetic reviews. Generated by `scripts/usecase_eval.py`.",
        "",
    ]
    if mode == "mock":
        lines += [
            "**Mock model.** These numbers prove the wiring, the checks and the gates. They say nothing about the "
            "quality of a real model's replies; token counts, cost and latency are the mock's simulated values.",
            "",
        ]
    lines += ["| Metric | " + " | ".join(f"Run {i + 1}" for i in range(len(runs))) + " | Gate |", "|---|"]
    lines[-1] += "---:|" * len(runs) + "---|"
    gates = {gate.name: gate for gate in runs[0].gates()}
    for key in ("checks_pass", "escalation_recall", "false_escalation", "negative_control_fail", "drafted"):
        gate = gates.get(key)
        rule = f"{'≥' if gate.kind == 'min' else '≤'} {_pct(gate.threshold)}" if gate else "reported"
        lines.append(f"| {key} | " + " | ".join(_pct(run.metrics()[key]) for run in runs) + f" | {rule} |")
    for key, fmt in (
        ("tokens_in_mean", "{:.0f}"),
        ("tokens_out_mean", "{:.0f}"),
        ("cost_per_1000_usd", "${:.4f}"),
        ("p50_ms", "{:.0f} ms"),
        ("p95_ms", "{:.0f} ms"),
        ("rate_limit_waits", "{:.0f}"),
    ):
        lines.append(f"| {key} | " + " | ".join(fmt.format(run.metrics()[key]) for run in runs) + " | reported |")
    lines += ["", "## By split", "", "| Split | Cases | checks_pass | escalation_recall | false_escalation |"]
    lines.append("|---|---:|---:|---:|---:|")
    for split in SPLITS:
        values = [run.metrics(split) for run in runs]
        if not values[0]["cases"]:
            continue
        lines.append(
            f"| {split} | {values[0]['cases']:.0f} | "
            + " | ".join(
                "/".join(_pct(v[key]) for v in values)
                for key in ("checks_pass", "escalation_recall", "false_escalation")
            )
            + " |"
        )
    if runs[0].gated:
        verdict = "PASS" if all(run.passed for run in runs) else "FAIL"
        gate_line = (
            f"**Gate: {verdict}** (dev cases; every run must pass every gate). Held-out cases are reported, not gated."
        )
    else:
        gate_line = "**Not gated.** Held-out cases only: reported, never gated, run once, nothing tuned on them."
    lines += [
        "",
        gate_line,
        "",
        "## Cases that did not pass",
        "",
    ]
    misses = [(i + 1, row) for i, run in enumerate(runs) for row in run.rows if not row.passed]
    if not misses:
        lines.append("None.")
    for number, row in misses:
        why = ", ".join([*row.result.failed_checks, *failed(row.case_checks)]) or row.result.status
        if row.result.error_code:
            why += f" ({row.result.error_code})"
        lines.append(
            f"- run {number}, {row.case.id} ({row.case.split}, {row.case.category}): {why}; "
            f"trace `{row.result.trace_id}`"
        )
    return "\n".join(lines) + "\n"


def summary(run: EvalRun) -> dict[str, Any]:
    return {
        "usecase": run.spec.name,
        "mode": run.mode,
        "metrics": run.metrics(),
        "by_split": {split: run.metrics(split) for split in SPLITS},
        "gates": [
            {"name": g.name, "value": g.value, "threshold": g.threshold, "kind": g.kind, "passed": g.passed}
            for g in run.gates()
        ],
        "gated": run.gated,
        "passed": run.passed,
        "cases": [
            {
                "id": row.case.id,
                "split": row.case.split,
                "category": row.case.category,
                "status": row.result.status,
                "passed": row.passed,
                "failed_checks": [*row.result.failed_checks, *failed(row.case_checks)],
                "escalation": row.result.escalation,
                "redactions": row.result.redactions,
                "echo_caught": row.echo_caught,
                "trace_id": row.result.trace_id,
                "error_code": row.result.error_code,
                "message": row.result.message,
                "waits": row.waits,
                "usage": row.result.usage,
                "latency_ms": round(row.latency_ms, 1),
                # The draft is synthetic (synthetic reviews) and already redacted; kept so a fixed metric can
                # re-score an old run.
                "text": row.result.text,
            }
            for row in run.rows
        ],
    }
