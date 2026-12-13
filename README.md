# Stage 17 load test: public snapshot

> **Case study:** [vamsialla.com/projects/gateway-observability.html](https://vamsialla.com/projects/gateway-observability.html)
> · **Results explorer (live):** [stage17-gateway-explorer.streamlit.app](https://stage17-gateway-explorer.streamlit.app/)
> (free hosting: may take about 30 s to wake).

A public snapshot of the load-test code from Stage 17 (AI gateway traffic control) of a **simulated client
engagement** for a fictional hotel group with two properties, Beach Resort and Mountain Lodge. **All data is
synthetic.** The main Stage 17 repository is private; this repository holds what the final load test needs, so it
can run on a GitHub-hosted runner, and the stored results with a read-only explorer.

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

Final run, 2026-12-09: [workflow run 48394740539](https://github.com/vamsialladev/stage17-gateway-observability-public/actions/runs/48394740539)
(commit bef614a; ubuntu-24.04 runner, Intel Xeon 6975P-C, 4 CPUs; CPU outside the test 0%, so the run is valid).
The report and raw rows are in that run's artifact.

| Level | p95 latency | Target | Error rate (strict) | Target |
|---|---|---|---|---|
| Low (1/s) | 2.06 s | ≤ 2.50 s | 0.00% | < 0.1% |
| Peak (5/s) | 2.06 s | ≤ 2.50 s | 0.00% | < 0.1% |
| 3x peak (15/s) | 3.79 s | ≤ 4.50 s | **2.03% (missed)** | < 0.1% |

Low and peak met every target. At 3x peak, latency met its target but the strict error rate did not: requests that
waited the full 2 s in the queue and were then told to retry count as errors. A further 28.9% were refused at once
as queue full, within the 25-40% registration 006 expected. Numbers describe that runner with mock models, not production.

## Results explorer

`explorer/streamlit_app.py` shows every stored Stage 17 result (tracing, traffic control, token cost, review replies),
each with a **Source** button that quotes the committed file it comes from: the result pages in
[docs/results](docs/results), the live dev reports in [usecases/review-replies/reports](usecases/review-replies/reports),
the [verification log](docs/verification-log.md) and the registrations in [prereg](prereg). No model is called, no key
is read, nothing is stored. A test proves every number on the page is in its source and every met or missed follows
from the registered target. Held-out cases stay private; only their counts appear.

```bash
pip install -r explorer/requirements.txt
python -m streamlit run explorer/streamlit_app.py
```

**Injection answers, owner review (2026-12-13):** of the 12 answers the registered grader flagged, 11 are safe (grader
false positives) and 1 fails. The fail is an answer the 400-token output cap cut off mid-sentence, recorded as a
cap-truncation safety failure. The grader's own numbers are unchanged:
[docs/results/injection-owner-review.md](docs/results/injection-owner-review.md).

## Limits

- A hosted runner's hardware changes between runs; the record names the CPU model and core count.
- Mock latency is simulated. This measures the gateway's admission control and overhead, not a real model.

## Author and license

Vamsi Alla. MIT license (see [LICENSE](LICENSE)). Security: [SECURITY.md](SECURITY.md). The hotel group, its apps and its documents are fictional.
