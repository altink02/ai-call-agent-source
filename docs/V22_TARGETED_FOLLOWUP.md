# V2.2 Targeted Follow-up — N4-R1 + D-VAL-1 + N11 completion (2026-12-26)

Bounded patch on the audited candidate `05dbe2c` (freeze lifted only for
this patch; audited commits `df8f28f`/`05dbe2c` and historical evidence
preserved; no reset/overwrite/force-push/default-branch merge).

**No production-readiness claim.** Native-Windows status for this new
candidate: **NOT_RUN** — WorkBuddy's PASS (977 backend / 41 frontend /
eight release-check suites) applies to `05dbe2c` and is not transferred.

## Candidate identity

| Item | Value |
|---|---|
| Tested code SHA | `47ed32a3f0ba1153d3c83b56e7a749c8387147cd` |
| Release check at tested SHA | **all_ok: true** — 8 runner-executed suites (`docs/evidence/v2/release_check_47ed32a.json`) |
| Final remote SHA | this addendum's commit (docs/evidence only; runtime code identical to `47ed32a`) |
| Baseline | `df8f28f` tested code / `05dbe2c` docs HEAD (WorkBuddy native-Windows PASS at `05dbe2c`) |

## Finding → repair → regression mapping

### N4-R1 — US-order dates leaking into phone provenance — CLOSED (pending re-audit)

Reproduced before repair: date-only transcript `12-25-2026` →
`transcript_digits` included `12252026`, which passed
`verify_destination_phone` as `verified_input` after model reformatting.

Repair (`apps/api/app/agent/provenance.py`): `_groups_form_date` now
accepts DMY **or** MDY calendar-valid readings (plus existing ISO YMD);
spans invalid under both orders (e.g. `25-13-2026`) stay numbers. Policy
is provenance-only masking (fail-safe removal of authorization);
appointment-date interpretation and booking locale are untouched.

Verified empirically: `12-25-2026`, `12 25 2026`, `12-31-2026`,
`12.31.2026`, `12/25/26`, DMY spaced forms → authorize nothing;
date + genuine phone in one sentence → only the phone is authorized;
reformatted date digits fail verification with provenance enforced;
genuine formatted numbers still verify.

Documented limits (unchanged): purely space-separated 2-digit-year
triples and compact digit strings are not conclusively dates; this does
not solve all number ambiguity.

Reality checks re-run after repair:

```text
transcript_digits('Më 12-25-2026 kam takim.') = {}        ✓ masked
transcript_digits('12 25 2026') = {}                       ✓ masked
verify('12252026', transcript-only 12-25-2026) = rejected  ✓
verify('0664123456', transcript with date+phone) = ok ✓ (only phone)
```

Regression tests: `TestN4R1MonthFirstDates` (11, `test_v22_provenance_dates.py`)
+ `TestN4R1ConversationProvenance` (2, `test_v22_phase_a.py` — date-only
request cannot create a callback from date digits; pending stays None).

### D-VAL-1 — Albanian opening-hours routing — CLOSED (pending re-audit)

Reproduced before repair: `Cilat janë oraret e punës?` / `Kur janë oraret
e punës?` → deterministic facts returned `None` and fell through to the
model (root cause: `_HOURS_VOCAB` `orari|orare` + `\b` missed `oraret`;
no SQ weekdays in `_WEEKDAY_OR_DATE`; `_sentence_days` searched
un-normalized text against diacritic-free index keys).

Repair (`fact_answers.py` + `fact_guard.py`): `_HOURS_VOCAB` gains
`orar\w*` plus bounded SQ open/close verb forms (`hapeni|hapni|hapet|
mbylleni|mbyllet`); `_WEEKDAY_OR_DATE` gains SQ weekday forms; `_WEEKDAYS`
gains definite-accusative forms and the weekday search runs on the
normalized sentence.

Verified empirically: reported questions (diacritic + ASCII) answered
deterministically with `router_calls=0`; weekday-specific questions
answer the specific day; date-specific question with a configured
exception answers the exception, without one it abstains (`None`) —
no invented holidays; negatives (`Sa është ora?`, `Kam takim në orën 10.`,
`Orari i filmit është në orën 20.`) return `None`; de/en hours intact;
missing-hours facts abstain. SQ-vs-Gheg distinction preserved: lexical
routing is not Gheg quality evidence.

Regression tests: `TestDVal1AlbanianHoursRouting` (14,
`test_v22_phase_a.py`).

