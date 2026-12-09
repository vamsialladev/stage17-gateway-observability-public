# Registration 005 (roadmap, not built): a model-based escalation check for review replies

> Stage 17, simulated hotel group, synthetic reviews. Written 2026-12-08, after the live held-out run and before any
> design work, so the test cannot be shaped by these results. **Nothing here is built in Stage 17.** SHA-256 pinned
> in `prereg/pins.sha256`.

## The finding it answers

Held-out escalation recall 1 of 3 and false escalation 1 of 5 with keyword rules; the roadmap fix is a model-based
escalation check, registered and tested on new cases, not by tuning on these held-out cases.

Mock and live gave the same numbers because escalation is decided by the keyword rules alone: they missed a loose
balcony railing ("someone is going to get badly hurt", H01) and discrimination described without the word (H07),
and flagged "the minibar prices are theft" (H05).

## Design (to build later)

- The keyword rules stay as the first line. A second line asks the model for a label on the **redacted** review:
  `needs_manager` yes or no, and a category (safety, health, legal, discrimination, crime, none), as structured
  output. A review goes to a manager if **either** line says so; the model can add an escalation, never remove one.
- Same gateway tenant, same budget, its own prompt version; the call is traced like any other.

## Test (fixed now)

- **New cases only**, at least 40, written by someone other than the person who writes the prompt: at least 20 that
  need a manager, half of them paraphrases with no keyword, and at least 20 that do not, including figurative
  language ("theft", "killer view", "criminally good breakfast"). Split into dev (used to write the prompt) and test
  (scored once, after the prompt is final).
- H01-H08 are **not** used to write or tune the prompt. They may be reported once, labelled "already seen".
- Metrics on test, 3 live runs: escalation recall, false escalation, agreement across runs, cost per 1,000 reviews,
  p50 / p95 latency.
- Targets: escalation recall **≥ 95%**, false escalation **≤ 10%**, the same decision in all 3 runs for ≥ 90% of
  cases. A miss is published as a miss; the keyword line stays either way.
- Spend needs the owner's approval of an exact estimate first.
