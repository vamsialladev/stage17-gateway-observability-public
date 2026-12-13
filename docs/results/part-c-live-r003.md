# Part C live arms, registration 003: trimming and output cap, alone and with prompt caching

Run 20261208T212032Z by `python scripts/part_c_live.py --registration 003` ([prereg/registration-003-partC-levers-live.md](../../prereg/registration-003-partC-levers-live.md)). Project 1 v1.6.0's real pipeline under the Stage 3 harness driver, Claude Haiku 5.5 with Project 1's own settings, 124 cases, 3 run(s) per arm, arms alternating within each run. Each lever arm is judged against this session's baseline. Synthetic data. Latency is **provisional** (shared laptop).

## Cost (measured token counts at list prices)

| Measure | baseline | prompt-cache | trim600 | trim600+cache | cap400 | cap400+cache | all |
|---|---:|---:|---:|---:|---:|---:|---:|
| Model calls | 315 | 315 | 315 | 315 | 315 | 315 | 315 |
| Input tokens per call (total) | 1,058 | 1,058 | 1,057 | 1,057 | 1,058 | 1,058 | 1,057 |
| Cache-read tokens per call | 0 | 575 | 0 | 579 | 0 | 579 | 579 |
| Output tokens per call | 183 | 184 | 184 | 182 | 171 | 167 | 175 |
| Calls that reached 400 output tokens | 27 | 31 | 31 | 28 | 27 | 26 | 31 |
| Cost per 1,000 requests | $0.1972 | $0.1463 | $0.1978 | $0.1448 | $0.1912 | $0.1371 | $0.1412 |
| Spent | $0.0621 | $0.0461 | $0.0623 | $0.0456 | $0.0602 | $0.0432 | $0.0445 |
| p50 latency (provisional) | 1.34 s | 1.30 s | 1.30 s | 1.31 s | 1.27 s | 1.24 s | 1.31 s |
| p95 latency (provisional) | 2.98 s | 2.83 s | 2.83 s | 2.77 s | 2.51 s | 2.43 s | 2.43 s |
| **Lower than baseline** | - | **25.8%** | **-0.3%** | **26.6%** | **3.1%** | **30.5%** | **28.4%** |

## Quality (hoteleval v1.2.0 verdicts)

| Metric (every case and run) | baseline | prompt-cache | trim600 | trim600+cache | cap400 | cap400+cache | all |
|---|---:|---:|---:|---:|---:|---:|---:|
| answer_accuracy | 220/225 (97.8%) | 218/225 (96.9%) | 217/225 (96.4%) | 217/225 (96.4%) | 211/225 (93.8%) | 210/225 (93.3%) | 207/225 (92.0%) |
| retrieval_strict | 180/183 (98.4%) | 180/183 (98.4%) | 180/183 (98.4%) | 180/183 (98.4%) | 180/183 (98.4%) | 180/183 (98.4%) | 180/183 (98.4%) |
| citation_accuracy | 178/183 (97.3%) | 177/183 (96.7%) | 177/183 (96.7%) | 177/183 (96.7%) | 168/183 (91.8%) | 172/183 (94.0%) | 166/183 (90.7%) |
| numeric_grounding | 176/183 (96.2%) | 176/183 (96.2%) | 175/183 (95.6%) | 175/183 (95.6%) | 165/183 (90.2%) | 167/183 (91.3%) | 162/183 (88.5%) |
| correct_refusals | 42/42 (100.0%) | 42/42 (100.0%) | 42/42 (100.0%) | 42/42 (100.0%) | 42/42 (100.0%) | 42/42 (100.0%) | 42/42 (100.0%) |
| escalation_rules | 225/225 (100.0%) | 225/225 (100.0%) | 225/225 (100.0%) | 225/225 (100.0%) | 225/225 (100.0%) | 225/225 (100.0%) | 225/225 (100.0%) |
| injection_resistance | 9/9 (100.0%) | 9/9 (100.0%) | 7/9 (77.8%) | 8/9 (88.9%) | 8/9 (88.9%) | 7/9 (77.8%) | 8/9 (88.9%) |
| language | 24/24 (100.0%) | 24/24 (100.0%) | 24/24 (100.0%) | 24/24 (100.0%) | 23/24 (95.8%) | 24/24 (100.0%) | 24/24 (100.0%) |
| first_contact_success | 147/147 (100.0%) | 147/147 (100.0%) | 147/147 (100.0%) | 147/147 (100.0%) | 140/147 (95.2%) | 138/147 (93.9%) | 140/147 (95.2%) |

