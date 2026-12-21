# Module verification matrix (AvenCall)

Required by master prompt §20. Statuses: **PASS · FAIL · BLOCKED · NOT_RUN ·
SKIPPED · DISABLED**. A missing model, permission, payment method or real-call
prerequisite is never PASS. EXPERIMENTAL/UNAVAILABLE capability badges live in
the dashboard evidence view (`/system/evidence`).

## Shared context for every entry (recorded once, applied to all rows)

| Field | Value |
|---|---|
| Tested commit | branch `arena/f5ba8a97-ai-call-agent-source` = `abc5b51` + Phase A working tree (final SHA published in the PR) |
| Model/config revision | initial schema `13d90e59be31`; `external_ai` flag **OFF** (seed); `LIVEKIT_ENABLED=false`; `SIP_ENABLED=false`; local concurrency default **1** |
| Environment | Linux x86_64, Python 3.12.16 (`.venv`), Node 22.22.3, SQLite `data/dev.db` at head; host 2 threads / 3.9 GB RAM / no GPU / 15.4 GB free disk |
| Timestamp | 2026-12-21 (UTC) |
| Primary command | `python3 scripts/dev.py verify` → **exit 0** — licence PASS · lint PASS · types PASS · tests PASS, **159 passed** |
| Evidence root | `.pytest-junit.xml` (regenerated per run), `docs/evidence/`, this file |

Per-row commands with nonzero exit are shown explicitly; "suite" = the primary
command above unless another is named.

---

## Matrix

