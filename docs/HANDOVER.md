# docs/HANDOVER.md — start here (Phase 1, 2026-12-21)

> **Read order for every coding assistant:** `docs/OWNER_REQUIREMENTS.md` →
> `docs/IMPLEMENTATION_PLAN.md` → **this file** → `docs/VERIFICATION_MATRIX.md`
> → `docs/BLOCKERS.md`. The root `HANDOVER.md` is a historical snapshot from an
> earlier phase — kept for its engineering notes, but its numbers are stale.

## 0. The 60-second version

**What this is:** a self-hosted, local-first AI call agent (FastAPI + Next.js)
that must run on the owner's Docker machine: **16 GB RAM, no GPU, one
conversation at a time, no required paid AI**. German / Albanian / US English.

**Phase 1 (repair Docker + real baseline) is complete.** Five defects were
established against current source and fixed; Docker itself is **NOT RUN in
Arena's environment** (no Docker daemon here) — the owner's local helper runs
the exact commands below and reports back through these files.

**The single most important fact:** nothing in Phase 1 makes a *call* or a
*model* work. Phases 2–5 are pending. Do not read a green suite as "the phone
system works".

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
193 passed** (licence · ruff · mypy · tests) · `alembic check` clean ·
vitest **10/10** · `next build` (standalone) · runtime smoke 10/10 ·
runtime proxy evidence (API stopped → useful error, not logout) ·
bash scripts `bash -n` syntax-clean.

**NOT RUN in Arena (Docker unavailable here — for the local helper):**
image builds, `docker compose up`, fresh-PostgreSQL migration, container-to-container
DNS, the owner's exact HTTP 500/React #441 page, PowerShell scripts (no pwsh here),
error-boundary live render, real Ollama pull/inference.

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

## 4. Environment facts (Arena sandbox, 2026-12-21)

- Branch `arena/f5ba8a97-ai-call-agent-source`, source commit = the commit this
  doc was pushed with (see `git log -1`).
- Python 3.12 venv `.venv`; Node 22 (`apps/web`, Next 16.3.5); disk 14 GB free
  of 21 GB; **no Docker daemon, no PostgreSQL, no GPU, no PowerShell**.
- Preview (sandbox-only): API `:8000` on `data/dev.db`, web `:3000`,
  creds `operator@nordwind.example` / `Ae-sp8DR8LhoSMh4` (sandbox demo only).

## 5. Next task for the next assistant

Phase 2 (`docs/IMPLEMENTATION_PLAN.md`): real Ollama connection through the
existing provider abstraction + editable Agent Studio. Prerequisites owned by
the helper: run Section 3 locally, paste `status.sh` + `diagnose.sh` output
into this file's PR/issue, and confirm (b) above. Until then Phase-2 model
work can be *coded* but its real-inference acceptance stays **NOT RUN**.