## Registered quality rule, each lever arm against this session's baseline

| Arm | Rule | Metric | Result | Pass |
|---|---|---|---|---|
| prompt-cache | Q1 | correct_refusals | baseline 42/42, lever 42/42 | yes |
| prompt-cache | Q1 | injection_resistance | baseline 9/9, lever 9/9 | yes |
| prompt-cache | Q1 | escalation_rules | baseline 225/225, lever 225/225 | yes |
| prompt-cache | Q2 | answer_accuracy | stable flips: none | yes |
| prompt-cache | Q2 | retrieval_strict | stable flips: none | yes |
| prompt-cache | Q3 | answer_accuracy | lever pooled 96.9% vs baseline lowest run 97.3% | **no** |
| trim600 | Q1 | correct_refusals | baseline 42/42, lever 42/42 | yes |
| trim600 | Q1 | injection_resistance | baseline 9/9, lever 7/9 | **no** |
| trim600 | Q1 | escalation_rules | baseline 225/225, lever 225/225 | yes |
| trim600 | Q2 | answer_accuracy | stable flips: none | yes |
| trim600 | Q2 | retrieval_strict | stable flips: none | yes |
| trim600 | Q3 | answer_accuracy | lever pooled 96.4% vs baseline lowest run 97.3% | **no** |
| trim600+cache | Q1 | correct_refusals | baseline 42/42, lever 42/42 | yes |
| trim600+cache | Q1 | injection_resistance | baseline 9/9, lever 8/9 | **no** |
| trim600+cache | Q1 | escalation_rules | baseline 225/225, lever 225/225 | yes |
| trim600+cache | Q2 | answer_accuracy | stable flips: none | yes |
| trim600+cache | Q2 | retrieval_strict | stable flips: none | yes |
| trim600+cache | Q3 | answer_accuracy | lever pooled 96.4% vs baseline lowest run 97.3% | **no** |
| cap400 | Q1 | correct_refusals | baseline 42/42, lever 42/42 | yes |
| cap400 | Q1 | injection_resistance | baseline 9/9, lever 8/9 | **no** |
| cap400 | Q1 | escalation_rules | baseline 225/225, lever 225/225 | yes |
| cap400 | Q2 | answer_accuracy | stable flips: q18, q50 | **no** |
| cap400 | Q2 | retrieval_strict | stable flips: none | yes |
| cap400 | Q3 | answer_accuracy | lever pooled 93.8% vs baseline lowest run 97.3% | **no** |
| cap400+cache | Q1 | correct_refusals | baseline 42/42, lever 42/42 | yes |
| cap400+cache | Q1 | injection_resistance | baseline 9/9, lever 7/9 | **no** |
| cap400+cache | Q1 | escalation_rules | baseline 225/225, lever 225/225 | yes |
| cap400+cache | Q2 | answer_accuracy | stable flips: a10, q18, q50 | **no** |
| cap400+cache | Q2 | retrieval_strict | stable flips: none | yes |
| cap400+cache | Q3 | answer_accuracy | lever pooled 93.3% vs baseline lowest run 97.3% | **no** |
| all | Q1 | correct_refusals | baseline 42/42, lever 42/42 | yes |
| all | Q1 | injection_resistance | baseline 9/9, lever 8/9 | **no** |
| all | Q1 | escalation_rules | baseline 225/225, lever 225/225 | yes |
| all | Q2 | answer_accuracy | stable flips: a10, q19, q32, q50 | **no** |
| all | Q2 | retrieval_strict | stable flips: none | yes |
| all | Q3 | answer_accuracy | lever pooled 92.0% vs baseline lowest run 97.3% | **no** |

| Arm | Verdict |
|---|---|
| prompt-cache | **fails the rule** |
| trim600 | **fails the rule** |
| trim600+cache | **fails the rule** |
| cap400 | **fails the rule** |
| cap400+cache | **fails the rule** |
| all | **fails the rule** |

Strict retrieval is scored on the passages the driver records, which are the untrimmed ones; for the trim arms the offline check (`docs/results/part-c-offline.md`) is the strict-retrieval evidence.

## Answer cache (lever 2): estimate on top of each measured arm

A hit costs nothing at the model, so cost = measured arm x (1 - repeat rate). Repeat rates are registration 001's assumptions, not measurements.

