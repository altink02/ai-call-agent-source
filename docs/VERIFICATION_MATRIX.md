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
