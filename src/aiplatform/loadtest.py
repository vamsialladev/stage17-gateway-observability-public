"""The pure parts of the Part B load test: arrivals, classification and the summary against the targets.

The script (scripts/load_test.py) does the I/O: it starts the gateway, sends the requests and writes the report.
Targets are the registered ones (prereg/registration-001-targets.md, B1-B6).
"""

from __future__ import annotations

import math
import random
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

ANSWERED = "answered"
QUEUE_FULL = "queue_full"
QUEUE_TIMEOUT = "queue_timeout"
USER_LIMITED = "user_rate_limited"
ERROR = "error"
SILENT = "silent_drop"

LEVELS: dict[str, float] = {"low": 1.0, "peak": 5.0, "3x_peak": 15.0}
WARMUP_S = 5.0
SCORED_S = 60.0
# A final run starts only on a machine this idle (average total CPU load, percent). The first "final" attempt ran at
# 100% (other sessions, a VM, video calls) and starved the gateway; its numbers are kept as an invalid record.
FREE_LOAD_PCT = 25.0


# During a final run the load test itself (this process, the gateway and their children) uses the CPU, so the watch
# limits the CPU used by everything ELSE: above FREE_LOAD_PCT in CPU_OVER_SAMPLES samples in a row (CPU_WATCH_S apart,
# so 10 s sustained) makes the run invalid and stops it (owner's rule, 2026-12-09; decision 42).
CPU_WATCH_S = 5.0
CPU_OVER_SAMPLES = 2


def others_over_limit(
    samples: Sequence[Mapping[str, Any]], limit: float = FREE_LOAD_PCT, consecutive: int = CPU_OVER_SAMPLES
) -> bool:
    """True once ``others_pct`` (CPU used outside the load test) is above ``limit`` in ``consecutive`` samples in a
    row. Unknown samples (``None``) break a streak and never trigger it."""
    streak = 0
    for sample in samples:
        others = sample.get("others_pct")
        streak = streak + 1 if others is not None and others > limit else 0
        if streak >= consecutive:
            return True
    return False


def parse_proc_stat(text: str) -> tuple[int, int] | None:
    """Linux ``/proc/stat``: (idle, idle + busy) ticks over all CPUs from the first ``cpu`` line; iowait counts as
    idle, guest time is already inside user time."""
    for line in text.splitlines():
        parts = line.split()
        if parts and parts[0] == "cpu" and len(parts) >= 5:
            values = [int(v) for v in parts[1:9]]  # user nice system idle iowait irq softirq steal
            idle = values[3] + (values[4] if len(values) > 4 else 0)
            return idle, sum(values)
    return None


def parse_pid_stat(text: str) -> tuple[int, int] | None:
    """Linux ``/proc/<pid>/stat``: (parent pid, user + system ticks). The command name may hold spaces and
    parentheses, so fields are read after the last ')'."""
    end = text.rfind(")")
    if end < 0:
        return None
    fields = text[end + 1 :].split()
    if len(fields) < 13:
        return None
    return int(fields[1]), int(fields[11]) + int(fields[12])


def busy_pct(before: tuple[int, int], after: tuple[int, int]) -> float | None:
    """Total CPU busy, percent, between two (idle, all) readings."""
    span = after[1] - before[1]
    if span <= 0:
        return None
    return 100.0 * (span - (after[0] - before[0])) / span


def cpu_summary(samples: Sequence[Mapping[str, Any]], key: str) -> tuple[float | None, float | None]:
    """(average, maximum) of ``key`` over the known samples."""
    known = [float(s[key]) for s in samples if s.get(key) is not None]
    if not known:
        return None, None
    return sum(known) / len(known), max(known)


def machine_free(samples: Sequence[float | None], limit: float = FREE_LOAD_PCT) -> tuple[bool, float | None]:
    """(free, average load). Unknown samples are skipped; with none known the machine is not called free."""
    known = [s for s in samples if s is not None]
    if not known:
        return False, None
    average = sum(known) / len(known)
    return average <= limit, average


@dataclass(frozen=True)
class Target:
    measure: str
    limit: float | None  # None: reported, no target


TARGETS: dict[str, dict[str, Target]] = {
    "low": {
        "B1_p95_latency_s": Target("p95 latency of answered requests", 2.5),
        "B2_error_rate": Target("error rate", 0.001),
        "B3_silent_drops": Target("silent drops", 0),
        "B4_max_queue_wait_s": Target("max queue wait of answered requests", 2.0),
        "B5_p95_queue_wait_s": Target("p95 queue wait of answered requests", 0.10),
        "B6_queue_full_share": Target("share refused with queue full", 0.0),
    },
    "peak": {
        "B1_p95_latency_s": Target("p95 latency of answered requests", 2.5),
        "B2_error_rate": Target("error rate", 0.001),
        "B3_silent_drops": Target("silent drops", 0),
        "B4_max_queue_wait_s": Target("max queue wait of answered requests", 2.0),
        "B5_p95_queue_wait_s": Target("p95 queue wait of answered requests", 0.10),
        "B6_queue_full_share": Target("share refused with queue full", 0.01),
    },
    "3x_peak": {
        "B1_p95_latency_s": Target("p95 latency of answered requests", 4.5),
        "B2_error_rate": Target("error rate", 0.001),
        "B3_silent_drops": Target("silent drops", 0),
        "B4_max_queue_wait_s": Target("max queue wait of answered requests", 2.0),
        "B5_p95_queue_wait_s": Target("p95 queue wait of answered requests", None),
        "B6_queue_full_share": Target("share refused with queue full (expected 20-40%)", None),
    },
}


