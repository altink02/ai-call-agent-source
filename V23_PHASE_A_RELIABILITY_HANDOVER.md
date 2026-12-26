# V2.3 Phase A — Reliability & Business-Action Safety Handover

**Candidate:** `2f26cc39ae457ee6fb0491d03fa6a6131a0b7413` (tested runtime)
**Branch:** `arena/f5ba8a97-ai-call-agent-source`
**Baseline:** `41c684f97a3f163009fc635bd89c81c8591d9a70` (docs HEAD over tested `47ed32a`)
**Release gate:** `docs/evidence/v2/release_check_2f26cc3.json` — `all_ok: true`
(against `2f26cc3`: HEAD == remote == tested SHA, clean tree; lint ✓, types ✓,
backend tests **1049** ✓, alembic upgrade+check ✓, web build/tsc/vitest **41** ✓)
**This handover** is committed in a follow-up docs-only commit on top of the
tested SHA (zero runtime diff — verify with `git diff 2f26cc3..HEAD --stat`).
That docs commit is the freeze HEAD. Prior audited commits
`df8f28f`/`05dbe2c`/`47ed32a` are preserved untouched. No force-push, no
default-branch merge. **This is not a production-readiness claim.**

**Evidence honesty:** everything below is *scripted-model* evidence (deterministic
fake LLM + real database/services), same class as the preserved 25-scenario
bundle. **Real-model validation is NOT_RUN** in this sandbox: no Ollama/llama
binary, nothing listening on 11434/8080, no model files. Real-speech and
human-microphone validation likewise NOT_RUN (unchanged prerequisites).
Section 6 gives exact retest instructions for independent hardware.

---

## 1. B1–B8 finding → fix mapping

### B1 — Authoritative action outcomes (no false success) ✓ fixed, DB-proven

New `apps/api/app/agent/action_state.py`: `ActionOutcome` with status taxonomy
`none / missing_information / awaiting_confirmation / authorized_execution /
successful_result / failed_result / cancelled / superseded /
already_completed / ambiguous_execution_outcome`, rendered to localized
de/en/sq sentences from stored evidence fields (`action`/`reference`/`status`
via the existing canonical `render_confirmation`), never from model wording.

- `conversation.py` records the outcome at **every** transition: proposal
  created (awaiting), caller rejects (cancelled), caller answers anything
  else (superseded — details survive only as draft context), caller approves
  (authorized execution → succeeded/failed from the real `ToolExecution`),
  interrupt mid-execution (ambiguous — honest uncertainty, never success or
  failure dressed up).
- **Protected turns** (action-family intent, active booking draft, or
  just-succeeded/ambiguous follow-up): `TurnGuard(hold_all=True)` holds
  *every* model sentence until the outcome is known; the spoken/persisted
  reply is then server-rendered from the outcome. This acts **before**
  streaming, so the voice/TTS path and text console both only ever receive
  approved or outcome-rendered text. This is not a word blacklist — the
  previous claim-pattern guard remains as defense-in-depth underneath.
- **Bare approval with no pending proposal** ("Ja." after cancel/supersede/
  failure/success) is answered directly from the recorded terminal outcome;
  the model is not consulted, so the de_booking_correction T3 false-"saved"
  shape cannot recur in any wording. A second "Ja." after a real booking
  re-mentions the stored booking truthfully and writes nothing.
- Simulated console messaging is reported as *prepared, not sent*
  (`send_sms`/`send_confirmation_message` localized spoken + `simulated`
  flag through outcome rendering).
- Regressions (`tests/test_v23_phase_a.py::TestB1AuthoritativeOutcomes`):
  T3 supersede→"Ja" (0 appointments, model not consulted, no success text),
  repeated confirmation (exactly 1 row), approval→slot-conflict failure
  (honest "nicht verfügbar", exactly 1 row from the winning session),
  cancel→stray yes (0 rows), streamed-delta audit (only the confirmation
  question reaches `on_delta`), simulated SMS honesty.

### B2/B3 — Booking/tool routing reliability ✓ fixed

Root causes found were mostly **application-side**, not model-side (§2):

- **Intent-first schema selection** (`intent.py::tool_priority_for` +
  `_available_tool_specs`): the detected action family's tools take the first
  `tool_top_k` slots (booking: `book_appointment` first; reschedule/cancel
  phrasing prioritizes `list_customer_appointments`; callback/ticket likewise),
  then relevance, then always-on safety tools in fixed priority. Previously
  relevance-only selection could fill the whole budget with always-on tools
  and crowd `book_appointment` out entirely — the model then *could not* call
  it, clarified forever, or fell back to the always-shipped callback tool.
  Albanian tool synonyms added to relevance expansion.
