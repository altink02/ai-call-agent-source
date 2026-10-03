# Known Issues

Every limitation of this build that I know about, stated plainly.

This file exists because three separate places in the shipped source already point at it, and a
dangling reference in a docstring is worse than no reference at all:

- `apps/api/app/db/session.py` — `create_all` on SQLite is a development-only shortcut
- `apps/api/app/db/types.py` — `Vector` on SQLite is JSON in a TEXT column, not an index
- `tests/security/test_license_gate.py` — the request schema silently ignores unknown fields

Nothing here is a surprise waiting to be discovered in production. If you find something that
belongs on this list and is not on it, that is a bug in this document.

**Last verified:** 2026-09-18 · 146 tests passing · licence gate passing · ruff clean

---

## How to read the severities

| Severity | Meaning |
|---|---|
| **Blocker** | Cannot ship commercially until resolved. |
| **High** | Will bite you in production or cost you money/time. |
| **Medium** | Real limitation, workaround exists, document it for users. |
| **Low** | Rough edge. Annoying, not dangerous. |
| **Info** | By design. Listed so nobody "fixes" it by accident. |

---

## 1. The voice stack does not run on this machine

**Severity: Info (environmental) — but read it before believing any voice claim**

This is the single most important thing on this page.

The machine this was built on:

```
CPU      Intel64 Family 6 Model 126 Stepping 5 (Core i3-1005G1) @ 1.20 GHz — 4 cores / 4 threads
RAM      7.7 GB total, 1.6–1.7 GB free
GPU      Intel(R) UHD Graphics — integrated, VRAM 0, no CUDA
Disk     66.2 GB free
Profile  HardwareProfile.CPU_ONLY
```

The master prompt's weakest hardware profile is **Profile A**. This machine is *below* Profile A.
`detect_hardware()` says so, and refuses to pretend otherwise:

```
warning: Only 4 threads and 7.7 GB RAM detected. Local LLM + STT + TTS will not run at
         conversational latency on this machine.
warning: Only 1.7 GB RAM currently free — close other applications before starting local models.
warning: GPU Intel(R) UHD Graphics is an integrated Intel adapter with no CUDA support — it
         cannot accelerate LLM/STT/TTS inference.
```

`recommended_concurrent_calls = 1`, and that is optimistic.

**Consequence:** the realtime voice pipeline (`apps/voice-worker/`) is **not built**. There is no
LiveKit server running, no model weights downloaded, and no way to measure end-to-end voice latency
here. Any latency figure in this repository is a *measurement of the text pipeline*, clearly labelled
as such — never a claim about voice.

**What would resolve it:** a machine with a CUDA GPU and ≥16 GB RAM, or an external inference host.
The code is written to scale there; it has not been *proven* there. See
[`VOICE_BENCHMARK.md`](VOICE_BENCHMARK.md) for the exact command to run once you have such a machine.

---

## 2. `dev-lite` shortcuts that must not reach production

### 2.1 SQLite schema is created with `create_all`, not migrations

**Severity: Medium (dev only)**

Referenced from `apps/api/app/db/session.py`.

On SQLite, `init_models()` calls `Base.metadata.create_all()`. That is what makes the zero-setup
promise real: clone, install, run, and there is a working database with no migration step.

On PostgreSQL, `create_all` is **refused**:

```python
raise RuntimeError(
    "Refusing to create the schema on PostgreSQL with metadata.create_all.\n"
    "This database has no alembic_version row, so it has never been migrated.\n"
    f"Run:  alembic upgrade head    (expected head revision: {head})"
)
```

That refusal is deliberate. If the application created its own tables, the operator's first
`alembic upgrade head` would abort with "relation already exists" and the database would have no
revision history — a state that is neither migrated nor un-migrated, fixable only by hand.

**Risk if ignored:** running `dev-lite` SQLite semantics against a production Postgres by editing
`is_sqlite` would produce an unmigrated production database. Do not do it.

#### 2.1.1 Column drift: repaired automatically, but the repair is a shortcut

`create_all` creates **missing tables** and does nothing whatsoever to **existing** tables. A column
added to a model therefore never reaches a database created before the change.

