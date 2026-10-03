# AI Call Agent Platform

Self-hosted, multi-tenant, multilingual (**German, Albanian, English**) AI phone and WebRTC
call-agent platform. Built to run entirely on your own hardware with **zero paid AI APIs by
default**, and to be correct enough to sell.

---

## What actually works right now

This section is deliberately first, and deliberately honest. The project is built in layers, and a
machine with no GPU cannot run the voice models no matter how the code is written.

| Capability | Status on this machine |
|---|---|
| REST API (12 routers, 215 declared tools) | **Working** — 146 tests pass, mypy clean |
| Multi-tenant isolation, roles, permissions | **Working** — including cross-tenant tests |
| Agent lifecycle: create → configure → publish → version | **Working** |
| Text-mode agent loop (full turn pipeline) | **Working** |
| Knowledge ingestion, chunking, retrieval, gap detection | **Working** |
| Compliance engine (DNC, calling hours, consent, disclosure) | **Working** — enforced outside the model |
| Campaigns with dry-run-by-default | **Working** |
| Background worker: job queue, webhook retries, retention | **Working** |
| Evaluation suite (40 scenarios, DE/SQ/EN) | **Working** |
| Licence gate (CI, blocks a bad build) | **Working** |
| Dashboard (Next.js 16) | **Working** — 11 routes, EN/DE/SQ, agent create/publish/delete, verified against the live API |
| Voice worker (LiveKit realtime pipeline) | **Not built** |
| WebRTC / SIP calls | **Not possible here** — no LiveKit, and no GPU for local STT/TTS |
| Local LLM/STT/TTS at conversational latency | **Not possible here** — see below |

Full detail: [`docs/IMPLEMENTATION_STATUS.md`](docs/IMPLEMENTATION_STATUS.md).

### Why voice does not run on this machine

Measured, not assumed:

```
CPU      Intel Core i3-1005G1 @ 1.20 GHz — 4 cores / 4 threads
RAM      7.7 GB total, ~1.6 GB free
GPU      Intel UHD Graphics — integrated, no CUDA
Profile  cpu-only  (the spec's weakest profile is A; this is below it)
```

Running a local LLM plus STT plus TTS in the same process on 4 threads and 1.6 GB of free RAM
cannot hold conversational latency. Rather than pretend otherwise, the platform ships a
first-class **`dev-lite` profile**: SQLite, text-mode agent loop, honest simulation providers, and
the complete test suite — no containers, no models, no GPU. The same codebase scales to
PostgreSQL + pgvector + GPU when you have the hardware.

The API says this out loud rather than failing mysteriously:

```jsonc
// GET /api/v1/system/health
{ "status": "degraded",
  "degraded_reasons": [
    "livekit: not configured — real-time voice transport is unavailable",
    "sip: not configured — PSTN calling is unavailable"
  ]}
```

---

## Quick start (this machine, no containers)

```bash
python scripts/dev.py setup       # create .venv, install workspace packages
python scripts/dev.py migrate     # apply the database schema
python scripts/dev.py dev         # http://127.0.0.1:8000  (docs at /docs)

python scripts/dev.py test        # 146 tests
python scripts/dev.py verify      # licence gate + lint + types + tests
python scripts/dev.py benchmark   # measure the text pipeline; state what cannot be measured
```

`make` works too — every target forwards to `scripts/dev.py`, which is the single implementation.

### The dashboard

```bash
python scripts/dev.py web-setup   # npm install in apps/web (once)
python scripts/dev.py web         # http://127.0.0.1:3000, in a second terminal
```

On a fresh database it shows the **first-run setup** form, which creates the administrator account
and the first organisation. Otherwise, sign in with an existing account. See
[`docs/DASHBOARD.md`](docs/DASHBOARD.md).

First run can also be done headlessly through `POST /api/v1/auth/setup` (only possible once). After
that, additional organisations are onboarded by a platform operator via
`POST /api/v1/system/superadmin/tenants`, which invites the owner rather than setting a password
for them.

### What `setup` needs

Python 3.12 or 3.13. Nothing else. `uv` is used when present, `pip` otherwise. No Docker, no
Postgres, no Redis, no model downloads.

---

## Quick start (a real server, with containers)

```bash
cp infra/docker/.env.example infra/docker/.env        # set POSTGRES_PASSWORD
cp infra/docker/app.env.example infra/docker/app.env  # set SECRET_KEY, SECRETS_ENCRYPTION_KEY

docker compose -f infra/docker/docker-compose.yml up -d                    # postgres only
docker compose -f infra/docker/docker-compose.yml --profile voice up -d    # + LiveKit + coturn
docker compose -f infra/docker/docker-compose.yml --profile sip   up -d    # + SIP gateway
docker compose -f infra/docker/docker-compose.yml --profile app   up -d    # + api, worker, web
```

