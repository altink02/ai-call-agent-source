# Test Report

> **Stale snapshot.** Recorded 2026-09-18 (pre-Phase-1). For current results
> see [`VERIFICATION_MATRIX.md`](VERIFICATION_MATRIX.md) — Phase 2 implemented,
> 226 tests green in the Arena sandbox, real inference NOT RUN.

**Date:** 2026-09-18 · **Platform:** Windows 11 · Python 3.13 · pytest 9.1.1

What was actually run, and what it actually proved. Not a plan — a record.

---

## 1. Command and result

```bash
python scripts/dev.py test
# equivalently:
pytest tests -m "not voice and not sip and not gpu and not load" -o addopts=""
```

```
146 passed, 3 warnings in 195.70s (0:03:15)
```

**146 passed · 0 failed · 0 skipped · 0 errors.**

The `-o addopts=""` is not decoration: the project default is `-q`, which suppresses the summary
line. Overriding it is the difference between "tests ran" and "tests passed". Two tests that were
previously `skip` are now genuine: one had been masking a reserved-TLD email, the other a
structurally weak isolation assertion.

### The three warnings, assessed

| Warning | Source | Verdict |
|---|---|---|
| `StarletteDeprecationWarning: Using httpx with starlette.testclient is deprecated` | FastAPI/Starlette internals | Upstream. Not actionable until `httpx2` is standard. |
| `DeprecationWarning: anyio.abc.BlockingPortal alias is deprecated` | Starlette internals | Upstream. |
| `InsecureKeyLengthWarning: HMAC key is 30 bytes long` | **This suite's own fixture** | Correct and intentional — the test signs with a deliberately short key to prove tampering is rejected. |

---

## 2. Distribution

| File | Tests | Covers |
|---|---|---|
| `tests/security/test_license_gate.py` | **39** | Licence enforcement, auth boundary, credential storage, SSRF |
| `tests/test_smoke_e2e.py` | **28** | End-to-end through the real app: lifecycle, conversation, compliance, knowledge |
| `tests/integration/test_worker.py` | **22** | Job queue, webhook delivery, backoff, retention, reaping |
| `tests/integration/test_licence_and_types.py` | **20** | The defects a clean `mypy` run exposed: the model-detail 500, the missing licence warnings, the phantom webhook columns, the turn-detector keyword |
| `tests/unit/test_schema_and_fit.py` | **11** | Schema-drift detection, and the hardware fit verdict |
| `tests/security/test_cross_tenant.py` | **7** | Isolation between two real organisations, across 8 resource types |
| `tests/unit/test_benchmark.py` | **5** | Benchmark harness, including a readiness false positive |
| `tests/integration/test_write_responses.py` | **5** | Write endpoints return a usable response, and the same shape as their read endpoint |
| `tests/integration/test_migrations.py` | **5** | Migration correctness, proven by execution |
| `tests/unit/test_hardware.py` | **4** | Hardware detection and the core-count regression |
| **Total** | **146** | |

Still empty: `tests/voice/`, `tests/sip/`, `tests/load/`.

---

## 3. What each suite proves

### 3.1 Migrations (5 tests) — correctness proven by execution

This suite exists because autogeneration produced **four separate breakages that all exited 0**. A
migration that runs without error and produces the wrong schema is the most dangerous kind.

| Test | What it proves |
|---|---|
| `test_migration_files_are_valid_python` | Migrations parse. Catches truncated or syntactically broken files. |
| `test_migration_references_only_imported_names` | Every `app.db.types.*` reference has a matching import. This is the regression test for the 45 `NameError`s caused by the `render_item` hook emitting types without imports. |
| `test_upgrade_head_creates_the_full_schema` | `upgrade head` produces **66 tables** (65 + `alembic_version`). |
| `test_downgrade_base_is_clean_and_reupgrade_is_idempotent` | `downgrade base` leaves **only** `alembic_version`; re-upgrade reproduces an identical schema. |
| `test_migration_matches_the_models` | `alembic check` reports **"No new upgrade operations detected"** — the migrations and the SQLAlchemy models have not diverged. |