This was not a theoretical concern. It caused a real, silent failure: `voices.license_notes` was
missing from the reference `dev.db`, `seed_voices()` raised `no such column: voices.license_notes`,
and `main.py` catches seeding exceptions and logs them as a *warning*. The result was a system whose
model and voice catalogue were both completely empty while every health check reported success.

`init_models()` used to compare **table counts** only, which is why the drift passed. It now calls
`_reconcile_sqlite_columns()`, which:

- compares every model table against the actual SQLite schema,
- adds missing columns with `ALTER TABLE ... ADD COLUMN`, and
- logs the drift at **WARNING** level so it is visible rather than discovered later.

Limits of this repair, all of which are real:

| Limit | Consequence |
|---|---|
| SQLite cannot drop or retype a column | A renamed or narrowed column is **not** reconciled; it is reported and left alone |
| `ADD COLUMN` cannot add `NOT NULL` without a constant default | Such a column is logged as unreconciled and skipped rather than guessed at |
| The added column has no data | Defaults apply. For `license_notes` that is correct; for a column that needed backfilling it is not |
| This is a dev-lite path only | Postgres still requires a migration. A model change with no migration will reach production as a missing column |

**Risk if ignored:** on Postgres, a model change without a matching migration is still a hard
failure at query time. `alembic check` catches it in the gate — run it.

### 2.2 `Vector` on SQLite is brute-force similarity, not an index

**Severity: Medium (dev only)**

Referenced from `apps/api/app/db/types.py`.

| Backend | Storage | Search |
|---|---|---|
| PostgreSQL + pgvector | real `vector(n)` column | HNSW / IVFFlat index, `<=>` cosine operator, in-database |
| SQLite | JSON-encoded `TEXT` | computed in Python, full scan of every row |

Fine for a knowledge base of a few hundred chunks. **Not** fine for a production corpus — retrieval
cost grows linearly with chunk count and the whole vector set is loaded into process memory per
query.

**Mitigation in place:** retrieval degrades rather than crashing if the pgvector extra is not
installed (`load_dialect_impl` falls back to `Text`). **What is missing:** no warning is emitted
when this fallback happens. A Postgres deployment without `pgvector` installed silently loses index
acceleration. Tracked as §6.1 below.

### 2.3 Two different `pgvector` failure modes — one reported, one silent

**Severity: Medium**

These are easy to conflate and have different consequences:

| Failure | Detected? | Result |
|---|---|---|
| The Postgres **`vector` extension** is not installed | **Yes** — `/health` reports `pgvector MISSING (RAG will degrade)` | Reported, deployment continues |
| The **`pgvector.sqlalchemy` Python package** is not installed | **No** — silent | `Vector.load_dialect_impl` catches `ImportError` and returns `Text()` |

The extension case is handled well:

```python
has_vector = (
    await conn.execute(text("SELECT 1 FROM pg_extension WHERE extname = 'vector'"))
).scalar_one_or_none()
suffix = "pgvector ok" if has_vector else "pgvector MISSING (RAG will degrade)"
```

The Python-package case is the real gap. If `pgvector.sqlalchemy` is missing, every vector column
degrades to `Text` and similarity is computed in Python — with **no log line, no health signal, and
no warning**. On a large corpus this is a performance cliff disguised as normal operation. The code
comment says "degrade rather than crash", which is the right instinct, but degrading *silently* is
not.

**Workaround:** assert `pgvector` is importable as part of deployment validation. The container
image includes it; a manual `pip install` of the API alone may not.

**Recommended fix:** log at `WARNING` on the first fallback, and surface it in `verify_schema()` so
it appears in the same `degraded` channel as everything else.

---

## 3. Things that are simply not built yet

**Severity: High — these are gaps, not bugs**

