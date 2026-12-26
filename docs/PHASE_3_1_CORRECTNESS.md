# Phase 3.1 — Correctness round (business actions, factual claims, honest responses)

Date: 2026-12-22 · Branch `arena/f5ba8a97-ai-call-agent-source` · Status: implementation
complete locally; push/handover pending owner agreement (see HANDOVER §10).

This round answered one question: **when the assistant says something happened, is it
true?** Research rounds were explicitly ruled out — everything below is implemented,
tested, and gated.

---

## 1. Findings and disposition

| # | Finding (from the review) | Disposition | Evidence |
|---|---|---|---|
| F1 | `create_support_ticket` was a timeline event only — no `support_tickets` row | **FIXED** | handler persists a real row; `test_ticket_creation_creates_real_row_with_matching_reference` |
| F2 | `request_callback` was a timeline event only — no `callbacks` row | **FIXED** | handler queues a real row; `test_callback_request_creates_pending_row_with_matching_reference` |
| F3 | Spoken references could be placeholders unrelated to any record | **FIXED** | deterministic `T-`/`R-` sha256 references; spoken text and stored row read the same dict |
| F4 | Success confirmations possible when the service was missing or the write failed | **FIXED** | missing service → honest "not available" failure; write exception → "I won't claim it was taken"; `test_failed_write_cannot_generate_success_confirmation` |
| F5 | Retried actions could create duplicate rows | **FIXED** | lookup-before-insert + unique `(tenant_id, reference)` index; duplicate re-reads the existing row (`duplicate: true`); `test_retry_same_action_does_not_duplicate` |
| F6 | Callback wording implied a call was placed / a time was guaranteed | **FIXED** | stored + spoken status always `pending`, with explicit "no callback time confirmed yet" in de/en/sq |
| F7 | Owner had no view of the saved records | **FIXED** | Contacts page now lists tickets and callbacks (same reference/status the caller heard); `test_records_survive_restart_and_are_listed_for_the_owner` |
| F8 | "Number appears somewhere in business data" counted as proof | **REJECTED (owner) → FIXED** | FactGuard binds price/currency/qualifier/unit/hours/exceptions to the named service record; retrieved-paragraph numbers are never auto-approved |
| F9 | Service A's price could validate a Service B claim | **FIXED** | `test_service_a_price_cannot_validate_service_b` — mismatch renders Service B's canonical price |
| F10 | "from"/"ab" and unit qualifiers were dropped from the prompt | **FIXED** | prompt renders `Herrenschnitt: ab 35 EUR ab 30 Min.`; editor gained a qualifier select + unit field |
| F11 | Unknown dates could be declared open/closed | **FIXED** | no matching exception → neutral replacement; unanchored open/closed claims also neutral; `test_unknown_date_is_never_invented` cases |
| F12 | Critical claims could stream to TTS before validation | **FIXED** | one approved output path: `guard.feed` in the stream loop, `flush` before `final_text`; `test_on_delta_only_receives_approved_text` asserts the wrong price never reaches `on_delta` |
| F13 | Action claims had no evidence requirement | **FIXED** | ticket/callback claims held to end-of-turn and matched against `Evidence(action, record_id, reference)`; wrong action or wrong reference → neutral; paraphrases blocked in de/en/sq |
| F14 | Unimplemented appointment tools could be narrated as booked | **FIXED** | booking claims without a booking tool → neutral; `test_action_claim_without_tool_is_not_spoken` |
| F15 | `set_call_language` could fake a successful switch | **FIXED** | now returns `language_switch_unavailable`, preserves the current language, honest explanation; no partial switch possible |
| F16 | `pipeline.py` silently defaulted conversation language to German | **FIXED** | `or "de"` removed |
| F17 | Voice selection trusted filename guesses; missing metadata treated as compatible | **FIXED** | resolver tiers exact-locale → base → `mul`, refuses `voice_language_unverified`/`voice_language_mismatch`; readiness exposes `language_verified` per voice + a `voice_language_metadata` item |
| F18 | Date decisions used a hard-coded city / naive clock | **FIXED (tool layer)** | `get_holiday_status`/`check_calling_hours` use the configured services timezone (UTC fallback); prompt `_call_time` stays timezone-aware **and** cache-stable (WorkBuddy's repair untouched) |
| F19 | Blocked claims logged with unredacted customer text | **FIXED** | guard events are sha256-16 digests + bounded list (`MAX_EVENTS`); `test_event_payloads_are_redacted` |
| F20 | Timeline events as *substitute* for persistence | **FIXED** | audit fires **after** the row exists and points at the stored `reference`/`record_id`; never the other way round |
| F21 | Schema-level `AgentSessionConfig.timezone` default `Europe/Berlin` | **DEFERRED** | changing the schema default risks the prompt-stability tests and existing tenant rows; tool layer already honours configured tz with UTC fallback. Owner decision recorded |
| F22 | Broad TTS rewrite / persistent Piper integration | **NOT DONE (out of scope by instruction)** | feasibility probe `scripts/piper_persist_probe.py` (opt-in, no downloads, no gain claimed) left for the owner machine; no runtime wiring |
| F23 | `create_unique_constraint` on SQLite | **NOT REPRODUCIBLE after fix** | initial migration attempt used an ALTER SQLite cannot do → replaced with a unique index declared identically in the model; `alembic check` clean, `test_migration_matches_the_models` green |

## 2. Design decisions (deterministic, auditable)

- **References are content-addressed:** `T-`/`R-` + `sha256(tenant | call | subject|phone…)[:10]`.
  Same action → same reference → the retry is *recognised*, not duplicated. A different
  tenant or a different payload produces a different reference (cross-tenant collision
  impossible by construction).
- **Three outcome states, honestly separated:** confirmed saved (row + reference returned),
  confirmed failed (service missing / validation error — spoken as unavailable), outcome
  uncertain (write raised after the attempt — spoken as "couldn't save, won't claim";
  the retry path re-looks-up before trying again).
- **FactGuard is a sentence-level gate, not a second model:** structured facts only, no
  network, no paid API. Regexes are *additional* protection for claim detection — never
  presented as a complete factual guarantee.
- **One output path:** text and voice both consume the approved stream (`_emit_approved`
  closure). There is no "stream now, retract later" path.
- **Neutral replacement is localized** (de/en/sq) and by construction promises no
  callback, booking, transfer, or time (asserted in tests).

## 3. Gates (this round)

| Gate | Result |
|---|---|
| `ruff check apps/api tests scripts` | clean |
| `mypy apps/api/app` (+ correctness tests) | Success, 95 source files |
| `pytest -m "not voice and not sip and not gpu and not load"` | **384 passed** (baseline 341 + migration 5 + correctness 41 − overlap) |
| `alembic upgrade head` / `alembic check` | head `p31a0bfref01`; check clean; `test_migration_matches_the_models` green |
| `npx tsc --noEmit` (apps/web) | 0 errors |
| `next build` (apps/web) | success |
| `vitest run` | 10/10 |

Deterministic tests are **not** evidence of multilingual model quality, microphone
behaviour, or latency — those remain owner-machine blockers P3.1-L1/Q1/V1.

## 4. Demonstration narrative (what the owner will see)

1. Caller (German): *"Ich habe ein Problem mit meinem Termin, das sollte verschoben werden."*
   → assistant asks what happened → caller explains → assistant:
   **"Ihr Anliegen ist gespeichert. Vorgangsnummer T-XXXXXXXXXX, Status: offen."**
2. Owner opens **Contacts → Saved support tickets**: the same `T-XXXXXXXXXX`, subject,
   status `open`, timestamp. No placeholder, no invented number.
3. Caller: *"Können Sie mich morgen zurückrufen?"* → assistant saves the request and says
   **"…Status: vorgemerkt. Es ist noch kein Rückrufzeitpunkt bestätigt."** — the callback
   list shows the same `R-XXXXXXXXXX`, status `pending`. No claim that anyone called.
4. If the database were unavailable, the caller would hear that the request **could not**
   be saved — never a reference, never a success.
5. Wrong price claim by the model (*"85 EUR"*) is replaced in-stream with the stored
   price (`79 EUR`) before any audio is queued; the wrong number never reaches the
   speaker.

## 5. Deliberately not claimed

- No performance gains (persistent Piper is unmeasured — probe only, opt-in).
- No multilingual intelligence, dialect, microphone or latency claims from these tests.
- No appointment booking: the tool stays visibly unavailable and its claims stay blocked.
- No automatic outbound calling: a saved callback is a queued request, nothing dials.
- WorkBuddy's P3.1-L1 / Q1 / V1 blockers remain open.

---

## Round 2 — end-to-end connections (bounded completion patch, 2026-12-22 evening)

Base: `e9fcec4de801706f2473e7e5d53ba96885711024`. Each finding was first reproduced with a
failing regression test (`tests/test_phase31_end_to_end.py`), then fixed; the suite below is
deterministic (scripted model/provider). Genuine-inference results are reported separately
(§2.7) and are NOT mixed into the deterministic evidence.

### 2.1 Findings

| # | Finding | Reproduced | Disposition |
|---|---|---|---|
| R1 | Conversation executor never passed `confirmed` to `ToolContext` and had no pending-action state — a ticket call through the conversation always returned "confirmation required", so no ticket could ever be saved from a real conversation | YES (`test_request_asks_confirmation_and_approval_saves_exactly_one_ticket` failed: reply was neutral, no pending question) | **FIXED** — server-owned pending action in `AgentSession` (`_pending_action`): proposed action + validated arguments stored server-side, localized confirmation question (de/en/sq), approval bound to session/tenant/call/contact/action/arguments, approval executes ONLY the pending action with `confirmed=True`, rejection cancels, any unrelated caller turn discards the proposal, changed arguments create a new proposal/question, repeated request asks again, unbound tool names are refused outside the model, registry permission checks still run on approval |
| R2 | Ticket status wording ("Status: offen") interpreted as a business opening-hours claim → spoken ticket confirmation replaced by the neutral sentence (reference lost) | YES (ticket `spoken` through `TurnGuard` returned neutral for de/en/sq) | **FIXED** — `_STATUS_PHRASE` is masked before hours detection and reference+action-context sentences are exempt from hours classification; `test_ticket_status_is_not_an_opening_hours_claim`, `test_ticket_spoken_text_through_guard_stream_and_fallback` |
| R3 | Generic ticket/request patterns took precedence over callbacks ("Your callback request is saved…" classified as ticket claim → neutral) | YES (`test_callback_spoken_text_is_not_a_ticket_claim_and_keeps_reference` failed) | **FIXED** — domain words decide the action (`_CALLBACK_DOMAIN` before ticket; callback patterns cover saved/pending word order); `test_callback_claim_not_misclassified_as_ticket`, existing paraphrase tests still blocked |
| R4 | Confirmation references dropped from the streamed reply / model text without reference trusted | YES (model text "Your request is saved." with evidence returned without reference) | **FIXED** — structured action-specific rendering from verified `Evidence(action, record_id, reference, status)`: `render_confirmation()` produces canonical de/en/sq confirmation with the STORED reference and STORED status; invented extras (callback time) are dropped; reference-only sentences with a wrong/unrelated reference are blocked; raw internal UUIDs are blocked; sentences are space-joined correctly |
| R5 | Existing SQLite DB got the new column only via `_reconcile_sqlite_columns`; the new unique/normal indexes were never created; duplicate pre-existing references undetected | YES (`_reconcile_sqlite_indexes` missing; disposable copy of the owner DB lacked `callbacks.reference` and both indexes) | **FIXED** — `_reconcile_sqlite_indexes()` creates missing model indexes idempotently, skips unique indexes when duplicate rows exist (rows preserved, conflict reported via log + returned list + `verify_schema` degraded reason); `init_models` calls it after column reconciliation |
| R6 | Concurrent retries on separate DB sessions could raise IntegrityError and report failure even though a row was saved | YES (`test_simultaneous_callback_retries_create_one_pending_row` failed) | **FIXED** — `ToolServices._insert_idempotent()`: insert → on IntegrityError/locked rollback → poll-re-read committed row → both callers get the SAME stored reference/status; sessions remain usable; different requests keep different references (priority/category/language included in the reference hash) |
| R7 | Tool handler spoken text hardcoded status ("offen"/"pending") instead of the stored status | YES (inspection; covered by R2/R4 tests) | **FIXED** — ticket/callback handlers use `confirmation_from_result()` with the stored status |

Not reproduced / unchanged: no other gaps found in the reviewed paths. No model downloads, no
runtime changes, no storage/Docker/LucidLink/pagefile changes, no persistent-Piper work.

### 2.2 Confirmation workflow rules implemented

- Pending action is created only after schema validation of the arguments; invalid arguments
  never become a pending question.
- Fingerprint = sha256(tenant, call, contact, action, canonical arguments) — approval is
  bound to this session/customer/action/argument set.
- The confirmation question is server-owned and localized (de/en/sq); model text that
  claimed success before confirmation is held by the guard and discarded.
- On approval the server executes the pending action directly (model is not asked again),
  then speaks the structured confirmation built from the stored result.
- Any caller turn that is not an unambiguous yes/no discards the proposal; "yes" with a
  question mark or extra content is not an approval. Questions > 8 words are never approvals.
- Permission checks and the enabled-tool binding list are enforced in the registry/session,
  never by the model; `confirmed=True` is only ever set by the approval path.

### 2.3 Tests added (`tests/test_phase31_end_to_end.py`, 27 tests)

- `TestTicketConfirmationWorkflow` (8): request→question→approval→one row→same reference→
  owner-visible list; localized questions (en/sq); rejection cancels + later "yes" ignored;
  changed arguments new confirmation; unrelated turn clears proposal; repeated request asks
  again and does not duplicate; authorization outside model (permission denied on approval);
  unbound tool refused.
- `TestConfirmationsSurviveGuard` (11): ticket and callback spoken strings through
  `approve`, streaming with chunk sizes 1/5/9/13/whole, and `emit_fallback` for de/en/sq
  (reference preserved, no neutral, no invented callback time); ticket status not hours;
  callback not ticket; missing-reference claim gets structured confirmation; negative cases
  (failed write, wrong action, unrelated record, wrong reference, raw UUID).
- `TestSqliteUpgrade` (2): pre-correctness DB → column + both indexes created, rows/config
  preserved, repeated reconcile idempotent, writes work afterwards; pre-existing duplicate
  references reported, rows NOT deleted, unique index skipped.
- `TestConcurrentDuplicateRequests` (2): simultaneous ticket and callback retries from
  separate sessions → one row, same reference, one duplicate flag, sessions usable,
  different request not merged.
- `TestCompleteDemonstration` (4): A ticket, B callback, C failed write, D engine restart.
- Existing `test_phase31_correctness.py`: 4 assertions updated for the intentional
  structured-rendering change (claims with matching evidence now return the canonical
  confirmation with stored status instead of the model's exact sentence); 41 tests still pass.

### 2.4 Gates (this round)

| Gate | Result |
|---|---|
| `ruff check .` | clean |
| `mypy apps/api/app packages/provider-sdk packages/tool-sdk` | Success |
| `pytest -m "not voice and not sip and not gpu and not load"` | **413 passed, 1 skipped** |
| `tests/test_phase31_correctness.py` + `tests/test_phase31_end_to_end.py` | 68 passed |
| `alembic check` | unchanged (no model changes; `p31a0bfref01` head) |
| Web build | not rebuilt (no web changes) |

### 2.5 Database results — fresh vs upgraded

- **Fresh DB (tests):** `create_all` creates the schema with `callbacks.reference` and both
  indexes; all tests green.
- **Disposable copy of the owner's pre-correctness `dev.db`:** column `callbacks.reference`
  added; indexes `ix_callbacks_reference` + `uq_callbacks_tenant_reference` created; row
  counts and the agent's `business_facts` identical before/after; second reconcile run
  created nothing; conflicts none.
- **Owner's real `dev.db` (live startup on this code):** backup first
  (`<workspace>/data/backups/dev.db.pre-correctness2-*.bak`, SQLite backup API, WAL-safe);
  API startup logged "schema drift repaired: missing indexes were created"; `callbacks.reference`
  and both indexes verified present; existing data unchanged (8 agents, 3 tenants).

### 2.6 SQLite/WAL backup and recovery (short)

1. Stop the API (the only writer).
2. Copy `data/dev.db`, `data/dev.db-wal` and `data/dev.db-shm` together, or use the SQLite
   backup API (`sqlite3 dev.db ".backup backup.db"` / Python `sqlite3.Connection.backup`) —
   a plain copy of `dev.db` alone while WAL is non-empty loses recent commits.
3. Store the backup outside the repository; never upload the owner's database.
4. Recovery: stop the API, replace all three files with the backup set, restart; startup
   reconciliation re-adds missing columns/indexes idempotently.
5. Duplicate references: startup reports them and keeps the rows; resolve manually, then
   restart to create the unique index.

### 2.7 Genuine inference vs deterministic tests

- **Deterministic (executed):** all 27 tests above with a scripted model.
- **Genuine Qwen3-1.7B via the real app (executed, recorded separately):**
  * Prompt „Bitte legen Sie einen Vorgang an: Termin verschieben.“ → model did NOT call
    `create_support_ticket`; it asked for appointment details. **Limitation:** the 1.7B model
    does not reliably select the ticket tool from an indirect request.
  * Prompt „Erstelle bitte ein Support-Ticket. Betreff: Termin verschieben.“ → model called
    `create_support_ticket`; server held it and asked „Soll ich Ihr Anliegen „Termin
    verschieben“ als Vorgang speichern? Bitte antworten Sie mit Ja oder Nein.“; caller „Ja.“
    → „Ihr Anliegen ist gespeichert. Vorgangsnummer T-5604882827, Status: offen.“ and the row
    `T-5604882827 / Termin verschieben / open` existed. (Test row and temporary tool binding
    removed afterwards.)
  * Callback prompt „Bitte rufen Sie mich unter 0170 1234567 zurück.“ → model called
    `request_callback` and the row `R-C61428B650 / pending` was stored, but the model's own
    wording was poor (mentioned a raw record UUID and an odd sentence); the new raw-UUID
    guard blocks such IDs, but the general wording weakness of the 1.7B remains a model
    limitation (BLOCKERS P3.1-Q1). Test row removed.
- **NOT RUN this round:** human microphone re-test, latency, model benchmarks, web build.

### 2.8 WorkBuddy procedure to test this exact version

1. `git pull` (branch `arena/f5ba8a97-ai-call-agent-source`); `python scripts/dev.py verify`
   → expect **413 passed, 1 skipped**.
2. Back up the database (see §2.6), then start `python start_llm.py` and
   `python run_local.py --no-browser`; `GET /api/v1/system/version` shows the tested revision.
3. Check `data/dev.db`: `callbacks` has `reference`, indexes `ix_callbacks_reference` and
   `uq_callbacks_tenant_reference` exist.
4. In the console: send „Erstelle bitte ein Support-Ticket. Betreff: Test“ → expect a German
   confirmation question; answer „Ja.“ → expect a reference `T-…` and Status: offen; answer
   „Nein.“ to a new proposal → nothing saved.
5. Restart the API and confirm the saved ticket still appears in the owner's ticket list.
# 6. Integration — connection regression suites on the round-2 implementation (2026-12-23)

Two completion efforts landed on this branch: round 2 (§"Round 2" above,
commit `0af4c14`) implemented the server-owned confirmation workflow, structured
confirmations, safe SQLite upgrade and race-safe persistence; this session's
continuation was rebased onto it WITHOUT discarding either side (no force-push;
`0af4c14` is untouched). The implementation of record for findings R1–R7 is
round 2; this continuation contributes:

* **registry hardening** (`tool_sdk`): `ToolResult.error_code`
  (`confirmation_required`) and argument validation moved BEFORE the
  confirmation gate, so an invalid proposal fails as invalid and can never
  become a pending action (round 2 validates in the conversation; both layers
  now agree);
* **`tests/test_phase31_connections.py` (29 tests)** — the source-review
  connection findings written as regression tests over the integrated
  implementation: request → question → approval → ONE ticket with the stored
  reference spoken and owner-visible; rejection/changed-args/unrelated-turn
  invalidation; late "yes" never executes a discarded proposal; model-supplied
  `confirmed` flag not trusted; validation-before-gate; strict approval verdict
  table (`_approval_decision`, de/en/sq, rejection wins, `Ja, aber…` and
  `Nej.` are NOT approvals); callback conversation chain (validated number →
  one pending record → honest pending announcement with the stored reference);
  guard streaming with awkward chunk boundaries + tool-only fallback failure
  (no false confirmation); duplicate-request recovery on separate sessions
  (deterministic conflict → rollback → reread → same stored result, uncertain
  ≠ confirmed failure, different requests not merged);
* **`tests/integration/test_phase31_existing_db.py` (7 tests)** —
  complementary to `TestSqliteUpgrade`: the alembic `upgrade head` path on a
  seeded pre-correctness copy (subprocess), fresh-creation index presence,
  repair of an index dropped from an existing file, owner `alembic_version`
  never stamped by the SQLite path, workflow after upgrade, full engine
  restart visibility;
* docs integration (this section, HANDOVER §12, matrix rows below).

## 6.1 Findings → tests (integrated state)

| Finding (this session's numbering) | Round-2 disposition | Verified by (this suite) |
|---|---|---|
| 1 Conversation never passed `confirmed` — no real ticket could persist | R1 **FIXED** (server-owned `_pending_action`) | `test_request_asks_confirmation_then_approval_saves_one_ticket` |
| 2 Valid confirmations destroyed by the guard (status-as-hours, callback-as-ticket) | R2/R3/R4 **FIXED** (`_STATUS_PHRASE` mask, domain words, `render_confirmation`) | `test_ticket_status_sentence_is_not_business_hours`, `test_english_callback_confirmation_is_not_a_ticket_claim`, `TestConfirmationStringsSurviveGuard` (stream + fallback, de/en/sq) |
| 3 SQLite startup never added indexes | R5 **FIXED** (`_reconcile_sqlite_indexes`) | `test_existing_database_gets_missing_unique_index_on_startup`, alembic + startup-path upgrade tests |
| 4 No conflict handling — losing writer raised with a dirty session | R6 **FIXED** (`_insert_idempotent`) | `test_conflict_rolls_back_rereads_and_session_stays_usable`, `test_conflict_does_not_report_confirmed_failure`, `test_simultaneous_retries_converge_on_one_row`, `test_different_requests_are_not_merged` |
| 5 Verdict pattern missed `Ja, bitte!` | covered by round-2 word sets | `test_confirmation_verdict_recognizes_approvals_and_rejections` |

## 6.2 Test files and counts (integrated)

| File | Tests | Owner |
|---|---|---|
| `tests/test_phase31_end_to_end.py` | 27 | round 2 (`0af4c14`) |
| `tests/test_phase31_connections.py` | 29 | this continuation |
| `tests/integration/test_phase31_existing_db.py` | 7 | this continuation |
| `tests/test_phase31_correctness.py` | 41 | round 1 (4 assertions updated in round 2) |

**Full suite after integration: `450 passed` (56 s)**. Gates: `ruff check .`
clean · `mypy apps/api/app packages/tool-sdk` Success (97 files) ·
`alembic check` no drift (head `p31a0bfref01`) · web untouched by this
integration (round-1 `tsc`/`next build`/`vitest` remain valid).

## 6.3 Fresh vs upgraded database results

| Path | Scenario | Result |
|---|---|---|
| Fresh | new SQLite file → `init_models` path (`create_all` + reconcilers) | full schema + phase-3.1 indexes; repeated startup adds nothing |
| Upgraded (alembic) | seeded copy at `p31a0bfacts01` → `upgrade head` (subprocess) | column + unique index added; agent business facts, contacts, tickets preserved; legacy callback keeps `NULL` reference; re-upgrade no-op; ticket/callback workflow works after |
| Upgraded (SQLite startup, owner path) | same seeded copy → reconcilers | same preservation; owner `alembic_version` NOT stamped or rewritten; repeated startup idempotent; workflow works |
| Conflict | duplicate non-NULL `(tenant, reference)` rows, index missing | index NOT created; ERROR reported (log + conflict list + `verify_schema` degraded); BOTH rows intact |
| Restart | ticket written → engine disposed → new engine | record visible; further writes work |

## 6.4 Genuinely executed vs NOT RUN

**Executed here:** 450 deterministic tests (scripted model, no inference);
alembic upgrade/check on disposable copies of a seeded pre-correctness
database; SQLite startup reconciliation on disposable copies. Round 2 additionally
reported a genuine small-model run in §2.7 (separate from deterministic evidence).

**NOT RUN here:** PostgreSQL/Docker schema paths (no PostgreSQL in this
environment — alembic remains the PostgreSQL path, untested this round);
microphone hardware; WorkBuddy's owner benchmark. Those stay on the owner
machine (blockers P3.1-L1/Q1/V1 unchanged).

## 6.5 WorkBuddy procedure for THIS version (short)

Round 2's §2 procedure applies verbatim; the deltas from this integration:

1. Fetch this revision; review the combined diff (round-2 implementation +
   `tool_sdk` registry gate order + the two regression suites).
2. **Back up the owner DB first** (stop the app, copy `data/*.db` + `-wal`/`-shm`,
   or `sqlite3 data/app.db ".backup backup.db"`). SQLite needs no migration: the
   startup path adds columns and indexes itself. Do NOT run alembic against the
   SQLite owner DB — its `alembic_version` is deliberately left untouched;
   alembic `upgrade head` remains the PostgreSQL path.
3. Gates: `ruff check .` · `mypy apps/api/app packages/tool-sdk` ·
   `pytest tests/ -q` (expect **450 passed**) · `alembic check`.
4. Connection/DB spot-check:
   `pytest tests/test_phase31_connections.py tests/integration/test_phase31_existing_db.py -q`.
5. If the startup log reports duplicate-reference conflicts: resolve the listed
   rows MANUALLY (nothing was deleted), then restart; repeated startups are
   idempotent.
6. Genuine-model tool selection, microphone and latency tests remain separate
   on the owner machine — scripted tests are not those.


---

## 7. Combined-version local integration check (2026-12-22 23:20–23:59)

Verdict: **COMBINED CORRECTNESS CHECK: PASS** — after two bounded local repairs
recorded below. The optional short owner-assisted voice check was **NOT RUN**;
the language-quality and latency blockers stay open. This is not a
production-readiness approval.

### 7.1 Exact revisions

- **Remote inspected:** `94eaad0d5281774b9b16a2d85eea3a140439689d` — three commits on
  top of the round-2 implementation `0af4c14`: `9d07b3c` (`tool_sdk`
  `error_code` + validation before the confirmation gate), `ca6627b` (connection +
  existing-database suites), `94eaad0` (docs integration). No newer commits were
  present. `git merge-base --is-ancestor 0af4c14 94eaad0` → true; the local branch
  was fast-forwarded only (no reset, no force-push, no uncommitted work existed).
- **Bounded local repairs on top (committed and pushed with this check):**
  - `a636a626be88bb733245965c8222887b1ac228fb` — test isolation: three tests in
    `test_phase31_connections.py` reused subjects/phone also created by
    `test_phase31_correctness.py` / `test_phase31_end_to_end.py` in the same session
    DB. Running the four requested files in the requested order produced
    **3 failures** (ticket count 2≠0, commit-failure never reached, duplicate
    callback row); each file alone passed (41/27/29/7). Test-specific
    subjects/phone make the suite order-independent without weakening assertions.
  - `e43a1dfeb634c9c5725734d72f42b8465d799fd6` — FactGuard callback paraphrase:
    during real-model acceptance the 1.7B answered
    „Ich habe den Callback für den Ruf unter … erhalten. Sie werden bald
    zurückgerufen.“ although the pending row existed — the sentence was not
    recognised as an action claim, so the reply lost the stored reference and
    promised a callback. Reproduced by a new failing regression test
    (`test_paraphrased_callback_receipt_and_call_promise_are_replaced`); German/
    English receipt and passive callback-promise paraphrases now render ONE
    canonical stored-status confirmation (deduplicated) and stay neutral without
    evidence.
- **Running / tested code revision:** `e43a1dfeb634c9c5725734d72f42b8465d799fd6`
  (this documentation commit is docs-only; runtime code unchanged). API
  `GET /api/v1/system/version` reports `build_revision = e43a1df…`; API process
  started by `run_local.py` with working directory = repo and `--app-dir apps/api`;
  dashboard `:3000` `/login` HTTP 200; llama.cpp `:8080` `/health` `{"status":"ok"}`.
  The `BUILD_REVISION` label was set from `git rev-parse HEAD` of that tested code
  revision, never to a newer unreviewed commit.

### 7.2 Database protection and schema status

- **Actual path:** `ai-call-agent-source/data/dev.db` (default
  `sqlite+aiosqlite:///./data/dev.db`; API working directory is the repo; no `.env`
  override exists).
- **WAL-safe backup** via Python `sqlite3.Connection.backup` while the API was
  running: `<workspace>/data/backups/dev.db.pre-combined-20261222-234227.bak`
  (2,527,232 B, `integrity_check` ok; counts 3 tenants / 8 agents / 3 contacts /
  0 tickets / 0 callbacks). Private and local; not committed.
- **Schema verified present:** `callbacks.reference` column,
  `ix_callbacks_reference` and `uq_callbacks_tenant_reference` indexes (support
  tickets schema unchanged). No Alembic command was run against the owner SQLite
  DB; upgrade/conflict paths were exercised only on disposable test databases
  (`tests/integration/test_phase31_existing_db.py`, 7 passed).

### 7.3 Tests, lint and web build (actual counts)

- Four requested files **together**, after repairs: **105 passed** (41 correctness
  + 28 end-to-end + 29 connections + 7 existing-DB), 121.9 s.
- Before the two repairs: 102 passed / 3 failed in that combined order; each file
  alone: 41 / 27 / 29 / 7 passed.
- Full non-hardware suite (`-m "not voice and not sip and not gpu and not load"`):
  **450 passed, 1 skipped** (245.6 s; skip is the pre-existing environment-dependent
  eSpeak/aiortc test). `ruff check .` clean; `mypy apps/api/app packages/tool-sdk`
  Success, 97 files.
- **Frontend:** not rebuilt just because the backend moved. Source check showed the
  last web commit `1fee709` (records view) post-dated the served build (17:34), and
  the served `.next` output contained neither `/contacts/tickets/list` nor the
  records dictionary strings. Rebuilt (`npm run build`, success) only after that
  verification; built server chunks now contain `/contacts/tickets/list`,
  `/contacts/callbacks/list` and `records.tickets`/`Saved support tickets`.
  Dashboard restarted and `/login` returns 200.

### 7.4 Real-model acceptance (Qwen3-1.7B, existing llama.cpp `:8080`, `simulated=false`)

Temporary clearly-labelled test agents were used (then soft-deleted); no manual
tool invocation was counted as model selection.

- **A. Ticket:** „Erstelle bitte ein Support-Ticket. Betreff:
  P3.1-COMBINED-CHECK Termin verschieben.“ → model called
  `create_support_ticket`; server asked the German confirmation question; stored
  count before approval = 0. „Ja.“ → **exactly one** row `T-577469C9B5`, status
  `open`, subject as labelled; reply „Ihr Anliegen ist gespeichert. Vorgangsnummer
  T-577469C9B5, Status: offen.“; stored row and owner-visible
  `/contacts/tickets/list` match the displayed reference.
- **B. Rejection:** separate session, proposal „P3.1-COMBINED-CHECK Ablehnung“ →
  confirmation question; „Nein.“ → „In Ordnung, ich habe nichts gespeichert.“;
  count for that subject stayed 0.
- **C. Callback:** „Bitte rufen Sie mich unter 0170 5550124 zurück. Grund:
  P3.1-COMBINED-CHECK Rückruf.“ → model called `request_callback`; stored
  `R-55569EF916`, status `pending`, phone/reason as above; reply „Ihre
  Rückrufanfrage ist gespeichert — Referenz R-55569EF916, Status: vorgemerkt. Es
  ist noch kein Rückrufzeitpunkt bestätigt.“; owner list matches; no claim that a
  call was placed or a time guaranteed. (The pre-fix wording from the same model
  is the defect fixed by `e43a1df`.)
- **D. Persistence:** API restarted once; both labelled records
  (`T-577469C9B5`, `R-55569EF916`) remained visible in the owner lists with the
  same reference/status.
- **Indirect-request / tool-selection weakness (recorded, not hidden):** on the
  temporary callback agent, „Bitte rufen Sie mich unter … zurück. Grund: …“
  produced a digit-confirmation question instead of a tool call; the same model
  selected `request_callback` on the existing Local Qwen agent with „Rufen Sie
  mich bitte unter … zurück.“ and with the explicit „Grund: …“ prompt. Ticket
  selection still needs an explicit „Erstelle bitte ein Support-Ticket. Betreff:
  …“ request. This is the existing P3.1-Q1 model limitation; no prompt/model
  rewrite was started.
- **Short owner-assisted voice confirmation check:** **NOT RUN** — the owner did
  not participate in this session; no claim is made that the saved reference was
  heard through the real microphone/voice path. No multilingual microphone
  benchmark was repeated.

### 7.5 Remaining blockers (unchanged)

P3.1-L1 **PARTIAL** (latency targets missed), P3.1-Q1 **FAIL** (1.7B quality;
Qwen3-4B deferred on disk/RAM), P3.1-V1 **PASS with limits** (earlier owner mic
test); persistent-Piper runtime not implemented; PR #1 unmerged; shared-branch
development handed back to Arena after this check.
