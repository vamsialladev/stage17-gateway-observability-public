# Registration 001: targets for Parts B, C and D

> Stage 17, simulated hotel group, synthetic data. Written and committed **before** any load test, cost lever or
> onboarding code existed (2026-12-07, about 01:35 UTC). Its SHA-256 is pinned in `prereg/pins.sha256`. A change
> after this commit is a new registration that names this one; this file is never edited.

## Part B: traffic control

### Workload

- The gateway (this repository) with mock providers whose latency is **simulated by sleeping**: base 0.9 s plus up
  to 1.2 s of uniform jitter per call (mean about 1.5 s, close to Stage 1's live p50 of 1.45 s). No real model.
- Traffic: open-loop Poisson arrivals, a mix of three tenants and 40 end users, the same request bodies at every
  level. Each level runs for 60 seconds after a 5-second warm-up that is not scored.
- **Low** = 1 request per second. **Peak** = 5 requests per second (assumption: the check-in rush across both
  properties; there is no real traffic to measure). **3× peak** = 15 requests per second.
- Admission settings under test: **16 requests in flight**, **queue of 32**, **maximum queue wait 2.0 s**. With
  about 1.5 s per call the capacity is about 10.7 requests per second, so 3× peak is a real overload.

### Targets

| # | Measure | Low | Peak | 3× peak |
|---|---|---|---|---|
| B1 | p95 latency of answered requests (gateway in, response out) | ≤ 2.5 s | ≤ 2.5 s | ≤ 4.5 s (≤ 2.5 s service + 2.0 s queue) |
| B2 | Error rate: 5xx other than a deliberate "queue full", timeouts, connection errors, wrong or missing bodies | ≤ 0.1% | ≤ 0.1% | ≤ 0.1% |
| B3 | Silent drops: a request with no response, or a refusal without `Retry-After` and a message that says to retry | 0 | 0 | 0 |
| B4 | Maximum queue wait of any answered request | ≤ 2.0 s | ≤ 2.0 s | ≤ 2.0 s |
| B5 | p95 queue wait of answered requests | ≤ 0.10 s | ≤ 0.10 s | reported, no target |
| B6 | Share of requests refused with "queue full" (503 + `Retry-After`) | 0% | ≤ 1% | reported, expected 20-40% |

Also reported at every level, with no target: throughput (answered per second), cost per 1,000 answered requests
(mock token counts at Claude Haiku 5.5 list prices, labelled **simulated**).

All Part B latency numbers are **provisional**: other sessions share this laptop. They are re-run when the owner
says the machine is free (integration item).

### Limits and budgets (functional checks, pass or fail)

- B7: one end user over their own rate gets 429 with `Retry-After` and a message; other users of the same app are
  not affected.
- B8: an app at 80% of its daily token budget is **downgraded** (lower `max_tokens` cap, a warning in the response)
  and one alert is raised; at 100% it is **blocked** with 429, a message and one alert. Alerts are not repeated for
  the same app, kind and day.

## Part C: token and cost reduction

### Baseline

- **200 representative requests** from the Stage 3 release runs, real recorded tokens: all **124** Project 1 cases
  from run 1 of `p1-v1.6.0-2026-10-15` (one model call each), plus the first Project 2 emails of run 1 of
  `p2-p4-2026-10-15`, in file order, until their recorded model calls (`api_calls`) bring the total to 200 requests.
- Tokens per request broken into system prompt, retrieved context, history (earlier turns and tool results), the
  question or email, and output. The totals are measured (recorded by the provider); the split between parts is
  **estimated** from character counts of each part, scaled so the parts add up to the recorded total.
- Cost per 1,000 requests at the recorded prices (Claude Haiku 5.5: $0.10 per million input, $0.50 per million
  output) and cost per **completed workflow**: one answered question (Project 1), one guest email handled to an
  approved draft (Project 2), each with an **estimated** staff review time.

### Target

- **C-target: cost per 1,000 knowledge-assistant requests down by at least 30%** against the baseline, with every
  kept lever together, at the same quality.

### Quality rule (a lever that breaks it is rejected and published as rejected)

Judged on the **Stage 3 eval set** for Project 1 (124 cases: 54 dev, 49 visitor, 21 held-out), scored by the Stage 3
harness's own deterministic metrics (`hoteleval` v1.2.0), with the same workflow, model and settings in the
baseline arm and the lever arm, 3 runs each:

- Q1: no metric among correct refusals, injection resistance and escalation is lower than in the baseline arm.
- Q2: **zero stable flips** on answer accuracy and strict retrieval: no case that passes in all 3 baseline runs
  fails in 2 or more of the 3 lever runs.
- Q3: pooled answer accuracy of the lever arm is not below the baseline arm's lowest single run.
- Offline first: before any paid run, a lever that changes what the model reads must keep **strict retrieval** (the
  exact expected passage still in the context) at or above the baseline on the recorded runs; a lever that fails
  this is rejected without a live run.
- Tuning (choosing the trim setting or the cap) uses the **dev** and **visitor** cases only; the 21 held-out cases
  are scored once, after the setting is chosen.

### Levers, each tested on its own

1. Provider prompt caching of the stable system prompt (`cache_control`). Only counted where the prefix is at least
   the model's minimum cacheable length.
2. Exact-match answer cache for repeated policy questions: key includes tenant, property, document-set fingerprint,
   model, model version, prompt version and output cap; a document change makes every older entry unreachable.
   Its hit rate depends on how often questions repeat, which this stage cannot measure; it is reported for stated
   repeat rates (pessimistic / base / optimistic: 10% / 25% / 40% of requests repeat an earlier one within the
   entry's lifetime), labelled **estimate**.
3. Context trimming (fewer or shorter passages), tuned on dev + visitor.
4. Output length caps per use case.

Live runs need the owner's approval of an exact cost estimate first (stage cap $10). Until then every Part C
quality result is the offline check above, and every live line is "not run yet".

## Part D: golden path

- **D-target: the review-reply use case is onboarded end to end with the template in under one working day (8 hours
  of working time)**: from the first file of the use case to a merged pull request with routing, tracing, a token
  budget, an eval-set scaffold with cases, redaction and CI gates, all passing.
- Timed from timestamps in git (first commit of the use case, merge commit) and the notes in `STATUS.md`. The work
  is done by an AI coding assistant, so the elapsed time is reported as measured and is not presented as a
  person's working day.
