# Part B load test: attempted final run, NOT VALID (machine busy)

> **Not a result.** Run 2026-12-09T024048Z by `python scripts/load_test.py --final` after the owner said the machine
> was free. Checked right after the run: total CPU load **100%** on 8 logical CPUs. A WSL virtual machine
> (`vmmemwsl`, about 133% of one CPU), Chrome, Zoom, a screen recorder and Python processes from two other stages
> were running. At 3x peak the gateway could not even reach its own admission control: 0 refused as queue full,
> 777 requests timed out in the client at 30 s with no answer, 2.63 answered/s against 10.77 in the provisional run.
> That is a starved laptop, not the gateway's controls. Kept as a record; the provisional numbers stand until a run
> on a machine that is actually free. A first attempt minutes earlier crashed before 3x peak (the gateway took over
> 30 s to start) and wrote nothing.
>
> Written by hand after the run; the table below is the script's unchanged output.

Registration: `prereg/registration-002-partB-retest.md`. Workload as registered in
`prereg/registration-001-targets.md`: mock providers that sleep 0.9 s + up to 1.2 s
per call, open-loop Poisson arrivals, three apps, 40 end users, the same 20 request bodies (Project 1's
prompt with retrieved passages) at every level, 5 s warm-up then 60 s
scored. Admission: 16 in flight, queue of 20, 2.0 s maximum wait, deadline re-checked on every wake-up. Costs are **simulated**: mock token counts at Claude Haiku 5.5 list prices.

Machine: Windows 11, 8 logical CPUs, Python 3.12.10. Gateway: one uvicorn worker on 127.0.0.1:17080.

## Results

| Measure | low (1/s) | peak (5/s) | 3x_peak (15/s) |
|---|---:|---:|---:|
| Sent (scored) | 47 | 283 | 937 |
| Answered | 47 | 283 | 158 |
| Throughput (answered/s) | 0.78 | 4.72 | 2.63 |
| p50 latency | 1.66 s | 1.70 s | 22.59 s |
| p95 latency | 2.09 s | 3.12 s | 30.03 s |
| p95 queue wait | 0.00 s | 0.00 s | 0.98 s |
| Max queue wait | 0.00 s | 0.00 s | 1.74 s |
| Refused: queue full (503) | 0 (0.0%) | 0 (0.0%) | 0 (0.0%) |
| Refused: queue timeout (503) | 0 (0.0%) | 0 (0.0%) | 2 (0.2%) |
| Refused: per-user limit (429) | 0 | 0 | 0 |
| Errors (B2, strict) | 0.00% | 0.00% | 0.21% |
| Silent drops | 0 | 0 | 777 |
| Cost per 1,000 answered (simulated) | $0.0305 | $0.0253 | $0.0252 |

## Against the registered targets

| Level | Check | Target | Measured | Verdict |
|---|---|---:|---:|---|
| low | B1 p95 latency of answered requests | 2.50 s | 2.09 s | met |
| low | B2 error rate | 0.1% | 0.0% | met |
| low | B3 silent drops | 0 | 0 | met |
| low | B4 max queue wait of answered requests | 2.00 s | 0.00 s | met |
| low | B5 p95 queue wait of answered requests | 0.10 s | 0.00 s | met |
| low | B6 share refused with queue full | 0.0% | 0.0% | met |
| peak | B1 p95 latency of answered requests | 2.50 s | 3.12 s | missed |
| peak | B2 error rate | 0.1% | 0.0% | met |
| peak | B3 silent drops | 0 | 0 | met |
| peak | B4 max queue wait of answered requests | 2.00 s | 0.00 s | met |
| peak | B5 p95 queue wait of answered requests | 0.10 s | 0.00 s | met |
| peak | B6 share refused with queue full | 1.0% | 0.0% | met |
| 3x_peak | B1 p95 latency of answered requests | 4.50 s | 30.03 s | missed |
| 3x_peak | B2 error rate | 0.1% | 0.2% | missed |
| 3x_peak | B3 silent drops | 0 | 777 | missed |
| 3x_peak | B4 max queue wait of answered requests | 2.00 s | 1.74 s | met |
| 3x_peak | B5 p95 queue wait of answered requests | none | 0.98 s | reported |
| 3x_peak | B6 share refused with queue full (expected 20-40%) | none | 0.0% | reported |

B2 is read strictly: a `queue_timeout` 503 counts as an error, because the registration names only
"queue full" as a deliberate 5xx. Both carry `Retry-After` and a message that says to retry.

Raw rows (no message text): `results/loadtest/2026-12-09T024048Z-final-attempt-invalid.json`.
