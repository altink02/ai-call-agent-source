# PROJECT_MEMORY.md — State of the AI Call Agent Platform

> This file exists so the project state survives context loss. Read it before starting any new phase.
> Last updated: 2026-09-18 (end of the build session)

---

## 1. What this project is

A self-hosted, multi-tenant, multilingual **AI phone / WebRTC call-agent platform**.
Primary language **German**, secondary **Albanian (Tosk + Kosovo/Gheg)** and **English**.
Commercial goal: private use first, then sellable as SaaS / on-prem.
Default runtime cost target: **zero paid AI APIs** — everything possible local. Paid providers are
optional, admin-configured fallbacks.

Source of truth for requirements: **`docs/SPEC.md`** (3228 lines — the master execution prompt,
vendored into the repo).

**Where to look first:** `README.md` for the honest capability table, then
`docs/IMPLEMENTATION_STATUS.md` for what is actually built, then `docs/KNOWN_ISSUES.md` for every
limitation. For the dashboard, `docs/DASHBOARD.md`.

---

## 2. HARDWARE REALITY (verified 2026-09-18)

| Item | Value |
|---|---|
| Machine | ASUS VivoBook X421JAY / X413JA (laptop) |
| OS | Windows 11 Home 10.0.26200 (x64) |
| CPU | Intel Core i3-1005G1 — **2 physical cores / 4 threads**, 1.20 GHz (Ice Lake, 10th gen) |
| iGPU | Intel UHD Graphics — **no CUDA, no NVIDIA**, 0 GB VRAM |
| RAM | 7.7 GB total, **1.1–1.7 GB free** |
| Disk | 66.2 GB free |
| Python / uv | 3.13.14 / 0.12.6 |
| Node | 22.22.2 |
| Docker | present, **never used in this build** |

### Detected profile: `CPU_ONLY` — below the spec's Profile A

Consequences, decided and recorded so they are not re-litigated every session:

1. **The full stack cannot run locally at usable latency.** LiveKit + Postgres + local LLM +
   Whisper + TTS simultaneously on 4 threads / 1.6 GB free RAM will not produce a conversational
   response.
2. Therefore the platform is built **hardware-aware and deployment-flexible**:
   - **dev-lite** (this machine): SQLite, text-mode agent loop, simulation providers, full test
     suite, **no containers**.
   - **LOCAL** (16 GB+ machine): Docker Compose core + optional LiveKit profile.
   - **GPU**: vLLM + faster-whisper + Chatterbox.
3. **Nothing is faked.** Where a component cannot be exercised on this hardware,
   `docs/KNOWN_ISSUES.md` and `docs/TEST_REPORT.md` say so explicitly, with the exact command a user
   must run on adequate hardware to verify it.

> **Note on core detection.** `detect_hardware()` used to report 4 *physical* cores because it
> assigned `os.cpu_count()` (logical) to `cpu_cores`. Fixed — it now probes physical cores and sets
> `cpu_cores_exact=False` with a warning when it cannot. See `docs/KNOWN_ISSUES.md` §4.7. On this
> machine it currently reports `cores: 4, exact: False`, because neither `psutil` nor `wmic` is
> available.

---

## 3. Stack decisions (short form — full reasoning in docs/ARCHITECTURE_DECISION_RECORD.md)

| Layer | Decision | Licence |
|---|---|---|
| Voice agent runtime | **LiveKit Agents** (primary), Pipecat (documented alternative) | Apache-2.0 / BSD-2 |
| Realtime transport | LiveKit Server + LiveKit SIP, coturn for TURN | Apache-2.0 / BSD-3 |
| Backend | Python 3.12+ / **FastAPI** / Pydantic v2 / SQLAlchemy 2 async / Alembic | MIT/BSD |
| DB | **PostgreSQL 16 + pgvector** (prod) / **SQLite + aiosqlite** (dev-lite) | PostgreSQL Licence |
| Frontend | **Next.js 16 + React 19 + TypeScript + Tailwind v4** — built, 9 routes | MIT |
| Queue | DB-backed `scheduled_jobs` (dev + prod); **Valkey** only for multi-node | BSD-3 |
| LLM | Qwen3 (Apache-2.0) — llama.cpp (dev) / vLLM (GPU) | Apache-2.0 |
| STT | faster-whisper (MIT) / whisper.cpp (MIT) / sherpa-onnx (Apache-2.0) for SQ | permissive |
| TTS | Chatterbox (MIT) DE/EN; **Piper `sq_AL` voices via sherpa-onnx** for SQ | MIT / Apache-2.0 |
| VAD | **Silero VAD (MIT)**; turn detection: Pipecat SmartTurn (BSD-2) | see audit |
| Embeddings | BGE-M3 (MIT) | MIT |
| Reranker | bge-reranker-v2-m3 (Apache-2.0) | Apache-2.0 |

### Hard licence rules baked into code

Blocked in commercial mode (enforced by `scripts/licence_gate.py`, 4 checks):

