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