| Component | State | Impact |
|---|---|---|
| `apps/web/` — Next.js dashboard | **Built** (11 routes; agent create/publish/delete) | See `docs/DASHBOARD.md`. Verified against the live API by `scripts/verify_dashboard.py`. No browser-interaction or accessibility testing, and the Server Action dispatch is not executed — the harness replays the action's payload instead. |
| `apps/voice-worker/` — LiveKit realtime agent | Not started | No realtime voice. Text-mode agent loop only. |
| `benchmarks/run_benchmark.py` | **Built** | Measures the text pipeline. Refuses to report a voice number. See §9. |
| `tests/voice/`, `tests/sip/`, `tests/load/` | Empty directories | The voice, telephony and load suites do not exist. Smoke, security, integration and unit suites do. |
| 176 of 215 tools | Declared, not implemented | They appear in the catalogue with `implementation=STUB`. Invoking one returns a clear "not implemented" rather than a silent success. |
| WebRTC / SIP call transport | Not wired | `/api/v1/calls/outbound` refuses with `transport_unavailable`. |
| Real local AI models | Not downloaded | Simulation providers only (`simulated: true` on every response). |

**On the 176 stubs:** the tool registry registers all 215 tools the spec names, with side-effect
classification, JSON-Schema validation and permission gates applied uniformly. 39 have real
implementations. The remaining 176 are honest placeholders. `GET /api/v1/tools` distinguishes them
via the `implementation` field, and `GET /api/v1/tools/dangerous` lists the 12 `DESTRUCTIVE` and
3 `FINANCIAL` ones regardless of implementation state — because the *classification* is correct even
where the *code* is not written.

**Resolved:** `scripts/dev.py benchmark` now runs `benchmarks/run_benchmark.py`, which measures the
text-mode turn pipeline and reports the voice prerequisites it cannot satisfy. See §9.

---

## 4. Behavioural traps that cost real debugging time

These are all *working as designed*, and all *surprising*. They are listed because each one cost me
an hour or more, and will cost you the same if you do not know.

### 4.1 Request schemas silently ignore unknown fields

**Severity: Medium** — referenced from `tests/security/test_license_gate.py`

Pydantic ignores unknown keys by default. Posting

```jsonc
{ "kind": "llm", "provider_type": "deepseek", "credentials": { "api_key": "sk-..." } }
```

does **not** produce a validation error. `credentials` is silently dropped, and the request then
fails with a confusing `409 requires an api_key` — pointing at the wrong problem entirely. The
correct shape is a top-level `api_key`.

**Impact:** a client integrating against the API can believe it sent credentials when it sent
nothing, and get an error that blames a different field.

**Recommended fix (not yet applied):** set `model_config = ConfigDict(extra="forbid")` on request
schemas so unknown fields are rejected loudly. This is a **breaking change** for any client relying
on the lenient behaviour, so it is deliberately left for a considered decision rather than smuggled
into this build. See [`DECISIONS.md`](DECISIONS.md).

### 4.2 Malformed `X-Tenant-Id` was a 500

**Severity: Fixed** — recorded for context

A non-UUID `X-Tenant-Id` header raised an unhandled `ValueError` from `uuid.UUID(...)` and returned
HTTP 500. A malformed *client* header must never be a server error. Now returns `400 bad_request`.

### 4.3 `X-Tenant-Id` naming a non-existent tenant was a 400

**Severity: Fixed** — recorded for context

It returned `400 "select a tenant with the X-Tenant-Id header"`, which is wrong twice: the header
*was* present, and the problem is that the tenant does not exist. Now returns
`404 no tenant with id <id>`, which also stops the error message from confirming nothing about
which tenant IDs are valid.

### 4.4 `StringEnum` in migrations must not import application enums

**Severity: Info (contributor trap)**

`StringEnum.enum_cls` is optional *specifically* so that a migration never imports an application
enum. If a migration imports `app.models.something.SomeEnum` and that enum is later renamed or
deleted, an old migration that ran fine at release time will crash on a fresh database a year later.
Migrations must be self-contained snapshots, not references to current code.

### 4.5 Alembic `post_write_hooks` cannot resolve `ruff`

**Severity: Low (contributor trap)**

`[post_write_hooks]` was configured to run `ruff format` on new migrations. It failed with
`Could not find entrypoint console_scripts.ruff` — the PyPI `ruff` package exposes no
`console_scripts` entrypoint that Alembic can resolve. Worse, `alembic revision` exited **1** even
though the migration file was written correctly.

Removed. `apps/api/alembic/versions/` is excluded from ruff instead, because generated code is not
hand-written code and formatting it fights the generator.

