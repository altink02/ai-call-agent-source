# HANDOVER.md — historical snapshot (superseded)

> **The current handover is [`docs/HANDOVER.md`](docs/HANDOVER.md)** (Phase 1,
> 2026-12-21). Read `docs/OWNER_REQUIREMENTS.md` → `docs/IMPLEMENTATION_PLAN.md`
> → `docs/HANDOVER.md` first. This file is kept for its engineering notes and
> traps (§5) — its test counts and "what is not done" list are stale.

# HANDOVER.md — start here

> **Read this file first.** It exists so that a new engineer — or a new AI assistant with no memory of
> the previous sessions — can understand exactly where this project stands within a few minutes,
> without re-deriving anything or, worse, re-doing work that is already done.
>
> **Written:** 2026-09-18 · **Last verified by running:** `scripts/dev.py verify` → `VERIFY PASSED`

---

## 0. The 60-second version

**What this is:** a self-hosted, multi-tenant, multilingual (German / Albanian / English) AI
phone-agent platform. FastAPI backend + Next.js dashboard. Designed to run on your own hardware with
**zero paid AI APIs** by default.

**Where it stands:** the backend is real, tested and honest. The dashboard is built and verified
against the live API. The **voice runtime does not exist**, and this specific machine **cannot** run
the voice models regardless of how good the code is.

**The single most important thing to understand:** almost all of the project's remaining risk lives
in the voice path, and *none of it has been exercised*. Everything voice-adjacent in this repo is
**designed, not demonstrated**. Do not read a green test suite as "the phone system works".

**Do not start by rewriting anything.** The parts that are hard to retrofit (the provider interface,
the router, the compliance precedence, the turn-detection layering, the licence gate) are already
built and tested. Read §3 before touching them.

---

## 1. Where to look, in order

### Published locations

| What | Where |
|---|---|
| **Public portfolio repo** (case study, screenshots, demo page) | https://github.com/altink02/ai-call-agent |
| **Live demo page** (GitHub Pages) | https://altink02.github.io/ai-call-agent/ |
| **Private source repo** (this codebase) | https://github.com/altink02/ai-call-agent-source |

The public repo is a **case study only** — it holds no source code. It is the counterpart of the
private one, following the same split used for this account's other projects (a public
`<project>` repo plus a private `<project>-source` repo). Screenshots in it are regenerated with
`python scripts/capture_demo.py`, which never touches `data/dev.db`.

### Documents

| # | File | Why you open it |
|---|---|---|
| 1 | **`HANDOVER.md`** | This file. Orientation + what is left undone. |
| 2 | **`README.md`** | The honest capability table — what works, what does not, and why. |
| 3 | **`docs/IMPLEMENTATION_STATUS.md`** | Per-subsystem state, each claim tied to how it was measured. |
| 4 | **`docs/KNOWN_ISSUES.md`** | Every limitation, named. Read before believing anything works. |
| 5 | **`PROJECT_MEMORY.md`** | Hardware reality, decisions, and *why* they were made. |
| 6 | **`docs/SPEC.md`** | 3228 lines — the original master requirements prompt. The source of truth. |
| 7 | `docs/ARCHITECTURE_DECISION_RECORD.md` | Why the stack is what it is. |
| 8 | `docs/TEST_REPORT.md` | What the 146 tests actually assert. |
| 9 | `docs/DASHBOARD.md` | The frontend, including precisely what is *not* verified. |

**Verify the state yourself before trusting this document:**

```bash
python scripts/dev.py verify      # licence gate -> lint -> types -> tests. Must print VERIFY PASSED.
```

If that does not print `VERIFY PASSED`, something has drifted since this file was written, and
finding out what is your first job.

---

## 2. Verified state at handover

Every number below was produced by **running code**, not by reading it.

| Metric | Value | How measured |
|---|---|---|
| Tests | **146 passed, 0 failed, 0 skipped** | `pytest tests -m "not voice and not sip and not gpu and not load"` |
| Verify gate | **PASSED** (licence · lint · types · tests) | `scripts/dev.py verify` |
| Types | **clean, 95 source files** | `mypy apps/api/app packages/provider-sdk packages/tool-sdk` |
| Lint | clean | `ruff check .` |
| API operations | **173** across **135** paths | `app.openapi()["paths"]` |
| Tools registered | **215** — **39 implemented**, **176 stubs** | `registry_stats()` |
| Evaluation scenarios | **40** (20 DE · 10 SQ · 10 EN) | `len(ALL_SCENARIOS)` |
| Dashboard routes | **11**, EN/DE/SQ | `scripts/verify_dashboard.py` |
| Hardware profile | `CPU_ONLY` — below the spec's Profile A | `detect_hardware()` |

