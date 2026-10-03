# DECISIONS.md — running log of technical decisions

Chronological, append-only. Anything a future session should not have to re-litigate goes here.
Long-form reasoning for architectural items lives in `ARCHITECTURE_DECISION_RECORD.md`.

| # | Date | Decision | Why | Alternatives rejected |
|---|---|---|---|---|
| D-001 | 2026-09-18 | Target Python **3.12–3.13** (`>=3.12,<3.14`) | Dev machine has 3.13.14; spec says 3.12+; onnxruntime + llama-cpp-python publish 3.13 wheels | 3.11 (too old for some libs), 3.14 (no wheels yet for key native deps) |
| D-002 | 2026-09-18 | **SQLite dev-lite profile is a first-class supported mode**, not a hack | Machine has 8 GB RAM / 2 cores; Docker + Postgres + LiveKit will not coexist usefully | Forcing Docker everywhere (machine can't), mocking the DB (worthless tests) |
| D-003 | 2026-09-18 | Portable column types + a dialect-aware `Vector` type | One model layer, two databases | Separate model trees per DB (maintenance trap) |
| D-004 | 2026-09-18 | **UUID v4 primary keys**, generated in Python (`uuid4()`), not DB-side | Works identically on SQLite and Postgres; no extension needed | `gen_random_uuid()` (Postgres-only), serial ints (leaks row counts, bad for multi-tenant) |
| D-005 | 2026-09-18 | Timestamps are `TIMESTAMP WITH TIME ZONE`, stored UTC, serialised ISO-8601 | German/EU product; DST bugs are a real support cost | naive UTC datetimes |
| D-006 | 2026-09-18 | **Soft delete** (`deleted_at`) on tenant-owned business entities only | Retention/GDPR workflows need "deleted but auditable"; logs/metrics are hard-deleted | Hard delete everywhere (breaks audit), soft delete everywhere (bloats hot tables) |
| D-007 | 2026-09-18 | Auth: **JWT access token (short) + opaque refresh token in an httpOnly cookie**, Argon2id hashing | Spec requires secure cookies + password hashing + session security | Server sessions in Redis (extra infra on a machine that can't afford it) |
| D-008 | 2026-09-18 | Every tenant-owned table carries `tenant_id` **and** the repository layer always filters on it; Postgres additionally gets RLS | Spec §24 demands belt *and* braces; tested by `tests/security/test_tenant_isolation.py` | Trusting the ORM, RLS-only (SQLite has no RLS) |
| D-009 | 2026-09-18 | Provider credentials encrypted with **Fernet** using `SECRETS_ENCRYPTION_KEY`; masked on read | Spec §66 | Plaintext (unacceptable), KMS (external dependency) |
| D-010 | 2026-09-18 | Default shipped LLM family is **Qwen3 (Apache-2.0)**; Llama/Gemma are customer-installed options only | Contractual surface area for a sold product | Llama 3.3 (naming + "Built with Llama" + MAU trigger), Gemma (remote-restriction clause) |
| D-011 | 2026-09-18 | **No softswitch in the default stack** — generic SIP via LiveKit SIP | Standard SIP is the interop contract; halves the media surface | Asterisk/FreeSWITCH by default (GPL/MPL surface + ops cost) |
| D-012 | 2026-09-18 | **Valkey** if a Redis-compatible store is ever needed; single-node needs none | BSD-3 vs Redis's non-OSI RSALv2/SSPL | Redis (licence ambiguity) |
| D-013 | 2026-09-18 | Turn detection = **Silero VAD (MIT) + heuristic/semantic EOU**, SmartTurn (BSD-2) when the model is present | LiveKit's turn-detector weights are proprietary and LiveKit-Agents-only | LiveKit turn-detector as default (weight-licence trap) |
| D-014 | 2026-09-18 | Piper is invoked **out-of-process only**; never linked | `piper1-gpl` is GPL-3.0; on-prem distribution would otherwise force source release | Importing `libpiper` (licence contamination) |
| D-015 | 2026-09-18 | A single `licensing.py` denylist is shared by API, worker and CI | One place to change; CI cannot drift from runtime | Per-module lists (drift) |
| D-016 | 2026-09-18 | Tool registry ships a **generic HTTP/JSON/SQL-readonly** adapter set rather than 215 vendor integrations | Spec asks for ≥120 *callable* tools in the architecture; generic adapters + tenant-configured instances is how that scales without 215 bespoke integrations | Hard-coding 215 vendor SDKs (unmaintainable) |
| D-017 | 2026-09-18 | Side-effecting tools are **deny-by-default**, allowlisted per tenant and per agent, and every invocation is audited | Spec §19 and §38: the LLM must never get unrestricted network/SQL/FS access during a call | Prompt-level restrictions (not a security boundary) |
| D-018 | 2026-09-18 | Money stored as **integer minor units** (`*_cents`) | Float money bugs are unacceptable in a billing-adjacent product | Numeric/float |
| D-019 | 2026-09-18 | Every API response is Pydantic-validated; OpenAPI is generated, not hand-written | Spec §39 | Hand-maintained OpenAPI (drifts) |
| D-020 | 2026-09-18 | Tests never assert on a "passed" result they did not produce; hardware/credential-dependent tests **skip with a machine-readable reason** that is surfaced in the test report | Spec §61: no hallucinated implementation | Silently passing/skipping (dishonest) |
| D-021 | 2026-09-18 | Frontend state: TanStack Query for server state, no global client store | Fewer moving parts; server is the source of truth | Redux (overkill), Zustand for server data (duplication) |
| D-022 | 2026-09-18 | The webhook delivery table **is** the retry queue | Durable across restarts without a broker | In-memory queue (loses work), Celery (heavy) |