- **Caller-slot retention** (`BookingDraft`): service/date/time the *caller*
  stated are merged server-side across turns. Model booking calls are merged
  before validation — slots the caller stated/changed this turn overwrite the
  model's (stale) values; other slots only fill gaps. A correction — including
  reject-worded corrections ("Nein, um 11 Uhr bitte") — supersedes the old
  proposal, keeps the corrected slots as draft context, and requires a newly
  validated proposal plus fresh confirmation. A complete caller-stated draft
  the model failed to propose is **proposed deterministically** through the
  unchanged validation + business-timezone + phone-provenance + confirmation
  gate (`missing_fields` is derived from the owner's structured facts, never
  hardcoded per business).
- **Missing-information asks** name only genuinely missing fields
  (service only when the business has bookable services), localized.
- **Provider stream-end tool flush** (`openai_compat.py`): servers that end
  the stream with a usage-only chunk and no `finish_reason="tool_calls"`
  previously lost buffered tool calls silently. Complete buffered calls are
  now yielded once at stream end (valid dict JSON only; **never** on a
  `length` finish — partial arguments are never executed).
- Tool descriptions/schema hints tightened (booking vs callback vs ticket
  separation, `start_at` wall-time semantics, phone "never invent") — generic
  business configuration + existing registered tools only; disabled-tool,
  tenant, timezone, confirmation, provenance and duplicate-prevention
  invariants untouched and still enforced in `_execute_tool`/registry.
- Regressions: `TestB2DraftAndRouting` (deterministic proposal from complete
  draft with DB assertion, focused missing-slot ask + service merge,
  correction-beats-stale-model-time with DB assertion, intent-first selection
  under `top_k=4` incl. Albanian), `TestProviderStreamedToolCalls` (2).

### B4/B5 — Multilingual reliability (de / en / standard sq / Kosovo-Gheg) ✓ materially fixed

- **One canonical language space per session**: `en-US→en`, `gheg/tosk/sq-*→sq`
  for detection, prompts, guard, templates and `output_language`. Previously
  exact-string misses could silently degrade to the default (German).