> **Note on the pytest exit code.** On this Windows machine the sandbox's bulk-delete guard intercepts
> the run as pytest tears down its temp directory, so **pytest reports a non-zero exit code even when
> every test passes**. `dev.py verify` now cross-checks pytest's own `--junit-xml` report before
> believing the exit code (`_verify_step_result()` in `scripts/dev.py`). If you run pytest by hand and
> see `exit=1` alongside 146 dots and no `F`, that is this, not a failure. **Check the dots, not the
> exit code.**

---

## 3. What is done — and safe to build on

These are implemented, wired, and covered by tests. Do not rewrite them; extend them.

### 3.1 Backend core — solid

- FastAPI app, **12 routers**, 173 operations. Dialect-portable DB layer (SQLite in dev, Postgres
  intended). Alembic migrations proven by execution: `upgrade head` → 65 tables, `alembic check` →
  no drift, `downgrade base` → clean, re-upgrade → identical schema. Locked in by 5 tests.
- Auth: Argon2id, JWT access + refresh, password change. API keys are hashed and **never echoed**.
- Multi-tenancy: 8 roles, `Principal` / `TenantScoped` / `require_tenant`. Cross-tenant isolation is
  proven by a test that onboards a **real second organisation**, invites, accepts, logs in as it, and
  fails to see the first tenant's data — across 8 resource types.
- Audit logging. Health endpoints that report `degraded` **with reasons** rather than lying.
- Envelope encryption for provider credentials, tested at rest.

### 3.2 Provider layer — complete, with simulated bodies

The abstraction is finished: `ProviderRouter`, fallback chains, per-model licence gating,
credential decryption, health caching, and error classification (`ProviderLicenceRefused` /
`ProviderAuthError` are non-retryable **by design**).

**What is missing is model weights, not code.** LLM/STT/TTS/VAD/embeddings are registered with
simulated implementations that stamp `simulated: true` on their output. Swapping `ScriptedLLM` for a
real local Qwen3 runtime is a **provider registration, not a rewrite**.

### 3.3 Agent runtime — works in text

The full turn pipeline: prompt building + versioning, **untrusted-data wrapping**
(`<<<UNTRUSTED_DATA>>>`), and **layered end-of-turn detection** — frame VAD, adaptive pause timing
(the spec explicitly forbade a fixed 2 s), a semantic/punctuation heuristic, and a contextual
override so trailing connectives (*"und"*, *"dhe"*, *"and"*) suppress end-of-utterance even after a
pause. Agent lifecycle: create → configure → publish → version → rollback.

### 3.4 Compliance — enforced, not requested

DNC list, calling hours, consent records, AI disclosure, refusal **precedence**. The precedence test
matters: a DNC number must be refused *for being on the DNC list*, not for a missing transport —
otherwise compliance silently depends on infrastructure state.

### 3.5 The licence gate

`scripts/licence_gate.py`, wired into CI and into `verify`. It caught real drift on its first run and
then caught a conceptual error in its own logic, where capability rejection had been conflated with
licence rejection. A gate that only ever passes is decoration.

### 3.6 Background worker

Durable queue with **atomic claim** (conditional `UPDATE`, exactly-once, tested), webhook delivery
with HMAC signing, 6-step retry backoff (monotonicity tested), replay rejection, SSRF allowlist
(parametrised matrix), retention purge, stale-call reaper, idempotent periodic rescheduling.
Verified by running `worker --once` twice: the second run created 0 duplicates and ran 0 jobs.

### 3.7 Dashboard (Next.js 16 / React 19 / TS / Tailwind v4)

11 routes. Agent **create / publish / delete** work end-to-end via Server Actions.
`scripts/verify_dashboard.py` drives all authenticated routes against a live API and asserts HTTP
200, the shell rendered, a page-specific marker, and no error digest — plus that an unauthenticated
request redirects to `/login`.

---

## 4. WHAT IS NOT DONE — read this carefully

Ordered by how much it matters. Nothing here is hidden; the point of this section is that you should
not have to discover it.

### 4.1 The voice runtime does not exist — **the largest gap by far**

`apps/voice-worker/` is **scaffolded only**: a `pyproject.toml` declaring intended dependencies plus
six **0-byte** package stubs. There is no realtime pipeline, no streaming audio I/O, no barge-in, no
jitter buffer. It has never been run.