| Model | Reason |
|---|---|
| `ten-vad` | Agora clauses forbid multi-tenant deployment |
| `f5-tts` | MIT code, **CC-BY-NC-4.0 weights** — non-commercial |
| `xtts-v2` | CPML |
| `mms-tts-sqi`, `mms-tts-deu` | CC-BY-NC |
| `jina-embeddings-v3` | CC-BY-NC |
| `kokoro-82m` | **Apache-2.0** — rejected on *capability* (no DE/SQ voice), not licence |

The gate distinguishes `MUST_BE_LICENCE_BLOCKED` from `MUST_BE_DENYLISTED` precisely so a capability
decision is never misreported as a legal one.

**Piper engine is GPL-3.0** (`OHF-Voice/piper1-gpl`). Invoked **out-of-process only**; `libpiper` is
never linked. For on-prem distribution the recommended path is the same `.onnx` voices through
**sherpa-onnx (Apache-2.0)**.

---

## 4. Ports

| Service | Port |
|---|---|
| API (FastAPI) | 8000 |
| Web (Next.js) | 3000 |
| Postgres | 5432 |
| Valkey | 6379 |
| LiveKit WS | 7880 |
| LiveKit RTC (TCP/UDP) | 7881 / 7882 |
| LiveKit SIP | 5060/udp, 5060/tcp |
| coturn | 3478, 5349 |

---

## 5. Commands

`scripts/dev.py` is the single source of truth. `make` is a thin wrapper and **is not installed on
Windows** — call `python scripts/dev.py <task>` directly.

```bash
python scripts/dev.py setup        # create .venv, install workspace packages
python scripts/dev.py migrate      # apply the schema (SQLite: create_all)
python scripts/dev.py dev          # run the API on 127.0.0.1:8000
python scripts/dev.py test         # 146 tests
python scripts/dev.py verify       # licence gate + lint + tests, PASS/FAIL per step
python scripts/dev.py lint         # ruff check
python scripts/dev.py fmt          # ruff format
python scripts/dev.py typecheck    # mypy — clean, 94 files
python scripts/dev.py migration -m "msg"   # autogenerate against a throwaway DB
python scripts/dev.py licence-audit
python scripts/dev.py status
python scripts/dev.py up / down / logs / ps
```

---

## 6. Status board

### Completed

- [x] Phase 1 — machine inspection, hardware profile recorded
- [x] Phase 1 — OSS + licence research (`RESEARCH_MATRIX.md`, `THIRD_PARTY_LICENSE_AUDIT.md`)
- [x] Phase 1 — architecture decisions (`ARCHITECTURE_DECISION_RECORD.md`, `DECISIONS.md`)
- [x] Phase 1 — monorepo scaffold
- [x] Phase 2/5 — backend core: FastAPI, 12 routers, 173 operations, auth, multi-tenancy, roles
- [x] Phase 2 — infra: docker compose (5 profiles), Dockerfiles, `dev.py`, `Makefile`, licence gate
- [x] Phase 3 — provider layer + simulation adapters + ProviderRouter
- [x] Phase 4/5 — agent runtime: conversation loop, layered turn detection, prompt building
- [x] Phase 6 — call data, compliance engine, campaigns, contacts, telephony API
- [x] Phase 7 — knowledge/RAG: ingest, chunk, retrieve, gaps
- [x] Phase 9 — multi-tenant hardening + cross-tenant tests (8 resource types, two real orgs)
- [x] Phase 14 (partial) — 146 tests: smoke, security, integration, unit
- [x] Phase 16 — **documentation set complete (16 documents)**

### Not started

- [x] **Phase 8 — frontend dashboard (9 routes, verified against the live API)**
- [ ] **Voice worker (`apps/voice-worker/`) — LiveKit realtime pipeline**
- [ ] Phases 10–13, 15, 17 — see `docs/IMPLEMENTATION_STATUS.md`
- [ ] `tests/voice/`, `tests/sip/`, `tests/load/`
- [ ] 176 of 215 tool implementations

---

## 7. Verified state at end of session

```
146 passed, 0 failed, 0 skipped          pytest tests -m "not voice and not sip and not gpu and not load"
LICENCE GATE PASSED                     scripts/licence_gate.py (4/4 checks)
All checks passed!                      ruff check .
134 files already formatted             ruff format --check .
No new upgrade operations detected      alembic check
```

| Gate | State |
|---|---|
| Tests | **146 passing** |
| Licence gate | **PASS** (denylist, dependencies, modes, documentation) |
| Lint | **PASS** |
| Format | **PASS** (134 files) |
| Migrations | **PASS** — upgrade / check / downgrade / re-upgrade verified |
| **mypy** | **PASS** — `Success: no issues found in 94 source files`. Repaired from a corrupt install; the first run found 4 real bugs (15–18). Now a step in `verify`. |
| Dashboard build | **PASS** — `next build` succeeds, `tsc --noEmit` clean (9 routes) |
| Dashboard routes | **PASS** — 8/8 authenticated routes + guard, via `scripts/verify_dashboard.py` against the live API. Not in `verify`: needs two live servers. |
| Cross-tenant isolation | **PASS** — 7 tests, 8 resource types, second org created through the live onboarding flow. Proven non-vacuous by removing the tenant filter. |