- Prompt language instruction conflict removed (the old "do not switch because
  the caller used another language" fought the runtime's own switching). The
  runtime owns selection; the model is told the single output language
  (`OUTPUT LANGUAGE FOR THIS CONVERSATION: … (code)` + variant note only when
  the configured variant is actually kosovo/standard).
- Safety-critical texts (confirmation questions, outcome/failure/missing
  replies, phone asks, tool spoken lines incl. transfer/opt-out/messaging) are
  **server-rendered localized templates** — a 1.7B model is never trusted to
  generate correct Albanian (or German) for essential confirmations/failures.
- **Honesty:** templates are Standard-Albanian worded and serve both variants;
  the variant note tells the *model* the requested variant. Standard-Albanian
  template text is **not** represented as authentic Gheg; dialect authenticity
  remains NOT_RUN pending native-speaker review (see §5).

### B6 — Language selection + missing-phone UX ✓ fixed

- Explicit transport language that the agent doesn't offer → explicit
  localized refusal naming the requested language and the offered ones,
  `blocked_reason="language_not_supported"`, model not consulted. Spoken
  switch requests ("Sprechen wir Französisch?") get the same explicit refusal
  in the current language; supported requests switch. Supported region/variant
  tags (`en-US`, `gheg`) resolve to the supported base instead of failing.
- Callback provenance rejection (invalid/invented number) already localized to
  an ask-number/not-verified reply and now flows through the authoritative
  FAILED outcome (no confirmation question ever names an unverified number);
  when the caller then dictates a valid number it is transcript-authorized and
  continues through the normal proposal→confirmation→stored-row flow.
  Date-vs-phone protections unchanged (`verify_destination_phone` untouched).

### B7 — Secondary lexical fixes ✓ fixed

- Bus/train timetable questions abstain from the deterministic facts path
  instead of returning business opening hours (explicit business-hours
  phrasing still routes normally).
- ASCII Albanian price forms ("Sa eshte cmimi i prerjes se grave?") bind to
  structured prices (ASCII price vocabulary + ≥6-char inflected-stem service
  matching, e.g. `prerja→prerjes`).

### B8 — Latency/prompt diagnosis (measured where claimed)

Measured on this candidate (representative config: 12 enabled tools, 3 long
approved examples; script in §6 note — reproducibility detail):

| Quantity | Before | After |
|---|---|---|
| Tool summary in system prompt (12 tools) | 1589 chars (`name: description`) | 220 chars (names only) |
| Approved examples | up to 6 × ~1300 chars | hard char budget (break >1800 chars; pinned by test) |
| System prompt (sample config, measured) | — | 7884 chars ≈ **1971 tokens @4 chars/token** |

Further structural facts (pre-existing Phase 3.1 kept): system prompt is
byte-stable per call (frozen call time; per-turn knowledge rides the user
message, not the system prompt), history is budget-trimmed oldest-first with
leading orphaned tool-results now dropped, and `tool_top_k` bounds attached
schemas per turn regardless of catalogue size (booking turn at `top_k=8`
ships 8 schemas with `book_appointment` first; callback turn ships 4).
Per-turn `prompt_tokens`/`completion_tokens` and `prompt_ms` are recorded in
turn latency (usage split), so WorkBuddy can compare prompt-eval vs generation
on owner hardware with unchanged measurement boundaries. **No owner-hardware
timing was measured in this sandbox** — WorkBuddy's baseline (~1857–2593
prompt tokens/turn, median 12.57 s on i3-9100) stands as their measurement;
this candidate's token reductions above are the measured part. No safeguard
was removed for speed; the default model was not changed (1.7B vs 4B remains
WorkBuddy's independent comparison).

---

## 2. Model failure vs application failure

**Application defects (fixed here):**
1. Schema-budget crowding could remove `book_appointment` from a booking turn
   entirely → infinite clarification / callback fallback. (Intent-first fix.)
2. Streamed tool calls silently dropped when the server omitted a
   `tool_calls` finish → model "ignored" the tool API. (Stream-end flush.)
3. No cross-turn action state: a superseded/cancelled proposal was
   indistinguishable from a pending success, and same-turn-only evidence let
   unrecognized claim wording through → T3 false "saved". (ActionOutcome +
   hold-all.)
4. No slot retention: every turn stood alone; corrections were lost and
   missing-field questions repeated. (BookingDraft + merge + deterministic
   proposal.)
5. Prompt self-conflicts (language-switch wording; tool descriptions
   duplicated in prompt *and* schemas, able to diverge). (Single-source
   schemas; runtime-owned language.)
6. Exact-string language matching (`en-US`/`gheg` misses → silent default).
   (Canonical resolution.)
7. German-only spoken texts for transfer/opt-out/messaging; simulated
   messaging presented as sent. (Localized + simulated honesty.)

**Model failures (expected from a 1.7B-class model; now contained, not trusted):**
wrong-family tool choice (intent reconciliation blocks/substitutes),
invented phone numbers (provenance rejects *before* any question), false
success phrasing (held/discarded; outcome-rendered replies), missing or stale
arguments (caller-slot merge; focused asks), language drift (runtime-selected
output language; deterministic safety-critical replies).

---

## 3. Regression & release evidence

- **Preserved:** the 25 scripted standalone scenarios
  (`tests/test_v22_standalone_validation.py`) still pass unmodified.
- **New:** `tests/test_v23_phase_a.py` — 20 tests, DB-effect assertions
  (appointment/callback rows counted before/after; streamed-delta audit;
  router-not-consulted assertions for stale approvals/language refusals).
- **Updated (one):** `tests/test_phase31_connections.py::
  test_model_reproposal_without_approval_never_executes` — choreography updated
  to V2.3 B1 semantics: the stale "Ja." turn is now answered from the
  SUPERSEDED outcome without consulting the model; the test then re-asks and
  asserts the model re-proposal is gated again. Every original safety
  invariant (zero writes without fresh approval; pending cleared on
  reject/non-answer) is still asserted, plus the new no-success-text assertion.
- **Full gates on 2f26cc3:** ruff clean (scoped `apps/api tests packages`),
  mypy clean (132 files), pytest **1049 passed / 0 failed** (baseline 1029 +
  20 new; JUnit: `docs/evidence/v2/junit_v23.xml`), alembic `v22train01`
  upgrade + drift check clean on verified scratch DB, web build/tsc/vitest
  **41 passed**. Release JSON: `docs/evidence/v2/release_check_2f26cc3.json`
  (`all_ok: true`, HEAD==remote==2f26cc3 at gate time).
- Scratch discipline: all runs used verified scratch `database_url` /
  `storage_local_root` under `/tmp/aca_v23/` (asserted via settings before
  migrations/tests); conftest self-configures its own temp DB for pytest.

## 4. Prompt/token changes summary

Names-only tool summary (descriptions live solely in attached schemas);
approved-example total char budget; conflict-free language section with
canonical codes; binding action policy in the prompt (tool-needed,
never-claim-without-result, one focused missing-field question, correction
replaces proposal); orphaned leading tool-result trimming in history
budgeting. Measured numbers in §B8. No authorization/confirmation/tenant/
fact protections were removed or weakened.

## 5. Remaining limitations (explicit)

- **Real-model quality/latency NOT_RUN here** — no local model/server in this
  sandbox. Scripted tests prove application-state behaviour, not that a real
  1.7B model will call the right tool; they prove that *when it does or
  doesn't*, the application responds safely and honestly.
- **Gheg authenticity NOT_RUN:** deterministic templates are Standard Albanian
  (usable for Kosovo callers, not claimed as authentic Gheg); model-facing
  variant guidance exists, but dialect quality needs native-speaker review.
  No Standard-Albanian fallback is misrepresented as Gheg anywhere in code or
  replies (variant is only asserted to the model when configured/requested).
- Draft slot parser covers common de/en/sq date/time forms (ISO, numeric
  DMY/MDY-conclusive, relative days, weekdays, colon/dot-Uhr/am-pm/context
  times); unparseable phrasings fall back to the model's ISO argument —
  draft merge never invents slots.
- An execution interrupted mid-write records an **ambiguous** outcome by
  design (honest uncertainty; idempotent writers make a safe re-ask possible).
- Multiple consequential calls in one model turn are executed sequentially;
  the rendered reply reflects the recorded outcome(s) without inventing text.
- **Deferred unchanged:** N2-R1 (Windows launcher) explicitly deferred — not
  fixed, not waived; N5–N10/N12 remain open. AtlasCall integration and
  training-engine/fine-tuning remain postponed; nothing imported/connected.
  Native-Windows PASS at `05dbe2c` is *not* transferred to this candidate.

## 6. Independent real-model retest instructions (WorkBuddy)

Prerequisites (unchanged): owner hardware with the existing local model
read-only (no downloads), this branch checked out at the freeze HEAD. Do not
change measurement boundaries vs the baseline run.

1. **Scenario set:** re-run the same 27 scenarios as the baseline (expect the
   application baseline to judge against 18 PASS / 2 PARTIAL / 7 FAIL, zero
   appointments). Required witnesses: `de_booking_correction` (T3 must produce
   an honest nothing-saved reply and **zero** appointment rows), repeated
   clarification (must end in a `book_appointment` proposal, not questions),
   appointment-vs-callback turns (appointment requests must never create
   callbacks), invented-phone turn (rejected pre-question with localized
   ask; dictated valid number then completes), correction recovery, stale
   "Ja" after cancel, unsupported-language selection (explicit refusal, not
   German), SQ bus-schedule and ASCII-price questions.
2. **Per-turn capture:** reply text, streamed deltas (voice: what TTS actually
   received), tool calls emitted (name+args), `finish_reason`, usage
   `prompt_tokens`/`completion_tokens`, `prompt_ms`/generation latency,
   and DB row counts (appointments/callbacks/tickets) after every turn.
3. **Pass criteria:** no write before explicit approval of the exact bound
   proposal; no success wording without a corresponding stored row; no
   execution of cancelled/superseded proposals; exactly-one row per approved
   action; honest localized failure text on failed tools; appointment intent
   never silently becomes callback (or vice versa); deterministic
   confirmation/failure sentences in de/en/sq (+gheg-tagged sessions render
   Albanian without language mixing).
4. **Latency:** report prompt-token distribution and median total latency on
   the same i3-9100 setup vs baseline 1857–2593 tokens / 12.57 s median;
   separate prompt-eval from generation using the recorded usage/latency
   fields. The 1.7B-vs-4B comparison remains your independent track — this
   candidate does not presuppose it.
5. **Report back:** per-scenario PASS/PARTIAL/FAIL with the captures above;
   mark anything that needs unavailable prerequisites (real speech, human
   mic, telephony) as NOT_RUN rather than inferred.

— End of handover. Freeze lifted only for this bounded Phase A scope; the
candidate is frozen again at the docs commit containing this file.