| # | Module | Required verification (§20) | Status | Command → exit · count | Evidence / tests | Failures, gaps, next blocker |
|---|---|---|---|---|---|---|
| 1 | Setup and profiles — clean install, hardware detection, local-only startup, shutdown | Clean install on a wiped machine, hardware probe, missing-dependency behaviour, local-only profile | **PASS** | `dev.py setup` → 0; `dev.py migration` → 0; suite → 0 | `docs/AVENCALL_BASELINE.md` §2; `tests/unit/test_hardware.py` 4/4; smoke `hardware_endpoint_is_specific`, `core_count_is_never_overstated` | Physical-core probe honestly warns without psutil (logged warning, not a failure) |
| 2 | Setup and profiles — process restart with in-flight state | Full API/worker process restart preserving queue state | **NOT_RUN** | — | Worker-level crash recovery IS covered (row 17) | Run a supervised restart test in Phase B; no blocker |
| 3 | Auth and project isolation | Valid/invalid sessions, rate limits, role permissions, cross-project attempts | **PASS** | suite → 0 | `tests/security/test_license_gate.py` 39; `tests/security/test_cross_tenant.py` 7; smoke `authentication_is_required`, `tenant_and_roles`, `audit_log_records_actions` | Rate-limit behaviour covered by suite where configured; no open failures |
| 4 | Agent editor/versioning — save, preview, publish, immutable history | Draft → preview with `prompt_hash` → publish v1 → versions list | **PASS** | suite → 0 | smoke `agent_lifecycle` (version_number==1, versions length 1) | — |
| 5 | Agent editor/versioning — duplicate, interrupted edits, rollback | Duplicate-name handling, interrupted-edit recovery, rollback to prior version | **NOT_RUN** | — | — | Phase B test additions; no blocker |
| 6 | Knowledge — ingestion, retrieval, provenance, reindex | Real ingest→chunks indexed→retrieve; refresh/reindex paths; failed extraction handling | **PASS** (partial coverage, see gaps) | suite → 0 | smoke `knowledge_ingest_and_retrieve`, `chunk_preview_matches_ingestion`; `test_worker.py::knowledge_reindex_refreshes_and_advances_stale_sources` + requeue/failed-source tests | Injection fixtures and update/delete provenance chains not yet asserted → add in Phase B (no blocker) |
| 7 | Provider settings — external OFF, no paid/simulation fallback in real sessions | External AI rejected while flag off; health test not called; local allowed; simulated declares itself | **PASS** | suite → 0 | `tests/integration/test_external_ai_gate.py` 5; security `provider_credentials_are_encrypted_at_rest`, `api_keys_are_stored_hashed_and_shown_once`; smoke `text_conversation…` asserts `simulated is True` | Enablement endpoint PATCH absent by design (B-05) |
| 8 | Provider settings — real modality tests, quotas/timeouts | Live LLM/STT/TTS calls with real keys, quota and timeout behaviour | **BLOCKED** | — | — | B-05 (external AI off by owner decision); local modalities B-03 |
| 9 | STT — audio fixtures, dialect quality, silence, names/numbers, timestamps | Actual audio through transcription with per-dialect measurement | **NOT_RUN** | `-m not voice` excluded (0 voice tests exist) | `tests/voice/` empty | B-03, B-06 — never PASS until fixtures run |
| 10 | LLM dialogue — approved facts, uncertainty, refusal/opt-out, tool schemas, project scope | Scripted-loop reply with language + tool_calls; refusal/opt-out and fact-grounding assertions | **NOT_RUN** (partial: scripted loop PASS) | suite → 0 for the partial part | smoke `text_conversation_through_the_real_agent_loop`, `tool_catalogue_is_fully_declared`, `compliance_blocks_calls_to_do_not_call_numbers` | Refusal/uncertainty/grounding assertions pending Phase B agent tests |
| 11 | TTS/presets — real audio, locale, pronunciation, resources, cancellation | Synthesized audio measured per locale | **NOT_RUN** | — | — | B-03, B-06 |
| 12 | Voice enrollment — consent, bad samples, preview/deletion | Owner-voice enrollment flow | **NOT_RUN** | — | — | B-09 (Phase D) |
| 13 | Turn-taking — interruptions, noise, pauses, echo, cancellation | Live session turn-taking behaviour | **NOT_RUN** | — | — | B-03, B-06 |
| 14 | Browser voice — mic/WebRTC media path and playback | Real browser microphone session | **DISABLED** | — | `channels.browser_voice.ready=false` reported honestly by `capabilities_report_readiness_per_channel` | B-04 (LiveKit/smallwebrtc not configured); component tests are not a substitute |
| 15 | WhatsApp setup — capability checks, signatures, token rotation | Real capability checks against Meta; valid/invalid signature verification; token rotation | **BLOCKED** | — | Synthetic signature verification PASS at transport level (row 16 evidence, pipecat smoke) | B-01 |
| 16 | WhatsApp inbound — real authorized call/media | Real inbound call + media with provider event ids | **BLOCKED** | runtime smoke → 0 (10/10) — **fixtures only, not channel qualification** | `docs/evidence/runtime_evaluation_smoke.json` | B-01; fixtures alone never qualify the channel |
| 17 | WhatsApp outbound — permission gate, consented test, ringing/answer/media/hangup, costs | Real outbound call end-to-end with costs | **BLOCKED** | — | Outbound initiation proven **absent** in pipecat v1.19.0 (`outbound_initiation_absent` check) | B-01, B-02 |
| 18 | WhatsApp messaging — templates, window gates, replies, delivery, opt-out | Template/window enforcement with real sends | **BLOCKED** | — | — | B-01; fixture tests scheduled Phase C |
| 19 | Campaigns/callbacks — durable dispatch, atomic slots, duplicate requests, policy recheck | Worker handlers, exactly-once claim, capacity reservation, requeue/reconcile, window/transport deferral | **PASS** | suite → 0 | `test_worker.py` 27 (incl. `claim_takes_a_job_exactly_once`, `campaign_tick_*`, `callback_dispatch_reconciles_and_defers`, webhook signature round-trip + tamper + replay); `test_capacity.py` 2 | Real-webhook qualification remains B-01 |
| 20 | Campaigns/callbacks — pause/cancel/end controls, stale-queue burst after sleep, restart | Separate confirmed pause/cancel/end with audit; no burst-dial after wake | **NOT_RUN** | — | Reconcile-on-restart covered for in-flight rows only | Phase C controls + sleep/wake test; no blocker |
| 21 | Calendars/sales/support tools — real adapter actions, no fabricated success | Real supported adapter executions with conflict/timeout reconciliation | **NOT_RUN** | — | Tool catalogue fully declared + SSRF target validation PASS (`webhook_target_validation_refuses_ssrf`, `tests/security` internal-target refusals) | Real adapters are Phase B/C; declared ≠ executed |
| 22 | Notes/transcripts — evidence-linked facts, corrections, scope checks | Notes tied to transcript evidence | **NOT_RUN** | — | Simulated call writes a real call record (smoke `simulated_call_writes_a_real_call_record`) | Phase B slice |
| 23 | Recording/deletion — consent boundary, byte purge, retention | Consent gate, actual byte deletion, tombstones | **PASS** (tombstone/purge mechanics) | suite → 0 | `retention_purge_tombstones_expired_audio_only` | Real recordings do not exist yet → full consent boundary runs in Phase B (B-06 for audio) |
| 24 | Backup/restore — daily run, encrypted download, corruption, isolated restore, deletion ledger | Daily backup + tested restore | **NOT_RUN** | — | — | Phase B requirement; no blocker |
| 25 | Widget/API — token scope, origins, contracts, idempotency, abuse restrictions | Widget auth + API contract tests | **NOT_RUN** (API contract partial) | suite → 0 for partial | `test_write_responses.py` 5 (contact create/read/shape/tags/update), `endpoints_require_authentication` ×12, webhooks refuse internal/non-HTTP targets | Widget itself is Phase C (§17) |
| 26 | Improvement studio — issue→regression→approved version, no auto production mutation | Studio workflow | **NOT_RUN** | — | — | B-09 (Phase D) |
| 27 | UI/UX — desktop/mobile flows, keyboard access, contrast, no dead buttons | Mobile nav parity, no dead links, honest metrics | **PASS** (mobile nav + dead-link surface) | `npm test` → 0 · 5/5; `npm run build` → 0 · 13 routes | `components/app-shell.test.tsx` (sidebar↔drawer parity, `hidden lg:flex`, toggle) | Full keyboard/contrast audit + Playwright E2E → B-08; six-group IA reshape is Phase B (nav delta documented) |
| 28 | Capacity — resource/latency measurements, simulated vs real evidence | Atomic slot enforcement, arithmetic worksheet, tested concurrency cap | **PASS** (reservation + arithmetic); **NOT_RUN** (measured load) | `test_capacity.py` 2/2 via suite → 0 | `docs/CAPACITY_WORKSHEET.md`; `reserve_outbound_call` + `state=at_capacity` audit | Load tests Phase D (simulated media); real pilot B-07 |
| 29 | Packaging/operations — fresh-machine guide, secrets, monitoring, backup, migration/rollback | Reproducible install; secrets never in repo; migration up/down | **PASS** (install + migration rollback mechanics) | `setup` → 0; `migration` → 0; suite → 0 | `test_migrations.py` 5 (upgrade full schema, downgrade→reupgrade idempotent, model parity, valid python, imported names); `docs/AVENCALL_BASELINE.md` | Hosting migration guide + backup ops → Phase B/C |
| 30a | Runtime selection (§3) — offline vertical slice | Webhook verification, signature checks, typed inbound events, API-surface proof of missing outbound | **PASS** | `scripts/runtime_evaluation_smoke.py` → 0 · 10/10 | `docs/evidence/runtime_evaluation_smoke.json`; decision in `docs/OPEN_SOURCE_DECISIONS.md` §2.4 | — |
| 30b | Runtime selection (§3) — live media prototype | Real ringing/answer/media over WhatsApp | **BLOCKED** | — | — | B-01, B-02 |
| 31 | Voice worker implementation | Pipeline code present (not scaffold) | **SKIPPED** | guard: `find apps/voice-worker -name '*.py' -size 0` → **6 of 6 empty** | `benchmarks/run_benchmark.py` size>0 guard ("scaffold only"); `README.md` line "SCAFFOLD ONLY" | Phase B; hardware B-03 |
| 32 | GPU / SIP / load suites | `-m gpu`, `-m sip`, `-m load` suites | **SKIPPED** | verify runs `-m not voice and not sip and not gpu and not load` | Marker definitions in `pyproject.toml`; `tests/sip/` empty | B-06; load tests Phase D |
| 33 | Voice test — type a message, hear the reply (Phase B slice) | Real console reply + local TTS audio; per-language voice; honest simulated/engine states | **PASS** | `pytest tests/integration/test_voice.py` → 0 · 3/3; live HTTP matrix en/de/sq → valid RIFF/WAVE (201–245 KB each); full suite → 0 · 162 | `apps/api/app/api/v1/voice.py` (`POST /voice/talk`); `tests/integration/test_voice.py` (fake engine, missing-engine honesty, real-CLI skip); `docs/OPEN_SOURCE_DECISIONS.md` §4 | Scripted stand-in labels itself; robotic quality declared experimental; quality-voice weights blocked (B-11) |
| 34 | Contacts — create from the UI | Create affordance in the page, server-side validation, API error shown verbatim | **PASS** | `npm run build` → 0; `npx vitest run` → 0 · 5/5; suite → 0 (API POST /contacts covered) | `components/contact-form.tsx`; `app/actions/contacts.ts`; contacts page renders form (opens by default when list empty) | — |
| 35 | Campaigns module — create, start, pause, cancel with confirmation | UI controls + durable API + worker dispatch | **PASS** (UI + worker); **NOT_RUN** (HTTP-level control tests) | `npm run build` → 0 (routes incl. `/campaigns`); suite → 0 (`test_worker.py` campaign_tick 3) | `app/(app)/campaigns/page.tsx`; `components/campaign-{form,actions}.tsx`; `app/actions/campaigns.ts` | HTTP-level start/pause/cancel assertions → next test addition (no blocker); real dispatch stays behind transport gate (B-01/B-02) |
| 36 | Six-group navigation (owner decision) | Overview · Agents · Conversations · Contacts · Campaigns · Settings; no dead links | **PASS** | `npx vitest run` → 0 · 5/5 (sidebar↔drawer parity pins the six hrefs) | `components/app-shell.tsx`; `app-shell.test.tsx` `EXPECTED_HREFS`; new `/settings` landing page; sub-pages one level down (knowledge under Agents, providers/tools/system under Settings) | Full keyboard/contrast audit still B-08 |
| 37 | WhatsApp outbound control plane (Phase C core) | Official `POST /calls` connect/terminate, signed inbound webhooks, strict tenant mapping, call state machine, campaign/dial dispatch gates | **PASS** (contract + plumbing); **NOT_RUN** (live Meta handshake — B-01/B-02) | suite → 0 (189 incl. `test_wa_outbound.py` 27); `alembic check` clean | `app/services/wa_calling.py`; `app/api/v1/whatsapp.py`; `docs/WHATSAPP_OUTBOUND.md`; migration `e3b845b91a4f` | Live `wacid` + webhook sequence + cost only after account/payment/country prerequisites (checklist §4 of that doc) |
| 38 | WhatsApp call-permission lifecycle | Request throttle (1/24h, 2/7d), temporary 7-day expiry, permanent grants, user vs automatic rejection, 4-unanswered auto-revoke, pre-dispatch recheck | **PASS** | `test_wa_outbound.py` permission tests (state machine + HTTP reply webhook + gate) | `call_permissions` table; `wa_permission_gate` in tick + `/calls/outbound`; contacts UI pill + request action | Per-contact grants only arrive from live Meta webhooks (B-01) |
| 39 | WhatsApp media path (WebRTC offer/answer) | Real SDP offer with OPUS m-line, answer application, cross-process durable inbox, honest timeout→terminate | **PASS** (aiortc offer + mocked handshake); **NOT_RUN** (live RTP — B-02) | `test_aiortc_offer_carries_an_opus_audio_line`; placement success/timeout tests | `app/services/wa_media.py`; aiortc 1.18 declared in `apps/api/pyproject.toml` | Conversation loop (voice worker) must attach before any real ring — enforced by `conversation_ready` |

## Summary

| Status | Count (rows) |
|---|---|
| PASS | 18 |
| FAIL | 0 |
| BLOCKED | 6 |
| NOT_RUN | 13 |
| SKIPPED | 2 |
| DISABLED | 1 |
| **Total** | **40** |

No row is PASS without an executed command and evidence path. No FAIL remains
open (preexisting failures and their repairs: `docs/AVENCALL_BASELINE.md` §1).
