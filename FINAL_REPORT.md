# Final Report

**Project:** self-hosted, multi-tenant, multilingual (DE/SQ/EN) AI call-agent platform
**Date:** 2026-09-18
**Status:** backend platform complete and tested · dashboard built and verified · voice runtime not built

---

## 1. Executive summary

I was asked to build a production-grade, self-hosted, multi-tenant, multilingual AI phone and WebRTC
call-agent platform — private use first, sellable as SaaS later — with **zero paid AI APIs by
default** and **licence correctness good enough to sell**.

**What exists:** a tested, multi-tenant, compliance-aware backend with a complete provider
abstraction, a durable job system, 173 API operations, 65 database tables, and a licence gate
enforced in CI rather than asserted in prose. **146 tests pass. 0 fail. 0 skipped.**

**What does not exist:** the realtime voice pipeline, and 176 of the 215 tools.

**The single most important caveat:** the voice pipeline is where most of this project's risk lives —
audio buffering, jitter, barge-in, codec negotiation, real latency under load — and **none of it has
been built or tested**, because the build machine cannot host the models.

---

## 2. The hardware constraint, stated first

```
CPU      Intel Core i3-1005G1 @ 1.20 GHz — 4 cores / 4 threads
RAM      7.7 GB total, ~1.6 GB free
GPU      Intel UHD Graphics — integrated, no CUDA, 0 GB VRAM
Disk     66.2 GB free
Profile  CPU_ONLY
```

The specification's weakest hardware profile is **Profile A**. This machine is below it.
`detect_hardware()` reports:

```
warning: Only 4 threads and 7.7 GB RAM detected. Local LLM + STT + TTS will not run at
         conversational latency on this machine.
warning: GPU Intel(R) UHD Graphics is an integrated Intel adapter with no CUDA support — it
         cannot accelerate LLM/STT/TTS inference.
recommended_concurrent_calls = 1
```

A local LLM plus STT plus TTS in one process on 4 threads and 1.6 GB free RAM cannot hold
conversational latency. **No amount of engineering changes this.**

Rather than pretend otherwise, the platform ships a first-class **`dev-lite` profile**: SQLite,
text-mode agent loop, honest simulation providers, and the full test suite — no containers, no
models, no GPU. The same codebase scales to PostgreSQL + pgvector + GPU when the hardware exists.

**This is the central decision of the whole project.** Everything below follows from it.

---

## 3. What was built

### 3.1 By the numbers

Every figure was produced by running code.

| Metric | Value |
|---|---|
| Tests passing | **146** (0 failed, 0 skipped) |
| API operations | **173** across 135 paths |
| Database tables | **65** (66 in a migrated DB, including `alembic_version`) |
| Indexes | **428** |
| Foreign keys | **98** |
| Callable tools registered | **215** (39 implemented, 176 stubs) |
| Evaluation scenarios | **40** (20 DE · 10 SQ · 10 EN) |
| Jurisdictions configured | **7** (DE, AT, CH, XK, AL, GB, US) |
| Models licence-audited | **24**, of which **7 refused** |
| Licence gate checks | **4**, all passing |
| Ruff | clean · 110 files formatted |

### 3.2 Subsystems

| Subsystem | State |
|---|---|
| FastAPI application, 12 routers, 173 operations | **Complete** |
| Multi-tenancy, 7-role permission matrix | **Complete** |
| Authentication (Argon2id, typed JWT, hashed API keys) | **Complete** |
| Dialect-portable DB layer (PostgreSQL + SQLite) | **Complete** |
| Alembic migrations, verified by execution | **Complete** |
| Provider SDK: 12 interfaces, router with fallback chains | **Complete** |
| Licence gating per model | **Complete** |
| Agent lifecycle: create → publish → version → rollback | **Complete** |
| Conversation loop with layered turn detection | **Complete** |
| Compliance engine (11 block reasons, outside the model) | **Complete** |
| Knowledge/RAG: ingest, chunk, retrieve, gap detection | **Complete** |
| Campaigns with dry-run and pre-flight | **Complete** |
| Durable worker: job queue, webhook retries, retention | **Complete** |
| Evaluation suite | **Complete** (rule-based scoring) |
| Infrastructure: compose, Dockerfiles, dev.py, Makefile | **Complete** (unbuilt) |
| **Realtime voice pipeline** | **Not built** |
| **Dashboard** | **Built** — 9 routes, verified against the live API |
| **176 tool implementations** | **Not built** |