`test_migration_references_only_imported_names` is the most valuable test here. It was written
*after* the bug, and it is the reason the same class of bug cannot come back silently.

### 3.2 Worker and webhooks (22 tests)

| Group | Tests | What it proves |
|---|---|---|
| HMAC signing | 2 | Round-trip verifies; tampered payloads rejected; replay outside the tolerance window rejected. |
| SSRF validation | 8 | Six refused destinations (no allowlist, not in allowlist, `ftp://`, `127.0.0.1`, `localhost`, `169.254.169.254`), one accepted public host, and subdomains permitted **without** permitting lookalikes. |
| Backoff | 1 | Monotonic and bounded across the 6-step schedule. |
| Delivery state machine | 4 | Success → delivered; transient failure → retry, not dead-letter; retries bounded → dead-letter; permanent failure → immediate dead-letter. |
| Claim semantics | 2 | A job is claimed **exactly once**; future-scheduled jobs are ignored. |
| Failure handling | 2 | Retry-then-permanent-fail; an unknown job type **fails rather than silently succeeding**. |
| Periodic jobs | 1 | Registered once, not duplicated on restart. |
| Retention / reaping | 2 | Purge tombstones only *expired* audio; the reaper closes abandoned calls. |

Two of these encode design intent that would otherwise erode:

- **`test_unknown_job_type_fails_rather_than_silently_succeeding`** — a queue that treats an
  unrecognised job as "done" loses work invisibly. This asserts the opposite.
- **`test_allowlist_permits_subdomains_but_not_lookalikes`** — `hooks.example.com.evil.com` must not
  match an allowlist entry for `example.com`. Naive `endswith()` matching would accept it.

### 3.3 Security and licence (39 tests)

| Group | Tests | What it proves |
|---|---|---|
| Licence audit completeness | 2 | The audit doc names the full denylist; the catalogue flags commercial-use status. |
| Per-model enforcement | 6 | Each of `ten-vad`, `f5-tts`, `xtts-v2`, `mms-tts-sqi`, `mms-tts-deu`, `jina-embeddings-v3` is refused with **403** when attached to an agent. |
| Credential storage | 3 | Passwords are never plaintext; API keys are hashed and returned once only; provider credentials are encrypted at rest (verified by scanning the SQLite file for a plaintext canary). |
| Tenant header handling | 5 | A forged header is refused; four malformed values — `not-a-uuid`, `12345`, empty, `'; DROP TABLE agents; --` — all produce a clean 4xx, never a 500. |
| Cross-tenant isolation | 7 | A **second organisation**, created through the live onboarding flow, owns one of eight resource types (agent, contact, knowledge base, campaign, provider, webhook, DNC entry, lead). For each: tenant B can read its own data (the control), tenant A cannot read it by id, it does not appear in tenant A's listings, and tenant A cannot mutate it — verified unchanged afterwards. Confirmed non-vacuous by removing the tenant filter from `_load_contact`: read and write isolation both failed. |
| Authentication boundary | 12 | Twelve endpoints require auth: agents, calls, contacts, providers, tools, system/tenant, system/users, system/capabilities, system/hardware, system/roles, knowledge/bases, campaigns. |
| Public diagnostics | 2 | `/health` and `/version` are public **and leak no tenant data** — the contract, not just the status code. |
| Token integrity | 2 | A garbage token and a token signed with the wrong key are both rejected. |
| Webhook SSRF | 6 | `127.0.0.1`, `localhost`, `169.254.169.254`, `10.0.0.1`, `[::1]`, `file:///etc/passwd` all refused. |

Three of these tests found **real bugs**, not hypothetical ones:

- `test_a_malformed_tenant_header_is_a_clean_4xx` — a non-UUID header was an unhandled `ValueError`
  → **HTTP 500**. Now `400`.
- `test_endpoints_require_authentication[.../system/hardware]` and `[.../system/roles]` — both were
  **publicly readable**, disclosing host specifications and the full permission matrix. Now
  authenticated.