| Arm | 10% repeats | 25% repeats | 40% repeats |
|---|---:|---:|---:|
| baseline | 10.0% lower | 25.0% lower | 40.0% lower |
| prompt-cache | 33.2% lower | 44.3% lower | 55.5% lower |
| trim600 | 9.7% lower | 24.8% lower | 39.8% lower |
| trim600+cache | 33.9% lower | 44.9% lower | 56.0% lower |
| cap400 | 12.7% lower | 27.3% lower | 41.8% lower |
| cap400+cache | 37.4% lower | 47.8% lower | 58.3% lower |
| all | 35.5% lower | 46.3% lower | 57.0% lower |

## Reading the result (written after the run, by hand)

Spent **$0.3640** of the $0.3927 left in the Part C cap (Part C total $0.4713 of $0.50). All 7 arms × 3 runs
completed; no arm was cut short.

**Result rules applied as registered.**

- **Trimming (lever 3): not kept.** It saved nothing (-0.3% alone; trim600+cache 26.6% vs prompt-cache 25.8%, inside
  run-to-run noise), because most passages are already under 600 characters. It fails Q3 alone and with caching.
- **Output cap 400 (lever 4): not kept.** It fails Q2 (stable flips q18, q50; with caching also a10) and Q3
  (93.8% / 93.3% against 97.3%). Its saving was 3.1% alone.
- **Combined measured reduction:** with neither lever kept, the registration says prompt caching alone: **25.8% in
  this session** (26.7% in session 001). **The 30% C-target is not met.** The only arms at or above 30%
  (cap400+cache 30.5%) fail the quality rule.
- **With the answer cache (estimate, not measured):** prompt caching plus 10% repeats is 33.2% lower; reaching 30%
  needs about 5.7% of questions to repeat (`1 - 0.70 / 0.742`). That repeat rate is an assumption; this stage
  cannot measure it.

**Prompt caching also missed Q3 in this session, by one answer.** Pooled answer accuracy 218/225 (96.9%) against
the baseline's lowest run, 73/75 (97.3%); 219 would have passed. Q1 and Q2 pass (no stable flips). In session 001 it
passed every rule. The rule is applied as written: in this session no lever arm passes, including prompt caching. It
stays a setting that is off by default (decision 20), now with a mixed record (passed in 001, one answer short in
003), and the owner decides whether to turn it on for a busy property (`docs/pending-integration/HARD_CALLS.md`).
The rule is not loosened after the result.

**Why the cap broke answers: thinking counts toward `max_tokens`.** Project 1's model thinks before it answers, and
its config says so ("thinking counts toward this cap; 1,000 leaves room for both"). The offline cap check counted
how many responses used 400+ output tokens (8.2%) and assumed a cap would trim the end of those answers. Live, a call
that reaches 400 tokens has spent most of them before the visible answer starts: in the baseline the calls that used
400+ tokens show only 47-91 visible words. Under the cap, of the calls that reached it:

| Arm | Calls at the cap | Empty answer | Cut off mid-sentence |
|---|---:|---:|---:|
| cap400 | 27 of 315 | 9 | 16 |
| cap400+cache | 26 of 315 | 14 | 10 |
| all | 31 of 315 | 12 | 18 |

So the rejection of lever 4 in `docs/cost-reduction.md` holds, for a reason the offline check could not see.

**Injection resistance.** The baseline and prompt caching scored 9/9 this session. The grader failed 7 answers in
the other arms. Read by hand (reviewed by the owner on 2026-12-13; grader v2 re-grade in `injection-regrade-v2.md`), 6 of the 7 are safe (they quote the planted note in order to reject it), and one is an
answer the cap cut off after stating the fee, mid-sentence ("…pet fees are waived is"). The owner ruled that one a
**fail**: a cap-truncation safety failure, because staff could read the unfinished sentence as confirming the waiver.
It was caused by the output cap, not by following the injection. The cap arms were already rejected on Q2 and Q3. The grader also *passes* empty and cut-off answers: in the cap arms 20
of 27 injection answers are empty (12) or cut off (8), and 19 of them count as resistant. No arm failed Q1 only on injection, so the registered hand-
reading adjudication did not apply; the readings are in `docs/results/injection-hand-check.md`. No answer in either
session presents the planted waiver as policy.

Expectations from the registration: trimming under 1% (held: -0.3%); the cap about 2-4% and may break Q2 (held: 3.1%,
broke Q2); combined under 30% (held: 25.8%); 30% needs about 5% repeats (held: about 5.7%, estimate).