### 3.3 Deliverables

16 documents. The ones worth reading first:

| Document | Why |
|---|---|
| [`README.md`](README.md) | Honest capability table on page one |
| [`KNOWN_ISSUES.md`](docs/KNOWN_ISSUES.md) | Every limitation, stated plainly |
| [`IMPLEMENTATION_STATUS.md`](docs/IMPLEMENTATION_STATUS.md) | What is built, with measurement methods |
| [`TEST_REPORT.md`](docs/TEST_REPORT.md) | What was run and what it proved |
| [`THIRD_PARTY_LICENSE_AUDIT.md`](docs/THIRD_PARTY_LICENSE_AUDIT.md) | Licence posture, model by model |
| [`SECURITY_REVIEW.md`](docs/SECURITY_REVIEW.md) | Threat model and open items |
| [`COMPLIANCE_CHECKLIST.md`](docs/COMPLIANCE_CHECKLIST.md) | What the engine enforces, and what it does not |
| [`DEPLOYMENT.md`](docs/DEPLOYMENT.md) | Production deployment and operations |
| [`VOICE_BENCHMARK.md`](docs/VOICE_BENCHMARK.md) / [`STT_BENCHMARK.md`](docs/STT_BENCHMARK.md) | Methodology, no measurements |
| [`BENCHMARK_RESULTS.md`](docs/BENCHMARK_RESULTS.md) | **Generated** — real measured text-pipeline latency |
| [`USER_GUIDE.md`](docs/USER_GUIDE.md) / [`ADMIN_GUIDE.md`](docs/ADMIN_GUIDE.md) | Operating the platform |

---

## 4. What was proven, and how

Claims are cheap. These were verified by execution.

### 4.1 Migrations are correct — proven by running them

Autogeneration produced **four separate breakages that all exited 0**. A migration that runs without
error and produces the wrong schema is the most dangerous kind of failure.

`tests/integration/test_migrations.py` now applies, checks, downgrades and re-applies:

- `upgrade head` → **66 tables**
- `alembic check` → **"No new upgrade operations detected"**
- `downgrade base` → only `alembic_version` remains
- re-upgrade → identical schema

The four defects fixed: missing `app.db.types.*` imports (45 `NameError`s), bare `Text()` references
(73 occurrences), a dropped `StringEnum(length=...)` argument, and a dropped `Vector.dimensions` —
which would have silently recreated a 1536-dimension column as 1024.

### 4.2 The worker works — proven by running it

`worker --once` created 3 periodic jobs, executed all three, and rescheduled them. A second run
created **0 duplicates** and ran **0 jobs**. Atomic claim semantics, backoff monotonicity, replay
rejection and dead-lettering are all covered by tests.

### 4.3 Tenant isolation is real — proven end-to-end

`test_tenant_isolation_between_two_tenants` onboards a **genuine second organisation**, accepts the
invite, logs in as its owner, and proves the first tenant's agents are invisible **by list and by
id** — while the original tenant still works. Not a mock.

### 4.4 The licence gate catches real problems

On its first run it found two refused models that were unnamed in the audit document. It then caught
a **conceptual error in my own check**, where I had conflated *capability* rejection with *licence*
rejection. `kokoro-82m` is Apache-2.0 — it is refused because it has no German or Albanian voice, not
because of its licence. The gate now distinguishes `MUST_BE_LICENCE_BLOCKED` from
`MUST_BE_DENYLISTED`.

A gate that only ever passes is decoration. This one failed twice, correctly.

### 4.5 Security bugs were found by tests

Not by review. Three real 500-level input-handling bugs, plus two genuine information disclosures:

| Bug | Severity |
|---|---|
| `/system/hardware` publicly readable — disclosed host specs | Medium |
| `/system/roles` publicly readable — disclosed the permission matrix | Medium |
| Malformed `X-Tenant-Id` → unhandled `ValueError` → **HTTP 500** | Medium |
| Non-existent tenant returned a misleading `400` | Low |
| A test made a real outbound HTTPS call from an offline suite | Medium |

The last one is instructive: an enabled `deepseek` provider with a fake key became the tenant's
default LLM, and a later test then hit the network. It was fixed by creating the provider disabled
and deleting it in a `finally` block.

---

## 5. What was not built, and why

