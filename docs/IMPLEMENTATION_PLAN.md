# IMPLEMENTATION_PLAN.md — the seven phases

**Persisted:** 2026-12-21 from the owner's prompt pack. Read together with
`docs/OWNER_REQUIREMENTS.md` and `docs/HANDOVER.md`. One phase at a time: the
owner sends a phase file, Arena finishes it, tests what it actually can,
commits, pushes and reports evidence before the next phase begins.

**Rule:** a later phase must not mark a dependent feature complete when an
earlier prerequisite is blocked. Independent UI or connector work can continue,
but its end-to-end status stays unverified.

Status key: `DONE` (phase finished, evidence in VERIFICATION_MATRIX) ·
`IN PROGRESS` · `PENDING` · `BLOCKED`.

| # | Phase | Status | Evidence |
|---|---|---|---|
| 1 | Repair Docker, expose real errors, reproducible CPU-only baseline | **DONE (2026-12-21)** | `docs/VERIFICATION_MATRIX.md` §Phase 1; commit on `arena/f5ba8a97-ai-call-agent-source` |
| 2 | Real local models (Ollama) + editable Agent Studio | PENDING | — |
| 3 | Real microphone conversation with local neural speech | PENDING | — |
| 4 | Business knowledge, appointments, actions, callbacks, history | PENDING | — |
| 5 | WhatsApp + optional Twilio behind permission and budget gates | PENDING (control plane from earlier rounds is implemented — see `docs/WHATSAPP_OUTBOUND.md`) | — |
| 6 | Coherent light/dark owner UI + onboarding | PENDING | — |
| 7 | Acceptance tests + complete Git handover | PENDING | — |

`09_AGENT_BEHAVIOR_STARTER.md` in the pack is a starter script for the
customer-facing agent **after** real inference works — it is not an instruction
to develop code now. `RESEARCH_NOTES.md` records source material; recheck
versions and licenses during implementation; do not download every model
mentioned there.

## Phase 1 acceptance (the phase this repository has just executed)

- Clean source installs locked dependencies and migrates a fresh database.
- The actual local profile boots **without GPU**.
- Login and main routes respond.
- Stopping/restarting preserves a saved test record.
- Intentionally stopping the API yields a useful error.
- Secrets do not appear in diagnostics.
- Each check marked **PASS / FAIL / NOT RUN** in `docs/VERIFICATION_MATRIX.md`.

## Phase summaries (from the pack — details in the phase files themselves)

- **Phase 2 — real local model + Agent Studio:** Ollama discovery/connection,
  streaming, cancellation, honest unavailable states through the existing
  provider architecture; `qwen3:4b` Q4 as an initial *candidate*; model manager
  with provenance/license/measured-inference status; owner-confirmed downloads;
  editable Agent Studio (identity, playbook, required questions, forbidden
  actions, examples, language/model/voice, draft/save/test/publish/rollback,
  version snapshots per conversation); disable scripted LLMs and eSpeak in the
  ordinary owner test path.
  **Status 2026-12-22: IMPLEMENTED on `arena/f5ba8a97-ai-call-agent-source`
  (both runtimes through one OpenAI-compatible provider path, Model Manager at
  `/settings/models`, 8-tab Agent Studio, abortable playground, examples &
  corrections, 5 playbooks, migration `p2a7e1x9q0z1`) and mock-verified
  (verify PASSED 226 + 35 Phase-2 tests). REAL INFERENCE NOT RUN in the
  sandbox — owner verification steps: `docs/PHASE_2_LOCAL_VERIFICATION.md`;
  do not describe Phase 2 as locally verified until those pass.**