Profiles are composable so you can run exactly what you need. See
[`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) for TLS, migrations, backup and the pre-flight checklist.

---

## Repository layout

```
apps/api/            FastAPI application
  app/agent/         conversation loop, turn detection, prompt building
  app/api/v1/        12 routers — agents, calls, contacts, knowledge, telephony,
                     campaigns, providers, tools, webhooks, evals, auth, system
  app/core/          config, hardware detection, licensing, crypto, security, logging
  app/db/            dialect-portable types, session, base
  app/models/        65 tables across 13 modules
  app/services/      business logic — call, knowledge, evaluation, webhook delivery, seed
  app/worker.py      durable background worker
  alembic/           migrations (verified upgrade/downgrade/check)
apps/web/            Next.js 16 dashboard — 11 routes, server-side API access, EN/DE/SQ
  app/(app)/         authenticated routes: overview, agents (list/new/detail), calls,
                     knowledge, contacts, providers, tools, system
  app/actions/       Server Actions — agent create / publish / delete, session, locale
  app/login/         sign-in and first-run setup
  lib/               API client, session cookies, i18n dictionaries, formatters
  components/        UI kit, form controls, app shell
  proxy.ts           Next.js 16 middleware: route guard + access-token refresh
apps/voice-worker/   LiveKit realtime agent — SCAFFOLD ONLY (pyproject + empty package stubs)
apps/worker/         empty; the background worker actually lives in apps/api/app/worker.py
benchmarks/          run_benchmark.py — measures the text pipeline, refuses to fake voice numbers
packages/provider-sdk/   provider interfaces + local/simulated implementations
packages/tool-sdk/       tool registry, permission and confirmation gates
infra/docker/        compose, Dockerfiles, LiveKit/SIP/coturn configs
scripts/             dev.py task runner, licence gate, dashboard verification, notices generator
tests/               146 tests across smoke, security, integration and unit
docs/                research, licence audit, ADRs, status, known issues, deployment
```

---

## Design decisions that shape everything

**Licence correctness is a build gate, not a document.** `scripts/licence_gate.py` fails the build
if a licence-blocked model becomes usable, if a copyleft dependency appears, if commercial mode is
misconfigured, or if the written audit falls behind the code. Seven models are refused outright —
including the classic traps: F5-TTS (MIT code, **CC-BY-NC-4.0 weights**), XTTS-v2, MMS-TTS `deu`/`sqi`,
jina-embeddings-v3, TEN VAD (Agora clauses forbid multi-tenant deployment), and Kokoro-82M
(licensable, but no German or Albanian voice). See
[`docs/THIRD_PARTY_LICENSE_AUDIT.md`](docs/THIRD_PARTY_LICENSE_AUDIT.md).

**Compliance lives outside the model.** Do-not-call lists, calling hours, consent and disclosure
are evaluated in Python before a dial is attempted. An LLM is never asked whether it is allowed to
make a call. The ordering is pinned by a test: a DNC number is refused *for being on the DNC list*,
not for a missing transport.

**The database is the queue.** `scheduled_jobs` and `webhook_deliveries` are queue tables, not a
cache in front of one. Jobs survive restarts, an operator can see exactly what is pending, and
claiming is an atomic conditional `UPDATE` so two workers cannot run the same job twice.

**One model layer, two backends.** The same SQLAlchemy models run on SQLite (dev-lite) and
PostgreSQL + pgvector (production). Custom `TypeDecorator`s handle vectors, money-as-integer-cents,
string-backed enums, and — importantly — timezone-aware UTC timestamps, because SQLite silently
drops tzinfo and every "has this expired?" comparison then raises.

**Migrations must be run, not trusted.** Autogeneration produced four separate breakages that all
exited 0. `tests/integration/test_migrations.py` now applies, checks, downgrades and re-applies the
schema, and `alembic check` asserts the migrations and the models have not diverged.

**Honesty over optimism.** Where something cannot work, the API says so with a reason. Where a
provider is a stand-in, it is stamped `simulated: true`. Where a percentile has no samples, the
report says that instead of inventing a number. Where a capability is missing, the health endpoint
returns `degraded` rather than `ok`.

---

## Documentation

| Document | What it covers |
|---|---|
| [`docs/DASHBOARD.md`](docs/DASHBOARD.md) | The operator console: routes, auth model, i18n, and what is not verified |
| [`docs/SPEC.md`](docs/SPEC.md) | The master execution prompt this was built against (3228 lines) |
| [`docs/IMPLEMENTATION_STATUS.md`](docs/IMPLEMENTATION_STATUS.md) | What is built, what is not, and why |
| [`docs/BENCHMARK_RESULTS.md`](docs/BENCHMARK_RESULTS.md) | Generated: measured text-pipeline latency |
| [`docs/KNOWN_ISSUES.md`](docs/KNOWN_ISSUES.md) | Every known limitation, stated plainly |
| [`docs/TEST_REPORT.md`](docs/TEST_REPORT.md) | What was actually run and what it proved |
| [`docs/SECURITY_REVIEW.md`](docs/SECURITY_REVIEW.md) | Threat model, controls, and open items |
| [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) | Production deployment and operations |
| [`docs/THIRD_PARTY_LICENSE_AUDIT.md`](docs/THIRD_PARTY_LICENSE_AUDIT.md) | Licence posture, model by model |
| [`docs/ARCHITECTURE_DECISION_RECORD.md`](docs/ARCHITECTURE_DECISION_RECORD.md) | Why the stack looks like this |
| [`docs/DECISIONS.md`](docs/DECISIONS.md) | Decision log (D-001 …) |
| [`docs/RESEARCH_MATRIX.md`](docs/RESEARCH_MATRIX.md) | Options considered and rejected |
| [`FINAL_REPORT.md`](FINAL_REPORT.md) | Where the project stands overall |

---

## Licence

Application code is intended to be distributed under a permissive licence. Third-party components
retain their own terms — run `python scripts/gen_licenses.py` to generate
`THIRD_PARTY_NOTICES.md` for the environment you are shipping, and read
[`docs/THIRD_PARTY_LICENSE_AUDIT.md`](docs/THIRD_PARTY_LICENSE_AUDIT.md) before any commercial
release.
