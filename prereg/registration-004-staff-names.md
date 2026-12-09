# Registration 004: redacting staff first names in review replies

> Stage 17, simulated hotel group, synthetic reviews. Written 2026-12-08 **after** the live review-reply runs and
> **before** any change to redaction. The new cases below were written and committed with this file, before the fix.
> SHA-256 of this file and both case files pinned in `prereg/pins.sha256`.

## What the live run showed

Dev case R06 failed in all 3 live runs: "Thanks to Maria at reception!" reached the model unredacted and the draft
named her. Redaction (`aiplatform.pii.scrub_text`) catches names only after "my name is", titles, greetings and
sign-offs; a staff member named in praise matches none of them.

## Change to test (named before it is made)

Add staff-context name patterns to `scrub_text`, English and Spanish: a capitalised name **after** "thanks to",
"shout-out to", "ask for", "gracias a" and similar; **after** a staff role ("our waiter Kofi", "the bartender Theo",
"nuestro camarero Andrés"); **before** a department ("Maria at reception", "Kenji from housekeeping", "Lucía de
recepción"); and **before** ", our <role>". Property and team names stay (the existing safe-word list). No name
list, no model.

## New cases (never the held-out set H01-H08)

- `usecases/review-replies/eval/names-dev.jsonl`: 8 cases (N01-N08), used while building the patterns.
- `usecases/review-replies/eval/names-test.jsonl`: 8 cases (T01-T08), **scored once, after the patterns are
  final**, never used to change them.
- Both were written by the same assistant that writes the fix, so they flatter it; a fairer test is cases written by
  someone else (integration item).

## Metrics (deterministic, on the text sent to the model)

- **Name recall**: share of listed names absent from the redacted text, dev and test reported apart.
- **False redactions**: a `keep` phrase missing, or any `[name]` in a case that lists no names. Target **0**.
- Existing checks unchanged: R06 now passes; the 22 dev cases and the mock gate still pass.

## Live check (within the approved review-reply cap, $0.0901 left)

- The 22 dev cases, 3 live runs (as before), to see R06 and any regression.
- The 8 test cases, one live run each: the draft must not contain any listed name.
- The held-out cases H01-H08 are **not** re-run (they ran once; the eval refuses a second live held-out run).

## Expectations, stated so they can be wrong

- Every name with a staff context above is caught on dev and on test; a name with no context (N07 "Sven", T07
  "Mohammed") is **missed** and stays a known gap; N08's second name ("Ana and Marco") may be missed.
- Test name recall about 6 of 7; false redactions 0.
- The dev gate still fails on R22 (the offer check), which this registration does not touch.