- `test_public_diagnostics_leak_no_tenant_data` — my first version wrongly assumed all endpoints
  require auth. `/health` and `/version` are *deliberately* public. I rewrote the test to assert the
  actual contract instead of my assumption.

That last one is worth dwelling on. The test was wrong, not the code. Writing the test to match
reality rather than forcing reality to match the test is the whole point.

### 3.4 End-to-end (27 tests)

Runs against the real FastAPI app through a session-scoped `TestClient`, with a real SQLite database.

| Group | Tests | What it proves |
|---|---|---|
| Probes & honesty | 4 | Root and probes respond; `/health` reports `degraded` **with reasons**; hardware output is specific (real CPU/RAM figures); capabilities disable what cannot work. |
| Auth & tenancy | 3 | Authentication required; tenant and roles resolve; plans were seeded. |
| Agents | 4 | Templates cover three languages; full lifecycle create → configure → publish → version → rollback. |
| Conversation | 1 | A text turn flows through the **real agent loop** and returns a reply. |
| Knowledge | 2 | Ingest and retrieve; chunk preview matches what ingestion actually produces. |
| Calls | 3 | A simulated call writes a **real** call record; outbound is refused **and says why**; the latency report admits when it has no data. |
| Compliance | 2 | Compliance is evaluated **before** transport; DNC numbers are blocked. |
| Safety defaults | 1 | Contact import is dry-run by default. |
| Evaluation | 1 | The suite runs and scores. |
| Tools | 1 | The catalogue is fully declared (215 tools). |
| Providers | 2 | Provider types and defaults; licence denylist enforced. |
| Webhooks | 1 | Target validation refuses SSRF. |
| Audit | 1 | The audit log records actions. |
| **Isolation** | 3 | Two-tenant isolation; duplicate slug rejected; an existing user can be invited to a second organisation. |

The three isolation tests are the ones I would defend hardest. `test_tenant_isolation_between_two_tenants`
onboards a **second real organisation**, accepts the invite, logs in as its owner, and proves the
first tenant's agents are invisible **by list and by id** — and that the original tenant still works
afterwards. It is not a mock.

`test_compliance_is_evaluated_before_transport` pins the refusal *ordering*: a DNC number must be
refused for being on the DNC list, not for a missing transport. If the ordering ever inverted,
compliance would silently depend on infrastructure state — a failure that would only appear in
production, on a machine where the transport *does* work.

`test_latency_report_admits_when_it_has_no_data` asserts `null`, not `0`. A percentile with no
samples is undefined; returning `0` would look like a perfect result.

---

## 4. Bugs found and fixed by this suite

Every one of these was found by *running* tests, not by reading code.

Bugs 15–18 were found by **repairing a check that had never run**. mypy was installed but broken,
so the codebase had never been type-checked; the first clean run reported 93 errors, four of which
were real. That is a third discovery mechanism, distinct from running tests and from building a
consumer, and it found things neither of the others could: a 500 on an endpoint no test called, a
health check that could only ever say "clean", and writes to columns that did not exist.

Bugs 12 and 13 were found a different way, and the distinction is worth recording: they were found
by **building a consumer**. Neither the test suite nor the lint gate had anything to say about them,
because both were correct-in-isolation code whose defects only appear when something tries to use
the result. Rendering the licence audit page showed "Known models: 0" next to a populated audit
list; rendering the model table showed 24 of 24 models "fitting" a 7.7 GB laptop. A dashboard that
displays what the API actually returns is an unusually effective integration test, because it has no
opinion about what the answer ought to be.