**It cannot be built or tested on this machine.** The measured hardware:

```
CPU   Intel Core i3-1005G1 — 2 physical cores / 4 threads @ 1.20 GHz
GPU   Intel UHD — integrated, no CUDA, 0 GB VRAM
RAM   7.7 GB total, ~1.6 GB free
```

LiveKit + Postgres + a local LLM + Whisper + TTS simultaneously on this box will not produce a
conversational response. **This is a hardware limit, not a code-quality limit.** No amount of work in
this repository changes it.

### 4.2 176 of 215 tools are declared stubs

The registry, permission gating and argument validation are done and tested. The **bodies** of 176
tools are not written. The dashboard surfaces this split as a headline statistic so it is visible
rather than implied. If you implement tools, read §5.1 first — there is a trap here.

### 4.3 Empty test directories

`tests/voice/`, `tests/sip/`, `tests/load/` exist and are **empty**. The 40 evaluation scenarios in
`app/services/evaluation.py` are **defined but have no runner that executes the voice path**.

### 4.4 Telephony is API-only

Trunks, numbers, routing rules, dial-plan preview, phone normalisation: all implemented and modelled.
The **SIP gateway container config is written but has never been started**. There is no SIPp suite.
Real PSTN calls are impossible here.

### 4.5 Knowledge / RAG: one implementation is unbenchmarked

SQLite brute-force retrieval works. The **pgvector + HNSW path is written but never benchmarked** —
there is no Postgres on this machine.

### 4.6 Smaller, named gaps

- **Email delivery for invites** — not implemented; invite tokens are returned in the API response.
- **Dashboard write flows** — agent create/publish/delete exist. **Editing** an existing agent's
  config, editing a provider, resolving a knowledge gap, and creating contacts are still API-only.
- **`ToolInvocation` is never persisted** — the table exists but nothing writes to it. This is an
  **observability gap**: tool calls inside a conversation leave no durable trace.
- **`AgentSession.summary()` is never called**, so `disclosures_played` never reaches the database.
  AI-disclosure text is *played* correctly, but the record that it was played is not persisted.
- **Cross-tenant tests do not cover telephony resources** (trunks, numbers, routing rules). 8 other
  resource types are covered.
- **No browser-interaction testing.** The sign-in form, language switcher and create-agent form are
  rendered but never clicked. No visual regression, no accessibility audit.
- **Server Action dispatch is reviewed, not executed.** Next's action wire protocol is internal and
  undocumented; testing it couples the suite to a format that changes between major versions. Phase 2
  of `verify_dashboard.py` replays the action's *payload* against the API instead. The residual risk
  is narrow — a form field name not matching what the action reads.
- **Docker images have never been built** (Docker is present but unused here).

---

## 5. Traps — things that will cost you hours if you do not know them

These are all real mistakes made during this build. Each one is cheap to avoid and expensive to
discover.

### 5.1 The `ToolContext.services` trap (this one is severe)

Tools reach their dependencies through **`ToolContext.services: dict[str, Any]`** — keys like
`dnc_checker`, `opt_out_writer`, `event_recorder`, `timezone`, `lead_creator`, `ticket_creator`,
`messaging_provider`, `retriever`, `storage_provider`, `http_allowlist`, `transfer_rules`,
`staff_directory`, `locations`, `holidays`, `business_hours`.

**If you construct an `AgentSession` without passing `tool_services=`, every service-dependent tool
degrades — silently.** This was a real bug: `ToolContext.services` was `{}` at both construction
sites. Consequences:

- `check_do_not_call` was **fail-open** (missing checker meant "not on the list").
- `save_opt_out` was a **no-op that claimed success** — it told the caller *"Ich habe vermerkt, dass
  Sie nicht mehr kontaktiert werden möchten"* and wrote nothing. That is a false statement to a
  consumer and a **GDPR Art. 21 violation**.

**Always** pass services built by `build_tool_services(db, tenant_id, ...)` from
`app/services/tool_services.py`. There are three construction sites; the `call_service` one must
attach `call_id` **after** `flush()`, because the id does not exist until then.

**Rule for new tools:** a tool that claims success without doing I/O must set `simulated=True`.
Never return `ok=True` for work you did not perform. The `_record()` helper in `tool_catalogue.py`
exists to make the honest path the easy path — use it.

### 5.2 SQLAlchemy silently accepts unmapped attribute writes

`webhook.last_test_ok = True` on a column that does not exist **does not raise**. SQLAlchemy treats
it as a plain instance attribute and it vanishes at the end of the request. This shipped a broken
endpoint behind a green test suite. If a write matters, assert it persisted.

