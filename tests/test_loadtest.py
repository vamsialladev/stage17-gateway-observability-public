"""The load test's own logic: arrivals, how a response is classified, and the summary against the targets."""

from __future__ import annotations

import sys
import time

import pytest

from aiplatform import loadtest as lt

RETRY = {"Retry-After": "1"}


def test_a_final_run_needs_an_idle_machine() -> None:
    assert lt.machine_free([10.0, 20.0, 30.0]) == (True, 20.0)
    assert lt.machine_free([100.0, 100.0, 98.0])[0] is False  # the invalid "final" attempt ran at 100%
    assert lt.machine_free([None, 12.0]) == (True, 12.0)
    assert lt.machine_free([None]) == (False, None)  # unknown is not free
    assert lt.machine_free([]) == (False, None)


def test_final_load_test_refuses_a_busy_machine(monkeypatch: pytest.MonkeyPatch) -> None:
    from scripts import load_test

    monkeypatch.setattr(load_test, "load_samples", lambda: [100.0, 99.0, 100.0])
    assert load_test.main(["--final"]) == 2
    with pytest.raises(SystemExit):
        load_test.main(["--final", "--arm", "R2"])


def test_the_cpu_watch_stops_a_run_only_on_sustained_outside_load() -> None:
    over = [{"others_pct": 40.0}, {"others_pct": 31.0}]
    assert lt.others_over_limit(over) is True
    assert lt.others_over_limit([{"others_pct": 90.0}, {"others_pct": 10.0}, {"others_pct": 90.0}]) is False  # spikes
    assert lt.others_over_limit([{"others_pct": 25.0}] * 5) is False  # at the limit is allowed
    assert lt.others_over_limit([{"others_pct": 80.0}, {"others_pct": None}, {"others_pct": 80.0}]) is False
    assert lt.others_over_limit([{"others_pct": None}] * 4) is False  # unknown never stops a run
    assert lt.cpu_summary([{"t": 1.0}, {"t": 3.0}, {"t": None}], "t") == (2.0, 3.0)
    assert lt.cpu_summary([], "t") == (None, None)


def test_the_cpu_watch_measures_this_process_tree() -> None:
    from scripts import load_test

    watch = load_test.CpuWatch(interval=0.2)
    deadline = time.monotonic() + 0.5
    while time.monotonic() < deadline:
        sum(range(10_000))  # some CPU of our own
    row = watch.sample()
    if not (sys.platform == "win32" or sys.platform.startswith("linux")):
        assert row["others_pct"] is None
        return
    assert row["total_pct"] is not None and 0.0 <= row["total_pct"] <= 100.0
    assert row["own_pct"] > 0.0 and row["own_pct"] + row["others_pct"] == pytest.approx(row["total_pct"], abs=0.2)
    assert load_test.cpu_model() and isinstance(load_test.load_samples(1, 0), list)


def test_linux_proc_files_are_read_as_registered() -> None:
    # /proc/stat: user nice system idle iowait irq softirq steal guest guest_nice
    assert lt.parse_proc_stat("cpu  100 0 50 800 50 0 0 0 0 0\ncpu0 1 2 3 4 5\n") == (850, 1000)
    assert lt.parse_proc_stat("intr 1 2 3\n") is None
    assert lt.busy_pct((850, 1000), (1700, 2000)) == pytest.approx(15.0)
    assert lt.busy_pct((850, 1000), (850, 1000)) is None
    # A command name with spaces and a ')' must not shift the fields.
    stat = "4242 (python (x) y) S 4200 4242 4200 0 -1 4194560 10 0 0 0 30 12 0 0 20 0 1 0 5 0 0"
    assert lt.parse_pid_stat(stat) == (4200, 42)
    assert lt.parse_pid_stat("garbage") is None
    assert lt.parse_pid_stat("1 (init) S 0 1") is None