### 4.6 Autogenerate against a populated database produces an empty migration

**Severity: Info (contributor trap)**

`alembic revision --autogenerate` against `data/dev.db` — which already has tables from the app's
own `create_all` — produces a migration containing **one column and no tables**, and exits 0.

`scripts/dev.py migration` now always autogenerates against a throwaway empty database
(`data/_autogen_scratch.db`). Do not run autogenerate by hand against a live dev database.

---

### 4.7 `cpu_cores` reported the logical count as physical

**Severity: Fixed** — recorded for context, and because the first test written for it did not work

`detect_hardware()` assigned `cpu_cores = os.cpu_count()`, which is the **logical** processor count.
On this 2-core / 4-thread CPU that reported **4 physical cores** — a 2x overstatement of the
machine's capacity, in a figure shown to operators and used for capacity planning.

The branch that was supposed to correct it made things worse by being misleading:

```python
# os.cpu_count() reports logical CPUs; try to recover the physical core count on Windows.
if sys.platform == "win32":
    cores = int(os.environ.get("NUMBER_OF_PROCESSORS", report.cpu_cores))
    report.cpu_threads = cores  # already correct — a no-op
```

The comment claims it recovers physical cores. It does not: it reassigns `cpu_threads`, which was
already right, and `NUMBER_OF_PROCESSORS` is the logical count anyway.

Now probed properly, with an explicit `cpu_cores_exact` flag and a warning when the count is
inexact:

```
cores: 4 threads: 4 exact: False
  warn: Physical core count could not be determined; 4 is the logical processor count and
        overstates the machine. Install psutil for an exact figure.
```

**The interesting part is the testing.** The obvious regression test — `cpu_cores <= cpu_threads` —
does **not** catch it, because the buggy code set both to 4. An end-to-end test cannot catch it
either, since it only observes whatever the probe returns on the host. I wrote an end-to-end test,
reintroduced the bug, and watched it pass.

The test that works injects a known probe result and asserts propagation
(`tests/unit/test_hardware.py`). That works because the defect was in the **caller** — the probe was
never wrong, it was never asked.

## 5. Operational gaps

### 5.1 No rate limiting on authentication endpoints

**Severity: High before public exposure**

`POST /api/v1/auth/login` has no attempt throttling and no account lockout. Argon2id makes offline
cracking expensive, but nothing slows an online password-spray. There is also no CAPTCHA and no
IP-level throttle.

**Before exposing this to the internet:** put a reverse proxy in front of it with rate limiting on
`/api/v1/auth/*`, or implement a login-attempt counter. Do not expose `/auth/login` directly.

### 5.2 No TLS termination in the compose stack

**Severity: High before public exposure**

`infra/docker/docker-compose.yml` serves plain HTTP. TLS is expected to be terminated by a reverse
proxy (nginx, Caddy, Traefik) in front of it. See [`DEPLOYMENT.md`](DEPLOYMENT.md) §TLS.

### 5.3 `SECRET_KEY` and `SECRETS_ENCRYPTION_KEY` are not auto-generated

**Severity: High**

Both must be set explicitly. The application refuses to start with a known-default value, which is
correct — but it means a first-time deployer hits a startup error rather than a working system. See
[`DEPLOYMENT.md`](DEPLOYMENT.md) for the exact `openssl` commands.

**Not yet implemented:** automatic key rotation. `SECRETS_ENCRYPTION_KEY` uses a `v1:` version
prefix specifically so rotation can be added without a migration, but no rotation tooling exists.

### 5.4 Retention purge deletes the audio reference, not necessarily the blob

**Severity: Medium**

The retention worker tombstones call audio (sets a deleted-at marker) and records the purge in the
audit log. If you are storing audio on an external object store, the purge removes the *reference*;
reclaiming the actual bytes depends on your object store's lifecycle policy.

**Action required by the operator:** configure a bucket lifecycle rule matching your retention
window, or the tombstone will accumulate orphaned blobs.

### 5.5 Webhook delivery requires an explicit allowlist

**Severity: Info (by design)**

Webhook targets are validated against an `allowed_hosts` allowlist to prevent SSRF. If the allowlist
is empty, **all** deliveries are refused rather than defaulting to permissive. This is intentional:
a webhook system that defaults to "send anywhere" is an SSRF primitive with a friendly name.