def arrivals(rate_per_s: float, duration_s: float, seed: int) -> list[float]:
    """Open-loop Poisson arrival times in [0, duration_s)."""
    if rate_per_s <= 0:
        raise ValueError("rate must be positive")
    rng = random.Random(seed)
    times: list[float] = []
    now = rng.expovariate(rate_per_s)
    while now < duration_s:
        times.append(now)
        now += rng.expovariate(rate_per_s)
    return times


def classify(status: int | None, body: Mapping[str, Any] | None, headers: Mapping[str, str]) -> str:
    """One response, in the terms of the registration. ``status`` None means no response at all."""
    if status is None or body is None:
        return SILENT
    if status == 200:
        return ANSWERED if str(body.get("content", "")).strip() else ERROR
    error = body.get("error") if isinstance(body.get("error"), dict) else {}
    code = str((error or {}).get("code", ""))
    message = str((error or {}).get("message", "")).lower()
    refusal_ok = "retry" in message and bool(headers.get("retry-after") or headers.get("Retry-After"))
    if status == 503 and code in (QUEUE_FULL, QUEUE_TIMEOUT):
        return code if refusal_ok else SILENT
    if status == 429 and code == USER_LIMITED:
        return USER_LIMITED if refusal_ok else SILENT
    return ERROR


def percentile(values: Sequence[float], q: float) -> float | None:
    """Nearest-rank percentile (q in 0-100). None for no values."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(q / 100.0 * len(ordered)))
    return ordered[rank - 1]


@dataclass
class LevelSummary:
    level: str
    rate_per_s: float
    sent: int
    counts: dict[str, int]
    p50_latency_s: float | None
    p95_latency_s: float | None
    p95_queue_wait_s: float | None
    max_queue_wait_s: float | None
    throughput_per_s: float
    error_rate: float
    queue_full_share: float
    queue_timeout_share: float
    cost_per_1000_usd: float | None
    checks: dict[str, dict[str, Any]] = field(default_factory=dict)


def summarize(
    level: str, rate: float, records: Iterable[Mapping[str, Any]], scored_s: float = SCORED_S
) -> LevelSummary:
    """``records`` are the scored requests (sent after the warm-up): kind, latency_s, queue_wait_s, cost_micro_usd."""
    rows = list(records)
    counts = {kind: 0 for kind in (ANSWERED, QUEUE_FULL, QUEUE_TIMEOUT, USER_LIMITED, ERROR, SILENT)}
    for row in rows:
        counts[row["kind"]] += 1
    answered = [row for row in rows if row["kind"] == ANSWERED]
    latencies = [float(row["latency_s"]) for row in answered]
    waits = [float(row.get("queue_wait_s") or 0.0) for row in answered]
    sent = len(rows)
    errors = counts[ERROR] + counts[QUEUE_TIMEOUT]  # strict reading of B2: only "queue full" is a deliberate 5xx
    cost = sum(int(row.get("cost_micro_usd") or 0) for row in answered)
    summary = LevelSummary(
        level=level,
        rate_per_s=rate,
        sent=sent,
        counts=counts,
        p50_latency_s=percentile(latencies, 50),
        p95_latency_s=percentile(latencies, 95),
        p95_queue_wait_s=percentile(waits, 95),
        max_queue_wait_s=max(waits) if waits else None,
        throughput_per_s=len(answered) / scored_s,
        error_rate=errors / sent if sent else 0.0,
        queue_full_share=counts[QUEUE_FULL] / sent if sent else 0.0,
        queue_timeout_share=counts[QUEUE_TIMEOUT] / sent if sent else 0.0,
        cost_per_1000_usd=(cost / len(answered) * 1000 / 1_000_000) if answered else None,
    )
    measured = {
        "B1_p95_latency_s": summary.p95_latency_s,
        "B2_error_rate": summary.error_rate,
        "B3_silent_drops": counts[SILENT],
        "B4_max_queue_wait_s": summary.max_queue_wait_s,
        "B5_p95_queue_wait_s": summary.p95_queue_wait_s,
        "B6_queue_full_share": summary.queue_full_share,
    }
    for key, target in TARGETS.get(level, {}).items():
        value = measured[key]
        if target.limit is None:
            verdict = "reported"
        elif value is None:
            verdict = "no data"
        else:
            verdict = "met" if value <= target.limit else "missed"
        summary.checks[key] = {"measure": target.measure, "target": target.limit, "value": value, "verdict": verdict}
    return summary