### 5.3 `lazy="selectin"` is not populated on Python-constructed objects

`POST /contacts` returned 500 **after committing** — `model_validate()` on a freshly constructed
object whose relationship had never been loaded. Fix: `await db.refresh(obj, ["tags"])`, or return
through a helper that re-reads. "It works in a GET" does not mean it works in a POST.

### 5.4 A checker that cannot fail is decoration

Two of the defects fixed in the most recent session were **in the verification tooling itself**, not
the product. `verify` was green the whole time. When you add or repair a check, **reintroduce the bug
it is meant to catch and confirm the check fails.** This was done for the licence gate, for the
cross-tenant tests, for the type-checker bugs, and for the new junit-based test verdict.

### 5.5 Backups must be verified *before* you patch

`contacts.py` is **untracked in git**. A `cp` backup was taken *after* patching, which silently
"restored" the bug and cost a full debugging cycle. Verify a backup with `diff -q` **before** you
edit, not after.

### 5.6 Scripted edits land in the wrong place

A `str.replace` inserted a module-level import **inside a function body** twice, producing
`Unexpected indent`. After any scripted edit run:

```bash
python -c "import ast; ast.parse(open('path/to/file.py',encoding='utf-8').read())"
```

### 5.7 `mypy` was corrupt for an entire phase, and the codebase was never type-checked

The declared, configured, invoked `mypy` had a corrupt install in `.venv` (payload present, no
`__init__.py` / `__main__.py` / `.dist-info`). It was excluded from `verify` on sound-sounding
reasoning and recorded as an honest gap — so nobody noticed **the code had never been type-checked**.
The first clean run found **93 errors, 4 of them real bugs**, including a `500` on an endpoint that
had been broken the whole time.

**The lesson is not "run mypy".** It is that *"we cannot run this check here"* is a statement about
the **environment**, not about the **code** — and it must not be treated as settled without a
repair attempt. Fix was `uv pip install --reinstall "mypy>=1.13"`.

### 5.8 `Principal.tenant_id` is `UUID | None`

A principal genuinely exists before a tenant is selected, so the type is optional even though every
`require_tenant`-guarded handler has one. **Do not** paper over this with 60 mechanical edits. Use the
existing `TenantScoped` narrowing subclass in `app/api/deps.py`. Both properties re-check at runtime,
so a mistake surfaces as `TenantRequired`, never `AttributeError`.

---

## 6. How to work on this repo — conventions that are load-bearing

### 6.1 Verify before you claim

```bash
python scripts/dev.py verify     # the gate. Must print VERIFY PASSED.
python scripts/dev.py test       # tests only
python scripts/dev.py typecheck  # mypy only
python scripts/dev.py lint       # ruff
```

`verify` runs **licence gate → lint → types → tests**. It must be green before you call anything done.

### 6.2 The house style, which is really a house rule

This codebase writes **honest software**. Concretely, and non-negotiable:

- Simulated providers stamp `simulated: true`. Undefined percentiles are `null`, **not `0`**.
  Health reports `degraded` **with reasons**.
- A tool that cannot do its job returns **`ok=False`** and says so out loud. It never claims success.
- Documentation states what is **not** verified as prominently as what is.
- Comments explain **why**, not what. The existing comments are unusually opinionated on purpose —
  they record rejected alternatives so a future reader does not re-litigate them.

If you add a feature that cannot be tested here, **say so in `docs/KNOWN_ISSUES.md`**, with the exact
command a user *with* the right hardware should run to verify it. That pattern is used throughout and
it is the reason this project can be trusted at all.

### 6.3 Tests are named as sentences

`test_a_do_not_call_number_is_refused_for_being_on_the_list_not_for_a_missing_transport`. A failing
test name should read as the broken requirement. Follow this.

### 6.4 Python

- Python **3.13**, `uv` for dependency management. `.venv` at the repo root.
- Ruff for lint **and** format. `ruff format` before committing — CI checks it.
- mypy is **strict-ish and must stay clean**. It found real bugs; treat it as a tool, not a formality.

### 6.5 Frontend

- Next.js **16** (App Router), React 19, TypeScript, Tailwind **v4**. `pnpm` or `npm`.
- **Dark-first by design** — not `prefers-color-scheme`. Rationale is in `globals.css`. Colours are
  **semantic tokens**, never raw hex at the call site. Every pairing meets WCAG AA.
- Server Actions live in `app/actions/` and return a `{error, fieldErrors}` state. They **never
  redirect on failure**.