- **Phase 3 — microphone conversation:** one shared Pipecat runtime; mic
  permission/device/meter/transcript; local faster-whisper STT (CPU/int8);
  local VAD, barge-in, interruption safety; Piper/sherpa-onnx neural voices
  (Albanian `sq_AL-edon-medium` pending owner listening); measured latency,
  not invented targets; eSpeak only as an explicitly labelled diagnostic mode.
  **Status 2026-12-22: IMPLEMENTED on `arena/f5ba8a97-ai-call-agent-source` as a
  transport-agnostic in-repo pipeline (Pipecat NOT installed — documented technical
  blocker, `OPEN_SOURCE_DECISIONS.md` §7): `apps/api/app/voice/`, voice WebSocket
  `/api/v1/voice/stream` (tickets, PCM transport, events, barge-in, metrics),
  Agent Studio Voice tab with readiness panel. REAL-MODEL VERIFIED with a synthetic
  microphone (Piper PCM → faster-whisper → llama.cpp Qwen3-1.7B → Piper) for DE 3
  turns, barge-in and EN/SQ sessions; real browser microphone NOT RUN (owner
  procedure: `docs/PHASE_3_LOCAL_VERIFICATION.md` §5). Latency is 9–24 s
  speech-end→first audio on this CPU (1.7B, ~1,400-token prompt) — not yet
  conversational; EN/SQ neural voices not installed.**
- **Phase 3 — microphone conversation:**
  **Status 2026-12-22: IMPLEMENTED on `arena/f5ba8a97-ai-call-agent-source`**
  — one shared orchestration inside the API (`app/voice/`: ticketed WebSocket,
  VAD → STT → streamed conversation → sentence-chunked TTS, 8-state machine,
  barge-in, measured metrics, session cleanup) on the existing provider-SDK
  contracts; Pipecat evaluated and **not** adopted as a dependency
  (`OPEN_SOURCE_DECISIONS.md` §7a); conversation intelligence for small models
  (compact prompts, top-k tool schemas, history budget, prompt diagnostics,
  real knowledge retrieval, anti-loop/unknown rules); Voice Studio tab with
  mic/speaker/STT tests + live transcript; generation/context parameters
  editable without code changes. Mock/simulated-verified: `verify` PASSED 310
  tests (24 conversation-intelligence + 50 WorkBuddy voice/unit); `tsc`/
  `next build` green.
  **NOT RUN here:** real microphone, real STT/TTS speech, owner-CPU latency
  numbers, Docker, dialect listening — steps in
  `docs/PHASE_3_LOCAL_VERIFICATION.md` §15. Phase-2 quality failures (L8/L9)
  remain open pending retest (BLOCKERS P3-Q1).
- **Phase 4 — business actions:** safe local knowledge ingestion with real
  embeddings (or labelled lexical mode); "correct this answer" → approved
  example + regression test; allowlisted tools with server-side authorization
  and idempotency; Europe/Belender calendar defaults with explicit business
  time zone, confirmation before booking, PostgreSQL conflict safety;
  callbacks for unresolved cases; full conversation history with version
  snapshots; recording consent/retention/export; backup/restore tested.
- **Phase 5 — external channels:** separate capabilities per channel with
  honest readiness; official Meta integration only (reusing the existing
  control plane in `docs/WHATSAPP_OUTBOUND.md`); permission lifecycle and opt-out
  enforced outside the model; outbound billing authorization stays disabled;
  IMPLEMENTED / FIXTURE-TESTED / LIVE-VERIFIED reported separately; Twilio
  off-by-default and labelled unfinished if unfinished.
- **Phase 6 — owner-first UI:** six destinations (Home, Agent Studio,
  Contacts, Conversations, Calendar, Settings); Agent Studio tabs with real
  persisted state; first-run assistant with skip/resume that never claims
  skipped steps passed; accessible light/dark themes; no no-op buttons;
  fabricated counters/demo customers out of normal mode.
- **Phase 7 — verification and handover:** six independent test lanes;
  demonstrations required before "local readiness" (fresh install, real model,
  real mic, knowledge deletion, appointment commit-once, callback, history,
  no silent cloud fallback, backup/restore); measured resource/performance
  evidence; final source handover with manifests, scripts, capability matrix,
  blockers and next-task instructions; final diff/status/secret review and
  remote SHA verification.

## Addendum 2026-12-22 — local-model milestone (owner machine)

- **Phase 2 real-inference prerequisite is met on the dev-lite path:** CPU-only llama.cpp
  b13584 + Qwen3-1.7B-Q4_K_M loaded from LucidLink, registered as `llamacpp` provider,
  answering through the agent console (`simulated=false`). Details: `docs/HANDOVER.md` §6,
  evidence: `docs/VERIFICATION_MATRIX.md` §"Local-model milestone".
