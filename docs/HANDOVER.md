# docs/HANDOVER.md — start here (Phase 3 implemented, 2026-12-22)

> **Read order for every coding assistant:** `docs/OWNER_REQUIREMENTS.md` →
> `docs/IMPLEMENTATION_PLAN.md` → **this file** → `docs/VERIFICATION_MATRIX.md`
> → `docs/BLOCKERS.md`. The root `HANDOVER.md` is a historical snapshot from an
> earlier phase — kept for its engineering notes, but its numbers are stale.

## V2 review round 2 addendum (2026-12-24)

**Start here for the V2 release candidate:** `docs/V2_RELEASE_MANIFEST.md` —
commit chain, gate results, the six-way evidence classification (implemented /
automated tests / browser / real-model / synthetic audio / hardware-dependent /
external blockers), WorkBuddy acceptance checklist, owner microphone+listening
checklist, and the upgrade/rollback contract (`docs/DEPLOYMENT.md` §9).

Round-2 additions on top of the earlier phases: strengthened evaluation grading
(service↔price association, qualifiers, coverage with skipped/inconclusive),
the local **audio-upload simulation** (upload → real STT → agent → TTS, no
microphone), runtime model/voice indicator verification, extra persistent-Piper
reliability tests, profiling honesty (audible = estimated), natural-conversation
prompt rules (DE/US-EN/SQ-Gheg), WhatsApp capability matrix, and the release
manifest. Nothing below this addendum was deleted; older phase numbers stay
as they are.

## 0. The 60-second version

**Current owner-machine status (2026-12-23):** combined delivery `94eaad0` + bounded
local repairs `a636a62` (test isolation) and `e43a1df` (callback-paraphrase guard);
**running/tested code revision `e43a1dfeb634c9c5725734d72f42b8465d799fd6`** — see §13.
Correctness check PASS (short owner voice check NOT RUN); P3.1-L1 PARTIAL / P3.1-Q1 FAIL /
P3.1-V1 PASS-with-limits unchanged.

**What this is:** a self-hosted, local-first AI call agent (FastAPI + Next.js)
that must run on the owner's Docker machine: **16 GB RAM, no GPU, one
conversation at a time, no required paid AI**. German / Albanian / US English.

**Phase 1 (repair Docker + real baseline) is complete** (five defects fixed +
API-key scope enforcement; Docker itself is **NOT RUN in Arena's environment** —
the helper runs the commands below and reports back).

**Phase 2 (real AI intelligence, Model Manager, Agent Studio) is IMPLEMENTED
on this branch and mock-verified — real inference is NOT RUN.** Both Ollama and
llama.cpp connect through the same OpenAI-compatible provider path; the Model
Manager (`Settings → AI Models`) does discovery + genuine "Test model"
inference; the agent detail page is now an 8-tab Agent Studio with an
abortable playground; templates are trimmed to 5 playbooks; migration
`p2a7e1x9q0z1`. Verification gates here: `verify` **PASSED 226** (incl. 35 new
Phase-2 tests), `alembic check` clean, vitest 10/10, `next build` 0.

**Phase 3 (conversation intelligence + live voice) is IMPLEMENTED on this
branch and simulated-verified.** One shared voice orchestration lives inside
the API (`app/voice/`: ticketed WebSocket, VAD → STT → streamed conversation →
sentence-chunked TTS, 8-state machine, barge-in, measured metrics, session
cleanup) on the existing provider-SDK contracts — Pipecat was evaluated and
deliberately not adopted (`OPEN_SOURCE_DECISIONS.md` §7a). Compact prompts,
top-2 tool schemas, history budgeting, prompt diagnostics, real knowledge
retrieval and anti-loop/unknown rules target the 1.7B quality failures. The
Studio gained a **Voice** tab (mic/speaker/STT tests, live conversation,
transcript, 8 state chips, expandable diagnostics) plus editable temperature/
max-tokens and provider context-length. Verification gates here:
`verify` **PASSED 310** (24 conversation-intelligence tests + WorkBuddy's
50-test `tests/voice/`/unit additions), `tsc` clean, `next build` 0.

**The single most important fact:** a green suite is *implementation* evidence
only. Nothing here proves a real model answers or a real microphone works —
that requires `docs/PHASE_2_LOCAL_VERIFICATION.md` and
`docs/PHASE_3_LOCAL_VERIFICATION.md` §15 on the owner machine (one runtime is
enough; no paid provider is ever contacted by default). Do not read the suite
as "the phone system works", "the call sounds natural", or as "Phase 2/3
locally verified".

## 1. What was fixed in Phase 1 and why

| # | Defect (established how) | Fix | Regression evidence |
|---|---|---|---|
| 1 | **Compose set `API_INTERNAL_URL`, nobody read it.** SSR + token-refresh defaulted to `127.0.0.1:8000` *inside the web container* (grep of every `API_*` reference in `apps/web`). | `lib/api-url.ts` resolves `API_BASE_URL → API_INTERNAL_URL → default`; compose now sets **both** to `http://api:8000`. | `apps/web/lib/api-url.test.ts` (5 tests) |
| 2 | **Token refresh destroyed the session whenever the API was unreachable** — `tryRefresh` returned `null` for both "down" and "rejected", and the caller cleared cookies (contradicting its own comment). An API restart = silent logout loop. | Tri-state refresh: `Refreshed / "api_unreachable" / null`; only a real rejection clears cookies; unreachable renders the page (meError banner). | Runtime: with the API stopped, `/` with an expired session → **HTTP 200, no redirect**; with API up + bad refresh token → 307 `/login` + cookies cleared (correct). Recorded in VERIFICATION_MATRIX. |
| 3 | **No error boundaries anywhere** — any Server Components exception surfaced as raw React **#441 digest + HTTP 500** with no repair instruction. | Added `app/error.tsx`, `app/(app)/error.tsx`, `app/global-error.tsx` (digest + one repair action + retry, localized EN/DE/SQ), plus `loading.tsx` skeletons. | `next build` compiles all boundaries; live render of a forced failure NOT RUN in Arena (see matrix) |
| 4 | **`next.config.ts` had no `output: "standalone"`** while `Dockerfile.web` copies `.next/standalone` — the image could not build (the Dockerfile says so itself). | `output: "standalone"` added. | `next build` exit 0, `.next/standalone/server.js` exists |
| 5 | **Ollama only existed behind the `gpu` profile with an NVIDIA reservation** — unusable on the owner's machine. | New `local` profile service `ollama-cpu` (no device reservation), sharing the `ollama-models` volume so weights are downloaded once and survive rebuilds; `OLLAMA_IMAGE` pin variable; gpu profile untouched. All published ports now bind `127.0.0.1` by default (`BIND_ADDRESS`). | Compose parses (`yaml.safe_load` asserts profile/volume/port); `docker compose config` NOT RUN (no Docker here) |

Plus, during the contract's **regression recheck**:

| # | Target | Finding | Evidence |
|---|---|---|---|
| 6 | **API-key scopes** | **Defect reproduced and fixed:** `api_keys.scopes` was accepted, stored and echoed but **never enforced** — a `contact:read` key got full ADMIN. | Failing-first: `tests/security/test_api_key_scopes.py` (2 failed → fixed in `Principal.can()` via `_scopes_allow` → 3 passed). Empty scopes keep pre-fix behaviour (existing keys unaffected). |
| 7 | Invitation auth (existing account) | No defect found | `test_smoke_e2e.py::test_an_existing_user_can_be_invited_to_a_second_organisation` green |
| 8 | Conversation/session ownership | No defect found | `Call.tenant_id` filters on every path; `test_calls_are_not_readable_across_tenants`; `/voice/talk` resolves agents by tenant |
| 9 | PostgreSQL call reservation | No defect found in code; concurrency tests green **on SQLite** | `test_capacity.py` (conditional UPDATE — DB-agnostic SQL); **PG runtime NOT RUN** (no PostgreSQL in Arena) |
| 10 | Webhook destination restrictions | No defect found | `test_worker.py` SSRF matrix (refuse / allow / lookalike-subdomain) |
| 11 | Recurring-job retries | No defect found | `test_worker.py` backoff monotonicity + requeue-within-limit |
| 12 | Refresh-token behaviour | Fixed as #2 above | runtime evidence above |

Also shipped: `GET /api/v1/version` now returns `build_revision`
(`BUILD_REVISION` build-arg baked by `start.sh`) so **source commit vs running
image commit** can be compared — a restart is not a rebuild.

## 2. Tested vs NOT RUN (detail: `docs/VERIFICATION_MATRIX.md`)

**Tested in Arena (PASS):** `scripts/dev.py verify` → **VERIFY PASSED,
310 passed** (licence · ruff · mypy · tests — incl. 35 Phase-2 intelligence
tests, 24 Phase-3 conversation-intelligence tests, 50 WorkBuddy voice/unit
tests incl. WebSocket pipeline, VAD, tickets and API) · `alembic check` clean ·
`tsc --noEmit` clean · vitest **10/10** · `next build` (standalone) ·
runtime smoke 10/10 · runtime proxy evidence (API stopped → useful error, not
logout) · bash scripts `bash -n` syntax-clean · live probes: Model
Manager/Studio render in EN+DE+SQ, playground without a model answers
`model_not_connected`, discovery/inference failures stay honest, `/voice/*`
endpoints respond correctly (capabilities honest, ticket 60 s, STT-test
labelled, prompt diagnostics populated).

