# ARCHITECTURE_DECISION_RECORD.md

> Format: ADR-nnn · Status · Context · Decision · Rationale · Consequences · Rejected alternatives.
> Statuses: **Accepted** · Superseded · Proposed.
> Date: 2026-09-18.

---

## ADR-001 — Primary voice-agent runtime: **LiveKit Agents**

**Status:** Accepted

**Context.** The spec asks to benchmark LiveKit Agents, Pipecat, TEN and Bolna and choose exactly
one primary runtime, explicitly warning against combining frameworks.

**Decision.** **LiveKit Agents** is the primary session runtime. **Pipecat is retained as the
documented alternative**, and one Pipecat component — the BSD-2 `SmartTurn` end-of-turn model — is
used directly, because it is the only fully-permissive semantic EOU model in the ecosystem.

**Rationale.**
- LiveKit Agents and LiveKit Server/SIP share a single vendor and licence (Apache-2.0), so
  transport, SIP and orchestration need no glue code.
- Built-in `AgentServer` process-pool model maps cleanly onto **per-tenant worker isolation**
  (`JobExecutorType.PROCESS` on Linux), which the multi-tenant requirement needs.
- Built-in telephony path (`livekit/sip`) covers the spec's SIP requirements without a softswitch.
- Native WebRTC transport = browser test call works with no extra media server.
- 70+ provider plugins let us ship the provider abstraction quickly, and our own
  `packages/provider-sdk` keeps business logic framework-free so a swap is one adapter.

**Consequences.**
- We must **not** use the LiveKit turn-detector weights outside LiveKit Agents (proprietary weight
  licence). Default EOU is Silero VAD + SmartTurn.
- Framework-specific code is confined to `apps/voice-worker/`.
- A future swap to Pipecat costs one adapter in `apps/voice-worker/` and nothing else.

**Rejected.**
- **TEN Framework** — Apache-2.0 plus additional conditions that forbid deployment "that enables
  any third party to develop or deploy Applications". A multi-tenant SaaS where customers build and
  deploy their own agents sits inside that prohibition. Licence blocker.
- **Bolna** — MIT and active, but Twilio/Plivo-centric and less mature for a European SIP market.
  Kept as OPTIONAL.
- **Vocode** — unmaintained since Aug 2024.
- **Both LiveKit Agents *and* Pipecat as runtimes** — explicitly forbidden by the spec and a real
  maintenance liability.

---

## ADR-002 — Transport & telephony: **LiveKit Server + LiveKit SIP + coturn**, generic SIP only

**Status:** Accepted

**Context.** The product must interoperate with Asterisk, FreeSWITCH, 3CX and generic carriers
without hard-coding a vendor.

**Decision.** LiveKit Server (SFU/signalling) + LiveKit SIP (SIP↔WebRTC bridge) + coturn (TURN for
hostile NAT). **No softswitch in the default stack.** Generic SIP trunks, SIP URIs, inbound and
outbound trunks, digest auth, caller-ID, codec selection, DTMF (RFC 2833 + SIP INFO), REFER-based
transfer and hangup. A thin `TelephonyProvider` adapter layer covers carrier-specific extras.

**Rationale.** Standard SIP is the interop contract. Adding FreeSWITCH/Asterisk to the default
compose would double the media path and the operational surface for zero functional gain at this
stage. Single-node LiveKit needs **no Redis** — verified — which keeps the footprint small.

**Consequences.**
- Public PSTN numbers and carrier minutes are **not free** and are not included. Documented in
  `docs/DEPLOYMENT.md` and in the onboarding wizard.
- FreeSWITCH (MPL-1.1) is the preferred softswitch if a B2BUA is ever required; Asterisk/Kamailio
  (GPL) only as unmodified out-of-process services.
- **PJSIP is never linked directly** — we consume it only indirectly through LiveKit SIP.

---

## ADR-003 — Backend: **Python 3.12+ / FastAPI / Pydantic v2 / SQLAlchemy 2 async / Alembic**

**Status:** Accepted

**Rationale.** The voice ecosystem (LiveKit Agents, faster-whisper, sherpa-onnx, llama-cpp-python)
is Python-native. FastAPI gives async I/O, Pydantic validation at the boundary, and OpenAPI for
free (spec §39). SQLAlchemy 2 async + Alembic gives typed models and versioned migrations.