| # | Bug | Symptom | Root cause |
|---|---|---|---|
| 1 | `TypeError: can't compare offset-naive and offset-aware datetimes` | 500 on invite expiry check | SQLite drops `tzinfo`. Fixed centrally with a `UTCDateTime` `TypeDecorator` covering ~90 `TimestampType` usages. |
| 2 | `GET /providers/models` → 500 | `fits_hardware`/`fit_reason` required | `ModelPublic.model_validate()` ran before the required fields were assigned. Constructed in one step instead. |
| 3 | `GET /tools/catalogue?search=` → 500 | `NameError: name 'name'` | Loop variable shadowed; should be `definition.name`. |
| 4 | Malformed `X-Tenant-Id` → 500 | Unhandled `ValueError` | `uuid.UUID()` unguarded. Added `BadRequest`. |
| 5 | Unknown tenant → misleading 400 | "select a tenant with the X-Tenant-Id header" | Header *was* present. Now `404`. |
| 6 | Worker: "no such table: scheduled_jobs" | `create_all` reported success | `init_models()` ran before `app.models` was imported, so metadata was empty. Now imports and **verifies table count**. |
| 7 | `run_one_job` never exhausted `max_attempts` | Infinite retry when called directly | Counter incremented in the wrong function. Moved to `run_one_job`. |
| 8 | `/system/hardware` and `/system/roles` public | Info disclosure | Missing auth dependency. |
| 9 | Test suite made a real outbound HTTPS call | Network egress from an offline suite | An enabled `deepseek` provider with a fake key became the default LLM. Provider now created disabled and deleted in `finally`. |
| 10 | `cpu_cores` reported the **logical** count as physical — 4 cores on a 2-core CPU | Hardware report overstated capacity 2x | `cpu_cores` was `os.cpu_count()`; the Windows branch meant to fix it reassigned `cpu_threads` (already correct) while its comment claimed otherwise. Now probed, with an `cpu_cores_exact` flag and a warning when inexact. |
| 11 | Benchmark readiness check reported the voice worker as **present** when no code exists | False positive in a prerequisite report | The check was `any(rglob("*.py"))`, which counted `apps/voice-worker`'s six **0-byte** `__init__.py` stubs. Now requires non-empty files. |
| 12 | `check_model_fit` reported **all 24 models as fitting** a 7.7 GB / 2-core machine, including Llama-3.3 70B | A fit verdict that could never be "no" | The function took the memory requirement as a parameter and the seeder passed `0.0`, with a comment asserting that `app.core.hardware` "owns that knowledge". It did not — no per-model requirement existed anywhere. With both thresholds at zero every model fell through to `fits=True`. Added `MODEL_REQUIREMENTS` as the single source of truth, with a fallback inside `check_model_fit` and a seeder backfill for rows already written. |
| 13 | Seeding failed silently on every startup: **`no such column: voices.license_notes`**, leaving the entire model and voice catalogue empty while health reported OK | Column drift passed the schema check | `init_models()` compared **table counts** only. `metadata.create_all` creates missing tables and does nothing to existing ones, so a column added to a model never reaches a database created before the change. The failure surfaced far away, inside the seeder, whose exception is caught and logged as a warning. Added `_reconcile_sqlite_columns()`, which adds missing columns via `ALTER TABLE` and logs the drift at WARNING level. |
| 14 | **`POST /api/v1/contacts` returned HTTP 500 — after committing the row.** `PATCH` returned a reduced shape (no tags, consents or DNC flag) that disagreed with `GET` | A write that reports failure while succeeding, and a resource with two shapes | `Contact.tags` is a ``lazy="selectin"`` relationship. It is populated when the object comes out of a query, but **not** when it was built in Python and flushed. `ContactDetail.model_validate(contact)` read an unloaded relationship, the async lazy loader tried to emit SQL outside the greenlet context, and `MissingGreenlet` propagated out of response serialisation. Extracted `_contact_detail()`, used by `POST`, `GET` and `PATCH`; `POST` now refreshes `tags` before serialising. |
| 15 | **`GET /api/v1/providers/models/{model_key}` returned HTTP 500 for every model** | A broken endpoint behind a green gate | Two mistakes in one return value: `licence.risk.value`, but `RiskLevel` is a `Literal[...]` of plain strings so there is no `.value`; and `licence.notes`, while the dataclass field is `note` (singular) — `notes` is the name on the *schema*, which is what made it easy to write. |
| 16 | **`audit_report()` had no `warnings` key**, but two consumers read it | A health check that could only report success, and a licence page that could never warn | `system.py` built its `licence_gate` component from `report.get("warnings", [])` and `providers.py` filled `LicenseAuditResponse.warnings` the same way. Both silently got `[]`, so the component reported `ok=True, detail="clean"` unconditionally. `warnings` is now populated from the registry — a HIGH-risk or attribution-bearing model is a fact about the catalogue whether or not anyone has wired it up. |
| 17 | The webhook test endpoint **wrote to two columns that do not exist** (`last_test_ok`, `last_test_detail`) | The test result was discarded | SQLAlchemy accepts an assignment to an unmapped attribute as a plain instance attribute, so nothing raised — the values simply vanished at the end of the request. Removed rather than backed by new columns: the outcome is already recorded durably on the `WebhookDelivery` row, which is what the delivery history reads. |
| 18 | `AgentSession.evaluate_turn` passed a `language` keyword that `LayeredTurnDetector.decide` does not accept | A `TypeError` waiting for the first caller | The detector carries its own `language` field, so `decide` correctly takes none. Latent rather than live: the method has no call sites today. |