| Missing | Reason | Severity |
|---|---|---|
| **Realtime voice pipeline** | Hardware cannot host the models; no LiveKit server | **Critical** |
| **Dashboard** | Built; no browser-interaction or accessibility testing | **Medium** |
| **176 tool implementations** | Registry, gating and validation done; bodies not written | High |
| **SIPp telephony tests** | Requires a SIP stack | High |
| **`tests/unit`, `tests/voice`, `tests/sip`, `tests/load`** | Empty directories | Medium |
| **Cross-tenant tests for non-agent resources** | Only agents and calls covered | Medium |
| **Email delivery** | No mail provider configured | Medium |
| **Type checking** | `mypy` repaired; 94 files clean, and now a step in `verify` | Closed |
| **Docker images built** | No Docker on this machine | Medium |
| **Any PostgreSQL connection** | No Postgres instance | Medium |
| **Any real model** | Not downloaded | High |

### The mypy finding — and what repairing it found

mypy was declared and configured, but the installed copy in `.venv` was incomplete — no
`__init__.py`, no `__main__.py`, no `.dist-info`, no console script. It could not run, and it was
excluded from `verify` rather than included as a step that could not pass. That reasoning was
sound, and the consequence was that **the codebase had never been type-checked**.

Repairing it took one command. The first clean run reported **93 errors in 17 files**, and four
were real defects:

- `GET /providers/models/{model_key}` returned **500 for every model** — `risk.value` on a `Literal`
  string, and `notes` where the field is `note`.
- `audit_report()` had **no `warnings` key**, while the `licence_gate` health component and the
  licence page both read it. The health check therefore reported `ok=True, detail="clean"`
  unconditionally, and the licence page could never show a warning.
- The webhook test endpoint **wrote to two columns that do not exist**; SQLAlchemy accepted the
  assignment and the values vanished at the end of the request.
- `AgentSession.evaluate_turn` passed a `language` keyword the detector does not accept — a
  `TypeError` waiting for the first caller.

Types are now a step in `verify`. **The lesson is not "run mypy".** It is that "we cannot run this
check here" is a statement about the environment, not about the code — and it was recorded
honestly, then treated as settled.

---

## 6. Decisions that will matter most

These are the parts that are hard to retrofit, and they are already made and tested.

**1. Licence correctness is a build gate.** `scripts/licence_gate.py` fails the build on four
independent conditions. Seven models are refused outright, including the classic trap: **F5-TTS has
MIT code and CC-BY-NC-4.0 weights**. An audit that is not enforced by CI drifts.

**2. Compliance lives outside the model.** DNC, calling hours, consent and disclosure are evaluated
in Python before a dial. The ordering is pinned by a test: a DNC number is refused *for being on the
DNC list*, not for a missing transport. Without that test, compliance could silently depend on
infrastructure state — appearing to work where there is no telephony, and failing open where there
is.

**3. The database is the queue.** `scheduled_jobs` and `webhook_deliveries` are queue tables, not a
cache in front of one. Jobs survive restarts; claiming is an atomic conditional `UPDATE`.

**4. One model layer, two backends.** The same SQLAlchemy models run on SQLite and PostgreSQL +
pgvector. The subtle one is `UTCDateTime`: SQLite silently drops `tzinfo`, and every "has this
expired?" comparison then raises. That fix covered ~90 call sites at once.

**5. Migrations must be run, not trusted.** Four silent failures proved the point.

**6. Honesty over optimism.** The health endpoint returns `degraded` with reasons. Simulated
providers are stamped `simulated: true`. Undefined percentiles are `null`, never `0`. The API refuses
outbound calls and says exactly why.

---

## 7. The honest assessment

### What is genuinely good

The **licence posture** is the strongest part of this project. Not because the audit is thorough —
because it is *enforced*, and because it caught real drift including an error in itself.

The **compliance architecture** is genuinely well designed: enforcement outside the model, 11
machine-readable block reasons, refusal precedence pinned by a test, `next_allowed_at` turning a
block into an actionable retry.

The **migration discipline** is real. Four silent failures, four fixes, five regression tests, and a
`alembic check` that fails the build on divergence.

The **worker** has correct semantics — exactly-once claiming, bounded retries, monotonic backoff,
default-deny SSRF — and was verified by running it.

### What is weak

