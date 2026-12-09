"""Part B load test: the same workload at low, peak and 3x peak against the gateway, as registered.

    python scripts/load_test.py                       # all three levels, about 4 minutes
    python scripts/load_test.py --levels low --scored 10 --warmup 2   # a quick smoke run (not a result)

The gateway runs in its own process (uvicorn on 127.0.0.1:17080), with mock providers that sleep their simulated
latency (0.9 s + up to 1.2 s). No network beyond localhost, no model, no spend. Tenant keys are generated per run
and never written down.

Every number this produces on a shared laptop is PROVISIONAL (other sessions run at the same time). Results go to
results/loadtest/<stamp>.json (raw rows, no message text) and docs/results/part-b-load-test.md.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import random
import secrets
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from aiplatform import loadtest as lt  # noqa: E402
from aiplatform.workflows import p1_prompt, search  # noqa: E402

PORT = 17080
TENANTS = ("knowledge-assistant", "guest-request-agent", "loyalty-support")
USERS = 40
QUESTIONS = (
    "Can a guest bring a dog?",
    "What time is check-out?",
    "Is there a resort fee?",
    "How much is parking?",
    "Is breakfast included?",
    "When does the pool open?",
    "Can a guest get a late check-out?",
    "What is the cancellation policy?",
    "Is there a shuttle to the airport?",
    "What should staff do if a guest reports smoke?",
)
PROPERTIES = ("beach-resort", "mountain-lodge")


def bodies() -> list[dict[str, Any]]:
    """The same 20 request bodies at every level: Project 1's prompt with the passages its search returns."""
    out = []
    for prop in PROPERTIES:
        for question in QUESTIONS:
            chunks = search.search(question, prop, 5)
            if not chunks:
                continue
            out.append(
                {
                    "model": "assistant-default",
                    "messages": [
                        {"role": "system", "content": p1_prompt.system_prompt(prop)},
                        {"role": "user", "content": p1_prompt.user_prompt(question, chunks)},
                    ],
                    "max_tokens": 1000,
                    "prompt_version": "p1-answer@1",
                }
            )
    return out


def load_samples(n: int = 3, gap_s: int = 2) -> list[float | None]:
    """Total CPU load, in percent, ``n`` times ``gap_s`` apart; [None] if it cannot be read (no extra dependency)."""
    try:
        if sys.platform == "win32":
            script = (
                f"1..{n} | ForEach-Object {{ (Get-CimInstance Win32_Processor | "
                f"Measure-Object -Property LoadPercentage -Average).Average; Start-Sleep -Seconds {gap_s} }}"
            )
            out = subprocess.run(
                ["powershell", "-NoProfile", "-Command", script],
                capture_output=True, text=True, timeout=120, check=True,
            ).stdout  # fmt: skip
            return [float(line) for line in out.split()]
        samples: list[float | None] = []
        for _ in range(n):
            before = system_times()
            time.sleep(gap_s)
            after = system_times()
            if before is not None and after is not None:  # Linux: busy share over the gap, from /proc/stat
                samples.append(lt.busy_pct(before, after))
            else:
                samples.append(min(100.0, os.getloadavg()[0] / (os.cpu_count() or 1) * 100))
        return samples
    except (OSError, ValueError, subprocess.SubprocessError):
        return [None]


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _K32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _K32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    _K32.OpenProcess.restype = wintypes.HANDLE

    class _Entry(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", wintypes.LONG), ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260),
        ]  # fmt: skip

    def _ticks(ft: wintypes.FILETIME) -> int:
        return (int(ft.dwHighDateTime) << 32) | int(ft.dwLowDateTime)

    def system_times() -> tuple[int, int] | None:
        """(idle, idle + busy) across all CPUs since boot, in 100 ns ticks."""
        idle, kernel, user = wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME()
        if not _K32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
            return None
        return _ticks(idle), _ticks(kernel) + _ticks(user)  # kernel time includes idle time

    def tree_times() -> dict[int, int]:
        """CPU ticks used so far by this process and every process it started (the gateway and its children)."""
        snap = _K32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
        if not snap or snap == ctypes.c_void_p(-1).value:
            return {}
        parents: dict[int, int] = {}
        try:
            entry = _Entry()
            entry.dwSize = ctypes.sizeof(_Entry)
            ok = _K32.Process32FirstW(snap, ctypes.byref(entry))
            while ok:
                parents[int(entry.th32ProcessID)] = int(entry.th32ParentProcessID)
                ok = _K32.Process32NextW(snap, ctypes.byref(entry))
        finally:
            _K32.CloseHandle(snap)
        tree, grew = {os.getpid()}, True
        while grew:
            more = {pid for pid, parent in parents.items() if parent in tree and pid not in tree and pid != parent}
            tree |= more
            grew = bool(more)
        out: dict[int, int] = {}
        for pid in tree:
            handle = _K32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
            if not handle:
                continue
            try:
                times = [wintypes.FILETIME() for _ in range(4)]
                if _K32.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
                    out[pid] = _ticks(times[2]) + _ticks(times[3])
            finally:
                _K32.CloseHandle(handle)
        return out

