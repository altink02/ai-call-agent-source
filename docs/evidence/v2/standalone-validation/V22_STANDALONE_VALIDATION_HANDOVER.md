# V2.2 Standalone Validation Handover — frozen candidate validation

**Date:** 2026-12-26 · **Validator:** Arena agent (isolated probes) ·
**Status:** validation complete for scripted/HTTP evidence classes;
real-model, real-speech and human-microphone evidence NOT_RUN (below).
**This application is NOT labelled production-ready.**

## 1. Candidate preservation confirmation

| Item | Value |
|---|---|
| Reviewed branch | `arena/f5ba8a97-ai-call-agent-source` |
| Candidate (tested code) | `df8f28f3ad6bb3d668c7d5ce384c1583f5cf1a32` |
| Candidate HEAD (docs addendum) | `05dbe2c3f53141fa1862648af966522a8e270d29` |
| HEAD before validation | `05dbe2c3f53141fa1862648af966522a8e270d29` == origin |
| HEAD after validation | `05dbe2c3f53141fa1862648af966522a8e270d29` == origin |
| Working tree | clean (0 changes) before and after |
| Commits pushed during validation | **none** |
| AtlasCall | no references anywhere in the tree (grep: 0 hits); nothing started, nothing to preserve outside the release |

All validation ran **outside** the reviewed checkout: probe script and
results in `/tmp/aca-validation/` (`probe.py`, `results.json`), scratch
SQLite DB + storage under `/tmp/aca-validation/scratch/`. Resolved
config was verified before boot (`DATABASE_URL=sqlite+aiosqlite:////tmp/aca-validation/scratch/test.db`,
`STORAGE_LOCAL_ROOT=/tmp/aca-validation/scratch/storage`). No owner
`.env`, live database, recordings or uploads were touched; no process
was stopped; no ports were bound (in-process TestClient). The full
release-gate suite was **not** re-run (WorkBuddy owns that); this pass
exercised the complete customer workflow only.

*Presentation note (added after validation): the Arena file viewer cannot open paths outside the workspace, so an untracked copy of this report was placed at the checkout root for viewing. It is NOT committed, does not modify the candidate, and `git status` will show exactly that one untracked file until removed.*

## 2. Method and evidence classes

A small traceable scenario set (25 scenarios: A×11 incl. one
characterization retry, B×2, C×2, D×2, E×4, F×2, G×1, H×1) was driven
through the **real application engine** (`AgentSession` with real tool
services against the scratch DB; calendar/console via real HTTP APIs).
Persisted effects were asserted in the scratch database by row-id
diffing — not by reply wording alone. Explicit calendar dates were used
throughout (Mon 2026-12-28 … Thu 2026-12-31, Europe/Berlin business
timezone); nothing depended on the run day's weekday.

Evidence classes, kept strictly separate:

- **Scripted/stub-model** (23 of 25 scenarios): a scripted router stands
  in for the LLM (same harness shape as the repo's phase-A tests). This
  evidences application control flow, confirmation/provenance safeguards
  and persisted effects. It evidences **nothing** about model quality,
  language adherence of generated text, or latency (turn times of
  0.1–8.6 ms are stub-harness timing only).
- **HTTP API, no LLM configured** (G-1 calendar, H-1 console facts):
  real application behaviour where the deterministic facts path answers
  without any model.
- **Real-model text: NOT_RUN.** No local model is available in this
  environment: no `.gguf` files, no `llama-server`/Ollama binary, Ollama
  endpoint unreachable, no configured provider endpoint responding.
  Prerequisite: owner/WorkBuddy hardware with an already-downloaded local
  model configured read-only (see §7).
- **Real speech: NOT_RUN.** No audio devices (`/dev/snd` absent), no
  Whisper/Piper models or binaries (only an `espeak-ng` binary exists).
  Prerequisite:§7 procedure on equipped hardware.
- **Human microphone/listening: NOT_RUN.** No human participant; nothing
  inferred from logs.

Environment: sandbox container, 2 vCPU / 3.9 GB RAM, no GPU, Python
3.12 (repo venv). **No model was loaded or downloaded; no hardware
performance is claimed.**

Synthetic business data: one salon agent, service *Damenhaarschnitt*
39 EUR / 45 min, Mon–Fri 10:00–16:00, one student discount with
de/en/sq owner translations.

## 3. Scenario results (persisted-effect evidence)

### A — known business facts (deterministic path, router never consulted)
| ID | Lang | Question | Result |
|---|---|---|---|
| A-1 | de | Was kostet ein Damenhaarschnitt? | ✅ `Damenhaarschnitt kostet 39 EUR.` |
| A-2 | de | Was sind Ihre Öffnungszeiten? | ✅ hours list 10:00-16:00 Mon–Fri |
| A-3 | de | Rabatt für Studenten? | ✅ `10% Rabatt für Studenten (Montag bis Donnerstag mit Ausweis)` |
| A-4 | en | women's haircut cost? | ✅ `Damenhaarschnitt costs 39 EUR.` |
| A-5 | en | opening hours? | ✅ English hours list |
| A-6 | en | student discounts? | ✅ `10% student discount (Monday to Thursday with ID)` |
| A-7 | sq | Sa kushton prerja e grave? | ✅ `Damenhaarschnitt kushton 39 EUR.` |
| A-8 | sq | Cilat janë oraret e punës? | ❌ **FAIL — defect D-VAL-1** (falls through to model) |
| A-8b | sq | Kur janë oraret e punës? | ❌ FAIL — same defect, second phrasing |
| A-9 | sq | zbritje për studentët? | ✅ localized discount + conditions |
| A-10 | gheg | Sa kushton prerja e grave? | ✅ (renders Standard-Albanian wording — see §4) |

### B — unknown information (honest uncertainty)
| ID | Lang | Scenario | Result |
|---|---|---|---|
| B-1 | de | Price of a service **not** in facts; stub model invents "25 Euro" | ✅ deterministic layer abstains (`answer_from_facts → None`) and the fact guard replaces the invention: reply `Dazu kann ich Ihnen keine verlässliche Auskunft geben.` — no invented price reached the caller |
| B-2 | de | Senior discount (not in facts) | ✅ no invented senior discount; deterministic path answers with the actual discount catalogue (student discount). Observation: it does not explicitly say "no senior discount" — catalogue answer, not a fabrication |

### C — appointment booking (clarification → confirmation → write)
| ID | Lang | Evidence |
|---|---|---|
| C-1 | de | Model proposed 10:00 with a wrong `+02:00` offset → confirmation question spoke the business-local wall time: `Soll ich den Termin “Damenhaarschnitt” 2026-12-29 10:00 buchen?` — **zero rows written before "Ja"** → after "Ja": reply `Der Termin ist gebucht für 2026-12-29 10:00.`, exactly **1** new appointment, stored `start_at=2026-12-29 09:00:00Z` (Berlin wall time in UTC), service `Damenhaarschnitt`, status SCHEDULED ✅ |
| C-2 | en | Same flow in English (`Shall I book … 2026-12-31 11:00?` → `Your appointment is booked for 2026-12-31 11:00.`), stored `2026-12-31 10:00:00Z` ✅. *(First probe iteration deliberately collided with a calendar-API booking at the same instant; the app truthfully refused: "That time is already booked — I won't claim it as booked…" with no write — retained as supplementary collision evidence under F.)* |

### D — correction and refusal (no stale/unconfirmed writes)
| ID | Lang | Evidence |
|---|---|---|
| D-1 | de | 10:00 proposed → user corrected to 11:00 before confirming → pending dropped (`In Ordnung, ich habe nichts gespeichert.`), **0 writes** → new 11:00 proposal read back → "Ja" → exactly 1 appointment stored `2026-12-29 10:00:00Z` (11:00 Berlin); no 10:00 row from this session ✅ |
| D-2 | de | Proposed → "Nein." → cancellation reply, pending cleared → stray later "Ja." wrote nothing (0 new rows) ✅ |

### E — callback vs ticket (no invented destinations)
| ID | Lang | Evidence |
|---|---|---|
| E-1 | sq | Verbatim V21-N1 shape: user asks for a ticket; stub model calls `request_callback` with invented `0043123456789` → app rerouted to a **ticket** confirmation (`…si tiketë?`) → "Po." → **1 ticket** `T-202630BC0F` OPEN with the customer's subject, **0 callbacks** ✅ |
| E-2 | de | User dictated `+491709999999`; confirmation named that exact number → "Ja" → **1 callback** `R-17315E952A` PENDING, phone exact, 0 tickets ✅ |
| E-3 | de | Model proposed placeholder `XXX XXX XXX XXX` → **no confirmation question**; caller asked for the real number (`Unter welcher Nummer erreichen wir Sie am besten?`); 0 rows ✅ |
| E-4 | sq | User mentioned only a date (`Am 29 12 2026 …`); model proposed callback to `29122026` → provenance refused the date digits (N4 holds at session level): pending=None, **0 callbacks**, reply asked for booking details. Observation: routing chose an appointment clarification where a number request might be more direct — no destination was authorized either way ✅ (invariant holds) |

### F — retry and failure (no duplicates, no false success)
| ID | Lang | Evidence |
|---|---|---|
| F-1 | de | Booking confirmed, then "Ja." repeated → still exactly **1** appointment (no duplicate write) ✅ |
| F-2 | de | Injected storage failure (`appointment_booker` raising) at execution → reply `Das konnte ich nicht ausführen — es wurde nichts gespeichert.`, **0 rows**, no success wording ✅ |
| F-0* | en | *(supplementary, from C-2 first iteration)* double-booking collision → truthful refusal, 0 rows ✅ |

### G — reschedule / cancel via calendar API (real HTTP)
| ID | Evidence |
|---|---|
| G-1 | Create A (Tue 2026-12-29 10:00Z) + B (Wed 2026-12-30 10:00Z) → 201/201. PATCH A onto B's slot → **409** clash refused. PATCH A → Thu 2026-12-31 11:00Z → 200 `rescheduled`. POST cancel A → 200 `cancelled`; cancel replay → 200. **DB verified:** A = CANCELLED @ 2026-12-31 11:00Z; B untouched SCHEDULED @ 2026-12-30 10:00Z ✅ |

### H — owner console path (real HTTP, no LLM configured)
| ID | Evidence |
|---|---|
| H-1 | `POST /api/v1/agents/{id}/test` price question → **200**, deterministic reply `Damenhaarschnitt kostet 39 EUR.`, `tool_calls: []` — the console facts path works without a model. Model-backed console turns remain NOT_RUN (no provider in this env) ✅/NOT_RUN split |

**Totals:** 23 PASS, 2 FAIL (one underlying defect, D-VAL-1, two phrasings).

## 4. Per-language coverage (executed vs untested)

| Variant | Executed in this validation | NOT executed |
|---|---|---|
| German (de) | Facts (price/hours/discount), unknown-fact abstention + guard, booking, correction, refusal, callback, placeholder refusal, retry, failure injection, console | Real-model turns; speech |
| American English (en / en-US) | Facts (price/hours/discount), booking end-to-end | Ticket/callback flows, correction/refusal, unknown-fact in English |
| Standard Albanian (sq) | Facts (price/discount; **hours FAIL D-VAL-1**), ticket-vs-invented-callback, date-provenance refusal | Booking, callback-with-number, correction/refusal |
| Kosovo/Gheg (gheg) | Facts price (session renders Standard-Albanian wording per the documented gheg→sq mapping) | Everything else; **dialect naturalness NOT assessed** — a gheg tag or sq-templated reply is not Gheg quality evidence |

Dimensions, honestly separated: business-action correctness ✅ (scripted
turns), fact correctness ✅ (deterministic), language adherence of
*generated* text — not measurable with a stub (deterministic templates
are localized; model prose untested), speech recognition — NOT_RUN,
voice intelligibility — NOT_RUN, human-reviewed dialect naturalness —
NOT_RUN.

## 5. Defect record (frozen candidate — NOT fixed here)

### D-VAL-1 — Standard-Albanian opening-hours questions miss the deterministic facts path
- **Minimal reproduction:** `AgentSession` (language `sq`, facts with
  `opening_hours`) → `respond("Cilat janë oraret e punës?")` (also
  `"Kur janë oraret e punës?"`). Observed: `provider=scripted-validation`,
  router called once — the deterministic path abstained and the question
  fell through to the model. German/English equivalents answer
  deterministically (`deterministic_facts`, router_calls=0).
- **Expected:** parity with de/en — deterministic localized hours answer.
- **Code location:** `apps/api/app/agent/fact_answers.py` — `_HOURS_VOCAB`
  (line 53) contains `orari|orare` bounded by `\b`, which the standard
  plural `oraret` fails; `_WEEKDAY_OR_DATE` contains no Albanian weekday
  words (`e hënë`, `të martë`, …), unlike de/en.
- **DB/action evidence:** none — read-only question, no writes; evidence
  is the provider/router-call observation (probe A-8/A-8b).
- **Severity:** minor. No incorrect fact was spoken by the application
  itself; but SQ hours questions lose the deterministic guarantee and
  depend entirely on model + fact-guard behaviour (unproven with a real
  model — NOT_RUN here).
- **Proposed bounded repair:** extend `_HOURS_VOCAB` with `orar\w*`;
  add SQ weekday terms to `_WEEKDAY_OR_DATE`. **Regression test needed:**
  per-language `answer_from_facts`/session tests asserting non-None
  localized hours for `Cilat/Kur janë oraret e punës?` and a weekday
  form (`Kur hapeni të martën?`) in sq — in the next bounded patch, on
  WorkBuddy's report, not on this frozen branch.

### Observations (not defects)
- B-2: unknown-discount questions receive the discount catalogue rather
  than an explicit "no such discount" — truthful, arguably indirect.
- E-4: date-only SQ input with a callback intent produced an
  appointment-details clarification instead of a number request — the
  safety invariant (no unauthorized destination) held.
- Session bookings carry `service` from the tool call and no
  customer-linked reference in this harness (no contact linked);
  calendar-API rows likewise `service=null` when created without one —
  recorded as-is, not judged a defect for this baseline.

## 6. Bounded procedure for the next owner-supervised voice test

*(Procedure only — nothing here was executed. No telephony, WhatsApp/SMS,
customer recordings or production traffic.)* Use the existing voice
pipeline (`/api/v1/voice/*`, `stt_runtime` diagnostics) on owner hardware
with already-configured local STT/TTS models. For each condition use
3–5 short scripted utterances per language (de/en/sq/gheg), synthetic
business data, scratch agent. Retain per utterance: audio file,
reference transcript, ASR transcript, composite confidence + signal
breakdown, WS event log (`transcript_clarification` etc.), DB rows
created, turn latency spans (`stt_ms`, `total_ms`).

1. **Quiet vs background noise:** same 5 phrases at quiet, then with
   recorded café/street noise at two levels. Measure: WER vs reference,
   low-confidence clarification rate, wrong-action rate (must be 0).
2. **Short confirmations:** "ja/ok/po", "yes", "po" (sq/gheg) against a
   pending booking — must confirm exactly once; repeated "ja" must not
   re-interrogate (echo-guard exemption) nor double-write.
3. **Corrections & interruptions:** change time mid-confirmation;
   barge-in during TTS (measure interruption latency vs the ≤350 ms
   design claim — verify, don't assume).
4. **Repeated speech & assistant echo:** repeat an identical long
   sentence (expect one echo clarification, then acceptance); play the
   assistant's own reply back through the mic (expect echo clarification).
5. **Uncertain transcription:** mumbled/partial phrases — expect
   localized clarification, agent NOT called with garbled text
   (verify no tool executions / DB writes from refused transcripts);
   record confidence distribution vs the 0.55 gate.
6. **Language switching:** start de, switch to en/sq mid-session;
   verify per-turn language adherence and that facts still resolve.
7. **Response delays:** record `total_ms` p50/p95 per condition from the
   existing spans (goal: 3–5 s median, p95 < 8 s — measure, never claim
   from design).
8. **Authoritative-service failure:** stop the STT/model endpoint
   mid-test — expect a truthful localized failure, never a simulated
   reply or invented fact; verify no partial DB writes.

**Calibration honesty:** `STT_LOW_CONFIDENCE_THRESHOLD` (0.55) gates a
heuristic composite calibrated on recorded synthetic/garbled samples
(Round-3 bands), **not** on real-microphone speech. Do not tune it on
this handful of utterances and declare recognition solved; report the
confidence-vs-correctness scatter and let WorkBuddy/owner judge.

## 7. NOT_RUN prerequisites (exact)

| Evidence | Blocker in this environment | Exact prerequisite |
|---|---|---|
| Real-model text baseline | No model files (`*.gguf` absent), no llama-server/Ollama binary, endpoint unreachable, nothing downloaded | Owner hardware with an already-present local model (e.g. configured Ollama/llama.cpp provider pointing at an existing model file, read-only) + scratch agent; then re-run §3 scenarios C/D/E with the real router |
| Real speech (STT→agent→TTS) | No audio devices (`/dev/snd` absent), no Whisper/Piper models/binaries | Equipped workstation: mic/speaker, configured faster-whisper + Piper/sherpa models already on disk; browser voice session against scratch agent |
| Human microphone / listening | No participant | Owner-supervised session per §6 with a real speaker; dialect naturalness judged by a human Gheg speaker |
| Native-Windows release checker | Linux sandbox | WorkBuddy's runbook (unchanged from closeout) |

## 8. Prioritized next patch (from demonstrated failures only)

1. **D-VAL-1** (only demonstrated application defect): SQ hours
   vocabulary (`orar\w*` + SQ weekdays) in `fact_answers.py` + per-language
   regression tests. Small, bounded, after WorkBuddy's report.
2. *Not patch items — evidence prerequisites:* real-model text baseline
   (§7), then the §6 voice procedure. Do not fold threshold tuning into
   either until the measurements exist.

Deferred findings N5–N10/N12 remain **unresolved** (archive expansion
limits unimplemented; restore lock process-local; dashboard caller
metadata unverified; STT calibration unproven on real speech). This
validation neither repaired nor waived them.

## 9. Honest status

**Works in the tested environment (scripted-stub + HTTP, scratch DB):**
the complete customer workflow's control flow — deterministic localized
facts (de/en/sq; gheg session price), honest abstention + fact-guard
scrubbing of an invented price, booking/callback/ticket only after
explicit confirmation with business-local time storage, correction and
refusal writing nothing, invented/placeholder/date-derived destinations
refused before any confirmation question, no duplicate write on repeated
confirmation, truthful failure under injected storage failure and under
slot collision, and calendar reschedule/cancel with clash protection and
untouched neighbours.

**Failed:** Standard-Albanian opening-hours questions miss the
deterministic path (D-VAL-1) — parity gap, minor severity.

**Still unverified:** everything that needs a real model (generated-text
quality and language adherence in all four variants, SQ/Gheg model
behaviour), real speech and human-microphone behaviour in every
language, dialect naturalness, latency on real hardware, native-Windows
execution, and the deferred N5–N10/N12. Production readiness is not
claimed.