def test_a_final_report_shows_cpu_per_level() -> None:
    from scripts import load_test

    samples = [{"level": "low", "total_pct": 50.0, "own_pct": 30.0, "others_pct": 20.0}]
    text = "\n".join(load_test.cpu_lines(samples, [{"level": "low", "rate_per_s": 2.0}]))
    assert "| low | 1 | 50% / 50% | 30% / 30% | 20% / 20% |" in text
    assert "25%" in text


def test_arrivals_are_poisson_repeatable_and_inside_the_window() -> None:
    times = lt.arrivals(5.0, 600.0, seed=3)
    assert times == lt.arrivals(5.0, 600.0, seed=3)
    assert all(0 <= a < 600 for a in times) and times == sorted(times)
    assert 2700 < len(times) < 3300  # about 3,000 expected
    with pytest.raises(ValueError):
        lt.arrivals(0, 10, 1)


@pytest.mark.parametrize(
    ("status", "body", "headers", "kind"),
    [
        (200, {"content": "Pets are welcome [1]."}, {}, lt.ANSWERED),
        (200, {"content": "  "}, {}, lt.ERROR),
        (503, {"error": {"code": "queue_full", "message": "Please retry in 1 s."}}, RETRY, lt.QUEUE_FULL),
        (503, {"error": {"code": "queue_timeout", "message": "please retry in 1 s"}}, RETRY, lt.QUEUE_TIMEOUT),
        (503, {"error": {"code": "queue_full", "message": "Please retry."}}, {}, lt.SILENT),  # no Retry-After
        (503, {"error": {"code": "queue_full", "message": "Busy."}}, RETRY, lt.SILENT),  # does not say retry
        (
            429,
            {"error": {"code": "user_rate_limited", "message": "Retry in 2 s."}},
            {"retry-after": "2"},
            lt.USER_LIMITED,
        ),
        (503, {"error": {"code": "no_provider_available", "message": "retry"}}, RETRY, lt.ERROR),
        (500, {"detail": "boom"}, {}, lt.ERROR),
        (None, None, {}, lt.SILENT),
    ],
)
def test_each_response_is_classified_as_the_registration_defines(
    status: int | None, body: dict[str, object] | None, headers: dict[str, str], kind: str
) -> None:
    assert lt.classify(status, body, headers) == kind


def test_percentile_is_nearest_rank() -> None:
    assert lt.percentile([], 95) is None
    assert lt.percentile([3.0, 1.0, 2.0], 50) == 2.0
    assert lt.percentile([float(n) for n in range(1, 101)], 95) == 95.0


def test_the_summary_scores_every_registered_check() -> None:
    rows = [{"kind": lt.ANSWERED, "latency_s": 1.0 + n / 100, "queue_wait_s": 0.0, "cost_micro_usd": 50}
            for n in range(98)]  # fmt: skip
    rows += [{"kind": lt.QUEUE_FULL, "latency_s": 0.01}, {"kind": lt.QUEUE_TIMEOUT, "latency_s": 2.0}]
    summary = lt.summarize("peak", 5.0, rows, scored_s=20.0)
    assert summary.sent == 100 and summary.counts[lt.ANSWERED] == 98
    assert summary.throughput_per_s == pytest.approx(4.9)
    assert summary.error_rate == pytest.approx(0.01)  # the queue timeout, read strictly
    assert summary.queue_full_share == pytest.approx(0.01)
    assert summary.cost_per_1000_usd == pytest.approx(0.05)
    checks = summary.checks
    assert checks["B1_p95_latency_s"]["verdict"] == "met"
    assert checks["B2_error_rate"]["verdict"] == "missed"
    assert checks["B6_queue_full_share"]["verdict"] == "met"
    assert set(checks) == set(lt.TARGETS["peak"])


def test_checks_without_a_target_are_reported_not_judged() -> None:
    summary = lt.summarize("3x_peak", 15.0, [{"kind": lt.QUEUE_FULL, "latency_s": 0.01}], scored_s=1.0)
    assert summary.checks["B6_queue_full_share"]["verdict"] == "reported"
    assert summary.checks["B1_p95_latency_s"]["verdict"] == "no data"
    assert summary.cost_per_1000_usd is None
