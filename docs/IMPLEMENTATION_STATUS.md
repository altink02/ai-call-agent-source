# Implementation Status

> **Stale snapshot — do not use for current status.** Measured 2026-09-18,
> before Phases 1–2. Current, re-run numbers live in
> [`VERIFICATION_MATRIX.md`](VERIFICATION_MATRIX.md) and [`HANDOVER.md`](HANDOVER.md)
> (Phase 2 implemented: 226 tests, real inference NOT RUN).

**Measured:** 2026-09-18 · **Method:** every number below was produced by running code, not by reading it.

This document answers one question: *what exists right now, and how do I know?*

If you want the limitations instead, read [`KNOWN_ISSUES.md`](KNOWN_ISSUES.md). If you want the test
evidence, read [`TEST_REPORT.md`](TEST_REPORT.md).

---

## 1. Headline

| Metric | Value | How it was measured |
|---|---|---|
| Tests passing | **146** | `pytest tests -m "not voice and not sip and not gpu and not load"` |
| Tests failing / skipped | **0 / 0** | same run |
| API operations | **173** across **135** paths | `app.openapi()["paths"]` |
| Database tables | **65** | `len(Base.metadata.tables)` |
| Tables in a migrated database | **66** (65 + `alembic_version`) | `sqlite_master` on `data/dev.db` |
| Indexes | **428** | `sqlite_master WHERE type='index'` |
| Foreign keys | **98** | `sum(len(t.foreign_keys))` |
| Callable tools registered | **215** | `registry_stats()` |
| — of which implemented | **39** | `ToolImplementation.IMPLEMENTED` |
| — of which declared stubs | **176** | `ToolImplementation.STUB` |
| Evaluation scenarios | **40** (20 DE · 10 SQ · 10 EN) | `len(ALL_SCENARIOS)` |
| Licence gate checks | **4**, all passing | `scripts/licence_gate.py` |
| Ruff | clean, **134 files** formatted | `ruff check .` / `ruff format --check .` |
| Types | **clean**, 94 files | `mypy apps/api/app packages` |
| Hardware profile | `CPU_ONLY` | `detect_hardware()` |

**Bottom line:** the backend platform is real and tested, and the dashboard is built and verified
against it. The voice runtime is not built, and this machine cannot run the voice models regardless
of code quality.

---

## 2. Status by subsystem

Legend: **Complete** = implemented, wired, and covered by a test · **Partial** = works but has a named
gap · **Not started** = no code.

### 2.1 Backend core — Complete

| Area | State | Evidence |
|---|---|---|
| FastAPI application, 12 routers | Complete | 173 operations in the OpenAPI schema |
| Dialect-portable DB layer | Complete | `test_upgrade_head_creates_the_full_schema` |
| Alembic migrations | Complete | upgrade / check / downgrade / re-upgrade all verified |
| Authentication (Argon2id, JWT, refresh) | Complete | 12 auth operations; password-change and refresh tested |
| API keys (hashed, never echoed) | Complete | `test_api_keys_are_never_returned_in_plaintext` |
| Multi-tenancy + roles | Complete | 8 roles; cross-tenant test onboards a 2nd org |
| Audit logging | Complete | `GET /api/v1/system/audit` |
| Health / readiness / version | Complete | Honest `degraded` state with reasons |
| Envelope encryption for credentials | Complete | `test_provider_credentials_are_encrypted_at_rest` |

### 2.2 Provider layer — Complete (with simulated implementations)

The provider abstraction is finished. What is missing is *real model weights*, which this machine
cannot host.

| Interface | Registered | Real implementation |
|---|---|---|
| LLM | Yes | Simulated (`ScriptedLLM`) |
| STT | Yes | Simulated (`ScriptedSTT`) |
| TTS | Yes | Simulated (`ToneTTS`) |
| VAD | Yes | Simulated (`EnergyVAD`) |
| Embeddings | Yes | Simulated (`HashingEmbedding`) |
| Turn detection | Yes | Heuristic (real, not simulated) |
| Telephony (SIP) | Interface only | None |
| Realtime transport (WebRTC) | Interface only | None |
| Messaging | Yes | Simulated (`ConsoleMessaging`) |
| Vector store | Yes | SQLite brute force |
| **ProviderRouter with fallback chains** | Yes | Licence-gated, health-cached |
| **Licence gating per model** | Yes | 403 on 7 refused models, tested |