**Consequence:** webhooks silently do nothing until an operator configures hosts. The refusal is
logged, but not surfaced in the dashboard: `/system` shows the feature flags and the audit trail,
and there is no dedicated panel for "webhooks are being refused". An operator has to read the log.

---

## 6. Correctness gaps in implemented code

### 6.1 `POST /api/v1/system/superadmin/tenants` — no email delivery

**Severity: Medium**

Creating a tenant invites the owner by creating an invite token. **No email is sent** — there is no
mail provider configured. The invite token is returned in the API response for the operator to
deliver out-of-band.

This is honest but not finished. A real deployment needs SMTP or an email API, configured the same
way providers are.

### 6.2 Percentile latency with zero samples reports `null`, not `0`

**Severity: Info (by design)**

`GET /api/v1/calls/metrics/latency` returns `null` for p50/p90/p95/p99 when no calls have been
recorded. It does **not** return `0`. A percentile with no samples is undefined, and reporting `0`
would look like an excellent result. Consumers must handle `null`.

### 6.3 Evaluation scores are heuristic, not model-graded

**Severity: Medium**

`app/services/evaluation.py` scores scenarios with rule-based checks (expected phrases present,
forbidden phrases absent, tool calls made, compliance respected). Hard failures score `0.0`, soft
failures `0.5`.

This is deterministic and cheap, and it cannot be gamed by a persuasive model — but it also cannot
judge whether an answer was *helpful*, only whether it hit the checkpoints. A model-graded judge is
the natural upgrade and is not implemented.

### 6.4 Cross-tenant isolation is not tested for telephony resources

**Severity: Low**

`tests/security/test_cross_tenant.py` onboards a second organisation **through the live onboarding
flow** and covers eight resource types: agents, contacts, knowledge bases, campaigns, providers,
webhooks, DNC entries and leads. For each it asserts four things — tenant B can read its own data
(the control that keeps the suite from passing vacuously), tenant A cannot read it by id, it does
not appear in tenant A's listings, and tenant A cannot mutate it and leave it unchanged.

That coverage was proven non-vacuous by deleting the tenant filter from `_load_contact` and
re-running: the read and write isolation tests both failed. The listing test did not, because
`list_contacts` has its own filter — which is why the three checks are separate assertions.

**What is still missing:** trunks, phone numbers and routing rules are not in the matrix. The
isolation mechanism is shared (tenant-scoped query filters), so a systemic failure would likely
surface elsewhere first — but "likely" is not "proven".

### 6.5 There is no `GET /api/v1/providers/{id}`

**Severity: Low**

The providers router exposes list, `POST`, `PATCH /{id}`, `DELETE /{id}` and `POST /{id}/test`, but
no read-by-id. `GET /api/v1/providers/{id}` returns **405 Method Not Allowed** — the path matches
the PATCH/DELETE routes, so it is not a 404 and the response is misleading rather than merely
absent.

Consequences: the dashboard cannot offer a provider detail page, and a client holding an id must
fetch the list and filter. Found by the cross-tenant fixture, which assumed a read-by-id existed
for every resource and got a 405.

Every other resource in the isolation matrix has a read-by-id, so this is an inconsistency rather
than a deliberate design. Either add the route or document that the list is the read path.

---

## 7. Environment and sandbox notes

### 7.1 `uv` cache writes are denied in this sandbox

**Severity: Low (build environment only)**

```
error: Failed to initialize cache at .uv-cache
  Caused by: Access is denied (os error 5)
```

`uv pip install --python .venv/Scripts/python.exe` works and is what `scripts/dev.py setup` uses.
Only the cache initialisation fails. Workaround: set `UV_CACHE_DIR` to a writable path, or let
`dev.py` fall back to `pip`.

### 7.2 `make` is not installed on Windows

**Severity: Info**

`Makefile` exists and works where `make` is available, but every target is a thin wrapper around
`scripts/dev.py`, which is the single implementation. On Windows, call `python scripts/dev.py <task>`
directly.

### 7.3 `mypy` was corrupt and the codebase went untype-checked — **fixed**

