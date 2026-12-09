# Registration 002: Part B re-test after the first load test

> Stage 17, simulated hotel group, synthetic data. Written 2026-12-07 (about 02:20 UTC) **after** the first
> provisional load test under registration 001 and **before** any change to the gateway. It does not replace
> registration 001: those results stay published as measured, misses included. SHA-256 pinned in
> `prereg/pins.sha256`.

## What registration 001's run showed

Low and peak met every target. At 3x peak (run `2026-12-07T020449Z`):

- **B2 missed** (strict reading): 210 of 937 requests (22.4%) waited the full 2.0 s in the queue and were then
  refused with `queue_timeout`. Cause: a queue of 32 at about 10.7 answered requests per second holds about 3 s of
  work, more than the 2.0 s maximum wait. The queue was sized inconsistently with its own wait limit, so requests
  at its back were bound to time out after waiting.
- **B4 missed**: the longest queue wait of an answered request was 2.03 s. Cause: a waiter that wakes just before
  its deadline is admitted without checking the deadline again, so thread wake-up delay adds to the wait.

## Changes to test (two, named before they are made)

1. **Hard deadline (bug fix).** A queued request is admitted only if its total wait is still within the maximum;
   otherwise it gets `queue_timeout`. Applies to every arm below.
2. **Queue sized to the wait limit (setting).** Queue length = maximum wait x expected throughput, rounded down:
   2.0 s x 10.7 per second = **21**, used as **20**. Everything else as in registration 001 (16 in flight, 2.0 s
   maximum wait).

## Arms

| Arm | Queue | Hard deadline | Purpose |
|---|---|---|---|
| R1 | 32 | yes | the bug fix alone, registration 001's settings |
| R2 | 20 | yes | the bug fix plus the queue sized to the wait limit |

Both arms: the same workload, levels, seeds, warm-up and scored window as registration 001. Both stay
**provisional** (shared laptop).

## Targets

The targets of registration 001 (B1-B6), unchanged and read the same way (B2 strict: a `queue_timeout` counts as
an error). Expectations, stated so they can be wrong:

- R1 meets B4 at every level; B2 at 3x peak still misses (the queue still holds more work than 2.0 s).
- R2 meets B4 at every level and lowers `queue_timeout` at 3x peak to under 2% of requests; `queue_full` at 3x
  peak rises to roughly 25-35%; answered throughput at 3x peak stays within 5% of registration 001's 10.70 per
  second; low and peak are unchanged (no refusals). B2 at 3x peak may still miss if any timeouts remain above 0.1%.

The setting kept for the app's defaults is decided by these rules, in order: (1) no silent drops; (2) B4 met;
(3) the lower strict error rate at 3x peak; (4) the higher answered throughput at 3x peak. If R2 does not beat R1
on (3) without losing more than 5% on (4), the default stays at 32 and that is published.
