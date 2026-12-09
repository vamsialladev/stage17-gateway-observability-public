# Stage 17 load test: public snapshot

A public snapshot of the load-test code from Stage 17 (AI gateway traffic control) of a **simulated client
engagement** for a fictional hotel group with two properties, Beach Resort and Mountain Lodge. **All data is
synthetic.** The main Stage 17 repository is private; this repository holds only what the final load test needs, so
it can run on a GitHub-hosted runner.

## Why it exists

The final Part B load test needs a machine that stays idle for about four minutes. Two attempts on a shared laptop
were not valid, so the owner decided to run it on a GitHub-hosted runner instead (registration 006, written and
pinned before any run).

## What runs

- The gateway (one uvicorn worker on 127.0.0.1) with **mock model providers** that sleep a simulated latency
  (0.9 s plus up to 1.2 s). No real model, no API key, no secrets, no spend.
- Open-loop Poisson traffic from three simulated apps and 40 simulated users at **low** (1/s), **peak** (5/s) and
  **3x peak** (15/s), 5 s warm-up then 60 s scored per level.
- Admission control under test: 16 requests in flight, a queue of 20, a 2.0 s maximum queue wait.
- Targets B1-B6 from [registration 001](prereg/registration-001-targets.md); settings from
  [registration 002](prereg/registration-002-partB-retest.md); where and how from
  [registration 006](prereg/registration-006-partB-runner.md). Their SHA-256 hashes are pinned in
  [prereg/pins.sha256](prereg/pins.sha256) and checked in CI.
- A CPU guard: the run does not start if the runner's CPU is above 25%, and it stops itself if CPU used outside the
  load test stays above 25% in two 5-second samples in a row. A stopped run is recorded as not valid.

## Run it

On GitHub: Actions, "Final load test (registration 006)", Run workflow. The report, raw rows (no message text) and
console output are kept as the run's artifact.

Locally (Python 3.12):

```bash
python -m venv .venv
. .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python scripts/load_test.py --levels low --warmup 1 --scored 5 --no-report   # a quick smoke run, not a result
```

## Results

The final run's result is published in the private Stage 17 repository's records, whatever it is, with a link to
the workflow run here. Numbers describe that runner, not production.

## Limits

- A hosted runner's hardware changes between runs; the record names the CPU model and core count.
- Mock latency is simulated. This measures the gateway's admission control and overhead, not a real model.

## Author and license

Vamsi Alla. MIT license (see [LICENSE](LICENSE)). Security: [SECURITY.md](SECURITY.md). The hotel group, its apps and its documents are fictional.
