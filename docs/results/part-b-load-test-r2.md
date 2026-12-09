# Part B load test, arm R2 (PROVISIONAL)

Run 2026-12-07T021939Z by `python scripts/load_test.py`. **Provisional:** other sessions shared this laptop
while it ran, so latency and throughput will be re-measured when the machine is free (integration item).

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
| Answered | 47 | 283 | 646 |
| Throughput (answered/s) | 0.78 | 4.72 | 10.77 |
| p50 latency | 1.60 s | 1.46 s | 3.13 s |
| p95 latency | 2.07 s | 2.07 s | 3.79 s |
| p95 queue wait | 0.00 s | 0.00 s | 1.92 s |
| Max queue wait | 0.00 s | 0.00 s | 2.00 s |
| Refused: queue full (503) | 0 (0.0%) | 0 (0.0%) | 273 (29.1%) |
| Refused: queue timeout (503) | 0 (0.0%) | 0 (0.0%) | 18 (1.9%) |
| Refused: per-user limit (429) | 0 | 0 | 0 |
| Errors (B2, strict) | 0.00% | 0.00% | 1.92% |
| Silent drops | 0 | 0 | 0 |
| Cost per 1,000 answered (simulated) | $0.0305 | $0.0253 | $0.0252 |

## Against the registered targets

| Level | Check | Target | Measured | Verdict |
|---|---|---:|---:|---|
| low | B1 p95 latency of answered requests | 2.50 s | 2.07 s | met |
| low | B2 error rate | 0.1% | 0.0% | met |
| low | B3 silent drops | 0 | 0 | met |
| low | B4 max queue wait of answered requests | 2.00 s | 0.00 s | met |
| low | B5 p95 queue wait of answered requests | 0.10 s | 0.00 s | met |
| low | B6 share refused with queue full | 0.0% | 0.0% | met |
| peak | B1 p95 latency of answered requests | 2.50 s | 2.07 s | met |
| peak | B2 error rate | 0.1% | 0.0% | met |
| peak | B3 silent drops | 0 | 0 | met |
| peak | B4 max queue wait of answered requests | 2.00 s | 0.00 s | met |
| peak | B5 p95 queue wait of answered requests | 0.10 s | 0.00 s | met |
| peak | B6 share refused with queue full | 1.0% | 0.0% | met |
| 3x_peak | B1 p95 latency of answered requests | 4.50 s | 3.79 s | met |
| 3x_peak | B2 error rate | 0.1% | 1.9% | missed |
| 3x_peak | B3 silent drops | 0 | 0 | met |
| 3x_peak | B4 max queue wait of answered requests | 2.00 s | 2.00 s | met |
| 3x_peak | B5 p95 queue wait of answered requests | none | 1.92 s | reported |
| 3x_peak | B6 share refused with queue full (expected 20-40%) | none | 29.1% | reported |

B2 is read strictly: a `queue_timeout` 503 counts as an error, because the registration names only
"queue full" as a deliberate 5xx. Both carry `Retry-After` and a message that says to retry.

Raw rows (no message text): `results/loadtest/2026-12-07T021939Z-R2.json`.