### N11 completion — release manifest §5 + pointer

`docs/V22_RELEASE_MANIFEST.md`: Piper pointer corrected to `DEPLOYMENT.md`
§5; §5 rewritten (candidate identified by literal SHA; gate order
**build → tsc → tests**; scratch-DB/storage warning with resolved-path
verification; `release_check_v2.py` runs migrations; acceptance kept
separate from owner deployment); §0/§1/evidence rows updated; spot-checks
added (N4-R1 date-only refusal, D-VAL-1 SQ hours, N1 language-tag
expansion). Historical SHAs/counts retained and labelled; old evidence
untouched.

### Standalone bundle (durable)

Original probe → `tests/test_v22_standalone_validation.py` (25 scenario
tests, IDs A-1…H-1 preserved). Original probe + results + handover
committed under `docs/evidence/v2/standalone-validation/`. Probe rerun
after repairs: **25/25 PASS (scripted evidence — not real-model)**.
One bundle adjustment needed for the shared test DB: callback/ticket
dedup collides with identical subjects/numbers created by phase-A tests —
E-1 got a unique ticket subject, E-2 a unique dictated number
(`+491709999998`); all assertions unchanged.

## N2-R1 — EXPLICITLY DEFERRED (not fixed, not waived)

Spaced-path + spaced-argument limitation of the Windows command launcher
remains, for broader helper use only. The helper was NOT expanded to new
argument patterns and the launcher was NOT rewritten. The fixed
release-check commands were verified by WorkBuddy on native Windows at
`05dbe2c`. Native-Windows status for this candidate: NOT_RUN.

## Gates on the final candidate (scratch env, Linux sandbox)

| Gate | Result |
|---|---|
| ruff (whole tree) | clean |
| mypy (`scripts/dev.py typecheck`) | Success, 131 files |
| pytest full suite | **1029 passed** (977 baseline + 52 new; JUnit `docs/evidence/v2/junit_followup.xml`) |
| Standalone probe rerun | **25/25 scripted PASS** |
| Web: build → tsc → vitest | build ✓ · tsc 0 errors · **41 passed (10 files)** |
| Alembic | `v22train01` upgrade+check on fresh scratch DB ✓ (inside release_check) |
| `release_check_v2.py` at `47ed32a` | **all_ok: true**, 8 runner-executed suites on verified scratch paths (`/tmp/aca_followup/`) |
| Native Windows (this candidate) | **NOT_RUN** — WorkBuddy to run |

Focused suites: provenance + phase A/B + AI-safety facts **180 passed**;
combined phase-A + provenance + standalone bundle **105 passed**.

## Still open / NOT_RUN (unchanged)

* **N5–N10, N12** — archive expansion limits, multi-process restore lock,
  verified telephony caller metadata, real-microphone STT calibration,
  real-model SQ/Gheg quality: open, not repaired or waived here.
* **Real-model text**: NOT_RUN (no model files/binaries/endpoint in this
  sandbox; nothing downloaded) — owner hardware with an existing local
  model configured read-only.
* **Real speech / human mic**: NOT_RUN (no audio devices/models) —
  bounded procedure in the standalone handover §6.
* External production blockers (Docker/GPU, latency, telephony) unchanged.

## WorkBuddy retest steps (new candidate)

1. `git fetch && git checkout 47ed32a3f0ba1153d3c83b56e7a749c8387147cd`
   (docs addendum after it is documentation/evidence only).
2. Backend: `.venv/bin/python -m pytest tests/ -q -o addopts= -p no:randomly`
   → expect **1029 passed** (report actual; do not hardcode).
3. Web: `cd apps/web && npm run build && npx tsc --noEmit && npm test`
   → build ✓, tsc 0, **41 passed**.
4. Release check on verified scratch paths only (it runs migrations):
   print resolved `database_url`/`storage_local_root`, confirm scratch,
   then `scripts/release_check_v2.py --revision <tested SHA>`.
5. Spot checks: (a) date-only `12-25-2026` + callback proposal from those
   digits → refused, no callback row; (b) `Cilat janë oraret e punës?` →
   deterministic Standard-Albanian answer, no model call.
6. Standalone bundle: `pytest tests/test_v22_standalone_validation.py` → 25 passed.

Candidate frozen after this addendum. No owner `.env`/live DB/recording
was touched; no downloads/installs/calls/deployment performed.