**Severity: was Medium, now closed**

mypy is declared in `[dependency-groups] dev`, configured under `[tool.mypy]`, and invoked by
`scripts/dev.py typecheck`. The installed copy in `.venv` was corrupt — the package payload had
landed but there was no `__init__.py`, no `__main__.py`, no `.dist-info` and no console script:

```
$ python -m mypy apps/api/app
No module named mypy.__main__; 'mypy' is a package and cannot be directly executed
```

It was excluded from `verify` on the sound grounds that a gate which cannot run would either break
the build or force `--ignore-errors`. The cost of that decision was that **the codebase had never
been type-checked at all** — recorded as a gap, then treated as settled.

Repaired with:

```bash
uv pip install --python .venv/Scripts/python.exe --reinstall "mypy>=1.13"
```

The first clean run reported **93 errors in 17 files**. Most were type imprecision around
`Principal.tenant_id`, which is `UUID | None` because a principal genuinely exists *before* a tenant
is selected — while every handler annotated `TenantPrincipal` runs only after `require_tenant` has
refused the request if no tenant is present. One documented `cast` in `require_tenant`, plus a
`TenantScoped` subclass declaring the narrowed type, removed 61 of them without touching a single
call site.

Four were **real defects** (bugs 15–18 in `TEST_REPORT.md`): a 500 on every call to
`GET /providers/models/{model_key}`, a `warnings` key that did not exist while two consumers read
it, writes to two `Webhook` columns that do not exist, and a call passing a keyword the callee does
not accept.

`mypy` is now a step in `scripts/dev.py verify`.

### 7.4 Test suite emits three warnings

**Severity: Low**

| Warning | Source | Assessment |
|---|---|---|
| `StarletteDeprecationWarning: Using httpx with starlette.testclient is deprecated` | FastAPI/Starlette internals | Upstream. Not actionable until `httpx2` is standard. |
| `DeprecationWarning: The anyio.abc.BlockingPortal alias is deprecated` | Starlette internals | Upstream. |
| `InsecureKeyLengthWarning: The HMAC key is 30 bytes long` | **This test's own fixture** | A test signs a token with a deliberately short key to prove tampering is rejected. The warning is correct and the test is correct. |

---

## 8. Deliberate non-issues

Listed so nobody "fixes" them.

**`UP042` is ignored for 23 enums.** Ruff proposes replacing `class X(str, enum.Enum)` with
`enum.StrEnum`. That is *not* a pure refactor: `StrEnum` changes `str(member)` semantics, which
would alter JSON serialisation, log output and audit records. Ignored with a comment in
`pyproject.toml`.

**Seven models are refused by the licence gate, and two of them are not licence problems.**
`kokoro-82m` is Apache-2.0 — it is rejected on *capability* (no German or Albanian voice). The gate
distinguishes `MUST_BE_LICENCE_BLOCKED` from `MUST_BE_DENYLISTED` for exactly this reason. Collapsing
the two would misreport a capability decision as a legal one. See
[`THIRD_PARTY_LICENSE_AUDIT.md`](THIRD_PARTY_LICENSE_AUDIT.md).

**`/health` and `/version` are public.** They leak no tenant data by construction, and a health check
that requires credentials is useless to a load balancer. A test asserts the *contract* — that no
tenant data appears — rather than asserting authentication. `/system/hardware` and `/system/roles`
are a different matter: they disclose host specifications and the full permission matrix, and they
now require authentication.

**Fernet, not AES-GCM, for credential encryption.** Fernet is authenticated, versioned and hard to
misuse. Rolling custom AES-GCM with a hand-managed nonce is how credential stores get broken.

---

## 9. Benchmarking: what is measured and what is not

**Severity: Info — but read it before quoting any latency number**

`python scripts/dev.py benchmark` runs `benchmarks/run_benchmark.py`. It measures the **text-mode
agent turn pipeline** — prompt assembly, provider routing, the tool loop, persistence — and writes
`docs/BENCHMARK_RESULTS.md`.

**Measured on this machine:** the text-mode turn stage runs at roughly **p50 ≈ 250 ms,
p95 ≈ 270–290 ms** across runs, comfortably inside the platform's own 1500 ms conversational
threshold — for the *text* pipeline.

