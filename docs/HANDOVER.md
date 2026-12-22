# docs/HANDOVER.md — start here (Phase 2 implemented, 2026-12-22)

> **Read order for every coding assistant:** `docs/OWNER_REQUIREMENTS.md` →
> `docs/IMPLEMENTATION_PLAN.md` → **this file** → `docs/VERIFICATION_MATRIX.md`
> → `docs/BLOCKERS.md`. The root `HANDOVER.md` is a historical snapshot from an
> earlier phase — kept for its engineering notes, but its numbers are stale.

## 0. The 60-second version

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

**The single most important fact:** a green suite is *implementation* evidence
only. Nothing here proves a real model answers — that requires
`docs/PHASE_2_LOCAL_VERIFICATION.md` on the owner machine (one runtime is
enough; no paid provider is ever contacted by default). Do not read the suite
as "the phone system works" or as "Phase 2 locally verified".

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
226 passed** (licence · ruff · mypy · tests — incl. the 35-test
`tests/test_phase2_ai_intelligence.py`) · `alembic check` clean ·
vitest **10/10** · `next build` (standalone, new routes `/settings/models` +
`/api/console/test`) · runtime smoke 10/10 · runtime proxy evidence (API
stopped → useful error, not logout) · bash scripts `bash -n` syntax-clean ·
live UI probes: Model Manager/Studio render in EN+DE+SQ, playground without a
model answers `model_not_connected` (never a canned reply), discovery +
inference with the runtime down return honest failures and preserve config.

**NOT RUN in Arena (for the local helper):** real Ollama/llama.cpp pull and
inference (§`PHASE_2_LOCAL_VERIFICATION.md` — the only thing that upgrades
Phase 2 from "implemented" to "locally verified"); image builds,
`docker compose up`, fresh-PostgreSQL migration, container-to-container DNS,
the owner's exact HTTP 500/React #441 page, PowerShell scripts, error-boundary
live render.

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
  creds `operator@nordwind.example` / `Ae-sp8DR8LhoSMh4` (sandbox demo only).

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

**Phase 3 (do not start until Phase-2 real inference passes):** microphone
conversation on one shared Pipecat runtime — mic input, STT, neural voices,
streaming audio, interruption handling. `docs/IMPLEMENTATION_PLAN.md` §Phase 3.

## 6. Local-model milestone on the owner machine (2026-12-22, real inference PASSED)

First *real inference* evidence on the owner machine (Windows 11, 4 threads, 16 GB RAM, no GPU),
CPU-only and zero-cost, through the existing provider abstraction and Phase 2's own endpoints.

- **Runtime:** llama.cpp build `b13584` (CPU-only x64) in
  `C:/Users/panti/.local/llama.cpp/b13584` (`llama-server.exe`, `llama-cli.exe`).
- **Weights on LucidLink:** `C:/Volumes/localai/test/AI-Models/LLM/Qwen3-1.7B-Q4_K_M.gguf`
  (1,282,439,264 B, SHA256 `d2387ca2…d9bc7b5`, Apache-2.0), mmap-loaded straight from the
  mount (no local copy). Manifest: `docs/model-manifests/qwen3-1.7b-q4_k_m.json` (also in
  LucidLink `AI-Models/Model-Manifests/`).
- **Server flags:** `-c 2048 -t 4 -np 1 --reasoning-budget 0 --no-webui
  --chat-template-kwargs '{"enable_thinking":false}'` (thinking must stay off).
- **App wiring:** provider `llama.cpp local` (`provider_type=llamacpp`,
  `base_url=http://127.0.0.1:8080/v1`, `default_model=Qwen3-1.7B-Q4_K_M.gguf`, `is_local=true`,
  priority 100, timeout 120 s); agent `Local Qwen3 – Multilingual` (`llm_model_key=qwen3`,
  de/sq/en).
- **Phase 2 endpoints, live:** `POST /providers/{id}/inference-test` → `ok=true`,
  `detail="genuine inference succeeded"`, `reply_preview="OK"`, `simulated=false`,
  `recorded=true`, 1.5 s; `POST /providers/{id}/test` → `ok=true`, `HTTP 200` (~60 ms).
  Agent console: `simulated=false`, `provider=llamacpp:llama.cpp_local` on every turn.
- **Measured:** cold load 105 s; ~2.4 GB RAM working set; prompt eval ~65 tok/s (cached) /
  ~14 tok/s new; generation 3.6-9.7 tok/s; agent first turn 16-48 s (new session, ~1,800-token
  prompt), follow-ups 4-17 s; C: ~6 GB free; LucidLink cache 1.6 GB.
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
- **Quality limits (1.7B Q4, honest):** real inference works and DE/EN are mostly in-language,
  but answers are inconsistent: one DE turn said "Samstag ist geschlossen" despite the company
  facts, one EN turn replied in German, SQ is Albanian with imperfect wording. Treat 1.7B as a
  baseline; tune instructions in Agent Studio or benchmark a 3-4B quantised model when disk/RAM
  allow.
- **Workspace helpers (outside the repo, in the WorkBuddy workspace):** `start_llm.py`
  (detached llama-server, `--status/--stop`), `run_local.py --no-browser --restart`
  (API :8000 + dashboard :3000), `llm_probe.py`, `test_local_agent.py`.
- **Not done yet:** Docker Compose boot (needs `infra/docker/.env` + `app.env` secrets and
  disk for image builds), restart/LucidLink-reconnect test, STT/TTS neural models.