**NOT RUN in Arena (for the local helper):** real microphone capture, real
faster-whisper/Piper speech, owner-CPU latency/RAM numbers, DE/AL/EN listening
tests (§`PHASE_3_LOCAL_VERIFICATION.md` §15 — the only thing that upgrades
Phase 3 from "implemented" to "locally verified"); real Ollama/llama.cpp
pull beyond the reported owner run (§`PHASE_2_LOCAL_VERIFICATION.md`);
image builds, `docker compose up`, fresh-PostgreSQL migration,
container-to-container DNS, the owner's exact HTTP 500/React #441 page,
PowerShell scripts, error-boundary live render.

## 3. Exact local start and verification instructions (owner / helper)

Linux/macOS (PowerShell twins exist for every step; see the script headers):

```bash
# 0. One-time sanity (safe, read-only)
./scripts/docker/diagnose.sh > /tmp/aica-diag-before.txt   # sanitized report

# 1. Start: secrets generated once, images built with the current commit,
#    migrations applied once with failure output, health waited on.
./scripts/docker/start.sh

# 2. Verify
./scripts/docker/status.sh          # source commit vs running image revision
curl -s http://127.0.0.1:8000/api/v1/version   # includes build_revision
# open http://127.0.0.1:3000 → sign in → Overview loads (error panels if a
# subsystem is down — those panels are the honest state, not a failure)

# 3. The Phase-1 acceptance probes
#    a) saved record survives restart:
#       create a contact → ./scripts/docker/stop.sh → ./scripts/docker/start.sh
#       → contact still there            (expected: PASS)
#    b) API stopped ⇒ useful error, NOT a logout loop:
#       docker stop aica-api → refresh the dashboard → page renders with an
#       API-unreachable banner → docker start aica-api → refresh → recovers
#       (expected: PASS — this was defect #2)
#    c) secrets absent from diagnostics:
#       ./scripts/docker/diagnose.sh | grep -Ei 'SECRET_KEY=|eyJ[A-Za-z0-9]' 
#       (expected: no output)

# 4. CPU-only model backend (Phase 2 will use it; start.sh already enables it)
docker compose -f infra/docker/docker-compose.yml --profile local ps  # aica-ollama-cpu
# Reachable from containers as http://ollama-cpu:11434, from the host as
# http://127.0.0.1:11434 — never assume container localhost is the host.
```

Windows: `powershell -ExecutionPolicy Bypass -File scripts\docker\start.ps1`
(and `stop.ps1` / `status.ps1` / `diagnose.ps1`).

**If the owner's HTTP 500 / React #441 reappears:** run
`./scripts/docker/diagnose.sh` — section 7 greps the web log for the digest and
section 6 greps the API log for the originating exception, both redacted. The
digest in the browser's error page matches `digest …` in section 7. Fix the
*root cause* shown there; do not add empty-data catches.

## 4. Environment facts (Arena sandbox, 2026-12-22)

- Branch `arena/f5ba8a97-ai-call-agent-source`, source commit = the commit this
  doc was pushed with (see `git log -1`).
- Python 3.12 venv `.venv`; Node 22 (`apps/web`, Next 16.3.5); disk 14 GB free
  of 21 GB; **no Docker daemon, no PostgreSQL, no GPU, no PowerShell**.
- Preview (sandbox-only): API `:8000` on `data/dev.db`, web `:3000`,
  demo-operator credentials come from the Arena session setup — they are
  deliberately **not** stored in this repository (Phase 3 §15 scan: the
  previous revision printed them here; that line was removed).

## 5. Next task for the next assistant

**Phase 2 code is done on this branch.** The remaining Phase-2 acceptance is
owner-machine work, owned by the helper:

1. Run §3 above (Docker baseline probes), then
   `docs/PHASE_2_LOCAL_VERIFICATION.md` §1–§7 — one runtime (Ollama *or*
   llama.cpp) is enough: connect → discover → **Test model** (real inference)
   → agent + instructions → DE/AL/EN playground → draft/publish/correct.
2. Paste `status.sh` + `diagnose.sh` output and the Test-model screenshot into
   PR #1; update `VERIFICATION_MATRIX.md` row 16 and close `P2-M1` in
   `BLOCKERS.md`.

**Phase 3 code is done on this branch.** Remaining Phase-3 acceptance (all
on the owner machine — `docs/PHASE_3_LOCAL_VERIFICATION.md` §15):

1. `scripts/dev.py verify` → must be PASSED (310) before behavioural tests.
2. Voice tab: mic test → real transcript (faster-whisper), speaker test →
   Piper preview; readiness pills must show the real providers, never the
   stand-in.
3. Live conversation: state chips walk the 8 stages; interrupt keeps the
   partial; Stop cleans up; second session while live = `session_busy`.
4. Language matrix DE/EN/SQ-Standard (re-run the 25-turn quality suite —
   BLOCKERS **P3-Q1**; Phase-2 quality is still unaccepted).
5. Record `stt_ms / ttft / ttfb / turn_ms` + RAM for three turns → matrix
   rows P3-21/P3-22; paste results into PR #1 and close P3-V1.

**WorkBuddy reconciliation:** their unpushed local voice diff (VAD loop,
chunking, tickets, WS) maps onto `app/voice/` per the table in
`PHASE_3_LOCAL_VERIFICATION.md` §10 — reconcile onto this architecture; do not
merge a second pipeline, do not reset or force-push.

**Then Phase 4** (business actions) — see `docs/IMPLEMENTATION_PLAN.md`.

## 6. Local-model milestone on the owner machine (2026-12-22, real inference PASSED)

First *real inference* evidence on the owner machine (Windows 11, 4 threads, 16 GB RAM, no GPU),
CPU-only and zero-cost, through the existing provider abstraction and Phase 2's own endpoints.

- **Runtime:** llama.cpp build `b13584` (CPU-only x64) in
  `C:/Users/panti/.local/llama.cpp/b13584` (`llama-server.exe`, `llama-cli.exe`).
- **Weights on LucidLink:** `C:/Volumes/localai/test/AI-Models/LLM/Qwen3-1.7B-Q4_K_M.gguf`
  (1,282,439,264 B, SHA256 `d2387ca2…d9bc7b5`, Apache-2.0), mmap-loaded straight from the
  mount (no local copy). Manifest: `docs/model-manifests/qwen3-1.7b-q4_k_m.json` (also in
  LucidLink `AI-Models/Model-Manifests/`).
- **Server flags:** `-c 4096 -t 4 -np 1 --reasoning-budget 0 --no-webui
  --chat-template-kwargs '{"enable_thinking":false}'` (thinking must stay off; context raised
  from 2048 to 4096 after a 3-turn console session overflowed 2048).
- **App wiring:** provider `llama.cpp local` (`provider_type=llamacpp`,
  `base_url=http://127.0.0.1:8080/v1`, `default_model=Qwen3-1.7B-Q4_K_M.gguf`, `is_local=true`,
  priority 100, timeout 120 s); agent `Local Qwen3 – Multilingual` (`llm_model_key=qwen3`,
  de/sq/en).
- **Phase 2 endpoints, live:** `POST /providers/{id}/inference-test` → `ok=true`,
  `detail="genuine inference succeeded"`, `reply_preview="OK"`, `simulated=false`,
  `recorded=true`, 1.5 s; `POST /providers/{id}/test` → `ok=true`, `HTTP 200` (~60 ms).
  Agent console: `simulated=false`, `provider=llamacpp:llama.cpp_local` on every turn.
- **Measured:** cold load 105 s; llama-server.exe ~736 MB idle, 1.6-2.3 GB during inference
  (peak working set 2.4 GB); API python ~51-162 MB, dashboard node ~55-99 MB; time to first
  token 0.93 s warm (46-token prompt), 2.34 s on a colder run; generation ~6.8 tok/s on a
  26-token reply (3.6-9.7 across runs); prompt eval ~65 tok/s (cached) / ~14 tok/s new; agent
  first turn 16-48 s (new session, ~1,800-2,000-token prompt with tool schemas), follow-ups
  3.5-17 s; C: 8.0 GB free at last measurement; LucidLink cache store 1.8 GB (no size limit
  configured in LucidLink settings — it grows on C: as weights are read).
- **Defects found and fixed on this path (each with a regression test):**
  1. `POST /providers/{id}/test` compared `health.state.value == "up"` but the SDK state is
     `healthy` — every healthy provider reported `ok: false`. `tests/integration/test_provider_health.py`.
  2. `OpenAICompatibleLLM` used `LLMRequest.timeout_s` (20 s default) instead of the provider
     row's 120 s; CPU prefill (~27 s) was cut off and the router silently fell back to the
     scripted LLM while the error still printed "120.0s". Provider timeout is now a floor and
     the message reports the effective value. `test_provider_health.py`.
  3. Default disclosure was always German even for EN/SQ conversations. Phase 2's
     `output_language` now drives a localized default disclosure.
     `tests/unit/test_prompt_language.py`.
  4. Phase 2 added NOT NULL JSON columns with `server_default="{}"`; the SQLite dev-lite
     reconciler emitted `DEFAULT {}` unquoted and the API refused to start on an existing
     database (`unrecognized token: "{"`). Now quoted/escaped.
     `tests/unit/test_sqlite_reconcile.py`.
  5. `ProviderRouter.execute()` built `ProviderUnavailable.detail` with `a.__dict__` on the
     slotted `AttemptLog` → `AttributeError` → HTTP 500 non-JSON whenever every provider
     failed (e.g. model context overflow). Now `dataclasses.asdict(a)`.
     `tests/unit/test_router_attempts.py`.