**The exact figures are deliberately not repeated here.** They change every run, so any number
written into a hand-maintained document goes stale immediately. The authoritative, machine-generated
numbers live in [`BENCHMARK_RESULTS.md`](BENCHMARK_RESULTS.md). Re-run `python scripts/dev.py
benchmark --write` to refresh them.

It is **not** a voice latency figure and must never be quoted as one.

**Not measured: anything to do with voice.** The benchmark checks five prerequisites and reports
each one rather than assuming:

```
[MISS] CUDA-capable GPU             1 GPU(s) detected, none usable for inference
[MISS] >= 16 GB RAM                 7.7 GB detected
[MISS] Model weights downloaded     no weights under data/benchmark-models/
[MISS] LiveKit configured           LIVEKIT_URL / LIVEKIT_API_KEY unset
[MISS] Voice worker implemented     scaffold only — 6 Python file(s), all empty
```

5 of 5 unsatisfied, so no voice number is produced. The script reports the gap instead of inventing
a figure — see [`VOICE_BENCHMARK.md`](VOICE_BENCHMARK.md) for the procedure once the hardware exists.

### 9.1 `apps/voice-worker` is scaffolded, not empty — and that caused a bug

Worth recording, because it produced a **false positive in the first version of the benchmark**.

`apps/voice-worker/` contains 7 files: a `pyproject.toml` declaring the intended dependencies
(`livekit`, `livekit-agents`, `faster-whisper`, `onnxruntime`) and **six `__init__.py` files, all
0 bytes**. The package structure is real; the implementation is not.

The original check was `any(rglob("*.py"))`, which counted those empty stubs and reported
"Voice worker implemented: present" — a prerequisite shown as satisfied when no code exists. Fixed
by requiring non-empty files, and locked in by
`tests/unit/test_benchmark.py::test_scaffold_only_worker_is_not_an_implementation`.

**The general lesson:** "the file exists" is not "the feature exists". Directory-existence checks
are a common source of false confidence in exactly this kind of readiness report.

---

## Summary table

| # | Issue | Severity | Owner |
|---|---|---|---|
| 1 | Voice stack cannot run here (hardware) | Info | Environment |
| 2.1 | `create_all` on SQLite only | Medium | Dev-only, enforced |
| 2.2 | Vector search is brute force on SQLite | Medium | Dev-only |
| 2.3 | Missing `pgvector.sqlalchemy` degrades silently (the extension case *is* reported) | Medium | Code |
| 2.1.1 | Column drift is auto-repaired on SQLite only; Postgres still needs a migration — **mitigated** | Low | Dev-only, enforced |
| 3 | Voice-worker not built | High | Code |
| 3 | 176/215 tools are stubs | High | Code |
| 4.1 | Unknown request fields silently ignored | Medium | Code |
| 4.7 | `cpu_cores` reported logical as physical — **fixed** | Fixed | Code + test |
| 7.3 | mypy corrupt → codebase never type-checked — **fixed** | Fixed | Environment |
| 9.1 | Voice-worker scaffold caused a readiness false positive — **fixed** | Fixed | Code + test |
| 12 | Model fit check reported every model as fitting — **fixed** | Fixed | Code + test |
| 13 | Column drift left the catalogue empty while health reported OK — **fixed** | Fixed | Code + test |
| 5.1 | No login rate limiting | High | Ops / code |
| 5.2 | No TLS in compose | High | Ops |
| 5.3 | No key rotation | Medium | Code |
| 5.4 | Audio blob lifecycle is operator's job | Medium | Ops |
| 6.1 | No email delivery for invites | Medium | Code |
| 6.3 | Evaluation is rule-based, not model-graded | Medium | Code |
| 6.4 | Cross-tenant isolation untested for telephony resources (trunks, numbers, routing) | Low | Tests |
| 6.5 | No `GET /providers/{id}` — returns 405, not 404 | Low | Code |
| 14 | `POST /contacts` returned 500 after committing — **fixed** | Fixed | Code + test |

---

*This document is part of the deliverable, not an afterthought. If a claim elsewhere in this
repository conflicts with something here, this file is right and the other file has a bug.*