### Bug 14 and the cross-tenant suite share a cause

Bug 14 was found while building the cross-tenant fixtures, and the reason is worth recording: the
existing cross-tenant coverage was **one test that requested a random UUID as the same tenant and
asserted 404**. That proves not-found handling, not isolation — it would still pass if every tenant
could read every other tenant's rows.

Building a real second organisation meant creating one of every resource type, which meant calling
`POST /contacts` for the first time in the suite. It had never been called: the smoke suite covers
contact *reads*. A completely broken endpoint had been sitting there with a green test suite.

`tests/security/test_cross_tenant.py` now creates a second tenant **through the live onboarding
flow** (`superadmin/tenants` → invite → accept) and asserts four properties per resource type:
tenant B can read its own data (the control — without it the suite could pass vacuously), tenant A
cannot read it by id, tenant A's listings do not contain it, and tenant A cannot mutate it *and
leave it unchanged*.

**Verified by removing the tenant filter from `_load_contact` and re-running:** both the read and
the write isolation tests failed with `cross-tenant read leak: ['contact (…) was readable']` and
`cross-tenant write leak: contact: PATCH … succeeded with HTTP 200`. The listing test did **not**
fail, because `list_contacts` has its own filter — which is exactly why the three checks are
separate assertions rather than one.

Bug 10 is worth dwelling on because of how it was found and how the *first* test written for it
failed to catch it.

The bug was invisible to every existing test: `cpu_cores >= 1` passed, and the obvious invariant
`cpu_cores <= cpu_threads` also passed, because the buggy code set both to 4. An end-to-end test
cannot catch it either — it can only observe whatever the probe returns on the host, and on a
machine where the probe fails, correct and buggy code look identical.

I wrote an end-to-end test first, reintroduced the bug, and **watched the test pass anyway**. That
is the whole reason for reverting-and-retesting: a regression test that does not fail on the
original bug is worthless, and without checking, it would have shipped looking like coverage.

The test that does catch it (`tests/unit/test_hardware.py`) injects a known probe result and asserts
it is *propagated*. That works because the defect was in the **caller**, not the probe — the probe
was never asked.

Bugs 6, 9, 10 and 11 share a pattern: **the code reported success while doing nothing useful.** An
empty schema that `create_all` called fine; a test suite quietly reaching the network; a hardware
report that doubled the machine's core count; a readiness check that counted empty files as an
implementation.

Bug 11 is the purest example. `apps/voice-worker` contains a `pyproject.toml` and six `__init__.py`
files totalling **zero bytes** of code. Checking whether the directory "exists" or contains "any
`.py` file" answers a question nobody asked. The question that matters is whether there is an
*implementation*, and that requires looking at content, not paths.

---

## 5. What is NOT tested

Being explicit, because a test report that only lists wins is marketing.