---

## 8. Unresolved failures / open risks

| # | Item | Severity | Note |
|---|---|---|---|
| R1 | No GPU → local LLM/STT/TTS cannot be benchmarked to spec latency | HIGH | Blocked by hardware. Commands provided in `docs/VOICE_BENCHMARK.md`. |
| R2 | Voice pipeline not built → **no audio path has ever been tested** | **CRITICAL** | The largest risk in the project. |
| R3 | Dashboard is read-only — no create/edit flows | MEDIUM | Agents, providers and knowledge gaps are still API-only. |
| R4 | 176/215 tools are stubs | HIGH | Registry, gating and validation are complete. |
| R5 | No SIP carrier credentials → real PSTN calls untested | HIGH | Local SIP/SIPp only. |
| R6 | ~~mypy has never run~~ — **closed**: repaired, clean, gated. The first run found 4 real bugs. | CLOSED | — |
| R7 | No login rate limiting | HIGH before internet exposure | Rate-limit `/api/v1/auth/*` at the reverse proxy. |
| R8 | No TLS in compose; `cookie_secure` defaults `False` | HIGH before internet exposure | Terminate at a reverse proxy. |
| R9 | Docker images never built; compose never started; Postgres never connected | MEDIUM | Tags resolved against live registries, config written from upstream docs. |
| R10 | Cross-tenant isolation untested for telephony resources | LOW | 8 resource types covered by `tests/security/test_cross_tenant.py`; trunks, numbers and routing rules are not. |
| R11 | Albanian STT/TTS quality bounded by model availability | MEDIUM | MMS-TTS `sqi` is licence-blocked, removing the obvious option. |
| R12 | LiveKit turn-detector weights are proprietary | MEDIUM | Mitigated: default to Silero VAD + SmartTurn. |
| R13 | Piper GPL-3.0 on-prem distribution | MEDIUM | Out-of-process only; sherpa-onnx alternative documented. |
| R14 | No dependency CVE scanning | MEDIUM | The licence gate checks licences, not vulnerabilities. |

---

## 9. Bugs found and fixed this session

Recorded because each was **silent** — the code reported success while doing nothing useful.

| # | Bug | Class |
|---|---|---|
| 1 | Migration referenced `app.db.types.*` with no import → 45 `NameError`s | Silent (exit 0) |
| 2 | Migration referenced bare `Text()` → 73 occurrences | Silent (exit 0) |
| 3 | `StringEnum(length=...)` dropped `enum_cls` → `TypeError` | Silent (exit 0) |
| 4 | `Vector()` dropped `dimensions` — a 1536-dim column would be recreated as 1024 | Silent (exit 0) |
| 5 | `init_models()` ran before `app.models` was imported → `create_all` created an **empty schema** and reported success | Silent |
| 6 | Test suite made a real outbound HTTPS call (enabled provider with a fake key) | Silent |
| 7 | `cpu_cores` reported the logical count as physical — **2x overstatement** | Silent |
| 8 | `/system/hardware` and `/system/roles` were publicly readable | Info disclosure |
| 9 | Malformed `X-Tenant-Id` → unhandled `ValueError` → **HTTP 500** | Crash |
| 10 | Unknown tenant returned a misleading `400` instead of `404` | Misleading |

Full detail: `docs/TEST_REPORT.md` §4, `docs/KNOWN_ISSUES.md` §4.

**Lesson worth keeping:** bugs 5, 6 and 7 all *reported success*. A test that asserts a status code
would not have caught any of them. The ones that did were the ones that asserted a **contract** —
that the schema has the expected table count, that the suite makes no network calls, that the
reported core count is the one the probe returned.

---

## 10. Session log

- `2026-09-18` — full build session: backend, infra, provider layer, compliance, worker,
  documentation set. See `.workbuddy-ai/memory/2026-09-18.md` for the detailed log.
- `2026-09-18` (part 2) — benchmark harness, hardware core-count fix, documentation set completed.
- `2026-09-18` (part 3) — **dashboard built** (`apps/web`, Next.js 16, 9 routes, EN/DE/SQ). Found
  and fixed two API bugs the test suite could not see: a model-fit check that could never say
  "does not fit", and a schema check that compared table counts while a missing column silently
  emptied the model and voice catalogues. Tests 103 → 114.
- `2026-09-18` (part 4) — real cross-tenant isolation tests (a second tenant, created through the
  live onboarding flow) and the contact-write bug they exposed. Tests 114 → 126.
- `2026-09-19` — **mypy repaired and the codebase type-checked for the first time.** 93 errors,
  four of them real bugs. Types added to the `verify` gate. Tests 126 → 146.