Every simulated provider sets `simulated: true` on its output. Nothing pretends to be a real model.

**Why this is defensible:** the router, fallback ordering, licence gating, credential decryption,
health caching, and error classification (`ProviderLicenceRefused` / `ProviderAuthError` are
non-retryable *by design*) are all real and tested. Swapping `ScriptedLLM` for a local Qwen3 runtime
is a provider registration, not a rewrite.

### 2.3 Agent runtime — Partial

| Component | State |
|---|---|
| Conversation loop (full turn pipeline) | Complete |
| Prompt building + versioning | Complete |
| **Untrusted-data wrapping** (`<<<UNTRUSTED_DATA>>>`) | Complete |
| **Layered end-of-turn detection** | Complete |
| — frame VAD | Complete |
| — adaptive pause timing (not a fixed 2 s) | Complete |
| — semantic/punctuation heuristic | Complete |
| — contextual override (trailing connectives) | Complete |
| Tool calling with permission gates | Complete |
| Agent lifecycle: create → publish → version → rollback | Complete |
| Text-mode transport (console) | Complete |
| **Realtime voice transport** | **Not started** |
| **Streaming audio I/O** | **Not started** |

The end-of-turn logic is the part the spec was most specific about ("must not wait a fixed
2 seconds"), and it is genuinely layered: trailing connectives like *"und"*, *"dhe"*, *"and"*
suppress end-of-utterance even after a pause, so a caller who pauses mid-sentence is not
interrupted.

### 2.4 Compliance engine — Complete

Enforced in Python, before a dial is attempted. The model is never asked whether it is allowed to
call.

| Control | State |
|---|---|
| Do-not-call list | Complete — 4 operations |
| Calling hours / business hours | Complete |
| Consent records | Complete |
| AI disclosure | Complete |
| Voice consent tracking | Complete |
| DNC check endpoint | Complete |
| Refusal precedence (DNC before transport) | Complete — pinned by a test |

The precedence test matters: a DNC number must be refused **for being on the DNC list**, not for a
missing transport. If the ordering inverted, compliance would silently depend on infrastructure
state.

### 2.5 Knowledge / RAG — Complete

| Component | State |
|---|---|
| Source ingestion | Complete |
| Chunking + chunk preview | Complete |
| Retrieval (SQLite brute force) | Complete |
| Retrieval (pgvector + HNSW) | **Written, not benchmarked** — no Postgres here |
| Gap detection + resolution | Complete |
| Reindexing | Complete |
| Retrieval stats | Complete |

### 2.6 Telephony — Partial

| Component | State |
|---|---|
| Trunks, numbers, routing rules | Complete (API + models) |
| Dial plan preview | Complete |
| Business hours | Complete |
| Phone normalisation | Complete |
| SIP gateway container config | Written, **never started** |
| SIPp test suite | **Not started** |
| Real PSTN calls | **Not possible here** |

### 2.7 Background worker — Complete

| Component | State |
|---|---|
| Durable job queue (`scheduled_jobs`) | Complete |
| Atomic claim (conditional `UPDATE`) | Complete — exactly-once, tested |
| Webhook delivery + HMAC signing | Complete |
| Retry with backoff | Complete — 6-step schedule, monotonicity tested |
| Replay rejection | Complete |
| SSRF allowlist | Complete — parametrised matrix tested |
| Retention purge | Complete |
| Stale-call reaper | Complete |
| Periodic job rescheduling | Complete — idempotent, tested |

Verified by *running* it: `worker --once` created 3 periodic jobs, executed all three, rescheduled
them; a second run created 0 duplicates and ran 0 jobs.

### 2.8 Frontend — Built

`apps/web/` is a Next.js 16 / React 19 / TypeScript / Tailwind v4 dashboard. Eleven routes:

| Route | State |
|---|---|
| `/login` | Sign-in, and first-run setup when no account exists |
| `/` | Overview — call metrics, component health, hardware, capabilities |
| `/agents` | Agent list |
| `/agents/new` | **Create** an agent from one of 25 use-case templates |
| `/agents/[id]` | Agent detail: configuration, **publish**, version history, **delete** |
| `/calls` | Call history and latency percentiles |
| `/knowledge` | Retrieval bases |
| `/contacts` | Contacts and the do-not-call list |
| `/providers` | Providers, model catalogue, licence audit |
| `/tools` | Tool catalogue — declared vs implemented |
| `/system` | Runtime state, organisation settings, members, audit trail |

Verified by *running* it: `scripts/verify_dashboard.py` drives all eight authenticated routes against
a live API and asserts HTTP 200, the shell rendered, a page-specific marker, and no Next.js error
digest — plus that an unauthenticated request is redirected to `/login`. The production build
succeeds and `tsc --noEmit` is clean.

**What it is not:** there is no browser-interaction testing (the sign-in form, the language switcher
and the create-agent form are rendered but never clicked), no visual regression testing, and no
accessibility audit. The Server Action dispatch is **not executed** by the harness — phase 2 replays
the action's payload against the API instead, because Next's action wire protocol is internal and
undocumented. The wiring between form and action is therefore reviewed, not executed.

Full detail in `docs/DASHBOARD.md`.

### 2.9 Infrastructure — Complete

| Artifact | State |
|---|---|
| `docker-compose.yml` with 5 composable profiles | Complete — image tags verified |
| Dockerfiles (api, web) | Complete — **never built** (no Docker here) |
| LiveKit server + SIP config | Complete — **never started** |
| coturn TURN config | Complete |
| `scripts/dev.py` (21 subcommands) | Complete |
| `Makefile` (thin wrapper) | Complete |
| Licence gate | Complete — 4 checks |
| Third-party notices generator | Complete |

### 2.10 Documentation — Complete

| Document | State |
|---|---|
| `RESEARCH_MATRIX.md` | Complete |
| `THIRD_PARTY_LICENSE_AUDIT.md` | Complete |
| `ARCHITECTURE_DECISION_RECORD.md` | Complete |
| `DECISIONS.md` | Complete |
| `IMPLEMENTATION_STATUS.md` | This file |
| `KNOWN_ISSUES.md` | Complete |
| `TEST_REPORT.md` | Complete |
| `SECURITY_REVIEW.md` | Complete |
| `COMPLIANCE_CHECKLIST.md` | Complete |
| `DEPLOYMENT.md` | Complete |
| `VOICE_BENCHMARK.md` | Complete — methodology only, **no measurements possible here** |
| `BENCHMARK_RESULTS.md` | **Generated** — real text-pipeline latency, run via `dev.py benchmark` |
| `STT_BENCHMARK.md` | Complete — methodology only, **no measurements possible here** |
| `USER_GUIDE.md` | Complete |
| `ADMIN_GUIDE.md` | Complete |
| `FINAL_REPORT.md` | Complete |
| `README.md` | Complete |

---

## 3. Traceability to the master prompt

| § | Requirement | Status | Where |
|---|---|---|---|
| 2 | Compliance policy engine outside the LLM | **Done** | `app/compliance/` |
| 4 | Hardware-aware profiles A–E | **Done** | `app/core/hardware.py` — this box reports `CPU_ONLY`, below A |
| 9 | Do not stop after planning | **Honoured** | 146 tests run, failures fixed |
| 11 | Layered VAD / turn detection, no fixed 2 s | **Done** | `app/agent/` |
| 14 | Latency p50/p90/p95/p99 | **Done** (text pipeline) | `GET /calls/metrics/latency` |
| 18 | 25 use-case templates | **Done** | `GET /agents/templates` |
| 19 | 215 callable tools | **Registered; 39 implemented** | `registry_stats()` |
| 24 | Multi-tenant isolation + cross-tenant tests | **Partial** — agents proven, other resources not | `test_smoke_e2e.py` |
| 29 | SIPp telephony tests | **Not started** | — |
| 30 | Voice regression: 20 DE / 10 SQ / 10 EN | **Scenarios defined (40), runner not built** | `app/services/evaluation.py` |
| 38 | Prompt-injection defence | **Done** | `<<<UNTRUSTED_DATA>>>` wrapping |
| 40 | Webhook HMAC + retries | **Done** | `webhook_delivery.py` |
| 53 | Call state machine | **Done** | `app/models/call.py` |
| 57 | 12+ provider interface types | **Done** | `packages/provider-sdk/` |
| 61 | Implement, run, test, fix | **Honoured** | see `TEST_REPORT.md` |
| 64/65 | `COMMERCIAL_MODE` + CI licence gate | **Done** | `scripts/licence_gate.py` |
| 73 | PII redaction | **Done** | `app/core/` |
| 80 | Finish = documented and tested | **Partial** — voice + UI outstanding | this file |

---

## 4. What is genuinely finished

These are done, wired, and tested. I would ship them.

1. **The licence gate.** It caught real drift on its first run — two refused models were unnamed in
   the audit doc — and then caught a conceptual error in my own check, where I had conflated
   *capability* rejection with *licence* rejection. A gate that only ever passes is decoration.
2. **The migration chain.** Proven by execution, not inspection: `upgrade head` → 66 tables;
   `alembic check` → "No new upgrade operations detected"; `downgrade base` → only
   `alembic_version` remains; re-upgrade → identical schema. Locked in by 5 tests.
3. **The worker.** Atomic claim semantics, backoff, and periodic rescheduling all tested.
4. **Multi-tenant isolation.** A real second organisation is onboarded, invited, accepted, and
   logged in as, then proven unable to see the first tenant's agents.
5. **Compliance ordering.** Refusal precedence pinned by test.
6. **The honest-degradation pattern.** Health reports `degraded` with reasons; simulated providers
   are stamped `simulated: true`; undefined percentiles are `null`, not `0`.

---

## 5. What is not finished, in priority order

1. **`apps/voice-worker/`** — the realtime pipeline, and the single largest remaining gap. It is
   scaffolded (a `pyproject.toml` declaring the intended dependencies, plus six 0-byte package
   stubs) but has no implementation. Cannot be built or tested here.
2. **176 tool implementations** — the registry, gating and validation are done; the bodies are not.
   The dashboard now shows this split as a headline statistic, so it is visible rather than implied.
3. **`tests/voice/`, `tests/sip/`, `tests/load/`** — empty directories. (`tests/unit/` now has three
   files: hardware detection, the benchmark harness, and schema/fit regressions.)
4. **Cross-tenant tests for telephony resources** — trunks, phone numbers and routing rules are
   not yet in the isolation matrix. Agents, contacts, knowledge bases, campaigns, providers,
   webhooks, DNC entries and leads are covered by `tests/security/test_cross_tenant.py`.
5. **Email delivery for invites** — tokens are returned in the API response instead.
6. **Dashboard write operations** — agent create, publish and delete exist. Editing an existing
   agent's configuration, editing a provider, resolving a knowledge gap, and creating contacts are
   still API-only.

---

## 6. Honest assessment

**What this is:** a tested, multi-tenant, compliance-aware backend for an AI call platform, with a
complete provider abstraction, a durable job system, and a licence posture that is enforced by CI
rather than asserted in prose.

**What this is not:** a working phone system. It cannot place or receive a call, and no part of the
voice path has been exercised, because the hardware cannot host the models and no LiveKit server is
running.

**The most important caveat:** the voice pipeline is where most of the project's risk lives — audio
buffering, jitter, barge-in, codec negotiation, real latency under load — and **none of it has been
tested**. A reviewer should treat every voice-adjacent claim in this repository as *designed, not
demonstrated*.

The design decisions that will matter most when the hardware arrives are the ones already made and
tested: the provider interface, the router and its fallback ordering, the turn-detection layering,
the compliance precedence, and the licence gate. Those are the parts that are hard to retrofit.
