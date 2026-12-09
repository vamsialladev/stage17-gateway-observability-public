# Part B load test: final attempt, NOT VALID

Run 2026-12-09T190703Z by `python scripts/load_test.py --final`, after the owner said the machine was free.
Total CPU load measured by the script: 16% before (start limit 25%), 48% after. **Not valid:** CPU used outside the load test went above 25% during peak, so the run stopped there. Kept as a record; the provisional numbers stand.

Read with care: peak stopped part-way (142 scored requests of about 300 planned), but its throughput is still
divided by the full 60 s, so it is not meaningful; 3x peak did not run. Processes using the CPU right after the stop
(names only, averaged over 20 s): msmpeng (Microsoft Defender), claude, system, svchost, chrome, python, zoom. The
outside share is everything not in the load test's own process tree, so it would also count work the test causes in
other processes (for example antivirus scanning); this run cannot tell the two apart.

CPU during the run, sampled every 5 s (rule: everything outside the load test above 25% in 2 samples in a row makes the run invalid):

| Level | Samples | Total avg / max | Load test avg / max | Outside avg / max |
|---|---:|---:|---:|---:|
| low | 13 | 21% / 46% | 1% / 8% | 20% / 45% |
| peak | 8 | 28% / 36% | 2% / 6% | 27% / 36% |

Registration: `prereg/registration-002-partB-retest.md`. Workload as registered in
`prereg/registration-001-targets.md`: mock providers that sleep 0.9 s + up to 1.2 s
per call, open-loop Poisson arrivals, three apps, 40 end users, the same 20 request bodies (Project 1's
prompt with retrieved passages) at every level, 5 s warm-up then 60 s
scored. Admission: 16 in flight, queue of 20, 2.0 s maximum wait, deadline re-checked on every wake-up. Costs are **simulated**: mock token counts at Claude Haiku 5.5 list prices.

Machine: Windows 11, 8 logical CPUs, Python 3.12.10. Gateway: one uvicorn worker on 127.0.0.1:17080.

## Results

| Measure | low (1/s) | peak (5/s) |
|---|---:|---:|
| Sent (scored) | 47 | 142 |
| Answered | 47 | 142 |
| Throughput (answered/s) | 0.78 | 2.37 |
| p50 latency | 1.61 s | 1.45 s |
| p95 latency | 2.07 s | 2.08 s |
| p95 queue wait | 0.00 s | 0.00 s |
| Max queue wait | 0.00 s | 0.00 s |
| Refused: queue full (503) | 0 (0.0%) | 0 (0.0%) |
| Refused: queue timeout (503) | 0 (0.0%) | 0 (0.0%) |
| Refused: per-user limit (429) | 0 | 0 |
| Errors (B2, strict) | 0.00% | 0.00% |
| Silent drops | 0 | 0 |
| Cost per 1,000 answered (simulated) | $0.0305 | $0.0249 |

## Against the registered targets

| Level | Check | Target | Measured | Verdict |
|---|---|---:|---:|---|
| low | B1 p95 latency of answered requests | 2.50 s | 2.07 s | met |
| low | B2 error rate | 0.1% | 0.0% | met |
| low | B3 silent drops | 0 | 0 | met |
| low | B4 max queue wait of answered requests | 2.00 s | 0.00 s | met |
| low | B5 p95 queue wait of answered requests | 0.10 s | 0.00 s | met |
| low | B6 share refused with queue full | 0.0% | 0.0% | met |
| peak | B1 p95 latency of answered requests | 2.50 s | 2.08 s | met |
| peak | B2 error rate | 0.1% | 0.0% | met |
| peak | B3 silent drops | 0 | 0 | met |
| peak | B4 max queue wait of answered requests | 2.00 s | 0.00 s | met |
| peak | B5 p95 queue wait of answered requests | 0.10 s | 0.00 s | met |
| peak | B6 share refused with queue full | 1.0% | 0.0% | met |

B2 is read strictly: a `queue_timeout` 503 counts as an error, because the registration names only
"queue full" as a deliberate 5xx. Both carry `Retry-After` and a message that says to retry.

Raw rows (no message text): `results/loadtest/2026-12-09T190703Z-final-invalid.json`.