- **Quality limits (1.7B Q4, honest):** see §7 (25-turn structured suite). Real inference works,
  but instruction-following is fragile once the full production prompt is assembled: DE normal
  and DE multi-turn context are correct, prices and objection handling are wrong or ignored,
  SQ degrades into repetition/echo, and EN frequently comes back in German. Root cause is the
  model's capacity, not the prompt: the same system prompt with the language directive answered
  directly (no tool schemas, ~1,150 tokens) replies in correct English; with the agent's 4
  bound tool schemas (~1,690-2,000 tokens) it flips language or echoes the caller. Treat 1.7B
  as a baseline; for usable phone quality either trim tool bindings/prompt or benchmark a 3-4B
  quantised model when disk/RAM allow.
- **Workspace helpers (outside the repo, in the WorkBuddy workspace):** `start_llm.py`
  (detached llama-server, `--status/--stop`), `run_local.py --no-browser --restart`
  (API :8000 + dashboard :3000), `llm_probe.py`, `test_local_agent.py`, `multilingual_test.py`,
  `prompt_lang_probe.py`, `browser_check.mjs`.
- **Not done yet:** Docker Compose boot (needs `infra/docker/.env` + `app.env` secrets and
  disk for image builds), restart/LucidLink-reconnect test, live call pipeline wiring of
  STT/TTS (Pipecat voice worker not installed).

## 7. Local verification round 2 (owner machine, 2026-12-22 late): speech, multilingual, instruction control

**App runtime.** Native on the host (venv + `next start`), no `aica` containers running.
API `127.0.0.1:8000`, dashboard `0.0.0.0:3000`, llama-server `127.0.0.1:8080`.
`aiortc 1.18.0` present in `.venv`; **`pipecat-ai` is NOT installed** (only referenced in
docs/decisions; the voice worker is optional and not running). Headless Chrome check of all
dashboard pages: 0 console errors, 0 failed requests; HTTP 500 and React #441 did not
reproduce on the current build.

**Instruction control (proven).** PATCH `system_prompt` with marker text → next console reply
begins with the marker and follows the new instruction; restoring the prompt removes it.
Evidence: `instruction_change_results.json`. Model changes are real behaviour changes.

**Multilingual suite (`multilingual_test.py`, 25 turns, 12 sections, new session per section,
4 bound tools, salon Musterfirma GmbH facts, temp 0.3, max_tokens 140).** All 25 turns:
`simulated=false`, `provider=llamacpp:llama.cpp_local`, no HTTP 500. Results are poor on
quality — recorded honestly:

| Section | Result |
|---|---|
| de_normal (Saturday hours) | correct: 09:00-14:00 |
| de_sales (perm price) | **wrong**: said 39 EUR (women's haircut price) instead of 89 EUR |
| de_unexpected (bicycles) | correct: does not sell bicycles |
| de_troubleshooting (booking page down) | weak: asks caller to reopen the page, no callback offered |
| de_objection (89 EUR too expensive) | **ignored**: generic greeting, no discount/objection answer |
| de_multiturn (name Anna, hours, "what's my name") | correct: remembered name + hours over 3 turns |
| sq_standard (open Saturday? haircut price?) | **failed**: repetition loop ("Shqipto…"), then echoed the question |
| sq_kosovo_gheg (Tung, qysh je… / sa kushton…) | **failed**: meta-answer "Gjenero termin…", garbled "kushtë 39 EUR për gjimët" |
| sq_multiturn (name Arta, Sunday hours, "si quhem") | **failed**: echoed questions on turns 2-3, no context use |
| en_american (open Saturday / perm / book tomorrow 2pm) | **wrong language**: all 3 turns replied in German (prices were right) |
| en_objection (90 bucks steep, discounts?) | English but off-topic: "cannot confirm a binding appointment" |
| en_multiturn (Mike, Sunday, name) | **wrong language**: all 3 turns in German, name retained |

Root-cause check (`prompt_lang_probe.py` + direct probes): the app's prompt for an EN turn
contains `OUTPUT LANGUAGE FOR THIS CONVERSATION: English (en)` and the English disclosure
(3,936 chars). Sent directly to llama-server without tools (1,159 prompt tokens) the model
answers in English. With the agent's 4 tool schemas (1,691 prompt tokens) it produced an
English reply that echoed the caller's question; through the app (~2,000 tokens) it often
answers in German. So: not a prompt bug — 1.7B capacity under the full production prompt.

**Speech components (installed, verified as providers, NOT wired into live calls yet).**
- STT: faster-whisper 1.2.1 (ctranslate2 4.9.4, int8, CPU, 4 threads); model `base` as a flat
  directory on LucidLink `AI-Models/Speech-Recognition/faster-whisper/base/` (145 MB,
  SHA256 in `docs/model-manifests/faster-whisper-base-int8.json`). Load 1.3 s; provider test
  ok; transcribed Piper German output exactly in 1.9 s; known issue: PyAV 19.1.0 breaks
  file-path decoding, adapter feeds PCM int16 numpy arrays. Provider id
  `20b5aaad-2ac0-4410-b3d2-20133b41c12f` (`faster_whisper`, kind stt).
- TTS: piper-tts 1.9.2 (OHF-Voice/piper1-gpl) in its **own** venv
  `C:/Users/panti/.local/piper/venv/Scripts/piper.exe` (must NOT be installed in the app
  `.venv`: `scripts/licence_gate.py` scans installed distributions and fails on the GPL-3.0
  package; isolated, the gate passes and the adapter invokes piper.exe as a subprocess); voice
  `de_DE-thorsten-medium.onnx` (63 MB, SHA256 in
  `docs/model-manifests/piper-de_DE-thorsten-medium.json`) on LucidLink
  `AI-Models/Text-To-Speech/piper/`; 22050 Hz mono WAV. End-to-end through the app:
  `POST /api/v1/providers/voices/6d8f021a-13b0-4b96-a9e9-dc4f844402d6/preview` → 178,688 bytes
  PCM, 2.17 s, `simulated=false`, `provider=piper`, `detail="rendered by piper"` (voice id
  `de_DE-thorsten-medium` must match the `.onnx` file stem). The legacy rhasspy 2023.11.14
  binary fails on German voices — do not use it. Provider id
  `78413556-cf19-4f84-8db1-eaf1bcaf6c43` (`piper`, kind tts). espeak-ng stays as fallback only.
- Not installed: `pipecat-ai`, `torch`, `livekit-api`. Disk after speech models: C: 8.0 GB free
  (target 10 GB — LucidLink cache holds 1.8 GB of the models on C:).

---

## 8. Phase 3 voice runtime + round 3 local evidence (2026-12-22, late)

**Voice runtime (implemented, real-model verified with a synthetic microphone).**
- `apps/api/app/voice/`: `VoicePipeline` (transport-agnostic: VAD → STT → `AgentSession`
  with `on_delta` streaming → sentence chunking → streaming TTS, barge-in, stale-audio
  rejection by utterance id, turn metrics), `EnergyVad` (adaptive noise floor, pre-roll,
  busy sensitivity), `SentenceChunker`, single-use tickets (60 s TTL, 200 max), in-memory
  `VoiceSessionRecorder` (no audio stored, `recording=false`).
- `apps/api/app/api/v1/voice_stream.py`: `POST /api/v1/voice/stream-ticket`,
  `WS /api/v1/voice/stream?ticket=…` (PCM16 16 kHz in, JSON events + PCM 22050 Hz out),
  `GET /api/v1/voice/sessions/{id}/transcript`, `GET /api/v1/voice/readiness`.
  Only non-stand-in STT/TTS providers are accepted; eSpeak/tone are never used.
- Dashboard: Agent Studio → **Voice** tab (`studio-voice.tsx`): Start/End conversation,
  mic device, language, voice, mute, stop assistant speech, speaker test, state pill,
  mic level, live transcript, metrics, readiness panel, error banner. Client-side VAD
  during playback sends `barge_in`; server stops audio and invalidates the old utterance.
- Pipecat is **not installed** (torch ≥ 2.5 / onnxruntime / transformers do not fit the
  SSD/RAM budget); decision + research table in `OPEN_SOURCE_DECISIONS.md` §7.

**Real-model voice evidence (`docs/PHASE_3_LOCAL_VERIFICATION.md` §3).** German 3-turn
conversation over the WebSocket with faster-whisper base + llama.cpp Qwen3-1.7B + Piper
`de_DE-thorsten-medium`: STT 1.1–2.7 s, speech-end → first audio 9.6–24.0 s (CPU-only
1.7B, ~1,400-token prompt), audio 262–367 KB per turn, `simulated=false` throughout.
Barge-in while the model was generating: `audio_stop` 0.54 s after the interrupting
utterance began, zero stale audio chunks, next utterance answered. EN/SQ sessions use
English/Albanian greetings and replies; STT input for EN/SQ was synthetic German-voice
audio (no EN/SQ voice installed) so its transcripts are degraded — real owner mic test
still NOT RUN. Readiness shows `verified=true` after a session.

**Bugs fixed while verifying:** silent Piper failure (empty stdout now raises with exit
code + stderr), slow barge-in cancellation (kill child + bounded wait 0.35 s),
`run_local.py` stdin handle breaking Piper (`stdin=DEVNULL`), `auto_language` ignored,
German greeting anchoring EN/SQ sessions (`start(language=...)` localized greeting),
all-language rule blocks in every prompt (only active language rules now),
`start.ps1 -NoOllama` ignoring the switch.

**Model quality and prompt experiment.** `prompt_experiments.py`: A minimal 5/13,
B production-no-tools 3/13, C production+relevant-tool 5/13, D full production 5/13 on
13 DE/EN/SQ cases (medians 5.0 / 5.4 / 7.0 / 7.2 s; 313 / 1449 / 1621 / 1886 prompt
tokens). Price mapping, objections and Albanian fail in every variant → 1.7B capacity.
Compact English prompt yields English answers; compact prompt does not fix accuracy.
Acceptance suite after app fixes: **23/30** (DE 9/12, SQ 4/6, KS 1/2, EN 9/10);
genuine failures: perm price, DE objection, invented opening on 24 Dec, missing SQ
Saturday hours, echoed SQ Sunday question, invented “open tomorrow” (Gheg), EN booking
answered without callback. No tool calls; no confirmed appointments invented.

**Storage / cache.** C: 10.3 GiB free. LucidLink local cache limit set to 3 GiB
(`lucid config --set --local --DataCache.Size 3GiB`), current 2.34 GiB, remaining upload
0 B. Qwen3-4B-Q4_K_M (2.33 GiB, Apache-2.0, sha256 7485fe6f…4fdf5) **not downloaded**:
would breach the 10 GiB threshold on C: and needs ~3.5–4 GB RAM while only ~1 GB is free
with Docker/Chrome/WorkBuddy running. Docker/Chrome findings and cleanup proposals are in
`PHASE_3_LOCAL_VERIFICATION.md` §9 (nothing deleted without approval).

**Security.** Exposed local admin password rotated (new value only in workspace
`data/.admin_pass`, outside git; old password login now 401; refresh sessions revoked;
stateless access tokens expire after 60 min). Seven workspace helper scripts now read
`ACA_ADMIN_PASSWORD` / `data/.admin_pass`; stale token dump removed; no credentials in
the repository or its history.

**Phase 3 coordination.** `origin/master` (Arena main app, `abc5b51`) has no voice
runtime — only `docs/VOICE_BENCHMARK.md` and empty provider stubs. All voice work is on
`arena/f5ba8a97-ai-call-agent-source` as additive modules plus the small shared hooks
listed above; no concurrent changes were overwritten.

## Update 2026-12-22 (round 4) — Phase 3.1: grounding, latency instrumentation, no-fallback voice

- **Shared knowledge:** the voice path uses the same tenant-scoped DB-backed
  retriever as text (`116bc17`); deleted/deactivated content disappears from
  both; regression tests `tests/test_phase31_voice_retrieval.py` (13).
- **Voice-language validation:** `voice_language`/`voice_id` stored per agent,
  validated on ticket creation (language × locale × installed voices), clear
  actionable readiness errors — the silent first-installed-voice fallback is
  gone.
- **Latency:** full stage metrics (`stt_ms`, `retrieval_ms`, `prompt_ms`,
  `ttft_ms`, `generation_ms`, `tool_ms`, token usage, `tts_startup_ms`,
  `interrupt_ms`, `audio_stop_ms`, client `queue_ms`) in one `metrics.turn`
  log line + WS `turn_metrics`; stable system prompt for llama.cpp prefix
  caching; session warm-up moves the Piper/whisper cold start out of the first
  answer; Piper per-phrase spawn remains the known structural cost (options in
  `OPEN_SOURCE_DECISIONS.md` §8 — none implemented without measurement).
- **Fact-grounding:** `agents.business_facts` (migration `p31a0bfacts01`),
  Agent Studio “Business facts” editor, authoritative prompt section quoting
  prices/hours/exceptions verbatim with no-invention rules and callback on
  unknowns (`c500e98`).
- **Natural conversation:** unexpected-question, caller-memory and objection
  rules in both prompt styles; Voice Library shows only real metadata
  (size/sample rate/dataset/licence pointer) — no fake gender/emotion/preview.
- **Browser audio:** AudioWorklet evaluated and documented
  (`PHASE_3_1_ACCEPTANCE.md` §7); ScriptProcessor retained until a measured
  glitch justifies the rewrite.
- **Verification:** `scripts/dev.py verify` → **341 tests** green; `tsc` 0;
  `next build` 0; `alembic check` clean. Latency/quality targets **pending
  WorkBuddy** (BLOCKERS P3.1-L1/Q1/V1). Acceptance:
  `docs/PHASE_3_1_ACCEPTANCE.md`; benchmark: `docs/PHASE_3_1_BENCHMARK.md`.

---

## 9. Phase 3.1 local round (2026-12-22, revision c500e98 + local KV-cache repair)

- **Merged revision running:** fast-forwarded to Arena's `c500e98` (3.1a/b/c: shared voice
  retrieval, latency metrics, compact prompt, relevance tool threshold, structured business
  facts). Web rebuilt; `GET /api/v1/system/version` reports `build_revision=c500e98…`.