elif sys.platform.startswith("linux"):  # a GitHub-hosted runner (registration 006)

    def system_times() -> tuple[int, int] | None:
        """(idle, idle + busy) across all CPUs since boot, in clock ticks, from /proc/stat."""
        try:
            return lt.parse_proc_stat(Path("/proc/stat").read_text(encoding="ascii"))
        except (OSError, ValueError):
            return None

    def tree_times() -> dict[int, int]:
        """CPU ticks used so far by this process and every process it started, from /proc/<pid>/stat."""
        stats: dict[int, tuple[int, int]] = {}
        for entry in Path("/proc").iterdir():
            if not entry.name.isdigit():
                continue
            try:
                parsed = lt.parse_pid_stat((entry / "stat").read_text(encoding="utf-8", errors="replace"))
            except (OSError, ValueError):
                continue  # the process ended while we looked
            if parsed is not None:
                stats[int(entry.name)] = parsed
        tree, grew = {os.getpid()}, True
        while grew:
            more = {pid for pid, (parent, _) in stats.items() if parent in tree and pid not in tree}
            tree |= more
            grew = bool(more)
        return {pid: stats[pid][1] for pid in tree if pid in stats}

else:

    def system_times() -> tuple[int, int] | None:
        return None  # no watch on this system: every sample is unknown and never stops a run

    def tree_times() -> dict[int, int]:
        return {}


def cpu_model() -> str:
    """The processor's name, for the record (a hosted runner's hardware varies from run to run)."""
    try:
        if sys.platform.startswith("linux"):
            for line in Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace").splitlines():
                if line.lower().startswith("model name"):
                    return line.split(":", 1)[1].strip()
        if sys.platform == "win32":
            query = "(Get-CimInstance Win32_Processor | Select-Object -First 1).Name"
            out = subprocess.run(
                ["powershell", "-NoProfile", "-Command", query],
                capture_output=True, text=True, timeout=60, check=True,
            ).stdout  # fmt: skip
            return out.strip() or platform.processor()
    except (OSError, subprocess.SubprocessError):
        pass
    return platform.processor() or "unknown"


class CpuWatch:
    """Every ``lt.CPU_WATCH_S`` during a final run: total CPU, the load test's own share (this process tree) and the
    rest. Sets ``over`` when ``lt.others_over_limit`` says the rest stayed above the limit (decision 42)."""

    def __init__(self, interval: float = lt.CPU_WATCH_S) -> None:
        self.interval = interval
        self.level = ""
        self.samples: list[dict[str, Any]] = []
        self.over = threading.Event()
        self._done = threading.Event()
        self._began = time.monotonic()
        self._system = system_times()
        self._tree = tree_times()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def start(self) -> CpuWatch:
        self._thread.start()
        return self

    def stop(self) -> None:
        self._done.set()
        self._thread.join(self.interval + 10)

    def _loop(self) -> None:
        while not self._done.wait(self.interval):
            self.samples.append(self.sample())
            if lt.others_over_limit(self.samples):
                self.over.set()

    def sample(self) -> dict[str, Any]:
        now_system, now_tree = system_times(), tree_times()
        row: dict[str, Any] = {"t_s": round(time.monotonic() - self._began, 1), "level": self.level}
        if now_system is None or self._system is None or now_system[1] <= self._system[1]:
            row.update(total_pct=None, own_pct=None, others_pct=None)
        else:
            all_ticks = now_system[1] - self._system[1]
            busy = all_ticks - (now_system[0] - self._system[0])
            own = sum(max(0, t - self._tree.get(pid, 0)) for pid, t in now_tree.items())  # new processes start at 0
            total = 100.0 * busy / all_ticks
            mine = min(total, 100.0 * own / all_ticks)
            row.update(total_pct=round(total, 1), own_pct=round(mine, 1), others_pct=round(total - mine, 1))
        self._system, self._tree = now_system, now_tree
        return row


