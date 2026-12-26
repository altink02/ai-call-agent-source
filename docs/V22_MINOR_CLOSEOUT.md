# V2.2 Minor Closeout — N1, N2, N3, N4, N11 (2026-12-26)

Second independent acceptance (WorkBuddy) accepted the C1–C6/F14 repairs
in substance with remaining conditions. This patch executes the bounded
repairs **N1, N2, N3, N4, N11** on the existing branch
`arena/f5ba8a97-ai-call-agent-source`. **No deployment, no new training
system, no production-readiness claim.**

| | SHA |
|---|---|
| Starting point verified (fetch; HEAD == origin, clean tree, no newer commits) | `16a96ca47908b0686d3a70be89d245d9345fffa1` |
| **Tested code candidate** (`release_check_v2.py --all_ok: true`) | `df8f28f3ad6bb3d668c7d5ce384c1583f5cf1a32` |
| Final remote HEAD | this docs/evidence addendum (diff: docs + evidence only) |

The attached `V22_SECOND_INDEPENDENT_ACCEPTANCE.md` was not present in
the workspace/uploads (same as round 1); repairs were executed from the
message specification, which carries the full N1–N11 text.

## Finding → fix → regression test

### N1 — language-tag handling (`training_studio.py`, `schemas/agent.py`, `api/v1/agents.py`)
Root cause: `ExampleCreate` lowercased tags (`en-US` → stored `en-us`)
while `VARIANT_LANGUAGES["en-US"] = ("en", "en-US")` matched by exact
string — approved English examples silently vanished from datasets.
`ExampleUpdate` had no validator and could reintroduce any casing.
Fix: ONE policy, `normalize_language_tag` — strip, `_`→`-`, primary
lowercased, region uppercased (`en-us`/`EN_US` → `en-US`), bare `en`
stays `en`. Applied at example create AND update, approved-example
loading (canonical membership — legacy `en-us` rows included without
recreation), dataset validation/import (canonical compare + store), the
example list filter, and prompt-loader emission. Membership is never
widened: `en-GB` canonicalizes to itself and belongs to no variant;
de/sq-std/sq-gheg separation unchanged. `content_key` identity is
unchanged (text pair only): identical text under `en` + `en-US` is still
one duplicate → creation 409s writing nothing; existing dataset
checksums unaffected. The public variant key stays `en-US`.
Tests: `tests/test_v22_language_tags.py` (9) — distinct-text inclusion
(en/en-US/legacy en-us/en_US → 4 items, canonical export), draft/
disabled/wrong-agent/wrong-tenant exclusions, de/sq/gheg separation,
identical-text 409-no-write, create/update canonicalization,
`validate_items` policy, list-filter canonical matching.

### N2 — Windows release-check execution (`scripts/release_check_v2.py`)
Fix: `tool_command()` resolves npm/npx via `shutil.which` (PATHEXT-aware);
Windows `.cmd`/`.bat` shims (incl. paths with spaces) launch as
`[COMSPEC, "/c", shim, *args]` in strict list form — no `shell=True`, no
command strings, fixed safe args. Real `.exe` and POSIX resolutions run
directly. Launch failures (`FileNotFoundError`, `PermissionError`) and
timeouts are recorded as structured FAILED suites (attempted command,
timestamps, `error`, `exit_code: null`, no invented test count); git
check failures are recorded in `checks` instead of aborting (`collect_checks`);
an unwritable evidence path falls back to stdout with
`evidence_written: false` and a non-zero exit. Required suites, real
counts, revision + remote verification retained.
Tests: `tests/test_v22_release_check.py` (11) — mocked Windows shim with
spaces, `.exe` direct, POSIX direct, missing-tool fallback, missing/
permission/timeout structured failures, git-failure recording,
evidence-write success/failure.
**Native Windows: NOT_RUN.** Linux run + mocked-Windows logic tests do
not prove the complete native-Windows checker — WorkBuddy to verify
(exact steps below).

### N3 — empty restore tokens (`services/backup.py`)
Fix: `restore_backup` rejects missing/empty/whitespace-only confirmation
OR expected tokens before any archive processing (previously
`compare_digest("", "")` matched trivially). Constant-time comparison
kept for valid nonempty tokens; wrong-token message unchanged.
Tests: `TestEmptyRestoreTokens` in `tests/test_v22_restore_integrity.py`
(10) — 8 service-level empty combinations with target-untouched sentinel
proof, wrong-token mismatch preserved, API level (empty form field →
422 validation as before; whitespace-only → 400, target untouched).