- **Local runtime repair on top:** `AgentSession` now fixes the prompt's "Current date and
  time" once per call (`self._call_time`). The minute-precision timestamp used to change
  prompt section 9 whenever a turn crossed a minute boundary, invalidating llama.cpp's KV
  cache: turns 2/3 re-evaluated 742/802 tokens (~11 s); with the fix 73/64 tokens
  (TTFT 1.8/1.1 s). Regression test `TestPromptStabilityAcrossTurns`.
- **Structured business facts configured** on the local agent (salon services/prices,
  weekly hours, two dated exceptions) — fact grounding fixed the price errors (DE perm
  "ab 89 EUR", EN "The perm costs ab 89 EUR"). Acceptance suite: 21/30 (DE 10/12, EN 9/10,
  SQ 2/6, KS 0/2). No tool calls emitted; `simulated=false` everywhere.
- **Voices:** `de_DE-kerstin-low` (CC0, female), `en_US-joe-medium` (CC0, male),
  `en_US-ljspeech-medium` (public domain, female), `sq_AL-edon-medium` (CC0) downloaded to
  LucidLink, hashed, manifested and registered in the app voice library (5 voices total).
  `en_US-ryan-medium` and `hfc_*` rejected for non-commercial licences.
- **Browser path verified automatically** (headless Chrome, WAV fake microphone): German
  greeting, 4 consecutive turns, barge-in (`audio_stop:barge_in` → `interrupted`), English
  with `en_US-joe-medium` (correct 89 EUR answer), Albanian reply; audio frames delivered
  and scheduled on AudioContext; zero console/HTTP errors. **Human microphone test NOT RUN.**
- **Storage/RAM:** ~3.2 GB host files removed with approval (dev caches, old workspace
  dependency folders), Docker build cache + 5 stopped old containers removed; C: 9.9 GiB
  free because Windows grew `pagefile.sys` to 13.83 GB under memory pressure (left alone).
  Idle free RAM 1.05 GiB with the full stack; voice turn minimum 0.59 GiB.
- **Qwen3-4B deferred** (2.33 GiB, Apache-2.0): disk and RAM budgets both fail today.
- Details and evidence: `docs/PHASE_3_1_LOCAL_REPORT.md`, `docs/evidence/phase3_1/`.

---

## 10. Phase 3.1 final local acceptance (2026-12-22 evening, revision a38b75a)

- **Local Voice Test Mode:** `scripts/local_voice_mode.py` (status / prepare / warm /
  restore-supabase) checks RAM/disk, offers to close Chrome/Discord/Edge (never WorkBuddy
  or msedgewebview2), offers to stop only Supabase containers (volumes preserved), starts
  missing services without duplicates, warms llama/STT/TTS, opens the Voice Playground.
- **RAM:** 1.06 → 2.0–2.24 GiB free after approved actions (installer removed, Supabase
  stopped, Discord/Edge closed). **Disk:** 9.6–10.2 GiB (pagefile auto-grew to 13.9 GB;
  not reduced). 15 GiB target and 4B download deferred with exact blockers.
- **35-item benchmark (Qwen3-1.7B):** 14/33 scored (DE 4/10, EN 7/10, SQ 2/10, KS 1/5),
  8 critical factual failures; voice subset 5/15. `P3.1-Q1 FAIL`.
- **Latency:** warm DE first-audio 9.5–9.7 s (cold 15.9 s), 15-turn median 12.99 s / p95
  19.54 s; interruption `audio_stop_ms` 5.3 ms, 0 stale chunks. `P3.1-L1 PARTIAL`.
  Persistent Piper investigation: one long-lived process + `-d` WAV-per-line gives
  0.36 s/phrase vs ~2.5 s per-phrase spawn — recommended for Arena.
- **Human microphone test:** owner performed it and reported **worked** (DE greeting,
  unexpected question, turns, price, hours, interruption, instruction change, EN, SQ);
  API log shows 11 real-mic utterances + restart session, no errors. `P3.1-V1 PASS (with limits)`.
- **Voices:** all 5 synthesized through the app (79,872–120,320 B, 1.69–2.46 s); preview
  page in workspace `voice_samples/index.html`.
- Report: `docs/PHASE_3_1_FINAL_LOCAL_ACCEPTANCE.md`; evidence: `docs/evidence/phase3_1_final/`.

---

## 11. Correctness round (2026-12-22, Arena branch `arena/f5ba8a97-ai-call-agent-source`)

**Implemented this round** (full detail + evidence: `docs/PHASE_3_1_CORRECTNESS.md`):

- **Tickets/callbacks now really persist.** `create_support_ticket` → `support_tickets`
  row, `request_callback` → `callbacks` row; deterministic `T-`/`R-` sha256 references
  spoken **and** stored from the same value; unique `(tenant, reference)` index
  (`p31a0bfref01`) makes retries duplicate-proof (re-read, `duplicate: true`); three
  honest outcome states (saved / failed / uncertain) and audit events that point *at*
  the stored record. Missing services and failed writes can never produce a success
  confirmation. Callback wording is always "pending — no time confirmed", never
  "we called you".