- All three locales (**EN / DE / SQ**) must be updated together in `lib/dictionaries.ts`.
  `python -c` one-liner to check parity: every key must appear exactly three times.

### 6.6 Regenerating the screenshots

The README and the public demo page show screenshots of the running console. Regenerate them with:

```bash
python scripts/capture_demo.py
```

It orchestrates the whole pipeline: creates a **scratch** database (never `data/dev.db`), starts an
API against it, seeds realistic content over the public HTTP API, starts the console, signs in
through the **real login form** with a real browser, captures nine pages, then tears everything down
and deletes the scratch database.

Three things about it are load-bearing, and worth preserving if you change it:

1. **It signs in through the form, not by forging cookies.** The first version hand-built the session
   cookies, which bypassed the very code path a screenshot ought to prove works — and it silently
   photographed nine login redirects, all exactly 50.6 KB. If you ever see every screenshot the same
   size, that is what happened.
2. **It asserts a marker on every page** and fails if the page rendered an error screen, redirected
   to `/login`, or lacked the expected text. A screenshot harness that cannot fail is a screenshot
   harness that will ship a picture of a stack trace.
3. **It discovers Node rather than pinning it.** `find_node()` resolves the newest managed runtime
   and falls back to `PATH`. A hardcoded `versions/22.22.2-2/node.exe` broke the moment the managed
   runtime moved to `22.22.2-3`.

---

## 7. If you are an AI assistant picking this up

Read this file, then `README.md`, then `docs/KNOWN_ISSUES.md`. Then:

1. **Run `python scripts/dev.py verify` first.** Establish the true baseline before changing
   anything. If it is not green, fixing that is your task.
2. **Do not re-litigate settled decisions.** `PROJECT_MEMORY.md` and
   `docs/ARCHITECTURE_DECISION_RECORD.md` record them with reasons. If you think one is wrong, say so
   with evidence — do not silently reverse it.
3. **Do not claim anything you have not run.** The previous sessions were meticulous about this and
   it is the project's most valuable property. If you did not execute it, write *"reviewed, not
   executed"*. Vague optimism is worse than a named gap.
4. **If a check cannot run, say which check, why, and what command would run it** on adequate
   hardware. Then try to repair it anyway — see §5.7.
5. **Pick from §4**, highest item first, unless the user directs otherwise. §4.1 (the voice worker)
   is the largest gap but **cannot be done on this machine** — do not start it without a machine that
   can run it, or you will write unverifiable code, which this project explicitly refuses to do.
6. **When you finish, update this file and `docs/IMPLEMENTATION_STATUS.md`.** A stale handover is
   worse than none.

### Practical next candidates (in order)

| # | Task | Feasible here? |
|---|---|---|
| 1 | Persist `ToolInvocation` rows — close the observability gap (§4.6) | **Yes** |
| 2 | Call `AgentSession.summary()` so `disclosures_played` is stored (§4.6) | **Yes** |
| 3 | Extend the cross-tenant matrix to telephony resources (§4.6) | **Yes** |
| 4 | Dashboard: edit agent config / edit provider / create contact (§4.6) | **Yes** |
| 5 | Implement more of the 176 stub tools (§4.2) — mind §5.1 | **Yes** |
| 6 | Run the pgvector/HNSW path and benchmark it (§4.5) | Needs Postgres |
| 7 | `apps/voice-worker/` — the realtime pipeline (§4.1) | **No — needs GPU** |
| 8 | SIPp suite, real PSTN calls (§4.4) | **No — needs LiveKit/SIP** |

---

## 8. Honest assessment

**What this is:** a tested, multi-tenant, compliance-aware backend for an AI call platform, with a
complete provider abstraction, a durable job system, and a licence posture enforced by CI rather than
asserted in prose. It is correct enough to sell, and it is honest enough to be trusted.

**What this is not:** a working phone system. It cannot place or receive a call, and no part of the
voice path has been exercised — the hardware cannot host the models and no LiveKit server is running.

**The most important caveat, repeated because it matters most:** the voice pipeline is where nearly
all the risk lives — audio buffering, jitter, barge-in, codec negotiation, latency under load — and
**none of it has been tested**. Treat every voice-adjacent claim in this repository as *designed, not
demonstrated*.

The decisions that will matter when the hardware arrives are the ones already made and tested: the
provider interface, the router and its fallback ordering, the turn-detection layering, the compliance
precedence, and the licence gate. Those are the parts that are hard to retrofit — which is precisely
why they were built first.
