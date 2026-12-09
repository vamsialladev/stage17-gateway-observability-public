# Registration 006: the final Part B load test on a GitHub-hosted runner

> Stage 17, simulated hotel group, synthetic data. Written 2026-12-09, after two final attempts on the laptop were
> not valid and **before** any run under this registration. It amends where and how the final run of registrations
> 001 and 002 is done; it does not change their workload, levels or targets, and it replaces nothing: both invalid
> laptop records stay published as measured. SHA-256 pinned in `prereg/pins.sha256`.

## Why

The final run needs a machine that stays idle for about four minutes. The owner's laptop could not: the first
attempt ran at 100% CPU; the second started at 16% and was stopped by its own CPU watch during peak, when load from
other programs came back (owner's decision, 2026-12-09: stop retrying on the laptop).

## Where

- A **GitHub-hosted runner** (`ubuntu-24.04`), started by hand (`workflow_dispatch`) from a **public** repository
  that holds a snapshot of this stage's load-test code, so the run uses free public-repository minutes. The
  snapshot is exported through a pull request: no force-push, gitleaks clean, no secrets, no `.env`.
- **Mock model only.** No API key exists in that repository or its workflow; `AIP_PROVIDER_MODE=mock`. No spend.
- The record names the repository, the commit, the workflow run and the runner's CPU model and logical CPU count.
  A hosted runner's hardware varies between runs, so the result describes that runner, not the laptop and not
  production.

## What stays the same

- Workload, levels (low 1/s, peak 5/s, 3x peak 15/s), seeds, 5 s warm-up and 60 s scored window, mock latency
  (0.9 s + up to 1.2 s): registration 001.
- Admission settings: the shipped ones (16 in flight, queue of 20, 2.0 s maximum wait, hard deadline):
  registration 002, arm R2, `python scripts/load_test.py --final`.
- Targets B1-B6 and how they are read (B2 strict: a `queue_timeout` counts as an error): registration 001.

## The "outside load" guard, adapted to the runner

- **Start check:** total CPU busy share, from `/proc/stat`, sampled 3 times 2 s apart; the run does not start if
  the average is above **25%**.
- **During the run:** every 5 s, total CPU busy share (`/proc/stat`) and the load test's own share (this process
  and every process it started, from `/proc/<pid>/stat`). Everything else is "outside". Outside above **25%** in
  **two samples in a row** stops the run; it is then recorded as not valid (decision 42). The runner's own agent
  counts as outside.
- One attempt per dispatch. If an attempt is not valid, it is published as not valid with its record, and at most
  **two more** dispatches are made; after three invalid attempts the final numbers stay "not measured" and the
  provisional numbers stand.

## Expectations, stated so they can be wrong

- The start check and the watch pass on an idle runner (outside load under 10%).
- Low and peak meet B1-B6. At 3x peak, `queue_full` refusals are 25-40% of requests and B2 (strict) may still miss
  if any `queue_timeout` remains above 0.1%, as in the provisional run of registration 002.

## What gets published

The generated report and raw rows (no message text), the console output and the runner facts, copied into this
repository's `docs/results/` and `results/loadtest/` with the workflow run's link, whatever the result. Every
number is reported as measured on that runner.