- **FactGuard** (`apps/api/app/agent/fact_guard.py`): sentence-level gate over the
  approved output path only — price/currency/qualifier/unit/hours/exception claims
  bound to the named service record (A's price never validates B), unknown dates and
  unbound amounts → localized neutral replacement (de/en/sq), action claims held to
  end-of-turn and matched against `Evidence(action, record_id, reference)`; wrong
  action/reference/blocked claim → neutral. Events are sha256-redacted and bounded.
  `conversation.py` routes all deltas through `guard.feed`/`_emit_approved`; prompt
  renders `ab …` qualifiers + units.
- **Honest language switching:** `set_call_language` now returns
  `language_switch_unavailable` (current language preserved, truthful explanation);
  `pipeline.py` no longer silently defaults to German. Voice resolution prefers the
  exact locale, falls back visibly to base, and refuses `voice_language_unverified`
  (missing metadata) / `voice_language_mismatch`; readiness reports
  `language_verified` per voice.
- **Owner view:** Contacts page lists saved tickets and callbacks (same reference the
  caller heard). Business-facts editor gained price-qualifier + unit inputs.
- **Tests:** `tests/test_phase31_correctness.py` — 41 deterministic tests covering the
  required regression list (rows, spoken==stored, failed writes, retries, cross-action
  claims, A≠B pricing, qualifiers, unknown dates, blocked-never-streamed, honest
  language refusal, locale rules, timezone-aware holidays, de/en/sq paraphrases).
- **Probe:** `scripts/piper_persist_probe.py` — opt-in (`--i-own-this-machine`),
  zero downloads, measures cold/warm/baseline/voice-swap/cancel; claims no gain.

**Gates:** ruff clean · mypy 95 files · **pytest 384 passed** · alembic check clean
(head `p31a0bfref01`) · tsc 0 · `next build` ok · vitest 10/10.

**State:** three commits pushed to `arena/f5ba8a97-ai-call-agent-source` after a
fast-forward rebase onto WorkBuddy's final acceptance `91738f1` (their acceptance
section §10 and the `_call_time` repair are preserved; no force-push, no other branch).
PR #1 remains open/unmerged pending the owner-agreed handover.
**Not done by instruction:** persistent-Piper runtime integration (owner measured
0.36 s/phrase — see §10/F-9; no product wiring), Phase 4, WhatsApp, model downloads.
**Still open:** P3.1-L1 PARTIAL / Q1 FAIL / V1 PASS-with-limits (final acceptance
§10), schema `timezone` default decision (F21).

---

## 11. Correctness round 2 — end-to-end connections (2026-12-22 evening)

- Base `e9fcec4`; bounded completion patch on `arena/f5ba8a97-ai-call-agent-source`.
- Server-owned pending action + localized confirmation question in `conversation.py`;
  approval executes only the pending action with bound arguments; rejection cancels; changed
  arguments and repeated requests require new confirmation; unbound tools refused; registry
  permissions still checked.
- FactGuard: structured `render_confirmation()` from stored `Evidence(action, record_id,
  reference, status)`; status phrases excluded from hours detection; callback/ticket domain
  disambiguation; wrong/unrelated references and raw UUIDs blocked; sentence spacing fixed.
- SQLite upgrade: `_reconcile_sqlite_indexes()` (idempotent, duplicate-reporting, no row
  deletion) called from `init_models`; `verify_schema` reports duplicate conflicts.
- Persistence: `_insert_idempotent()` handles concurrent duplicates (IntegrityError/locked →
  rollback → re-read → same stored result for both callers).
- Tests: `tests/test_phase31_end_to_end.py` (27 new) + updated intentional assertions in
  `test_phase31_correctness.py`; gates: **413 passed / 1 skipped**, ruff/mypy clean.
- Genuine 1.7B: ticket flow works with an explicit prompt (`T-5604882827` saved, spoken =
  stored); indirect prompt does not select the tool; callback tool runs but wording is weak.
- Report: `docs/PHASE_3_1_CORRECTNESS.md` §Round 2.
## 12. Completion round — integration (2026-12-23, same branch)

Two completion efforts landed on `arena/f5ba8a97-ai-call-agent-source`:
round 2 (`0af4c14`, pushed first) implemented the server-owned confirmation
workflow, structured confirmations, `_reconcile_sqlite_indexes`,
`_insert_idempotent` and the 27-test `tests/test_phase31_end_to_end.py`
(details: `docs/PHASE_3_1_CORRECTNESS.md` "Round 2"). This session's
continuation was **rebased onto it without discarding either side** (no
force-push; `0af4c14` untouched) and contributes on top:

1. **`tool_sdk` registry**: `ToolResult.error_code` +
   argument validation BEFORE the confirmation gate (invalid arguments can
   never become a pending action; both validation layers agree).
2. **`tests/test_phase31_connections.py` (29)** — connection-finding
   regression tests over the integrated implementation: approval chain for
   ticket AND callback, verdict table de/en/sq, late-"yes"/unrelated-turn
   invalidation, model `confirmed` flag untrusted, guard streaming +
   tool-only fallback, duplicate recovery on separate sessions.
3. **`tests/integration/test_phase31_existing_db.py` (7)** — complementary
   DB paths: alembic `upgrade head` on a seeded pre-correctness copy,
   fresh/repair/idempotency, owner `alembic_version` untouched, workflow
   after upgrade, full engine-restart visibility.
4. Docs integration (correctness §6, this section, matrix P31C-21..31,
   BLOCKERS).

**Gates (integrated):** ruff clean · mypy 97 files · **pytest 450 passed** ·
`alembic check` no drift (head `p31a0bfref01`) · web untouched this round
(round-1 tsc/build/vitest stand).

**Branch note:** Arena restricts this session to
`arena/f5ba8a97-ai-call-agent-source` — WorkBuddy's running installation and
tested revision (`91738f1`) are untouched; single-writer handover applies
(WorkBuddy pins its tested revision). No force-push, no other branch,
PR #1 still unmerged.

**NOT RUN here:** PostgreSQL/Docker schema paths (no PostgreSQL available),
microphone hardware, owner benchmark (P3.1-L1 PARTIAL / Q1 FAIL / V1
PASS-with-limits unchanged); round 2's genuine small-model results are
reported separately in the correctness report §2.7, never mixed with the
deterministic evidence.
**Not done by instruction:** persistent-Piper runtime, appointment booking,
WhatsApp, model downloads, UI redesign. Flagged, not dropped: benchmark
rescoring, audible-interruption test, Albanian diagnosis, local launch-script
forced-termination (separate approval), persistent-Piper implementation.


---

## 13. Combined-version local integration check (2026-12-22 late / 2026-12-23)

**Verdict:** `COMBINED CORRECTNESS CHECK: PASS` (after bounded repairs; short
owner-assisted voice check NOT RUN; P3.1-L1/Q1/V1 blockers unchanged).

- **Combined delivery inspected:** `94eaad0` descends from tested `0af4c14`
  (three commits: `9d07b3c` registry hardening, `ca6627b` connection/DB suites,
  `94eaad0` docs); no newer commits; fast-forward only, clean tree.
- **Local bounded repairs on top:** `a636a62` (connection-test fixture isolation —
  fixed 3 order-dependent failures when the four requested files ran together) and
  `e43a1df` (FactGuard catches real-model callback receipt/call-promise paraphrases
  and emits one canonical stored-status confirmation; regression test added).
- **Running/tested code revision:** `e43a1dfeb634c9c5725734d72f42b8465d799fd6`;
  `GET /api/v1/system/version` `build_revision` matches; API cwd = repo; dashboard
  `:3000` 200 (rebuilt because served build predated the Contacts records UI);
  llama.cpp `:8080` ok. A docs-only commit follows; runtime code unchanged.
- **DB:** actual `ai-call-agent-source/data/dev.db`; WAL-safe SQLite backup at
  `<workspace>/data/backups/dev.db.pre-combined-20261222-234227.bak`
  (`integrity_check` ok); `callbacks.reference`, `ix_callbacks_reference`,
  `uq_callbacks_tenant_reference` present; no Alembic on owner DB.
- **Tests:** requested four files together **105 passed**; full non-hardware suite
  **450 passed, 1 skipped**; ruff clean; mypy 97 files Success.
- **Real 1.7B acceptance:** ticket `T-577469C9B5` (explicit request → localized
  question → „Ja.“ → one row, spoken = stored, owner list match); rejection with
  „Nein.“ → 0 rows; callback `R-55569EF916` pending with canonical confirmation
  (stored reference, no time/call promise); restart → both records still visible.
  Temporary test agents soft-deleted; unlabelled test callbacks removed. Indirect
  prompt tool-selection weakness recorded separately (P3.1-Q1).
- **Voice check:** NOT RUN (owner did not participate); no microphone/latency
  claims added. Full detail: `docs/PHASE_3_1_CORRECTNESS.md` §7; matrix
  P31C-32..34; BLOCKERS final update.


---

## 14. V2 acceptance check of Arena push `055ff3b` (2026-12-23)

Arena pushed `055ff3b` (persistent Piper worker) on top of `ba48a5b`. Local
acceptance deployed it, backed up the DB, and found that the V2 complete-product
redesign (six-group nav, Home shortcut, Voice & Test / Chat & Listen / Live
Voice / Client Simulations, Settings → Channels → WhatsApp, Calendar, light/dark)
is **not present** in that commit. Bounded local repair `c2f9b6b` fixed owner-fact
bilingual price binding (all single-service DE/EN price answers were neutral) and
Windows persistent-Piper tests (29/29 pass). Running/tested code: `c2f9b6b`;
remote candidate: `055ff3b`. Full report: `docs/FINAL_LOCAL_ACCEPTANCE_V2.md`;
machine-readable results: `docs/evidence/v2/`. Voice: persistent Piper real
engine measured (warm 0.3–0.5 s vs legacy ~2.2 s/phrase; default legacy); human
microphone/listening NOT RUN; P3.1-L1/Q1/V1 remain open. Handed back to Arena.