def start_gateway(keys: dict[str, str], queue: int = 32) -> subprocess.Popen[bytes]:
    env = {
        **os.environ,
        "AIP_PROVIDER_MODE": "mock",
        "AIP_MOCK_SLEEP": "1",
        "AIP_MAX_QUEUE": str(queue),
        "AIP_TENANTS_FILE": str(ROOT / "config" / "loadtest_tenants.toml"),
        **{f"AIP_KEY_{name.upper().replace('-', '_')}": key for name, key in keys.items()},
    }
    command = [
        sys.executable, "-m", "uvicorn", "aiplatform.app:create", "--factory", "--app-dir", "src",
        "--host", "127.0.0.1", "--port", str(PORT), "--log-level", "warning", "--no-access-log",
    ]  # fmt: skip
    process = subprocess.Popen(command, cwd=ROOT, env=env)
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        try:
            if httpx.get(f"http://127.0.0.1:{PORT}/healthz", timeout=1).status_code == 200:
                return process
        except httpx.HTTPError:
            time.sleep(0.2)
    process.terminate()
    raise RuntimeError("the gateway did not start on port 17080")


def run_level(
    level: str,
    rate: float,
    warmup: float,
    scored: float,
    keys: dict[str, str],
    seed: int,
    stop: threading.Event | None = None,
) -> dict[str, Any]:
    payloads = bodies()
    times = lt.arrivals(rate, warmup + scored, seed)
    rng = random.Random(seed + 1)
    plan = [
        (at, TENANTS[n % len(TENANTS)], f"u-{rng.randrange(USERS)}", payloads[rng.randrange(len(payloads))])
        for n, at in enumerate(times)
    ]
    rows: list[dict[str, Any]] = []
    lock = threading.Lock()
    client = httpx.Client(
        base_url=f"http://127.0.0.1:{PORT}",
        timeout=30.0,
        limits=httpx.Limits(max_connections=400, max_keepalive_connections=400),
    )

    def send(at: float, tenant: str, user: str, body: dict[str, Any]) -> None:
        started = time.perf_counter()
        status: int | None = None
        parsed: dict[str, Any] | None = None
        headers: dict[str, str] = {}
        try:
            response = client.post(
                "/v1/chat/completions",
                json=body,
                headers={"Authorization": f"Bearer {keys[tenant]}", "X-End-User": user},
            )
            status, headers = response.status_code, dict(response.headers)
            parsed = response.json()
        except (httpx.HTTPError, ValueError):
            pass
        latency = time.perf_counter() - started
        kind = lt.classify(status, parsed, headers)
        wait_ms = headers.get("x-queue-wait-ms")
        usage = (parsed or {}).get("usage") or {}
        row = {
            "at_s": round(at, 3),
            "tenant": tenant,
            "status": status,
            "kind": kind,
            "code": ((parsed or {}).get("error") or {}).get("code"),
            "latency_s": round(latency, 4),
            "queue_wait_s": round(float(wait_ms) / 1000.0, 4) if wait_ms else None,
            "cost_micro_usd": usage.get("cost_micro_usd"),
            "input_tokens": usage.get("input_tokens"),
            "output_tokens": usage.get("output_tokens"),
            "trace_id": headers.get("x-trace-id"),
        }
        with lock:
            rows.append(row)

    began = time.perf_counter()
    with ThreadPoolExecutor(max_workers=300) as pool:
        for at, tenant, user, body in plan:
            if stop is not None and stop.is_set():
                break  # the CPU watch made the run invalid: send nothing more
            delay = at - (time.perf_counter() - began)
            if delay > 0:
                time.sleep(delay)
            pool.submit(send, at, tenant, user, body)
    client.close()
    scored_rows = [row for row in rows if row["at_s"] >= warmup]
    summary = lt.summarize(level, rate, scored_rows, scored)
    return {"summary": asdict(summary), "rows": sorted(rows, key=lambda row: row["at_s"])}