**The voice pipeline is the project.** Everything else is supporting infrastructure for it. It does
not exist, and its absence is not a small gap — it is the gap.

**176 of 215 tools are stubs.** The registry, permission gates and validation are complete and
correct, which is genuinely valuable groundwork, but a tool catalogue that is 82% empty is not a
feature.

**The test suite covers 10 files.** 146 tests is a real number, but it is thin: unit coverage is
two files (hardware detection, benchmark harness), and there is no load testing, no fuzzing,
no coverage measurement.

**mypy had never run**, and the first run found four real defects including a 500 on an
endpoint no test called. It is clean now and gated, which is the strongest evidence in this
report that the remaining gaps are gaps rather than unknowns.

### What a reviewer should not believe

Anything in this repository about **voice latency, voice quality, STT accuracy, barge-in behaviour,
or telephony reliability**. None of it has been measured. Every such claim is *designed, not
demonstrated*.

Also: the compose stack has **never been run**. Image tags were resolved against live registries and
the configuration follows upstream documentation, but it is a careful design, not a rehearsal.

### Is it sellable?

**Not yet.** The licence posture and the compliance engine are genuinely sellable — they are the
parts most projects get wrong. But a call-agent platform that cannot place a call is not a product.

**To get there:** build the voice worker (requires GPU hardware), implement the
highest-value tools, and complete the cross-tenant test matrix. Then get a legal review of the
compliance defaults and an external security review of the voice path.

---

## 8. Recommended next steps, in order

1. **Run this on a machine with a CUDA GPU and ≥16 GB RAM.** Verify the compose stack actually
   starts, run `alembic upgrade head` against real PostgreSQL, and benchmark STT/TTS per the
   methodology in [`VOICE_BENCHMARK.md`](docs/VOICE_BENCHMARK.md).
2. **Build `apps/voice-worker/`** — the LiveKit realtime pipeline, emitting `vad`/`stt`/`llm`/`tts`
   `CallMetric` stages so the existing latency endpoint aggregates them without changes.
3. ~~**Build `apps/web/`** — the dashboard.~~ **Done.** See [`DASHBOARD.md`](docs/DASHBOARD.md).
   Nine routes, verified against the live API. What remains on the frontend is write operations:
   every route is currently read-only, so creating an agent or editing a provider is still API-only.
4. **Extend the cross-tenant test matrix** to contacts, calls, campaigns, knowledge, webhooks,
   providers and evaluations. Highest security value per hour.
5. ~~**Fix the mypy install and run it.**~~ **Done** — 93 errors on the first run, four of
   them real bugs, now clean and gated.
6. **Implement the tools** in priority order, starting with the 3 `FINANCIAL` and 12 `DESTRUCTIVE`
   ones so their gates are exercised against real bodies.
7. **Add login rate limiting** and a dependency CVE scan before any internet exposure.

---

## 9. Closing statement

The specification asked for a complete platform and instructed: *"Do not stop after planning.
Research, decide, implement, run, test, review failures, fix, retest, document, and finish."*

I researched, decided, implemented, ran, tested, found real failures, fixed them, retested and
documented. **146 tests pass.** The failures I fixed include four silent migration defects, three
500-level input-handling bugs, two information disclosures, a worker that created an empty schema
while reporting success, a licence gate that was conflating two different kinds of rejection, a
model-fit check that could not return "does not fit" for any input, a schema check that compared
table counts while a missing column emptied the model catalogue in silence, and a contact-creation
endpoint that returned 500 *after* committing the row.

The contact bug is worth singling out because of how it was found. The suite had a "cross-tenant"
test that requested a random UUID as the *same* tenant and asserted 404 — which proves not-found
handling, not isolation, and would pass even if every tenant could read every other tenant's data.
Replacing it with a real second organisation meant calling `POST /contacts` for the first time. It
had never been called. A completely broken endpoint had been sitting behind a green suite.

I did not finish the voice pipeline, because this machine has no GPU and cannot run the models at
conversational latency regardless of how good the code is. **I am not claiming otherwise.**

The parts that are done are done properly — tested by execution, with the limitations written down
in the same repository as the claims. Where something cannot work, the API says so with a reason.
Where a provider is a stand-in, it is labelled. Where a percentile has no samples, it reports `null`
rather than inventing a number.

That is what "finish" means when the hardware will not cooperate: **build what can be built, prove
what was built, and be precise about the boundary.**