| Not tested | Why | Risk |
|---|---|---|
| **Any real audio path** | No GPU, no model weights, no LiveKit server | **High** — buffering, jitter, barge-in, codec negotiation are all unexercised |
| **WebRTC / SIP calls** | No transport configured | High |
| **SIPp telephony suite** | Not written | High |
| **Concurrent load / soak** | `tests/load/` empty | Medium |
| **Unit coverage** | `tests/unit/` has three files (hardware, benchmark, schema/fit) | Medium |
| **PostgreSQL behaviour** | No Postgres instance | Medium — SQLite-specific code paths may diverge |
| **pgvector index performance** | No Postgres | Medium |
| **Docker images build** | No Docker on this machine | Medium |
| **LiveKit / coturn config validity** | Never started | Medium |
| **Dashboard interaction** | HTML is fetched and asserted on; the sign-in form, language switcher and create-agent form are never clicked | Medium |
| **Server Action dispatch** | Next's action wire protocol is internal and undocumented; the harness replays the payload against the API instead. The form-to-action wiring is reviewed, not executed | Medium |
| **Dashboard accessibility** | No axe/Lighthouse audit; contrast and focus rings chosen by hand | Low |
| **Cross-tenant isolation for telephony resources** | Trunks, numbers and routing rules are not in the isolation matrix | Low |
| **Email delivery** | No mail provider | Medium |
| **Model-graded evaluation quality** | Scoring is rule-based | Medium |

**The single most important line in this document:** the voice pipeline is where most of the
project's risk lives, and none of it has been tested. Treat every voice-adjacent claim in this
repository as *designed, not demonstrated*.

---

## 6. Reproducing this report

```bash
python scripts/dev.py setup      # create .venv, install packages
python scripts/dev.py test       # 146 tests
python scripts/dev.py verify     # licence gate + lint + tests, PASS/FAIL per step
python scripts/dev.py status     # environment summary
```

`verify` is the gate to run before committing. It reports each step separately rather than stopping
at the first failure, so one run tells you everything that is broken.

### Quality gates, current state

| Gate | Command | Result |
|---|---|---|
| Tests | `pytest tests -m "not voice and not sip and not gpu and not load"` | **146 passed** |
| Licence | `python scripts/licence_gate.py` | **PASS** (4/4 checks) |
| Lint | `ruff check .` | **All checks passed!** |
| Format | `ruff format --check .` | **134 files already formatted** |
| Migrations | `alembic check` | **No new upgrade operations detected** |
| Types | `mypy apps/api/app packages` | **Success: no issues found in 94 source files** |
| Dashboard (manual) | `python scripts/dev.py verify-web` | **9/9 routes + guard + agent write contract** — not in `verify`; needs two live servers |
| Dashboard types | `npx tsc --noEmit` in `apps/web` | **Clean** |

**On mypy — the gap that was, and what closing it found.** mypy was declared in
`[dependency-groups] dev`, configured in `pyproject.toml` and invoked by `scripts/dev.py typecheck`,
but the installed copy in `.venv` was corrupt: the package payload had landed, the metadata and
console script had not.

```
.venv/Lib/site-packages/mypy/            → 208 files, compiled .pyd + .py
                                         → but NO __init__.py
                                         → and NO __main__.py
.venv/Lib/site-packages/mypy-*.dist-info → MISSING
.venv/Scripts/mypy.exe                   → MISSING
```

```
$ python -m mypy apps/api/app
No module named mypy.__main__; 'mypy' is a package and cannot be directly executed
```

It was excluded from `verify` on the grounds that a gate which cannot run would either break the
build or force `--ignore-errors`, and a gate that ignores errors is worse than no gate. That
reasoning was sound, and it left **the entire codebase never type-checked**.

Repaired with `uv pip install --python .venv/Scripts/python.exe --reinstall "mypy>=1.13"`
(now 2.3.1). The first clean run reported **93 errors in 17 files**. Most were type imprecision;
four were real defects, listed as bugs 15–18 below. Types are now a step in `verify`.

**The lesson:** "we cannot run this check here" is a statement about the environment, not a
statement about the code. It was recorded honestly and then treated as settled — which is how a
whole class of defect stayed invisible behind a green gate.