def fmt(value: Any, kind: str) -> str:
    if value is None:
        return "n/a"
    if kind == "pct":
        return f"{value:.1%}"
    if kind == "pct0":  # already in percent
        return f"{value:.0f}%"
    if kind == "s":
        return f"{value:.2f} s"
    if kind == "usd":
        return f"${value:.4f}"
    return str(value)


def cpu_lines(samples: list[dict[str, Any]], levels: list[dict[str, Any]]) -> list[str]:
    """The CPU watch per level: total, the load test's own share (this process tree), and everything else."""
    lines = [
        f"CPU during the run, sampled every {lt.CPU_WATCH_S:g} s (rule: everything outside the load test above "
        f"{lt.FREE_LOAD_PCT:.0f}% in {lt.CPU_OVER_SAMPLES} samples in a row makes the run invalid):",
        "",
        "| Level | Samples | Total avg / max | Load test avg / max | Outside avg / max |",
        "|---|---:|---:|---:|---:|",
    ]
    for s in levels:
        rows = [r for r in samples if r.get("level") == s["level"]]
        cells = []
        for key in ("total_pct", "own_pct", "others_pct"):
            avg, top = lt.cpu_summary(rows, key)
            cells.append(f"{fmt(avg, 'pct0')} / {fmt(top, 'pct0')}")
        lines.append(f"| {s['level']} | {len(rows)} | " + " | ".join(cells) + " |")
    return lines