### N4 — dates becoming phone provenance (`agent/provenance.py`)
Root cause: `29 12 2026` / `am 29 12 2026` chained into one digit run by
`_DIGIT_RUN`, so `29122026` entered the authorized set; a model
reformatting those digits as a callback passed provenance and a generic
confirmation could bless it.
Fix: date-shaped spans with validated ranges (day 1–31, month 1–12,
4-digit year 1900–2099; dotted/dashed also allow 2-digit years) are
**masked out of `transcript_digits`** and **rejected as candidates** in
`looks_like_placeholder` (including word-prefixed `am 29 12 2026`).
Masking is span-local: a real spaced number in the same sentence still
extracts/verifies (`0664 123 456`). Caller-line and contact-record
authorized sources untouched. Failed verdicts still produce the
localized clarification before any confirmation exists (conversation
layer unchanged). Documented limit: purely space-separated 2-digit-year
triples (`29 12 26`) and day/month-swapped spaced forms are not
conclusively dates — they remain numbers by design (not "reject all
spaced numbers").
Tests: `tests/test_v22_provenance_dates.py` (22) — candidate validation
table, transcript extraction (dates in sentences authorize nothing,
numbers survive), reformatted-date-digits attack fails provenance,
real spaced numbers verify, date-only transcript authorizes nothing.

### N11 — release documentation (`V22_RELEASE_MANIFEST.md`, `VOICE_PROFILING.md`, `HANDOVER.md` §21, `BLOCKERS.md`)
- Current (`df8f28f`) vs historical (`3fe7930`/`4e57e84`) labelling made
  explicit; the old evidence JSONs are named as pre-C6 EMPTY-suites
  artifacts — kept intact, never presented as gate proof.
- Wrong pairing corrected: pytest at `3fe7930` was 872 (925 belongs to
  `fa02667`; current 977 at `df8f28f`).
- Nonexistent `VOICE_PROFILING.md` Piper-section pointers replaced with
  the real locations (`DEPLOYMENT.md` §5 `PIPER_WORKER_TEMP_DIR`,
  `config.py`).
- Duplicate/conflicting `STT_LOW_CONFIDENCE_THRESHOLD` rows merged to
  the single composite-confidence description (+ "None never blocks").
- Module counts corrected where stated (model_manifest 13→18,
  training_studio 22→29, restore_integrity 18→28).
- Owner checklist: checkout = current tested SHA; **build → tsc →
  frontend tests** order; explicit warning that `release_check_v2.py`
  **executes migrations** and must run against a scratch
  database/storage with resolved paths verified first.

### Incidental (documented, outside N1–N4)
`tests/test_calendar_booking.py` had a pre-existing date-dependent
failure (raw +1/+2 day arithmetic landing on the closed weekend;
reproduced standalone 2026-12-26, unrelated to this patch). Derived
slots now advance over weekends deterministically; assertions unchanged.
No coverage removed or skipped anywhere in this patch (+52 tests,
925 → 977).

## Gates at `df8f28f` (runner-executed, scratch env)
`DATABASE_URL=sqlite+aiosqlite:////tmp/aca_closeout/scratch.sqlite`,
`STORAGE_LOCAL_ROOT=/tmp/aca_closeout/storage` (resolved paths verified
via `get_settings()` before migrating; fresh DB → `alembic upgrade head`).
ruff **0** · mypy **131 files** · pytest **977 passed ×2** (JUnit:
`docs/evidence/v2/junit_closeout_run{1,2}.xml`) · alembic `v22train01`
upgrade+check ✓ · web build ✓ → tsc **0** → vitest **41 (10)** ·
`release_check_v2.py --all_ok: true` (`release_check_df8f28f.json`:
8 suites ok, `test_counts {tests: 977, web_tests: 41}`, head ==
expected == remote, `evidence_written: true`).

## Preserved / deferred — NOT fixed here (N5–N10, N12)
Recorded unresolved in `docs/BLOCKERS.md` (2026-12-26). In particular:
archive **expansion limits are not implemented** (a compressed-upload
size cap is not an expansion bound); the restore lock is **process-local,
not multi-process** protection; dashboard-supplied caller metadata is
**not verified telephony metadata**; STT regression tests do **not**
establish real-microphone calibration; **no real-model SQ/Gheg or
production-readiness claim** is made. Native Windows release-check
execution: **NOT_RUN**.

## WorkBuddy delta-verification (exact)
Repo: `altink02/ai-call-agent-source`, branch
`arena/f5ba8a97-ai-call-agent-source`.

1. `git fetch origin && git checkout arena/f5ba8a97-ai-call-agent-source`
   — confirm `git rev-parse HEAD` is the docs addendum and
   `git merge-base --is-ancestor df8f28f3ad6bb3d668c7d5ce384c1583f5cf1a32 HEAD`;
   `git show --stat <addendum>` shows docs/evidence only; tree clean.
2. Scratch env (verify resolved paths print the scratch paths BEFORE
   migrating — never the owner `.env`/DB/storage):
   `DATABASE_URL=sqlite+aiosqlite:////tmp/aca-review/scratch.sqlite STORAGE_LOCAL_ROOT=/tmp/aca-review/storage`
3. `python scripts/release_check_v2.py --revision df8f28f3ad6bb3d668c7d5ce384c1583f5cf1a32 --out /tmp/release_check_review.json`
   — expect `all_ok: true`, counts `{tests: 977, web_tests: 41}`.
4. Focused regressions:
   `pytest tests/test_v22_language_tags.py tests/test_v22_provenance_dates.py tests/test_v22_release_check.py tests/test_v22_restore_integrity.py tests/test_v22_training_studio.py tests/test_v22_backup.py tests/test_v22_phase_a.py tests/test_v22_phase_b.py tests/test_calendar_booking.py -q -o addopts= -p no:randomly`
5. **N1 spot-check (DB):** seed/keep an approved example with language
   `en-us`; create `en-US` dataset → included, exported as `en-US`;
   same text also tagged `en` → creation 409, no dataset row.
6. **N3 spot-check:** restore attempt with whitespace-only confirmation
   → 400 `non-empty confirmation token`, target counts unchanged.
7. **N4 spot-check:** caller says `Am 29 12 2026 …` (date only) → any
   callback proposal from those digits is refused with the localized
   number request, never a confirmation question.
8. **N2 native Windows (the NOT_RUN item):** on Windows, fresh checkout
   at `df8f28f`, scratch `DATABASE_URL`/`STORAGE_LOCAL_ROOT`, run
   `py scripts/release_check_v2.py --revision df8f28f…` — expect the web
   suites to launch through `npm.cmd`/`npx.cmd` shims (recorded `cmd`
   shows `cmd.exe /c …npm.cmd`); then break PATH for node and re-run:
   expect structured failed web suites (`error: FileNotFoundError…`,
   `exit_code: null`), evidence JSON still written, exit non-zero,
   `all_ok: false`.