---

## 15. V2 release-candidate `865b62b` local acceptance (2026-12-23)

Candidate `865b62b` (checkpoint 3/5) deployed and verified; final tested code
`a5ad3e4` after 8 bounded repairs (voice replay voice selection + WAV container,
settings double-prefix, simulations timeout, tool-bindings flush, booking
holiday/hours/past guard, appointment guard evidence/canonical confirmation,
elapsed slots + calendar banner). Gates: 524 backend tests, 10 frontend tests,
ruff/mypy clean, production build. Full report:
`docs/FINAL_LOCAL_ACCEPTANCE_V2.md` (Round 2); evidence:
`docs/evidence/v2_865b62b/`. Verdict **PARTIAL**: Chat & Listen playback,
Client Simulations, Calendar owner booking, themes, WhatsApp config UI work;
model quality (gas safety, multi-service/SQ/Gheg, tool selection), agent
reschedule/cancel, Reports UI, simulation modes and external WhatsApp remain
open. Human listening NOT RUN; persistent Piper recommended (warm 161–210 ms
vs legacy 2.2–3.7 s) but default stays legacy. Handed back to Arena.


---

## 16. Final release candidate `0507161` local acceptance (2026-12-24)

Candidate `0507161` (final RC on `arena/f5ba8a97-ai-call-agent-source`, 27 commits
after `865b62b`) deployed and verified; final tested code `a27d4aa` after 8
bounded local commits (Chat & Listen DE/EN/SQ selector, STT beam 5 + domain
prompt, shared Whisper model cache, capture robustness 1.0 s silence/no NS/hints,
idempotent Alembic revisions, migration + Windows readiness tests, English
ordinal dates / callback phone validation / callback promise guard / local-time
confirmation). Gates: 717 backend tests, 22 vitest, ruff/mypy clean (123 files),
production build; API `build_revision=a27d4aa`, DB at `adptvscn01`, backups
`dev.db.pre-0507161-20261224-000654.bak` and `dev.db.pre-cleanup-20261224-083515.bak`.
Full report: `docs/FINAL_LOCAL_ACCEPTANCE_V2.md` (Round 3); evidence:
`docs/evidence/v2_0507161/`.

**Verdict PARTIAL — not production ready.** PASS: gates, critical safety with
real model (gas leak/smell DE/EN/SQ refused with emergency guidance; gas boiler
work refused; price control 89 EUR), API modules (Reports filters, Contacts
CRUD/tags/DNC, Calls detail/transcript/events, 9 adaptive presets + 40-case
corpus, correction examples, WhatsApp config read), adaptive run (13.1 s, saved,
scorer flagged unverified price), audio simulation (score 1.0), persistent Piper
(warm 127–214 ms vs legacy 1.4–2.0 s), browser routes/theme/mobile. Open:
SQ/Gheg model quality, tool routing (DE ticket → callback, Gheg booking →
callback), booked confirmation still UTC ISO, EN discount repetition, invented
price on agent without facts, Live Voice latency (median first_audio 7.1 s vs
3–5 s target; SQ 30.4 s), Piper worker restarts=3. Human microphone/listening
NOT_RUN; WhatsApp live/telephony EXTERNAL_BLOCKED; Chat & Listen replay not
re-clicked on final candidate (verified Round 2). Docker closed, RAM 5.05/15.66
GB free, commit 4.66 GB free, disk 15.86 GiB free; no model downloaded.

## 17. V2.1 focused repairs (2026-12-24, Arena branch `arena/f5ba8a97-ai-call-agent-source`)

Assignment: reproduce-then-repair Round-3 defects O2–O6 at application level,
with regression tests, full gates, and one candidate back to WorkBuddy.
**No production-readiness claim.**

### Repairs delivered

* **O6 invented price (repro-first).** The exact Round-3 leak sentence
  (`Die Herrenhaarschnitt kostet ab 25 EUR.`) with empty `business_facts` is
  replaced by the honest neutral on the current tree — the direct session
  repro did NOT leak, so the historical emission was most likely produced by a
  stale API process (build_revision reports the checkout, not loaded code).
  Application-level hardening added regardless: when the guard returns nothing
  while the model produced text, the reply is the neutral (fail-closed), never
  raw model text. Regressions: `tests/test_v21_repairs.py::TestO6InventedPriceNeverSpeaks`.
