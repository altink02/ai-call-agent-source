# VERIFICATION_MATRIX.md — what was actually tested

**Tested commit:** see `git log -1` (Phase 1 push, 2026-12-21).
**Environment:** Arena sandbox — Linux, Python 3.12, Node 22, **no Docker daemon,
no PostgreSQL, no GPU, no PowerShell**. Statuses apply to *that* environment;
owner-machine checks are marked NOT RUN with the exact command to run there.

Status key: **PASS** (executed here, green) · **FAIL** · **NOT RUN** (cannot run
here or pending the owner's machine) · **FIXED** (defect reproduced by test or
code evidence, then the fix verified).

## Phase 1 — repair Docker and establish the real baseline

| # | Check | Status | Evidence / exact command |
|---|---|---|---|
| 1 | Licence gate + ruff + mypy + test suite | **PASS** | `python scripts/dev.py verify` → `VERIFY PASSED: … 193 passed` |
| 2 | Full test suite (simulated lane) | **PASS** | 193 passed / 0 failed (`pytest tests -m "not voice and not sip and not gpu and not load"`) |
| 3 | Frontend typecheck + unit tests | **PASS** | `cd apps/web && npx tsc --noEmit` clean; `npx vitest run` → 10/10 (incl. 5 new `api-url` regressions) |
| 4 | Production web build incl. `.next/standalone` | **PASS** | `npm run build` exit 0; `.next/standalone/server.js` exists (defect #4 fix) |
| 5 | Alembic schema drift | **PASS** | `alembic check` exit 0 |
| 6 | Runtime evaluation smoke | **PASS** | `scripts/runtime_evaluation_smoke.py` → 10/10 |
| 7 | API URL wiring (SSR reaches API in containers) | **FIXED** | defect #1 (grep evidence) + `api-url.test.ts` 5 tests |
| 8 | API stopped ⇒ useful error, no logout loop | **FIXED** | Runtime here: API process stopped → `/` with expired session = **HTTP 200** with API-unreachable panels (was: 307 `/login` + cookie wipe); API up + bad refresh = 307 + cookie clear (correct); `/login` with API down = **200** + honest panel showing `127.0.0.1:8000 … did not respond` |
| 9 | Rejected refresh token still logs out | **PASS** | same runtime probe as #8 (307 `/login?reason=expired`) |
| 10 | API-key scopes enforced | **FIXED** | `tests/security/test_api_key_scopes.py` — failed first (scoped key listed agents) → `Principal.can()` + `_scopes_allow` → 3/3 pass; empty-scope keys keep old behaviour |
| 11 | Invitation auth (existing account) | **PASS** | `test_smoke_e2e.py::test_an_existing_user_can_be_invited_to_a_second_organisation` |
| 12 | Conversation/session ownership | **PASS** | `test_calls_are_not_readable_across_tenants` + tenant filters on `Call` read/list (`calls.py`) |
| 13 | Call reservation concurrency | **PASS (SQLite lane) / NOT RUN (PostgreSQL)** | `test_capacity.py` (2 tests) green here; PG run: `./scripts/docker/start.sh` then the same suite against the compose DB |
| 14 | Webhook destination restrictions (SSRF) | **PASS** | `test_worker.py` allowlist matrix incl. lookalike-subdomain refusal |
| 15 | Recurring-job retry backoff | **PASS** | `test_worker.py` monotonicity + requeue-within-limit |
| 16 | Error boundaries compile & are routed | **PASS (build) / NOT RUN (live render)** | build includes `app/error.tsx`, `app/(app)/error.tsx`, `global-error.tsx`; live forced-failure render: helper confirms by triggering any server error and seeing the localized panel with `digest …` instead of a raw #441 page |
| 17 | Compose: CPU-only `local` profile, localhost binds, shared model volume | **PASS (parse) / NOT RUN (runtime)** | PyYAML asserts: `ollama-cpu` profiles `[local]`, shares `ollama-models`, ports `${BIND_ADDRESS:-127.0.0.1}:…`; runtime: `docker compose --profile local config` + `start.sh` on the owner machine |
| 18 | Start/stop/status/diagnose scripts (bash) | **PASS (syntax) / NOT RUN (execution)** | `bash -n scripts/docker/*.sh` clean; execution needs Docker → owner/helper |
| 19 | Start/stop/status/diagnose scripts (PowerShell) | **NOT RUN** | no PowerShell in Arena; helper runs `scripts\docker\start.ps1` |
| 20 | Secrets absent from diagnostics | **PASS (logic) / NOT RUN (against live containers)** | `diagnose.sh` redaction regexes reviewed + unit-free; helper runs the grep probe in `docs/HANDOVER.md` §3.3c against a live report |
| 21 | Clean source → locked deps + fresh DB migrate | **PASS (deps) / NOT RUN (fresh PostgreSQL)** | `scripts/dev.py setup` reproducible here (193-test suite runs on the migrated DB); fresh-PG: `docker volume create` is *not* used — the helper starts `postgres` profile on an empty named volume and runs `start.sh` (migration step) as documented |
| 22 | Stop/restart preserves a saved test record | **NOT RUN** | needs Docker: HANDOVER §3.3a probe |
| 23 | Login + main routes respond in the compose stack | **NOT RUN** | needs Docker: HANDOVER §3.1–3.2 |
| 24 | Docker memory limits + free disk reported | **NOT RUN (owner values)** | `status.sh`/`diagnose.sh` print `docker info` MemTotal + `df`; Arena's own values: 14 GB free disk, no daemon |

## Earlier rounds (still the baseline for non-Phase-1 work)

| Area | Status | Evidence |
|---|---|---|
| Backend suite at `5cf6197` (round 2) | PASS | verify = 0, 162 tests |
| WhatsApp outbound control plane (round 3) | PASS (fixture) / NOT RUN (live) | `tests/integration/test_wa_outbound.py` 27 tests; live blocked → `docs/BLOCKERS.md` B-02 + `docs/WHATSAPP_OUTBOUND.md` |
| Web build, six-group nav, EN/DE/SQ dicts | PASS | vitest + build + dict parity (1044 keys ×3) |

---

## Phase 2 — real AI intelligence, model management & Agent Studio

**Tested commit:** see `git log -1` (Phase 2 push, 2026-12-22).
**Environment:** same Arena sandbox as Phase 1 — **no Ollama, no llama.cpp,
no model weights, no Docker**. "Real inference" rows are therefore **NOT RUN**
here by definition; everything below distinguishes *implemented + mock-verified*
from *end-to-end verified on a real model*.

| # | Check | Status | Evidence / exact command |
|---|---|---|---|
| 1 | Licence gate + ruff + mypy + test suite | **PASS** | `.venv/bin/python scripts/dev.py verify` → `VERIFY PASSED … 226 passed` |
| 2 | Phase-2 intelligence tests (new) | **PASS** | `pytest tests/test_phase2_ai_intelligence.py` → **35/35**: local-endpoint policy (8 allowed + 5 refused + DNS fail-closed + extra-hosts), prompt composition (13 labelled sections, explicit output language, language-filtered/budgeted examples, safety last, no secrets), discovery via mock transport (ok / unsupported / refused-public-URL), genuine inference test + persistence + failure record, external-AI gate on the inference endpoint (flag off ⇒ zero packets), model id reaches the wire, draft-vs-published config source, no-silent-scripted on the console, examples CRUD + approval→prompt + agent scoping + correction origin, prompt-preview sources, streaming (ordered chunks + final usage), consumer-break teardown, timeout→ProviderError |
| 3 | Full suite regression | **PASS** | 226 passed / 0 failed (all Phase-1 tests still green, incl. voice `/voice/talk`, smoke conversation, external-AI gate, migrations) |
| 4 | Migration ↔ models drift | **PASS** | `alembic check` → "No new upgrade operations detected" (new migration `p2a7e1x9q0z1`: `agent_examples`, `agents.playbook/instructions/agent_rules`, `provider_configs.last_inference*`) |
| 5 | Frontend typecheck + unit tests | **PASS** | `cd apps/web && npx tsc --noEmit` clean (dict parity enforced by `TranslationKey` type across en/de/sq, +130 keys each); `npx vitest run` → 10/10 |
| 6 | Production web build | **PASS** | `npx next build` exit 0; new routes `/settings/models`, `/api/console/test` in the route table; `.next/standalone` intact |
| 7 | bash syntax of scripts | **PASS** | `bash -n scripts/docker/*.sh` |
| 8 | Live UI probes (dev servers, API + Next dev) | **PASS** | `/settings/models`, `/agents`, `/settings`, `/providers`, `/agents/{id}` all HTTP 200 with session cookie; Studio tabs render; **DE** locale shows "Verbindung testen / Modelle entdecken / Modell testen"; **SQ** studio shows "Përmbledhje / Udhëzime / Rregulla / Versionet" |
| 9 | No silent scripted fallback (live) | **PASS** | `POST /api/console/test` (no `allow_simulated`) → `reply:""`, `blocked_reason:"model_not_connected"`, `simulated:false` — the UI shows "Your AI model is not connected." + link to AI Models |
| 10 | Discovery / inference honesty with runtime **down** (live) | **PASS** | discovery → `failed` + "cannot reach …/models (ConnectError)" + `manual_entry_required:true`; inference-test → `ok:false`, `recorded:true`, provider's own error text; health test → `ok:false`. Saved endpoint/model untouched |
| 11 | Local endpoint policy (SSRF class) | **PASS** | unit rows in #2 + create/patch/call-time enforcement in `providers.py`; public URL on a local row → 409 / refused discovery |
| 12 | Paid fallback never engages | **PASS** | `test_external_ai_is_never_called_when_the_flag_is_off` (flag on → create row → flag off → inference endpoint refuses without contacting) + existing `test_external_ai_gate.py` (still green) |
| 13 | Streaming + cancellation + timeout | **PASS (mock transport) / NOT RUN (real runtime)** | rows in #2; real-runtime streaming/Stop against Ollama/llama.cpp → helper: §6 of `docs/PHASE_2_LOCAL_VERIFICATION.md` |
| 14 | Templates trimmed to 5 outbound playbooks | **PASS** | `test_templates_cover_three_languages` asserts exactly `{custom_blank, lead_qualification, technical_support_intake, appointment_booking, post_purchase_followup}` + 3-language greetings; removed templates still resolve for old rows (fallback) |
| 15 | Prompt construction / instruction persistence / language selection | **PASS (mock) / NOT RUN (real model)** | prompt unit rows in #2; persistence via agent PATCH + preview source rows; **varied DE/AL/EN questions against a real model → helper §6, NOT RUN here** |
| 16 | Real inference (Ollama **or** llama.cpp, owner machine) | **NOT RUN** | no runtime/weights in sandbox. Exact steps: `docs/PHASE_2_LOCAL_VERIFICATION.md` §1–§4 (DeepSeek helper flow). On success update this row + close P2-M1 |
| 17 | Docker stack + PostgreSQL + original HTTP 500 / #441 | **NOT RUN** | carried from Phase 1 (P1-D1…D5) — unchanged, never marked passed |
| 18 | Downloads owner-confirmed, no auto-download, no duplicate copies | **PASS (design + code)** | no download endpoint exists in the API; Model Manager prints terminal commands only ("never automatic" copy); model id is owner-entered or discovery-selected — no silent copy paths |

Status key as above. Rows 16–17 are the ones that gate the phrase
**"Phase 2 locally verified"** — until they are PASS, the honest claim is
**"Phase 2 implemented"**.

## Local-model milestone (owner machine, 2026-12-22; real model, CPU-only)

Environment: Windows 11, Python 3.13.14, 4 threads, 16 GB RAM, no dedicated GPU,
Docker engine 29.10.2 reachable, C: ~6 GB free. Supersedes row 16 for the dev-lite path.

| # | Check | Result | Evidence |
|---|---|---|---|
| L1 | llama.cpp b13584 CPU build installed | **PASS** | `llama-server.exe` / `llama-cli.exe` in `C:/Users/panti/.local/llama.cpp/b13584` |
| L2 | Weights on LucidLink, SHA256 verified through the mount | **PASS** | `Qwen3-1.7B-Q4_K_M.gguf` 1,282,439,264 B, sha256 `d2387ca2…d9bc7b5`; manifest `docs/model-manifests/qwen3-1.7b-q4_k_m.json` |
| L3 | Cold load via mmap from LucidLink | **PASS** | 105 s to `/health` ok; `data/llama-server.log` |
| L4 | Thinking mode suppressed | **PASS** | 6 direct probes: no `reasoning_content`, clean DE/SQ/EN |
| L5 | Provider registered + health button | **PASS** | `POST /providers` 201 (`llamacpp`, `is_local=true`, priority 100); `POST /providers/{id}/test` → `ok=true`, `HTTP 200`, ~60-110 ms |
| L6 | Phase 2 genuine inference endpoint | **PASS** | `POST /providers/{id}/inference-test` → `ok=true`, `detail="genuine inference succeeded"`, `reply_preview="OK"`, `simulated=false`, `recorded=true`, 1.5 s |
| L7 | Agent console uses the real model | **PASS** | DE/SQ/EN turns: `simulated=false`, `provider=llamacpp:llama.cpp_local`, `language` echoed correctly |
| L8 | Answer quality / language adherence (1.7B Q4) | **PARTIAL / FAIL on SQ & EN** | 25-turn suite (`multilingual_test.py`): DE normal/unexpected/multi-turn correct; DE perm price wrong (39 vs 89 EUR); DE objection ignored; SQ repetition/echo/garbled; EN answered in German on all 6 EN turns. Root cause: 1.7B capacity under the ~2,000-token production prompt (with 4 tool schemas), not the prompt itself — same prompt without tools answers EN correctly. See HANDOVER §7 |
| L9 | Language switch / multi-turn context | **PARTIAL** | DE multi-turn remembers name + hours (3/3); SQ multi-turn echoes questions (0/2 context turns); EN multi-turn keeps name but answers in German |
| L10 | RAM + disk after run | **PASS (measured)** | llama-server.exe 736 MB idle / 1.6-2.3 GB during inference; API 51-162 MB; dashboard 55-99 MB; C: 8.0 GB free; LucidLink cache store 1.8 GB (no size limit set) |
| L11 | `scripts/stack.py status` / `diagnostics` | **PASS** | api/dashboard/llama.cpp PASS; Docker 29.10.2 detected; secrets only set/unset |
| L12 | Existing SQLite dev DB upgrades to Phase 2 schema | **FIXED** | reconciler quoted `'{}'`; API starts on existing `data/dev.db`; `tests/unit/test_sqlite_reconcile.py` 3 tests |
| L13 | Compose `app + local` boot | **NOT RUN** | no `infra/docker/.env` / `app.env` secrets; image builds need disk beyond the reserve |
| L14 | Restart / LucidLink reconnect | **NOT RUN** | planned |
| L15 | Neural STT/TTS | **PASS (as providers, TTS preview end-to-end) / NOT wired to live calls** | faster-whisper 1.2.1 `base` (int8 CPU, LucidLink flat dir) provider `20b5aaad…` test ok ("…/base loaded"); piper-tts 1.9.2 in isolated venv `C:/Users/panti/.local/piper/venv`, provider `78413556…` test ok, voice preview via API → 178,688 B PCM, 2.17 s, `simulated=false`. `pipecat-ai` not installed; no live audio pipeline. Licence gate PASS after moving piper-tts out of the app `.venv` |
| L16 | Backend verify + tsc + vitest + next build after rebase onto Phase 2 | **PASS** | `scripts/dev.py verify` green; `tsc --noEmit` clean; vitest 10/10; build ok |
| L17 | Every-provider-failed error path (context overflow) | **FIXED** | `ProviderRouter.execute` used `AttemptLog.__dict__` on a slotted dataclass → HTTP 500 non-JSON; now `asdict`. `tests/unit/test_router_attempts.py`; 3-turn session runs clean with `-c 4096` |
| L18 | Changing system instructions changes real model behaviour | **PASS** | PATCH `system_prompt` with marker → reply starts with marker; restore → marker gone (`instruction_change_results.json`) |
| L19 | App reaches the real model server (not direct-only) | **PASS** | `inference-test` `simulated=false`, `recorded=true`, 1.5 s; console turns `provider=llamacpp:llama.cpp_local`, `simulated=false` on all 25 suite turns |
| L20 | Dashboard pages after Phase 2 rebase | **PASS** | headless Chrome check: all pages incl. `/providers`, `/tools`, `/system`, `/settings`, `/agents/new`, `/calls` — 0 console errors, 0 failed requests; HTTP 500 / React #441 not reproduced |
| L21 | Dependencies in the real environment | **PASS with gap** | `aiortc 1.18.0`, fastapi, uvicorn, httpx, pydantic, sqlalchemy, alembic, av, faster-whisper, ctranslate2, onnxruntime, numpy, soundfile, piper-tts present in `.venv`; **`pipecat-ai` / torch / livekit-api NOT installed** (voice worker not used) |
| L22 | Speech manifests on LucidLink | **PASS** | `AI-Models/Model-Manifests/{qwen3-1.7b-q4_k_m,faster-whisper-base-int8,piper-de_DE-thorsten-medium}.json`; SHA256 of all weight files recorded |

---

## Phase 3 — real-time voice (2026-12-22, owner machine dev-lite path)

Environment: Windows 11, Intel i3-9100 4 threads, 15.7 GB RAM, no GPU, C: 10.3 GiB free.
"Genuine-model" tests use Piper-synthesised PCM streamed over the authenticated WebSocket
into the real faster-whisper / llama.cpp Qwen3-1.7B / Piper providers. Real microphone:
NOT RUN. Details: `docs/PHASE_3_LOCAL_VERIFICATION.md`.

| # | Check | Result | Evidence |
|---|---|---|---|
| V1 | Voice WebSocket authenticated by single-use ticket; invalid/reused ticket rejected | **PASS** | `tests/voice/test_voice_api.py`; ticket endpoint returns `ws_path`; TTL 60 s, max 200 |
| V2 | Session ownership / tenant isolation of transcript endpoint | **PASS** | other-tenant transcript → 404 (`test_voice_api.py`) |
| V3 | Mocked-transport pipeline: streaming turn, sentence chunking, audio events, metrics | **PASS** | `tests/voice/test_pipeline.py` |
| V4 | Barge-in (server VAD during busy state) stops audio, cancels turn, no stale chunks, next utterance processed | **PASS (genuine models)** | `voice_ws_de_interrupt.json`: `audio_stop` reason `barge_in` 0.54 s after interrupt start, 0 stale chunks, next turn answered |
| V5 | Owner "Stop assistant speech" (`stop_playback`) and client `barge_in` control | **PASS (mocked)** | `tests/voice/test_pipeline.py` |
| V6 | Simulated/stand-in LLM is never spoken; `model_not_connected` → actionable error | **PASS (mocked)** | `tests/voice/test_pipeline.py`; `streaming_allowed` gate |
| V7 | STT/TTS failure produces an actionable `error` event and returns to listening | **PASS (mocked) + real TTS failure observed** | `test_pipeline.py`; Piper failure surfaced as `error {stage:"tts"}` after fix |
| V8 | Ticket/session cleanup; in-memory recorder stores no audio (`recording=false`) | **PASS** | `GET /voice/sessions/{id}/transcript` → `recording: false`, `audio_stored: false` |
| V9 | Genuine German 3-turn conversation over WS (STT → LLM → TTS) | **PASS (synthetic mic)** | `voice_ws_de_3turns.json`: 3 turns, audio 366/284/262 KB, `simulated=false` |
| V10 | Latency measured (median / worst) | **PASS (measured, poor)** | STT 1.16 s / 2.67 s; speech-end → first audio 22.76 s / 23.97 s; TTFT 13.3 s / 15.2 s |
| V11 | Language routing EN and SQ sessions | **PARTIAL** | `voice_ws_en.json`, `voice_ws_sq.json`: English/Albanian greetings + replies, `voice_id` falls back to German voice; STT input synthetic German-voice audio → degraded transcripts; no EN/SQ voice installed |
| V12 | Readiness endpoint (8 items, voices, verified flag) | **PASS** | all ready after session, `verified: true`; `voices` lists only `de_DE-thorsten-medium` |
| V13 | Voice Playground UI in Agent Studio | **BUILT / NOT HUMAN-TESTED** | `tsc --noEmit` clean, `next build` ok, `/api/voice/ticket` + `/api/voice/readiness` routes present; browser interaction NOT RUN |
| V14 | Real browser microphone (permission, device, meter, playback, local barge-in, echo cancellation) | **NOT RUN** | owner procedure `PHASE_3_LOCAL_VERIFICATION.md` §5 |
| V15 | Prompt/tool experiment A–D (same 1.7B model, 13 cases) | **DONE** | `prompt_experiments_results.json`: A 5/13, B 3/13, C 5/13, D 5/13; median latency 5.0/5.4/7.0/7.2 s; prompt tokens 313/1449/1621/1886 |
| V16 | Multilingual acceptance DE / SQ / KS-Gheg / EN (30 turns) | **23/30** | `multilingual_acceptance_results.json`: DE 9/12, SQ 4/6, KS 1/2, EN 9/10; no tool calls; no invented confirmations |
| V17 | Greeting language + active-language prompt rules fixes | **PASS** | `tests/unit/test_prompt_language.py` (6 tests); EN/SQ sessions now greet and reply in their language |
| V18 | Qwen3-4B-Q4_K_M fit assessment | **NOT DOWNLOADED (does not fit)** | 2.33 GiB, sha256 7485fe6f…; C: 10.3 GiB free, cache limit 3 GiB, ~1 GB RAM free |
| V19 | LucidLink cache limited to 3 GiB via CLI | **PASS** | `lucid config --set --local --DataCache.Size 3GiB`; `lucid cache --info`: limit 3 GiB, current 2.34 GiB, upload 0 B |
| V20 | Storage monitor utility (read-only, thresholds) | **PASS** | `scripts/storage_monitor.py`; `tests/unit/test_storage_monitor.py` |
| V21 | `-NoOllama` startup switch | **FIXED** | `scripts/docker/start.ps1` drops `local` profile with `-NoOllama` |
| V22 | Exposed local admin password rotated; no secrets in repo | **PASS** | change-password 204; old password login 401; new login 200; `git grep` for secrets clean; helper scripts read `data/.admin_pass` |
| V23 | Full backend verify after Phase 3 | **PASS** | licence gate PASS, ruff PASS, mypy PASS, pytest 285 passed / 1 skipped |
| V24 | Dashboard typecheck + production build | **PASS** | `npx tsc --noEmit` clean; `next build` ok (20 routes incl. voice API routes) |
## Phase 3 — conversation intelligence, voice pipeline & Voice Studio (2026-12-22)

| # | Check | Status | Evidence / exact command |
|---|---|---|---|
| P3-1 | Full gates after merge of WorkBuddy + Phase 3 | **PASS** | `scripts/dev.py verify` → licence + ruff + mypy + **310 tests** green |
| P3-2 | Tool relevance selection (top-k schemas per request) | **PASS** | `tests/test_conversation_intelligence.py::TestToolSelection` (5 tests: ≤k sent, relevant first, deterministic, within-budget full set) |
| P3-3 | Context budgeting never trims the system prompt | **PASS** | `TestContextBudgeting` (4 tests: oldest-first trim, system intact over budget, no-budget passthrough, developer policy survives) |
| P3-4 | Compact prompt keeps every mandatory rule | **PASS** | `TestCompactPrompt` (5 tests incl. safety/language/facts present in both modes; loop+unknown rules in both style variants; example cap 3 vs 6) |
| P3-5 | Prompt diagnostics (advanced section only) | **PASS** | `TestPromptDiagnostics` (2 tests) + live probe: `prompt-preview` → `diagnostics{mode: compact, estimated_prompt_tokens: 1041, tool_count: 4, tool_schema_tokens: 286, tool_top_k: 2}` |
| P3-6 | Real knowledge retrieval wired (no fake retrieval) | **PASS** | `TestDbRetriever` (2 tests, `knowledge.search` mapped to `RetrievalHit`; empty-KB → `[]`) |
| P3-7 | Barge-in keeps streamed partial, never fabricates | **PASS** | `TestInterruption` (3 tests: partial kept + `interrupted=True`, normal turn unaffected, flag resets) |
| P3-8 | Console/voice config carries Phase-3 defaults | **PASS** | `TestConsoleWiring` (2 tests) + `TestMessageResponse.interrupted` field |
| P3-9 | Sentence chunking (incremental TTS input) | **PASS** | `TestSentenceChunker` (5 tests: boundaries, flush, hard-split, no loss, quoted ending) |
| P3-10 | VoiceSession full turn over real built-in providers | **PASS** | `TestVoiceSession::test_full_turn…` — states walk thinking→speaking→listening; user+assistant transcripts; `text_delta`; `audio`; metrics with `stt/ttft/ttfb/turn` all measured; simulated flags true |
| P3-11 | Empty transcript never fabricates a reply | **PASS** | `test_empty_transcript_never_fabricates_a_reply` |
| P3-12 | Interrupt before generation skips the LLM | **PASS** | deterministic slow-STT test → `turn_end.interrupted=true`, no assistant transcript |
| P3-13 | Barge-in threshold + one-conversation-per-tenant | **PASS** | `test_barge_in…` (≥192 ms speech) ; `try_register` → `session_busy` |
| P3-14 | Session cleanup + archive keeps transcript, never audio | **PASS** | `test_close_emits_disconnected`, `test_session_archive_contains_transcript_not_audio` |
| P3-15 | WebSocket end-to-end (start → mic bytes → turn_end → stop) | **PASS** | `TestVoiceWebSocket::test_full_live_conversation_over_websocket` (real WS frames through `TestClient`, metrics validated) + named-error tests for bad-start/no-agent |
| P3-16 | REST honesty: capabilities / STT test / sessions | **PASS** | `TestVoiceRest` (4 tests) + live probes: capabilities reports `stt/tts unavailable` in sandbox; stand-in opt-in returns `simulated: true` |
| P3-17 | Ticket auth (no account credential in URLs) | **PASS** | live `POST /voice/stream-ticket` → `{ticket, expires_in: 60, ws_path}`; the 60 s single-use ticket travels once as `?ticket=` on the WebSocket upgrade; the long-lived JWT stays in the httpOnly cookie and is never placed in a URL |
| P3-18 | Frontend: typecheck, unit tests, production build | **PASS** | `tsc --noEmit` clean; `vitest` 10/10; `next build` exit 0 (Voice tab + diagnostics compile) |
| P3-19 | Voice Studio UI honesty (8 states, no fake readiness) | **IMPLEMENTED / UI smoke only here** | component renders behind auth; states come from server events (enforced by P3-10/15); full click-through needs the owner browser — steps in `PHASE_3_LOCAL_VERIFICATION.md` §15 |
| P3-20 | §15 secret scan + demo credential removal | **PASS** | `git diff` scanned (no secrets); `HANDOVER.md` demo password line removed and replaced with a non-reproducing note |
| P3-21 | DE/AL/EN end-to-end with real speech (§10) | **NOT RUN** | needs owner mic + models — exact steps `PHASE_3_LOCAL_VERIFICATION.md` §15 |
| P3-22 | Real STT/TTS latency & RAM on owner CPU (§11) | **NOT RUN** | metrics plumbing verified here; numbers must come from the owner run |
| P3-23 | Docker acceptance (stack.py compose path) | **NOT RUN** | no Docker daemon in sandbox (inherits L13/L14) |
| P3-24 | Quality retest of Phase-2 failures L8/L9 | **NOT RUN (open)** | mitigations implemented (P3-2..5); acceptance needs owner re-run of the 25-turn suite |

### Phase 3.1 (Arena, 2026-12-22)

| ID | Requirement | Status | Evidence |
| --- | --- | --- | --- |
| P31-1 | Shared voice/text knowledge retrieval | **IMPLEMENTED / VERIFIED** | `116bc17`; `tests/test_phase31_voice_retrieval.py` (13) |
| P31-2 | Voice × language × locale validation, no silent fallback | **IMPLEMENTED / VERIFIED** | `116bc17`; readiness + ticket-path validation tests |
| P31-3 | Latency stage instrumentation + session warm-up | **IMPLEMENTED / VERIFIED** | `e568d75` + follow-up; `tests/test_phase31_latency_metrics.py` (5) |
| P31-4 | Stable system prompt (llama.cpp prefix cache) + no cross-request knowledge cache | **IMPLEMENTED / VERIFIED** | prefix/isolation test in `test_phase31_latency_metrics.py` |
| P31-5 | Tool relevance threshold + always-on compliance tools | **IMPLEMENTED / VERIFIED** | `e568d75` tool tests (DE/EN cues) |
| P31-6 | Business facts editor + authoritative prompt section (verbatim, no invention, callback) | **IMPLEMENTED / VERIFIED** | `c500e98`; `tests/test_phase31_grounding.py` (10) incl. no-salon-hardcode scan |
| P31-7 | Natural-conversation rules in both prompt styles | **IMPLEMENTED / VERIFIED** | `test_natural_conversation_rules_in_both_styles` |
| P31-8 | Voice Library honesty (real metadata only, no fake controls) | **IMPLEMENTED / VERIFIED** | readiness sidecar metadata + studio select; `tsc` 0 |
| P31-9 | Browser AudioWorklet evaluation | **DOCUMENTED, NO CODE CHANGE** | `PHASE_3_1_ACCEPTANCE.md` §7 — measured-working ScriptProcessor retained per brief |
| P31-10 | 4-language realistic benchmark (35 items, critical-fact rules) | **CREATED / RUN PENDING** | `docs/PHASE_3_1_BENCHMARK.md`; BLOCKERS P3.1-Q1 |
| P31-11 | TTFA 3–5 s median / p95 < 8 s / stop ≤ 500 ms | **NOT CLAIMED — PENDING** | BLOCKERS P3.1-L1 (metrics shipped, owner run required) |
| P31-12 | Quality ≥90 % genuine multilingual, 0 critical-fact failures | **NOT CLAIMED — PENDING** | BLOCKERS P3.1-Q1 |
| P31-13 | Preserve test baseline + full local gates | **PASS 2026-12-22** | `scripts/dev.py verify` → 341 tests; `tsc` 0; `next build` 0; `alembic check` clean |

---

## Phase 3.1 — local round (2026-12-22, owner machine, revision c500e98 + KV-cache repair)

Environment: Windows 11, i3-9100 4 threads, 15.7 GB RAM, no GPU, native dev-lite.
Full evidence and numbers: `docs/PHASE_3_1_LOCAL_REPORT.md`, `docs/evidence/phase3_1/`.

| # | Check | Result | Evidence |
|---|---|---|---|
| P31-1 | Merged revision integrated and running | **PASS** | fast-forward to `15161e3` (includes 3.1a–d); `GET /api/v1/system/version` → `build_revision=15161e3…`; web rebuilt (`tsc` clean, `next build` ok); 87 targeted tests pass |
| P31-2 | Approved storage cleanup | **PASS** | dev caches/temp 0.25 GB; old workspace dependency folders 2.97 GB; Docker build cache 1.57 GB + 5 old stopped containers (~1.97 GB); Supabase stack, volumes and sources preserved |
| P31-3 | Disk after cleanup | **PARTIAL** | 9.9 GiB free: ~3.2 GB host data removed but Windows auto-expanded `pagefile.sys` to 13.83 GB during the RAM-pressure test (not reduced) |
| P31-4 | RAM measured with full stack | **PASS (measured, tight)** | idle 1.05 GiB free / commit 24.97 of 26.71 GiB; voice turn min 0.59 GiB free; llama 1,970 MB, API 489 MB, Chrome 3,502 MB, WSL 843 MB |
| P31-5 | Four Piper voices installed (de female, en male, en female, sq) | **PASS** | CC0/public-domain weights, SHA-256 in `docs/model-manifests/`, registered in app; preview synthesis 2.2–2.8 s each, `simulated=false`; LucidLink cache 2.73 / 3 GiB |
| P31-6 | Browser end-to-end (headless Chrome, WAV fake mic) DE greeting / 4 turns / interruption | **PASS (automated, not human)** | `voice_ui_u1/multi4/interrupt.json`: transcripts, audio frames 45/140/54, AudioContext running, zero console/HTTP errors; barge-in `audio_stop:barge_in` |
| P31-7 | Browser end-to-end EN and SQ with matching voices | **PASS / PARTIAL** | EN: correct English answer "The perm costs 89 EUR."; SQ: Albanian reply but whisper-base transcript degraded and test WAV looped before audio |
| P31-8 | Real human microphone acceptance (DE/EN/SQ) | **NOT RUN** | owner procedure in `PHASE_3_1_LOCAL_REPORT.md` §5 |
| P31-9 | Prompt KV-cache stability repair | **PASS** | `self._call_time` fixed per session; llama prompt eval turns 2/3 dropped 742/802 → 73/64 tokens; TTFT 11.1/11.6 s → 1.8/1.1 s; `TestPromptStabilityAcrossTurns` |
| P31-10 | Acceptance suite before/after | **21/30 → 21/30 (DE 8→10/12)** | a0029bc: DE 8, SQ 4, KS 0, EN 9; c500e98 + structured facts: DE 10, SQ 2, KS 0, EN 9; price errors fixed by fact grounding |
| P31-11 | Qwen3-4B-Q4_K_M fit | **DEFERRED** | 2.33 GiB, sha256 7485fe6f…, Apache-2.0; disk 9.9 GiB and ~1 GiB free RAM → not downloaded |
| P31-12 | Backend verify after repair | **PASS** | licence gate, ruff, mypy, pytest all green (see commit) |

---

## Phase 3.1 final local acceptance (2026-12-22 evening, revision a38b75a)

Environment: Windows 11, i3-9100 4 threads, 15.66 GB RAM, no GPU, native dev-lite.
Full report: `docs/PHASE_3_1_FINAL_LOCAL_ACCEPTANCE.md`; evidence: `docs/evidence/phase3_1_final/`.

| # | Check | Result | Evidence |
|---|---|---|---|
| F-1 | Local Voice Test Mode tool | **PASS** | `scripts/local_voice_mode.py` (status/prepare/warm/restore-supabase) + 3 unit tests; status report verified live |
| F-2 | Approved cleanup + RAM actions | **PASS** | installer 490 MB removed; 11 Supabase containers stopped (volumes preserved); Discord + Edge closed; RAM free 1.06 → 2.00–2.24 GiB |
| F-3 | Disk target 15 GiB | **NOT MET** | 9.6–10.2 GiB free: pagefile grew to 13.9 GB (not reduced); Docker vhdx 18.17 GiB cannot be compacted (wsl blocked, not admin); Chrome cache not approved |
| F-4 | Qwen3-4B evaluation | **DEFERRED** | 2.33 GiB / Apache-2.0; disk 9.6 GiB (<15) and RAM 2.0 GiB (<4) — blockers documented |
| F-5 | 35-item benchmark (Qwen3-1.7B, text) | **14/33 (42 %)** | `benchmark_phase31_17b.json`: DE 4/10, EN 7/10, SQ 2/10, KS 1/5; 8 critical factual failures; 2 interruption items (EN9/SQ9) not run separately |
| F-6 | Voice benchmark subset (5 items × DE/EN/SQ) | **5/15** | `voice_benchmark_subset.json`: DE 3/5, EN 2/5, SQ 0/5 |
| F-7 | Voice latency after RAM optimisation | **PARTIAL** | DE 3-turn warm first-audio 9.5–9.7 s (cold 15.9 s); 15-turn median 12.99 s, p95 19.54 s — targets (3–5 s / <8 s) missed; stage breakdown recorded |
| F-8 | Interruption | **PASS** | `interrupt_metrics.audio_stop_ms=5.3`, 0 stale chunks, next utterance answered; client-observed 0.64 s |
| F-9 | Persistent Piper feasibility (investigation for Arena) | **DONE** | 3 separate calls 6.09 s vs one long-lived process 2.18 s total; `-d` per-line WAVs: 0.36 s/phrase after warm-up |
| F-10 | All 5 voices verified through app | **PASS** | preview PCM 79,872–120,320 B, 1.69–2.46 s, `simulated=false`; preview page `voice_samples/index.html` |
| F-11 | Real human microphone acceptance (owner) | **PASS (owner-reported)** | owner "Tested — worked" for 9 checks; API log: 11 recognized real-mic utterances + restart session, no errors, readiness verified |
| F-12 | Backend verify | **PASS** | licence gate, ruff, mypy, pytest all green (see commit) |
| P3.1-L1 | latency and interruption | **PARTIAL** | interruption PASS; latency targets FAIL |
| P3.1-Q1 | multilingual intelligence | **FAIL** | 42 % on 35-item benchmark, 8 critical factual failures; 4B deferred |
| P3.1-V1 | voice quality and listening acceptance | **PASS (with limits)** | owner live mic test PASS; Gheg voice nonexistent; EN/SQ subjective quality not rated |

---

## Phase 3.1 — correctness round (2026-12-22, Arena branch `arena/f5ba8a97-ai-call-agent-source`)

Full narrative: `docs/PHASE_3_1_CORRECTNESS.md`. Deterministic application tests only —
no model-quality, microphone or latency claims.

| # | Check | Result | Evidence |
|---|---|---|---|
| P31C-1 | Ticket tool persists a real row; spoken reference == stored reference | **IMPLEMENTED / VERIFIED** | `test_ticket_creation_creates_real_row_with_matching_reference` |
| P31C-2 | Callback queued in the operational list with pending wording (no call placed / no time promised, de+en) | **IMPLEMENTED / VERIFIED** | `test_callback_request_creates_pending_row_with_matching_reference`, `test_callback_in_english_uses_english_pending_wording` |
| P31C-3 | Missing service / failed write cannot generate a success confirmation | **IMPLEMENTED / VERIFIED** | `test_missing_service_is_failure_not_simulated_success`, `test_failed_write_cannot_generate_success_confirmation` |
| P31C-4 | Retry/reconnect creates no duplicate rows | **IMPLEMENTED / VERIFIED** | deterministic reference + unique `(tenant, reference)` index `p31a0bfref01`; `test_retry_same_action_does_not_duplicate` |
| P31C-5 | Another action/record cannot authorize a claim; reference mismatch blocks | **IMPLEMENTED / VERIFIED** | `test_other_action_cannot_authorize_claim`, `test_reference_mismatch_blocks_even_with_same_action` |
| P31C-6 | Service A price never quotable for Service B; currency + "from" qualifiers correct | **IMPLEMENTED / VERIFIED** | `test_service_a_price_cannot_validate_service_b`, `test_wrong_currency_is_replaced_with_canonical`, `test_from_qualifier_is_preserved_and_enforced` |
| P31C-7 | Unknown dates never claimed open/closed | **IMPLEMENTED / VERIFIED** | `test_unknown_date_is_neither_open_nor_closed`, `test_known_exception_date_is_enforced` |
| P31C-8 | Blocked critical claims never enter the TTS queue (single approved output path) | **IMPLEMENTED / VERIFIED** | `test_on_delta_only_receives_approved_text`, `test_action_claim_without_tool_is_not_spoken` |
| P31C-9 | Language switch refuses honestly, no partial switch | **IMPLEMENTED / VERIFIED** | `test_set_call_language_refuses_without_partial_switch`; pipeline `or "de"` removed |
| P31C-10 | Voice rules: exact locale preferred, missing metadata unverified, cross-language refused | **IMPLEMENTED / VERIFIED** | `TestVoiceLocaleRules` (4 tests); readiness `language_verified` + `voice_language_metadata` item |
| P31C-11 | Records visible to the owner after restart (fresh session list endpoints) | **IMPLEMENTED / VERIFIED** | `test_records_survive_restart_and_are_listed_for_the_owner` |
| P31C-12 | Negative cases + paraphrases in German/English/Albanian | **IMPLEMENTED / VERIFIED** | parametrized claim tests (blocked without evidence, pass with matching evidence, negation) |
| P31C-13 | Blocked-claim logs redacted + bounded | **IMPLEMENTED / VERIFIED** | `test_event_payloads_are_redacted`; `MAX_EVENTS` cap |
| P31C-14 | Timezone-aware holiday/hours decisions from configured services tz | **IMPLEMENTED / VERIFIED** | `test_holiday_tool_uses_configured_timezone`, `test_checking_hours_uses_services_timezone_not_hardcoded_city` |
| P31C-15 | Prompt renders qualifier + unit | **IMPLEMENTED / VERIFIED** | `test_prompt_renders_qualifier_and_unit` + grounding suite |
| P31C-16 | Audit timeline points at the stored record (post-persistence) | **IMPLEMENTED / VERIFIED** | `test_audit_event_points_at_stored_reference` (real `Call` row, FK enforced) |
| P31C-17 | Migration matches models; `alembic check` clean | **PASS** | `p31a0bfref01` head; `test_migration_matches_the_models` green; SQLite-safe unique **index** |
| P31C-18 | Full regression baseline preserved | **PASS 2026-12-22** | **384 passed** (was 341); ruff clean; mypy 95 files; tsc 0; `next build` ok; vitest 10/10 |
| P31C-19 | Persistent-Piper feasibility (startup overhead, boundaries, cancel, sample rate) | **PROBE ONLY — RUN PENDING** | `scripts/piper_persist_probe.py` opt-in, no downloads, **no gain claimed**; owner machine |
| P31C-20 | Deterministic tests ≠ multilingual/mic/latency proof | **ACKNOWLEDGED** | P3.1-L1/Q1/V1 remain open (BLOCKERS) |

---

## Phase 3.1 correctness round 2 — end-to-end connections (2026-12-22 evening, base e9fcec4 + patch)

Deterministic tests (scripted model) unless marked genuine. Full detail: `docs/PHASE_3_1_CORRECTNESS.md` §Round 2.

| # | Check | Result | Evidence |
|---|---|---|---|
| C2-1 | Server-owned ticket confirmation workflow (request → localized question → explicit yes → one saved ticket → matching reference → owner-visible) | **PASS** | `tests/test_phase31_end_to_end.py::TestTicketConfirmationWorkflow` (8 tests); no row before approval; rejection/changed-args/repeated/old-yes/unbound-tool/authorization covered |
| C2-2 | Valid ticket & callback spoken strings survive the output guard (de/en/sq; streaming chunk sizes; tool-only fallback) | **PASS** | `TestConfirmationsSurviveGuard` (11 tests): reference + stored status preserved, no neutral replacement, no invented callback time, raw UUID blocked |
| C2-3 | Negative confirmations never succeed (failed write, wrong action, unrelated record, wrong reference) | **PASS** | `TestConfirmationsSurviveGuard::test_negative_cases_never_confirm` + `TestCompleteDemonstration::test_C_failed_write_never_confirms` |
| C2-4 | Existing SQLite DB upgrade (column + indexes, rows/config preserved, repeated startup safe, conflict reporting without deletion) | **PASS** | `TestSqliteUpgrade` (2 tests); disposable copy of owner dev.db: column + `ix_callbacks_reference` + `uq_callbacks_tenant_reference` created, data identical, idempotent; real dev.db upgraded at startup (backup taken) |
| C2-5 | Concurrent duplicate requests with separate sessions | **PASS** | `TestConcurrentDuplicateRequests` (2 tests): one row, same reference, one duplicate flag, sessions usable, different requests not merged |
| C2-6 | Complete demonstration A–D (ticket, callback, failure, engine restart) | **PASS (deterministic)** | `TestCompleteDemonstration` (4 tests) |
| C2-7 | Genuine Qwen3-1.7B ticket flow through the real app | **PASS with limitation** | explicit prompt → model called tool → confirmation question → „Ja.“ → `T-5604882827` saved, spoken and stored match; indirect prompt did NOT select the tool (model limitation) |
| C2-8 | Genuine Qwen3-1.7B callback flow | **PARTIAL** | tool called, row `R-C61428B650` pending stored; model wording poor (raw UUID/odd sentence) — raw-UUID guard added; wording remains P3.1-Q1 limitation |
| C2-9 | Gates | **PASS** | ruff clean, mypy clean, pytest **413 passed / 1 skipped** |
| C2-10 | Human microphone / latency / benchmarks / web build | **NOT RUN (not in scope this round)** | unchanged from Phase 3.1 final acceptance |
| P31C-21 | Real conversation obtains approval, saves ONE ticket, speaks the stored reference (acceptance criterion) | **IMPLEMENTED / VERIFIED** | `test_request_asks_confirmation_then_approval_saves_one_ticket` (question → approval → count==1 → spoken+stored reference match → owner-visible) + round-2 `test_request_asks_confirmation_and_approval_saves_exactly_one_ticket` |
| P31C-22 | Approval bound to session/action/customer/args; rejection cancels; changed args invalidate; old yes never reused; model flag not trusted | **IMPLEMENTED / VERIFIED** | `test_rejection_cancels_without_row`, `test_changed_arguments_replace_pending_before_approval`, `test_repeated_approval_does_not_duplicate`, `test_unrelated_answer_invalidates_pending`, `test_model_reproposal_without_approval_never_executes`, `test_model_generated_confirmation_flag_is_not_trusted` |
| P31C-23 | Confirmation verdicts de/en/sq; rejection wins; `Ja, aber…`/`Nej.`/questions are NOT approvals | **IMPLEMENTED / VERIFIED** | `test_confirmation_verdict_recognizes_approvals_and_rejections` (over round-2 `_approval_decision`, incl. `Ja, bitte!`) + round-2 localized-question tests |
| P31C-24 | Valid confirmations survive streaming + tool-only fallback, de/en/sq; no invented time/appointment | **IMPLEMENTED / VERIFIED** | `TestConfirmationStringsSurviveGuard` (4 params) + `test_failed_write_never_confirms_through_stream` |
| P31C-25 | Conversation-level callback: validated number → ONE pending record → honest pending announcement with reference | **IMPLEMENTED / VERIFIED** | `test_callback_conversation_saves_pending_callback_once` + round-2 demonstration B (stored status spoken, no invented acceptance) |
| P31C-26 | Failed write / unavailable service → no false confirmation (uncertain ≠ confirmed failure) | **IMPLEMENTED / VERIFIED** | `test_conflict_does_not_report_confirmed_failure`, `test_failed_write_never_confirms_through_stream`, round-2 demonstration C |
| P31C-27 | Duplicate requests on separate sessions → exactly one row, loser rereads, session reusable, other requests not merged, tenant preserved | **IMPLEMENTED / VERIFIED** | `TestDuplicateRequestRecovery` (`test_conflict_rolls_back_rereads_and_session_stays_usable`, `test_conflict_does_not_report_confirmed_failure`, `test_simultaneous_retries_converge_on_one_row`, `test_different_requests_are_not_merged`) + round-2 `TestConcurrentDuplicateRequests` (real parallel sessions) |
| P31C-28 | Existing DB upgrade: column + unique indexes via supported path, data/business facts preserved, legacy NULL refs kept, re-run idempotent, workflow after upgrade, owner alembic_version untouched | **IMPLEMENTED / VERIFIED** | `tests/integration/test_phase31_existing_db.py` — alembic path + SQLite startup path (7 tests) + round-2 `TestSqliteUpgrade` (2) |
| P31C-29 | Pre-existing duplicate references reported without deleting rows | **IMPLEMENTED / VERIFIED** | `test_duplicate_references_reported_without_deleting_rows` (ERROR log + both rows intact) |
| P31C-30 | Records survive a real application restart | **IMPLEMENTED / VERIFIED** | `test_written_records_visible_after_full_engine_restart` (engine disposed + reopened) |
| P31C-31 | Full regression after integrated completion round | **PASS 2026-12-23** | **450 passed** (round-1 baseline 387 + round-2 27 + connection/DB suites 36, −overlap); ruff clean; mypy 97 files; `alembic check` no drift; web untouched (round-1 web gates stand) |
| P31C-32 | Combined delivery `94eaad0` descends from tested `0af4c14`; combined revision locally verified (targeted suites, real 1.7B A–D, restart) | **PASS 2026-12-23** | `94eaad0` ancestor check true; local repairs `a636a62` (test isolation) + `e43a1df` (callback paraphrase guard); requested 4 files **105 passed**; full suite **450 passed, 1 skipped**; real ticket `T-577469C9B5` / callback `R-55569EF916` persisted across restart |
| P31C-33 | Owner SQLite DB protected (WAL-safe backup) and schema/indexes verified without Alembic | **PASS 2026-12-23** | `sqlite3.Connection.backup` → `<workspace>/data/backups/dev.db.pre-combined-20261222-234227.bak` (integrity ok); `callbacks.reference`, `ix_callbacks_reference`, `uq_callbacks_tenant_reference` present; upgrade/conflict tests disposable only |
| P31C-34 | Short owner-assisted voice confirmation of saved reference | **NOT RUN** | Owner did not participate; no microphone/latency claim added; P3.1-L1/Q1/V1 unchanged |