**Consequence — Python version.** The spec says 3.12+. The dev machine has **3.13.14**, and the
managed runtime is 3.13.12. We target **3.12–3.13** and pin `requires-python = ">=3.12,<3.14"`.
`onnxruntime` and `llama-cpp-python` wheel availability on 3.13 is the constraint to re-check on
every dependency bump — both publish 3.13 wheels as of this audit, and the provider layer degrades
gracefully (text-only mode) if a native wheel is missing.

---

## ADR-004 — Database: **PostgreSQL 16 + pgvector** in production, **SQLite + aiosqlite** in dev-lite

**Status:** Accepted

**Context.** The spec requires PostgreSQL + pgvector, **and** a hardware-aware fallback when the
machine cannot host the stack. The detected dev machine has 8 GB RAM, 2 cores and <1 GB free.

**Decision.** One `DATABASE_URL` drives both. Models use portable column types (`JSON`, `Uuid`,
`DateTime(timezone=True)`, `LargeBinary`) and a dialect-aware `Vector` column type that becomes
`pgvector.sqlalchemy.Vector` on Postgres and a JSON-encoded `TEXT` on SQLite. `DEPLOY_PROFILE=dev-lite`
selects SQLite so the API, the agent engine and the test suite run with **zero containers**.

**Rationale.** This is the only way to satisfy "must run on the current machine" and "must scale to
a production cluster" without maintaining two code paths. Tenant isolation is implemented at the
repository layer in both cases, and additionally with **PostgreSQL RLS** on Postgres.

**Consequences.**
- Vector search is exact (brute-force cosine) on SQLite and ANN (HNSW) on Postgres. Documented.
- `make dev` = Postgres; `make dev-lite` = SQLite. Both fully supported.
- Migrations are written to be dialect-neutral; a Postgres-only migration must be guarded.

---

## ADR-005 — Frontend: **Next.js 15 App Router + React 19 + TypeScript + Tailwind v4**

**Status:** Accepted

**Rationale.** Spec preference; MIT throughout; server components reduce client bundle; Tailwind v4
plus Radix primitives give an accessible, original design system without cloning a commercial
dashboard. TanStack Query for server state, Recharts for analytics.

---

## ADR-006 — Queue / event bus: **in-process for v1, Valkey (BSD-3) only for multi-node**

**Status:** Accepted

**Rationale.** The spec says "start simple" and "justify NATS if chosen". Nothing in v1 needs a
broker: call jobs are short-lived and owned by a worker process; campaigns are driven by a
scheduler; webhook retries use a durable DB table (`webhook_deliveries`) with a poller. That table
*is* the queue, and it survives restarts — which an in-memory broker would not.

When LiveKit goes multi-node it requires Redis as shared store + message bus; **Valkey** is the
BSD-3 drop-in and is what we document.

**Rejected.** NATS (extra moving part, no requirement met that the DB-backed queue does not meet);
Celery (heavy, sync-first, and Redis/RabbitMQ-backed); Kafka (absurd at this scale).

---

## ADR-007 — Provider abstraction is the architectural backbone

**Status:** Accepted

**Decision.** `packages/provider-sdk` defines typed contracts for `LLMProvider`, `STTProvider`,
`TTSProvider`, `EmbeddingProvider`, `RerankerProvider`, `VADProvider`, `TurnDetector`,
`TelephonyProvider`, `StorageProvider`, `MessagingProvider`, `CalendarProvider`, `CRMProvider`.
Every provider declares `ProviderCapabilities` (streaming, tool-calling, languages, sample rates,
licence metadata, cost model). A `ProviderRouter` resolves a *chain* per tenant per capability and
fails over on error/timeout/health, and refuses non-commercial providers when `COMMERCIAL_MODE=true`.

**Rationale.** This is what makes "zero paid AI by default, paid optional" real rather than
aspirational, and it is the single mechanism that lets the product run on a laptop and a GPU
cluster from the same codebase.

**Consequences.** Business logic never imports a vendor SDK directly. A new provider is one file
plus one registry entry plus one test.

---

## ADR-008 — Hardware-aware profiles and model gating