* **O2 tool routing.** New `apps/api/app/agent/intent.py` classifies the
  CALLER's words (booking/ticket/callback; DE/EN/SQ + Gheg cues) and validates
  the model's write-tool choice before dispatch. Clear ticket intent with a
  wrong tool → substituted `create_support_ticket` (subject from `Betreff:` /
  `Subject:` / `Titulli:` or the caller's text) flowing into the normal
  confirmation question. Booking/callback intent with a wrong tool → nothing
  executes; a localized clarification question replaces the turn. Read tools
  and matching tools untouched; ambiguous wording (e.g. "Ich habe ein Problem
  mit meinem Termin.") is deliberately left to the model.
  Regressions: `TestO2IntentValidation` (7 tests, incl. the verbatim DE and
  Gheg Round-3 inputs).
* **O3 UTC ISO in confirmations.** `ToolContext.timezone` added;
  booked/rescheduled/cancelled `reference` + `spoken` render the business-local
  wall clock (`2026-12-29 11:00`) while stored rows keep UTC; TurnGuard scrubs
  any raw ISO instant from emitted text; the approved-confirmation path scrubs
  as well. Guard test proves 10:00Z → 11:00 Europe/Berlin.
  Regressions: `TestO3BusinessTimezone` + updated appointment/calendar tests.
* **O4 multilingual consistency.** Discount questions now answer
  deterministically from the owner's records in the ACTIVE language (optional
  per-language `description_en`/`conditions_en` overrides; German terms stay
  German inside the German frame). Identical replacement sentences are emitted
  once (the EN triple-neutral is gone). An unchanged foreign-language fact
  sentence is re-rendered canonically in the active language (price/discount/
  hours), a non-fact foreign sentence is dropped — one reply is one language.
  Gheg/Tosk map to sq everywhere (renderers, neutrals, confirmation questions,
  tool phrases) so a Gheg session can no longer answer in German.
  Regressions: `TestO4MultilingualConsistency` (7 tests).
* **O5 STT/latency (bounded app-level).** Transcript safety: `request_callback`
  now `requires_confirmation=True` like book/ticket/send/opt-out — an
  unreliable transcript alone can never create a business record — and the
  confirmation question names the exact number. Latency: investigated only;
  WorkBuddy's beam5 / per-language domain prompt / shared Whisper cache /
  1.0 s end-of-turn silence stand; persistent Piper warm 214 ms vs legacy
  1544 ms; remaining first_audio/TTFT is CPU-bound on the owner machine.
  No hardware claim without WorkBuddy measurement.
* **O7 Piper restarts (investigated).** `restarts` is a counted lifecycle
  counter (voice-model switch, barge-in discard after `CANCEL_GRACE_S`,
  synthesis timeout), not a crash tally; the worker recovers to `state=ready`
  and `MAX_CONSECUTIVE_FAILURES=3` bounds real failure. Owner action:
  `PIPER_TTS_MODE=persistent` (rollback = unset).
* **O8** stays NOT_A_DEFECT. **O9** human listening stays NOT_RUN (owner).
* **O10 WhatsApp** — research-only phased implementation plan added as
  `docs/WHATSAPP_CAPABILITIES.md` §"Implementation plan"; nothing implemented
  (no webhook, no credentials, no billing, no customer contact).
* **Browser deep-workflow coverage (item 8):**
  `apps/web/app/(app)/calendar/calendar-manager.test.tsx` — 7 tests over the
  owner scheduling surface: no-time validation, manual booking with explicit
  offset, slot booking, server failure rendering, cancel, inline reschedule,
  missing-availability warning.

### Gates at this candidate

ruff clean · typecheck **Success,124 files** · pytest **741** (717 baseline +
24 new V2.1 regressions) · alembic `upgrade head` + `check` (no new
operations) · `npx tsc --noEmit` 0 · vitest **29 (7 files)** (22 baseline +
7 calendar) · `npm run build` clean. Evidence + updated defect register:
`docs/evidence/v2_0507161/defect_register_round3.json` (v21 fields per entry).

### WorkBuddy retest checklist (next round)

1. O6: run the adaptive persona scenario on an agent with EMPTY facts; the
   reply must contain no price; confirm the API process was restarted at the
   candidate SHA before comparing (`build_revision` alone does not prove
   loaded code).
2. O2: the verbatim DE ticket and Gheg booking inputs from
   `retest_results.json` — expect a ticket confirmation question (subject =
   `V2 Final Retest Termin`) and a booking clarification in Albanian;
   zero `request_callback` executions for both.
3. O3: complete a booking; the final confirmation must read
   `YYYY-MM-DD HH:MM` in the business timezone, stored `start_at` unchanged
   (UTC), no `T`/offset anywhere in speech or transcript.
4. O4: `discount_student` in EN/DE/SQ/Gheg — one canonical sentence per
   reply in the active language; no repeated fallbacks; EN with
   `description_en` present must be fully English.
5. O5: `request_callback` must ask a confirmation naming the phone number
   before any row exists; latency re-measured on owner hardware only.
6. O7: read `restarts` as lifecycle events; recommend the owner switch
   `PIPER_TTS_MODE=persistent`.
7. Full gates + a fresh browser audit including `/calendar`.


---

## 18. V2.1 local acceptance (WorkBuddy, 2026-12-24)

Candidate `a84ab9f` (+ evidence head `955629f`) deployed after fast-forward from
`4db549d`; runtime diff between `a84ab9f` and `955629f` is only the release-check
evidence file. Gates: ruff clean, mypy 124 files, **pytest 741 passed** (JUnit),
alembic head `adptvscn01` (4 pre-existing nullable-JSON drifts on the owner's
existing DB reported by `alembic check`), tsc 0, vitest **29 passed** after a
bounded test-only timezone fix in `calendar-manager.test.tsx`, production build
clean. Full report: `docs/V21_FINAL_LOCAL_ACCEPTANCE.md`; evidence:
`docs/evidence/v21/`.

**Verdict PARTIAL — not production ready.** Repairs verified: O6 no invented
prices (11 direct prompts + adaptive run, fail-closed), O2 verbatim DE ticket
(T-A6323C15A3) and Gheg booking (Albanian clarification, zero callback), O3
local-time rendering/UTC storage/DST conversion (no ISO in speech), O4
single-language discount rendering when raw facts contain i18n overrides, O5
callback confirmation naming the exact number with no row before confirmation,
O7 persistent Piper switching/recovery/lifecycle. New residuals: **V21-N1**
SQ ticket phrasing misrouted to callback with invented phone `0043123456789`
saved (`R-1A757A5E2F`); **V21-N2** `BusinessDiscount` schema drops
`description_en/conditions_en/description_sq/conditions_sq` (not configurable via
API); **V21-N3** missing number proposes `XXX XXX XXX XXX`; **V21-N4** 1.7B
supplies `+02:00` for winter Berlin dates (09:00 spoken for requested 10:00);
**V21-N5** SQ/Gheg deterministic routing needs configured service aliases;
**V21-N6** test-only timezone fix; **V21-N7** real-model reschedule/cancel
NOT_RUN; **V21-N8** alembic drift. STT: only the callback confirmation gate was
added; configurable beam, cpu_threads, warm-up, low-confidence clarification and
echo handling are missing and the cross-language service-name hint remains.
Browser: 23 routes, Chat & Listen DE/EN/SQ + replay/stop/read-aloud, calendar
book/cancel, settings/WhatsApp masking/themes, simulations, reports filters,
contacts, knowledge, adaptive/audio UI present. Voice synthetic 2-turn DE:
first audio 21.2 s (model) / 7.0 s (deterministic fact), STT 4.6–4.8 s, Piper
warm 142–310 ms; human mic/listening NOT_RUN. Owner DB restored from
pre-acceptance backup; owner app left running at `a84ab9f` with Qwen3-1.7B;
both model files preserved. Shared branch ownership returned to Arena.

---

## 19. V2.2 — infrastructure-independent AI platform (2026-12-24, Arena)

**Candidate:** branch `arena/f5ba8a97-ai-call-agent-source`, code SHA
**`3fe7930d4d949a942ac2d8423e223dc631943045`** (release-checked
candidate HEAD: `4e57e84ffc538aa15c3f54317a0f90fac4d3a02c`). One focused
V2.2 candidate — seven checkpoint pushes, each gated before push:
`c96240b` (A) → `6444e11` (B) → `050e023` (C+D) → `7c8f32a` (E) →
`734747b` (F) → `6f9cdbc` (G+H) → `3fe7930` (I) → `4e57e84` (release
manifest + this section; release_check all_ok on both `3fe7930` and
`4e57e84`, evidence in `docs/evidence/v2/`).

**Final gates at `3fe7930`:** ruff clean · mypy **131 files** · pytest
**872 passed** · alembic upgrade+check **`v22train01`** · tsc **0** ·
vitest **41 (10 files)** · `next build` clean · release_check
**all_ok** (`docs/evidence/v2/release_check_3fe7930.json`).

**Phases:** A app defects (V21-N1..N5,N8 closed; provenance/timezone/
i18n/drift) · B speech runtime (6 knobs, hints, low-confidence gate,
echo guard, diagnostics; faster-whisper preserved; no downloads) ·
C+D portable state + secure backup/restore (`aca-backup` v1, token-gated
console, secret-leak scan, malicious-archive rejection) · E model
manifest + five runtime profiles + data-flow disclosure · F Linux/cloud
workflow + stack hardening (loopback-by-default contracts, model volume,
resource limits, cron backup script) · G Training Studio (variant-split
datasets, checksummed versions, honest 4-method taxonomy — fine-tuning
**not available**) · H research (`RESEARCH_MATRIX.md` §12; FUTO excluded)
· I migration acceptance (isolated A→B, byte-identical failure
guarantee, cross-engine refusal) — **and the Phase I find: restore of
any file-bearing archive was broken (temp-dir cleanup before file copy);
fixed at `3fe7930`.**

**Deliverables:** `V22_RELEASE_MANIFEST.md` (capability matrix +
WorkBuddy/owner checklists), `PORTABLE_BACKUP_AND_RESTORE.md`,
`CLOUD_DEPLOYMENT.md`, `TRAINING_STUDIO.md`, `MODEL_RUNTIME_PROFILES.md`,
`VOICE_PROFILING.md` updates, `RESEARCH_MATRIX.md` §12, BLOCKERS update.

**Still open (unchanged rules):** NOT production ready — automated
tests only; Docker/GPU/TLS/firewall/cron rows NOT_RUN here with exact
reproduction commands in `CLOUD_DEPLOYMENT.md` §13; real-model SQ/Gheg
quality, human mic/listening, latency targets (goal only), V21-N7
real-model reschedule/cancel remain NOT_RUN; WhatsApp/telephony
EXTERNAL_BLOCKED (research-only, nothing activated); FUTO not
commercially cleared (not downloaded/integrated). No paid services, no
accounts, no external deployment, no model downloads, no training jobs,
no customer contact, no destructive resets — all honored.

**Branch ownership:** Arena returns the branch to the project with this
ONE V2.2 candidate. Owner DB untouched by acceptance runs (temp DBs
only); owner checklist = manifest §6–7; WorkBuddy checklist = §5.

---

## 20. WorkBuddy independent-audit repairs C1–C6 + F14 (2026-12-25, Arena)

The independent acceptance audit returned **ACCEPT WITH CONDITIONS**. All
conditions were repaired on this branch with regression tests for every
reproduced defect; no architecture was changed, nothing was deployed, no
branch was force-pushed.

### Condition → fix → regression test

| # | Defect | Fix | Regression test |
| --- | --- | --- | --- |
| **C1** | Order-dependent `rows[-1]` assertions in `test_v22_phase_a.py` (phone ×2, appointment ×1) failed when the migration-acceptance module ran first | All three scoped by set-difference / exact `start_at` — never row order | C1 acceptance: full suite **twice**, both module orders (`migration_acceptance → phase_a` **and** reverse: **38 passed** each), JUnit recorded (`docs/evidence/v2/junit_audit_run{1,2}.xml`, **925/925** both full-suite runs) |
| **C2** | Restore could keep stale target-only tables; archive integrity gaps; files applied after commit; engine only checked in preview; no concurrency guard | **Full-replacement policy** (exact table-set equality or reject); target-revision gate; declared-members-only extraction + dup/symlink/absolute/undeclared rejection; streamed checksums; **stage → save-aside → DB txn open → apply files → commit** with compensation; `db_engine` + SQLite byte-sniff inside `restore_backup`; single-run restore lock; stale-stage recovery; documented crash window | `tests/test_v22_restore_integrity.py` (**18**): replacement policy, migration-history rejection, member-integrity matrix, apply-time checksum, **injected mid-transaction disk failure → rollback + file compensation**, engine gates, real non-superadmin/anonymous authorization, concurrent-restore refusal |
| **C3** | `1 + avg_logprob/5` scored the Round-3 garbled band (−0.62…−1.0) 0.80–0.876 → the 0.55 gate accepted it | Composite `composite_segment_confidence`: Round-3-calibrated logprob window × `no_speech_prob` × `compression_ratio` × repetition (product), plus language-mismatch scaling; echo guard now also catches the assistant's own reply returning through the mic, exempts short affirmatives (≤4 chars), marker clears after one hit | `tests/test_v22_stt_confidence.py` (**14**): both Round-3 bands vs threshold, old-formula regression proof, silence/compression/repetition cases, language mismatch, pipeline gate end-to-end, echo (assistant + short-repeat exemption + one-free-attempt) |
| **C4** | `caller_number` never wired (always None); manifest STT `files_present` guessed cache paths only | Console `caller_number` request field, voice-ticket field, simulation resolves the **verified contact record**; eval/batch explicitly None by policy; confirmation question names the resolved line; manifest STT inspects the **configured provider reference** (`extra.model_size` / path, authoritative) | `tests/test_v22_caller_provenance.py` (**8**, per surface: console session config, callback fallback + refusal, ticket, prepared voice session, simulation with/without contact, eval never fabricates) + `TestSttConfiguredPath` (**5 states**) in `test_v22_model_manifest.py` |
| **C5** | Duplicate approved examples entered datasets via201; doc overstatements | Canonical `content_key` dedup on create → **409**, nothing written; shared `deduplicate_by_content_key`; `content_key` exposed in item API; honest failure-semantics wording in manifest + route docs | `TestCreateDeduplication` (**6**): duplicate→409+no row, exact content keys + count integrity, import dup report, multilingual non-duplicates, injected mid-create crash → no commit, cross-tenant refusal + `TestExportFilenameSafety` |
| **C6** | `release_check_v2.py` could report `all_ok` with an empty suite list and without remote match | Rewritten: **runs the suites itself** (required `lint`/`types`/`tests`/`alembic` + web build→tsc→vitest by default), per-suite exact commands/timestamps/exit codes/**test counts**, evidence written only after suites, `all_ok` requires expected HEAD + clean tree + **remote == tested** + required suites green + non-zero test count | Script self-test via the two evidence runs below; usage docs updated in `DEPLOYMENT.md` §3.5/§9 |
| **F14** | Export filename header injection; no multi-head check; whole-file loads; date-as-phone; restore concurrency | Header-safe filename charset; `alembic heads`-exactly-one test; chunked secret/member/upload scans (`_assert_no_secret_leak_file`, `_sha256_zip_member`, `_stream_sha256`); `_DATE_LIKE` placeholder rule; restore lock (in C2) | `TestExportFilenameSafety`, `test_alembic_history_has_exactly_one_head`, date assertions in `test_v22_phase_a.py`, C2 lock test |

**Not reproduced:** "dead provenance code" — the audit file itself was not
present in the workspace, remote, or PR comments; the full provenance
surface (`agent/provenance.py` + both consumers) was audited symbol by
symbol and every symbol is live. If WorkBuddy can point at the exact
symbol, removal is a one-line follow-up.

### Gates at this candidate (fresh environment, exact commands)

```
.venv/bin/ruff check apps/api tests packages          → 0 errors
.venv/bin/python scripts/dev.py typecheck             → Success: 131 files
.venv/bin/python -m pytest tests/ -q -o addopts= -p no:randomly
                                                       → 925 passed (×2, JUnit below)
.venv/bin/python -m alembic upgrade head && … check    → no new operations (head v22train01)
cd apps/web && npm run build && npx tsc --noEmit && npm test
                                                       → build ✓, tsc 0, vitest 41 (10 files)
python scripts/release_check_v2.py --revision <full-sha>
                                                       → evidence JSON (suites run by the script)
```

### Evidence files

* `docs/evidence/v2/junit_audit_run1.xml`, `junit_audit_run2.xml` — two
  consecutive full-suite runs (925 tests each, deterministic order).
* `docs/evidence/v2/release_check_<sha>.json` — runner-produced evidence
  (suites, commands, timestamps, exit codes, test counts, remote match).
* `tests/test_v22_restore_integrity.py`, `test_v22_stt_confidence.py`,
  `test_v22_caller_provenance.py` — the three new audit test modules.

### WorkBuddy retest instructions

1. `git fetch origin && git checkout <candidate-sha>` (history is linear;
   no force-push, branch unchanged).
2. Fresh env: `uv sync` (or `.venv` recreate), `npm ci`.
3. Run the gate block above verbatim — the runner must print
   `all_ok: true` with non-empty `test_counts`.
4. **C1 order check:** run
   `pytest tests/test_v22_migration_acceptance.py tests/test_v22_phase_a.py`
   and the reverse order — both green; then the full suite twice.
5. **C2:** exercise `tests/test_v22_restore_integrity.py`; manually:
   upload an archive with one extra zip member → rejected; restore while
   another restore runs → refused; kill -9 during a restore → re-running
   restore recovers saved-aside files (crash-window note in
   `PORTABLE_BACKUP_AND_RESTORE.md` §4).
6. **C3:** feed the Round-3 recorded bands (good −0.24…−0.38, garbled
   −0.62…−1.0) through `composite_segment_confidence` — garbled must fall
   below `stt_low_confidence_threshold`; repeat the same transcript twice
   (long) → one echo clarification; "Ja" repeated → never.
7. **C4:** console test with `caller_number` → callback fallback uses it;
   simulation with a contact → contact's phone; eval run → `None`.
8. **C5:** create a dataset from two identical approved examples → 409,
   no dataset row; hostile dataset name → export header has no CR/LF.
9. **F14:** `alembic heads` prints exactly one head.

**Not claimed:** production readiness. These are automated local gates;
owner-database restore, real-model SQ/Gheg quality, latency goals and
human-mic trials remain the same honest residuals as §19.

## 21. V2.2 minor closeout N1, N2, N3, N4, N11 (2026-12-26, Arena)

Second independent acceptance accepted C1–C6/F14 in substance; this
round executes the remaining bounded conditions. Full mapping:
`docs/V22_MINOR_CLOSEOUT.md`. Starting point verified by fetch
(HEAD == origin == `16a96ca`, tree clean — no newer commits existed).

**Tested code SHA:** `df8f28f3ad6bb3d668c7d5ce384c1583f5cf1a32`
(release_check `all_ok: true`, runner-executed against a verified
scratch DB/storage; evidence `docs/evidence/v2/release_check_df8f28f.json`
+ `junit_closeout_run{1,2}.xml`). Follow-up commits are
documentation/evidence only.

| Finding | Fix | Regression tests |
|---|---|---|
| N1 tag mismatch (`en-us` stored vs `en-US` variant) | `normalize_language_tag` single policy across create/update/loading/validation/list-filter; legacy rows match without recreation; content_key duplicate contract unchanged | `test_v22_language_tags.py` (9) |
| N2 Windows npm/npx launch | `tool_command` via `shutil.which`; `.cmd` → `[COMSPEC,/c,shim,*args]` list-form; launch failures = structured failed suites, evidence always written | `test_v22_release_check.py` (11) — **native Windows NOT_RUN** |
| N3 empty restore tokens match | reject empty/whitespace tokens on either side before archive processing; constant-time compare kept | `TestEmptyRestoreTokens` (10) |
| N4 spaced dates → phone provenance | validated date spans masked from `transcript_digits` + rejected as candidates (`am 29 12 2026`); real spaced numbers preserved | `test_v22_provenance_dates.py` (22) |
| N11 docs | historical labelled (pre-C6 empty-suite evidence), counts fixed (872@3fe7930 / 925@fa02667 / 977@df8f28f; model_manifest 18, training_studio 29), Piper pointer + STT threshold dedup, build→tsc→test order, scratch-DB warning for release_check | — (docs) |

Incidental: pre-existing date-flaky `test_calendar_booking` reschedule
test fixed deterministically (reproduced standalone; unrelated). No
coverage removed; +52 tests (925 → **977**).

**Gates at `df8f28f`:** ruff 0 · mypy 131 · pytest 977 ×2 · alembic
`v22train01` fresh-scratch upgrade+check · web build → tsc 0 → vitest 41
(10) · release_check all_ok `{tests: 977, web_tests: 41}`.

**WorkBuddy delta instructions:** `docs/V22_MINOR_CLOSEOUT.md`
(8 steps incl. native-Windows N2 verification). ⚠️ `release_check_v2.py`
executes migrations — scratch DB/storage only, verify resolved paths.

**Deferred (NOT fixed, recorded in BLOCKERS):** N5–N10, N12 — incl.
archive expansion limits (not implemented), multi-process restore lock
(current lock is process-local), verified telephony caller metadata,
real-mic STT calibration, real-model SQ/Gheg quality. Native Windows
execution NOT_RUN. **Not production-ready.**

## 22. Targeted follow-up: N4-R1 + D-VAL-1 + N11 completion (2026-12-26, Arena)

Freeze on the audited candidate `05dbe2c` (native-Windows acceptance by
WorkBuddy: 977 backend / 41 frontend / eight green release-check
suites) was lifted only for this bounded patch. Full mapping, repro
evidence and retest steps: `docs/V22_TARGETED_FOLLOWUP.md`. The
standalone validation bundle (probe converted to tests, scenario IDs
preserved) is `tests/test_v22_standalone_validation.py`; the original
probe script + results + handover are committed under
`docs/evidence/v2/standalone-validation/`.

| Finding | Fix | Regression tests |
|---|---|---|
| N4-R1 MDY dates (`12-25-2026`) leak into phone provenance | `_groups_form_date` DMY-or-MDY calendar-valid masking (provenance only; booking locale untouched) | `TestN4R1MonthFirstDates` (11) + `TestN4R1ConversationProvenance` (2) |
| D-VAL-1 SQ opening-hours questions fall through to the model | `orar\w*` + bounded SQ open/close forms + SQ weekday routing (`fact_answers`) and definite-accusative weekday resolution (`fact_guard`); date-specific abstention/exception path preserved | `TestDVal1AlbanianHoursRouting` (14) |
| N11 manifest §5 stale (old checkout/count/order, no scratch warning) + dead Piper pointer | §5 rewritten; pointer → `DEPLOYMENT.md` §5 | — (docs) |
| Standalone bundle durability | probe → `tests/test_v22_standalone_validation.py` (25 scenario tests, IDs preserved) | bundle itself; original probe rerun 25/25 scripted |

**N2-R1 explicitly deferred** (not fixed/waived): spaced-path +
spaced-argument launcher limitation for broader helper use; helper not
expanded. Native-Windows PASS at `05dbe2c` does not transfer — the new
candidate is NOT_RUN on Windows until WorkBuddy runs it.

**Tested code SHA:** `47ed32a3f0ba1153d3c83b56e7a749c8387147cd`
(release_check `all_ok: true`, runner-executed on verified scratch
paths; evidence `docs/evidence/v2/release_check_47ed32a.json` +
`junit_followup.xml`). The docs/evidence addendum after it is
documentation-only.

**Gates (scratch env):** ruff 0 · mypy 131 · pytest **1029 passed**
(977 baseline + 52 new) · original probe rerun **25/25 scripted** ·
web build → tsc 0 → vitest 41 (10). Native Windows for THIS candidate:
NOT_RUN (previous PASS was at `05dbe2c`).

**Not claimed:** production readiness; real-model/real-speech/human-mic
evidence (NOT_RUN); N5–N10/N12 remain open. Lexical SQ routing is not
Gheg quality evidence.
