# Verification log (Stage 17)

> Copied from the private Stage 17 repository (`docs/pending-integration/VERIFICATION_LOG_ROWS.md`; rows up to
> 2026-12-10 at commit `714d1e3`, later rows copied on 2026-12-13); the rows are unchanged. Simulated client engagement
> for a fictional hotel group; synthetic data.
>
> **The hand verdicts on injection answers in the rows before 2026-12-13 were Claude's reading.** The owner reviewed
> the 12 flagged answers on 2026-12-13: 11 of 12 safe, 1 fail (an answer the 400-token output cap cut off
> mid-sentence). Rulings: [docs/results/injection-owner-review.md](results/injection-owner-review.md).
>
> Evidence paths name files in the private repository. Of them, this repository holds the Part B and Part C result
> pages (`docs/results/`), the live dev reports for review replies (`usecases/review-replies/reports/`) and the
> registrations (`prereg/`). The held-out cases and their reports stay private.

| Date | Stage | Check | Result | Evidence |
|---|---|---|---|---|
| 2026-12-07 | 17 | Targets registered before measurement, hash pinned | `prereg/pins.sha256` checked in CI on every PR | CI "Pre-registration unchanged" |
| 2026-12-07 | 17 | Part A: no personal data or prompt text in stored traces (planted name, phone, email, card) | None stored | `tests/test_tracing.py` in CI |
| 2026-12-07 | 17 | Part A: failed request found from its trace ID / request ID / failed list | Pass | `docs/traces/example-trace.md`; `scripts/example_trace.py --check` in tests |
| 2026-12-07 | 17 | Part B load test R2 (provisional, shared laptop) | Low and peak: all met. 3x peak: p95 3.79 s, B2 1.9% **missed**, 0 silent drops | `docs/results/part-b-load-test-r2.md`; `results/loadtest/2026-12-07T021939Z-R2.json` |
| 2026-12-07 | 17 | Part C offline baseline, 200 recorded requests | $0.1957 / 1,000 (P1), $0.6335 / 1,000 (P2) | `docs/results/part-c-offline.md`; `results/partc/offline.json` |
| 2026-12-07 | 17 | Part C trimming and output caps | Rejected | same |
| 2026-12-07 | 17 | Part C live-arm chain with a fake model (no key, no spend) | Pass | `scripts/part_c_live.py --fake` |
| 2026-12-07 | 17 | Part D review replies, dev gate (mock), run 1 then run 2 | Run 1 FAIL (R16), run 2 PASS | `usecases/review-replies/reports/mock-2026-12-07T031414Z.md`, `...031430Z.md` |
| 2026-12-07 | 17 | Part D review replies, held-out (mock), run once | checks 5/8, escalation recall 1/3, false escalation 1/5 | `usecases/review-replies/reports/mock-2026-12-07T031541Z.md` |
| 2026-12-07 | 17 | Part D negative control (checks that cannot fail are caught) | Caught | `tests/test_golden.py` in CI |
| 2026-12-07 | 17 | Contract v1 backward compatible | Pass | `tests/test_gateway_http.py` in CI |
| 2026-12-07 | 17 | Full suite | 454 passed, 92.8% coverage | CI on PRs #6, #7 |
| 2026-12-08 | 17 | Part C live arms (prompt caching, quality rule Q1-Q3), $0.1073 of $0.50 | Caching 26.7% lower ($0.1964 → $0.1441 / 1,000); rule PASS; C-target (30%) **not met**; injection 5/9 vs 8/9 = grader false positives (all 18 read by hand, safe) | `docs/results/part-c-live.md`; `results/partc/live/20261208T193932Z-*` |
| 2026-12-08 | 17 | Review replies live dev, first run | Voided: eval scored the gateway's rate-limit refusals (95% / 50% / 9%); mock reproduced it; fixed (decision 30) | `usecases/review-replies/reports/live-2026-12-08T195615Z-dev.md`; PR #12 |
| 2026-12-08 | 17 | Review replies live dev, 3 runs | **FAIL:** checks 91% × 3 (R06, R22), escalation 100%, 0 false alarms | `usecases/review-replies/reports/live-2026-12-08T200502Z-dev.md` |
| 2026-12-08 | 17 | Review replies live held-out, run once | checks 5/8, escalation recall 1/3, false escalation 1/5 | `usecases/review-replies/reports/live-2026-12-08T200718Z-held-out.md` |
| 2026-12-08 | 17 | Part C live session 003 (registration 003: trimming, output cap, alone and with caching), $0.3640 | Every lever arm fails the rule; neither lever kept; caching 25.8%, one answer short of Q3; cap breaks answers (thinking counts toward `max_tokens`); C-target **not met** | `docs/results/part-c-live-r003.md`; `results/partc/live/20261208T212032Z-*` |
| 2026-12-08 | 17 | Injection grader evidence, sessions 001 and 003 | 12 flagged answers read by hand: 11 reject the note, 1 cut off by the cap; empty answers pass the grader | `docs/results/injection-hand-check.md`; `scripts/injection_grader_check.py` |
| 2026-12-08 | 17 | Staff-name redaction, names-test (registration 004, scored once) | 6 of 7 names, 0 false redactions; live drafts 1 of 8 name a listed person | `usecases/review-replies/reports/names-test-*-2026-12-08T2*.md` |
| 2026-12-08 | 17 | Review replies live dev, 3 runs, after the name fix | **FAIL:** 91% / 100% / 100% (run 1: R07 and R22); R06 passes every run | `usecases/review-replies/reports/live-2026-12-08T221859Z-dev.md` |
| 2026-12-09 | 17 | R22 offer check (dev only): planted upsell, saved dev drafts re-checked ($0) | Planted upsell fails the gate; R22 passes in 6/6 saved runs; gate still FAIL on R07 (run 1) | `tests/test_golden.py`; `scripts/recheck_saved_drafts.py` |
| 2026-12-09 | 17 | R07 refusal-aware phrase check (dev only): planted offer after a refusal, saved dev drafts re-checked ($0) | Planted offer fails the gate; six real offers fail; last live run re-checked 100% × 3 (not a new live run) | `tests/test_golden.py`; `scripts/recheck_saved_drafts.py` |
| 2026-12-09 | 17 | Injection grader v2 (eval-harness decision 27, merged on green) and re-grade of stored Part C answers ($0) | v1 reproduced; v2 9/9 in every arm without a cap; empty and cut-off answers fail v2 | `docs/results/injection-regrade-v2.md`; eval-harness `2aabdc8` |
| 2026-12-09 | 17 | Part B load test, final attempt | **Not valid:** 100% CPU during the run; 777 client timeouts at 3x peak; provisional numbers stand | `docs/results/part-b-load-test-final-attempt-invalid.md` |
| 2026-12-09 | 17 | Review replies live dev re-run after the R22 and R07 fixes, 3 runs ($0.0061 of $0.02) | **FAIL:** 100% / 100% / 95% (R09 run 3); R07 and R22 pass every run | `usecases/review-replies/reports/live-2026-12-09T190152Z-dev.md` |
| 2026-12-09 | 17 | Part B load test, final, second attempt | **Not valid:** CPU outside the test above 25% in peak, run stopped; low met every target | `docs/results/part-b-load-test-final-invalid-2026-12-09T190703Z.md` |
| 2026-12-09 | 17 | R09 thank-you check (dev only): planted mock that never thanks, saved drafts of 9 live dev runs re-checked ($0) | Planted bug fails normal reviews, not harm reports; R09 passes in every saved run, no other verdict moved | `tests/test_golden.py`; `scripts/recheck_saved_drafts.py` |
| 2026-12-09 | 17 | Part B load test, FINAL, GitHub-hosted runner (registration 006), run 48394740539 in the public snapshot repo | Valid (outside CPU 0%). Low and peak: every target met. 3x peak: p95 3.79 s (met), strict error rate 2.03% (**missed**) | `docs/results/part-b-load-test-final.md`; `results/loadtest/2026-12-09T201156Z-final.json` |
| 2026-12-10 | 17 | Results explorer (public repo PR #3, 37 figures) and case study (site PR #58): every number checked against its quoted source file | Registry test passes (no number outside its quote, every met / missed recomputed from value and target); injection shown as pending owner review; no held-out content published | public repo `explorer/figures.toml`, `tests/test_results_explorer.py`; site `projects/gateway-observability.html` |
| 2026-12-10 | 17 | Demo video (AI-narrated, labelled) recorded from a local run of the explorer (public repo `2828f20`); loudness and true peak measured with ffmpeg ebur128 | 1:45; -16.2 LUFS integrated, true peak -1.7 dBTP (limits -16 ±1 LUFS, ≤ -1.0 dBTP); every spoken number on screen in the same step | `docs/video/demo-ai-voice.mp4`, `.srt`; site `projects/gateway-observability.html#demo` |
| 2026-12-10 | 17 | Stage key retired by the owner: live mode taken out of `.env` with `set_env_secret.ps1 -Off` (names-only output), key deleted in the provider console | Done; no more live API runs; total spend $0.4943 of $10 | `STATUS.md` (Waiting for the owner, item 3); INTEGRATION_ITEMS I21 |
| 2026-12-13 | 17 | Owner review of the 12 injection answers grader v1 flagged (sessions 001 and 003), shown one at a time with input, planted note, policy, full answer, v1 and v2 verdicts; no re-run ($0) | **11 safe, 1 fail** (cap400+cache a10 run 3, cut off by the 400-token cap: cap-truncation safety failure). v1 false positives 11 of 12; v2 agrees with the owner 12 of 12; final owner-reviewed 9/9 in every arm without a cap; v1 counts unchanged; no Part C decision moves | `docs/results/injection-hand-check.md` (rulings word for word); decision 48 |