**Status:** Accepted

**Decision.** `app/core/hardware.py` probes CPU, cores, RAM, GPU vendor/VRAM and free disk, and
resolves a profile: `cpu-only`, `gpu-6-8`, `gpu-12-16`, `gpu-high`, `cluster`. The model registry
stores `min_ram_gb`, `min_vram_gb` and `languages`. The admin UI and the API refuse to select a
model that does not fit unless an explicit `force` flag is supplied, and always show the reason.

**Consequence on this machine.** Profile resolves to **`cpu-only` (constrained)** and the UI
recommends the text-mode console plus `qwen3:0.6b` rather than pretending a 3-second voice loop is
acceptable. Recorded in `PROJECT_MEMORY.md §2`.

---

## ADR-009 — Compliance & disclosure is a first-class engine, not prompt text

**Status:** Accepted

**Decision.** `app/compliance/` implements a policy engine with jurisdiction rules, calling-hours
enforcement, DNC/suppression lists, consent records, opt-out handling, recording-notice injection,
truthful-AI disclosure and retention jobs. Call flow consults the engine **outside** the LLM
(spec §38), so a prompt-injected document cannot disable a disclosure.

**Explicit non-goal.** No feature whose purpose is to impersonate a real person, deny being
automated when disclosure is required, bypass AI-detection, or evade telemarketing/consumer law.
Voice cloning requires stored consent metadata and can be disabled platform-wide.

---

## ADR-010 — Two-tier test strategy that tells the truth

**Status:** Accepted

**Decision.** Tier 1 runs **everywhere, including this laptop**: unit tests, API integration tests,
tenant-isolation tests, security tests, licence-gate tests, and a **text-mode** agent conversation
suite covering DE/SQ/EN scenarios. Tier 2 requires GPU/SIP/carrier credentials: real STT/TTS
latency benchmarks, SIPp, load tests, voice regression. Tier 2 tests are present and executable but
**skip with an explicit reason** when hardware or credentials are absent, and the skip reason is
written into `docs/TEST_REPORT.md`. Nothing is ever reported as "tested" when it was skipped.

---

## ADR-011 — Dev-lite must not pretend

**Status:** Accepted

**Context.** The temptation on an underpowered machine is to fake a "working voice call".

**Decision.** When the local stack cannot meet the requirement, the system says so in the UI
(hardware banner), in the API (`/api/v1/system/capabilities` returns `degraded` reasons), and in the
docs. Mocked or heuristic implementations are explicitly named `*_stub` / `*_heuristic` in code and
return `simulated: true` in their payloads. `docs/TEST_REPORT.md` records exactly what ran.

---

## System diagram

```
                       ┌────────────────────────────────────────────┐
  Browser / SIP trunk  │            LiveKit Server (SFU)            │
  ────────────────────▶│  WebRTC  ·  LiveKit SIP (PJSIP inside)     │
                       └───────────────┬────────────────────────────┘
                                       │ audio tracks
                       ┌───────────────▼────────────────────────────┐
                       │   apps/voice-worker  (LiveKit Agents)      │
                       │   VAD → STT → EOU → LLM ⇄ tools → TTS      │
                       │   call state machine · latency waterfall   │
                       └───────┬─────────────────────┬──────────────┘
                               │ provider-sdk        │ events (WS)
        ┌──────────────────────▼──────────┐   ┌──────▼───────────────┐
        │  local providers (default €0)   │   │   apps/api (FastAPI) │
        │  llama.cpp · faster-whisper ·   │   │  auth · tenants ·    │
        │  sherpa-onnx/Piper · Silero ·   │   │  agents · calls ·    │
        │  BGE-M3 (all local, all permissive) │ tools · RAG · evals │
        └─────────────────────────────────┘   └──────┬───────────────┘
        ┌──────────────────────────────────┐         │
        │ optional paid fallbacks (admin)  │   ┌─────▼────────────┐
        │ DeepSeek · OpenAI · Anthropic …  │   │ Postgres+pgvector│
        └──────────────────────────────────┘   │  (or SQLite)     │
                                               └──────────────────┘
                       ┌────────────────────────────────────────────┐
                       │ apps/web — Next.js admin dashboard         │
                       └────────────────────────────────────────────┘
```