def report(results: dict[str, Any], meta: dict[str, Any]) -> str:
    levels = [results[name]["summary"] for name in results]
    if meta["provisional"]:
        title = "# Part B load test" + (f", arm {meta['arm']}" if meta["arm"] else "") + " (PROVISIONAL)"
        status = [
            f"Run {meta['stamp']} by `python scripts/load_test.py`. **Provisional:** other sessions shared this laptop",
            "while it ran, so latency and throughput will be re-measured when the machine is free (integration item).",
        ]
    else:
        before, after = meta.get("cpu_load_before_pct"), meta.get("cpu_load_after_pct")
        if meta.get("valid") is False:
            title = "# Part B load test: final attempt, NOT VALID"
            verdict = (
                f"**Not valid:** CPU used outside the load test went above {lt.FREE_LOAD_PCT:.0f}% during "
                f"{meta['stopped_during']}, so the run stopped there. Kept as a record; the provisional numbers stand."
            )
        else:
            title = "# Part B load test: FINAL"
            verdict = "These are the final numbers; the earlier runs stay as provisional records."
        status = [
            f"Run {meta['stamp']} by `python scripts/load_test.py --final`"
            + (
                f" on {meta['host']} (registration 006)."
                if meta.get("host", "laptop") != "laptop"
                else ", after the owner said the machine was free."
            ),
            f"Total CPU load measured by the script: {fmt(before, 'pct0')} before (start limit"
            f" {lt.FREE_LOAD_PCT:.0f}%), {fmt(after, 'pct0')} after. {verdict}",
            "",
            *cpu_lines(meta.get("cpu_watch") or [], levels),
        ]
    lines = [
        title,
        "",
        *status,
        "",
        f"Registration: `prereg/{meta['registration']}`. Workload as registered in",
        "`prereg/registration-001-targets.md`: mock providers that sleep 0.9 s + up to 1.2 s",
        "per call, open-loop Poisson arrivals, three apps, 40 end users, the same 20 request bodies (Project 1's",
        f"prompt with retrieved passages) at every level, {meta['warmup_s']:g} s warm-up then {meta['scored_s']:g} s",
        f"scored. Admission: 16 in flight, queue of {meta['queue']}, 2.0 s maximum wait"
        + (", deadline re-checked on every wake-up" if meta["arm"] else "")
        + ". Costs are **simulated**: mock token counts at Claude Haiku 5.5 list prices.",
        "",
        f"Machine: {meta['machine']}"
        + (f"; CPU {meta['cpu_model']}" if meta.get("cpu_model") else "")
        + (f"; host {meta['host']}" if meta.get("host") and meta.get("host") != "laptop" else "")
        + f". Gateway: one uvicorn worker on 127.0.0.1:{PORT}.",
        "",
        "## Results",
        "",
        "| Measure | " + " | ".join(f"{s['level']} ({s['rate_per_s']:g}/s)" for s in levels) + " |",
        "|---|" + "---:|" * len(levels),
        "| Sent (scored) | " + " | ".join(str(s["sent"]) for s in levels) + " |",
        "| Answered | " + " | ".join(str(s["counts"][lt.ANSWERED]) for s in levels) + " |",
        "| Throughput (answered/s) | " + " | ".join(f"{s['throughput_per_s']:.2f}" for s in levels) + " |",
        "| p50 latency | " + " | ".join(fmt(s["p50_latency_s"], "s") for s in levels) + " |",
        "| p95 latency | " + " | ".join(fmt(s["p95_latency_s"], "s") for s in levels) + " |",
        "| p95 queue wait | " + " | ".join(fmt(s["p95_queue_wait_s"], "s") for s in levels) + " |",
        "| Max queue wait | " + " | ".join(fmt(s["max_queue_wait_s"], "s") for s in levels) + " |",
        "| Refused: queue full (503) | " + " | ".join(
            f"{s['counts'][lt.QUEUE_FULL]} ({s['queue_full_share']:.1%})" for s in levels) + " |",
        "| Refused: queue timeout (503) | " + " | ".join(
            f"{s['counts'][lt.QUEUE_TIMEOUT]} ({s['queue_timeout_share']:.1%})" for s in levels) + " |",
        "| Refused: per-user limit (429) | " + " | ".join(str(s["counts"][lt.USER_LIMITED]) for s in levels) + " |",
        "| Errors (B2, strict) | " + " | ".join(f"{s['error_rate']:.2%}" for s in levels) + " |",
        "| Silent drops | " + " | ".join(str(s["counts"][lt.SILENT]) for s in levels) + " |",
        "| Cost per 1,000 answered (simulated) | " + " | ".join(fmt(s["cost_per_1000_usd"], "usd") for s in levels)
        + " |",
        "",
        "## Against the registered targets",
        "",
        "| Level | Check | Target | Measured | Verdict |",
        "|---|---|---:|---:|---|",
    ]  # fmt: skip
    for s in levels:
        for key, check in s["checks"].items():
            unit = "pct" if "share" in key or "rate" in key else ("s" if key.endswith("_s") else "n")
            target = "none" if check["target"] is None else fmt(check["target"], unit)
            lines.append(
                f"| {s['level']} | {key.split('_')[0]} {check['measure']} | {target} | "
                f"{fmt(check['value'], unit)} | {check['verdict']} |"
            )
    lines += [
        "",
        "B2 is read strictly: a `queue_timeout` 503 counts as an error, because the registration names only",
        '"queue full" as a deliberate 5xx. Both carry `Retry-After` and a message that says to retry.',
        "",
        f"Raw rows (no message text): `{meta['raw']}`.",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--levels", nargs="+", default=list(lt.LEVELS), choices=list(lt.LEVELS))
    parser.add_argument("--warmup", type=float, default=lt.WARMUP_S)
    parser.add_argument("--scored", type=float, default=lt.SCORED_S)
    parser.add_argument("--seed", type=int, default=17)
    parser.add_argument("--no-report", action="store_true", help="do not write the markdown report")
    parser.add_argument("--queue", type=int, default=32, help="admission queue length (registered: 32; R2: 20)")
    parser.add_argument("--arm", default="", help="registration-002 arm name (R1, R2); empty = registration 001")
    parser.add_argument(
        "--final", action="store_true", help="the final run on a free machine: shipped queue (20), not provisional"
    )
    args = parser.parse_args(argv)
    if args.final:
        if args.arm or args.no_report:
            parser.error("--final is a full, reported run: no --arm, no --no-report")
        args.arm = "final"
        if "--queue" not in (argv if argv is not None else sys.argv[1:]):
            args.queue = 20  # the shipped default, chosen by registration 002's rule (decision 15)

    load_before = None
    if args.final:
        free, load_before = lt.machine_free(load_samples())
        if not free:
            shown = "unknown" if load_before is None else f"{load_before:.0f}%"
            print(
                f"not started: CPU load {shown} (a final run needs {lt.FREE_LOAD_PCT:.0f}% or less). "
                "Close other heavy work and try again.",
                file=sys.stderr,
            )
            return 2
    stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H%M%SZ")
    keys = {name: secrets.token_urlsafe(24) for name in (*TENANTS, "platform-admin")}
    search.search("warm up the index", "beach-resort", 1)
    results: dict[str, Any] = {}
    watch = CpuWatch().start() if args.final else None
    stopped_at = ""
    for n, level in enumerate(args.levels):
        if watch is not None:
            watch.level = level
        gateway = start_gateway(keys, args.queue)  # a fresh gateway per level: no state carried between levels
        try:
            rate = lt.LEVELS[level]
            print(f"{level}: {rate:g}/s for {args.warmup + args.scored:g} s ...", flush=True)
            stop = watch.over if watch is not None else None
            results[level] = run_level(level, rate, args.warmup, args.scored, keys, args.seed + n, stop)
            s = results[level]["summary"]
            print(f"  answered {s['counts'][lt.ANSWERED]}/{s['sent']}, p95 {fmt(s['p95_latency_s'], 's')}", flush=True)
        finally:
            gateway.terminate()
            gateway.wait(10)
        if watch is not None and watch.over.is_set():
            stopped_at = level
            print(f"STOPPED during {level}: CPU used outside the load test went above the limit", file=sys.stderr)
            break
    if watch is not None:
        watch.stop()
    invalid = bool(stopped_at)
    if invalid:
        args.arm = "final-invalid"
    meta = {
        "stamp": stamp,
        "warmup_s": args.warmup,
        "scored_s": args.scored,
        "seed": args.seed,
        "machine": f"{platform.system()} {platform.release()}, {os.cpu_count()} logical CPUs, "
        f"Python {platform.python_version()}",
        "cpu_model": cpu_model() if args.final else None,
        "host": os.environ.get("AIP_LOADTEST_HOST", "laptop"),
        "provisional": not args.final,
        "cpu_load_before_pct": load_before,
        "cpu_load_after_pct": lt.machine_free(load_samples())[1] if args.final else None,
        "cpu_watch": watch.samples if watch is not None else None,
        "cpu_limit_pct": lt.FREE_LOAD_PCT,
        "valid": not invalid if args.final else None,
        "stopped_during": stopped_at or None,
        "queue": args.queue,
        "arm": args.arm,
        "registration": "registration-001-targets.md" if not args.arm else "registration-002-partB-retest.md",
        # A run that writes no report is a smoke run: its rows go to the git-ignored results/tmp/.
        "raw": f"results/{'tmp' if args.no_report else 'loadtest'}/{stamp}{'-' + args.arm if args.arm else ''}.json",
    }
    raw = ROOT / meta["raw"]
    raw.parent.mkdir(parents=True, exist_ok=True)
    raw.write_text(json.dumps({"meta": meta, "levels": results}, indent=1), encoding="utf-8", newline="\n")
    if not args.no_report:
        name = f"part-b-load-test-{args.arm.lower()}.md" if args.arm else "part-b-load-test.md"
        if invalid:  # every invalid attempt keeps its own record
            name = f"part-b-load-test-final-invalid-{stamp}.md"
        out = ROOT / "docs" / "results" / name
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(report(results, meta), encoding="utf-8", newline="\n")
        print(f"wrote {out.relative_to(ROOT)} and {meta['raw']}")
    return 3 if invalid else 0  # an invalid final run is a failed job, with its record kept


if __name__ == "__main__":
    raise SystemExit(main())