- Fixed on that path (with regression tests): provider health verdict, per-provider timeout
  floor over `LLMRequest.timeout_s`, active-language prompt directive + localized default
  disclosure, `ProviderRouter` attempt details (`asdict` on slotted `AttemptLog`), SQLite
  reconciler quoting JSON defaults. Added `docs/model-manifests/qwen3-1.7b-q4_k_m.json`,
  `faster-whisper-base-int8.json`, `piper-de_DE-thorsten-medium.json`, `scripts/stack.py`
  (status/diagnostics/start/stop), `host.docker.internal` for host-run model servers.
- Round 2 (late 2026-12-22): speech providers (faster-whisper base, Piper de_DE-thorsten-medium)
  installed on LucidLink and health-tested; 25-turn DE/SQ/EN suite run (no 500s, quality weak —
  see HANDOVER §7); instruction-change behaviour proven; context raised to 4096.
- Still open: Docker Compose boot with the `local` profile; live voice pipeline (`pipecat-ai`
  not installed); 1.7B instruction-following under the full prompt; larger-model benchmark for
  Albanian quality.


## Addendum 2026-12-22 (late) — Phase 3 voice + round 3

- Voice runtime + Voice Playground + authenticated WebSocket PCM transport implemented and
  verified with genuine models over a synthetic microphone; barge-in latency 0.54 s, no stale
  audio. Evidence and limits: `docs/PHASE_3_LOCAL_VERIFICATION.md`.
- Prompt experiment A–D and 30-turn acceptance suite (23/30) recorded; active-language-only
  prompt rules and localized session greetings fixed in the app.
- Storage: C: 10.3 GiB free; LucidLink cache limited to 3 GiB (2.34 GiB used); monitoring
  utility `scripts/storage_monitor.py`; Qwen3-4B assessed as NOT fitting now (disk + RAM).
- Exposed local admin password rotated; helper scripts read `data/.admin_pass`; no secrets
  in the repo. `scripts/docker/start.ps1 -NoOllama` fixed.

## Phase 3.1 (2026-12-22, Arena)

- Merge fixes (shared voice/text retrieval, voice×language validation, doc
  audit): `116bc17`; latency instrumentation + stable prompt prefix + tool
  relevance threshold: `e568d75`; fact-grounding (business facts editor +
  authoritative prompt section): `c500e98`; natural-conversation rules,
  warm-up, Voice Library metadata: follow-up commit.
- Acceptance procedure: `docs/PHASE_3_1_ACCEPTANCE.md`; benchmark:
  `docs/PHASE_3_1_BENCHMARK.md` (DE/EN-US/SQ-Standard/Gheg, 35 items).
- Pending WorkBuddy/owner: TTFA measurements (P3.1-L1), quality benchmark run
  (P3.1-Q1), voice listening tests (P3.1-V1). Phase 4 / WhatsApp not started.

## Addendum 2026-12-22 (correctness round — Arena)

- **Done:** tickets/callbacks persistence with deterministic references + idempotent
  retries (migration `p31a0bfref01`); FactGuard single-approved-output-path gate with
  structured-fact binding, localized neutral replacement, redacted bounded events;
  honest `set_call_language` refusal; no silent German default; voice locale tiers +
  unverified/mismatch refusals + readiness `language_verified`; qualifier/unit prompt
  rendering + editor inputs; owner records view on the Contacts page; timezone-aware
  holiday/hours tools; 41 new deterministic tests (`tests/test_phase31_correctness.py`),
  suite now 384 green; opt-in `scripts/piper_persist_probe.py`.
- **Deferred by instruction/decision:** persistent-Piper runtime wiring (probe only, no
  gains claimed), full language-switch choreography (honest unavailable instead),
  schema `timezone` default change (F21), Phase 4 / WhatsApp / model downloads.
- **Owner machine:** run the Piper probe, P3.1-L1/Q1/V1, human microphone test.
- **Delivery:** commits local pending the agreed push protocol; PR #1 stays unmerged
  until the owner agrees handover.
