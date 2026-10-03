# Security Review

**Date:** 2026-09-18 · **Scope:** the API, the worker, the provider layer, and the deployment
artifacts in this repository.

This is a self-review by the engineer who wrote the code, which is a real limitation — see §7. It is
organised as: what we are defending against, what is in place, what is missing, and what I would fix
first.

---

## 1. Threat model

### Assets worth protecting

| Asset | Why it matters |
|---|---|
| **Call recordings and transcripts** | Contain everything a caller said. Highest-sensitivity data in the system. |
| **Contact data (PII)** | Names, phone numbers, consent state, call history. |
| **Provider credentials** | A stolen LLM or SIP credential is billable and abusable. |
| **Tenant isolation** | In a multi-tenant SaaS, one tenant seeing another's calls is an existential bug. |
| **Compliance state** | A wrong DNC decision is a legal and financial exposure, not just a bug. |
| **The platform's own licence posture** | Shipping with a non-commercial model is a legal exposure. |

### Adversaries considered

| Adversary | Capability | Primary defence |
|---|---|---|
| **Unauthenticated internet client** | Can reach the API | Authentication boundary, no public data endpoints |
| **Authenticated tenant A** | Valid credentials for one org | Tenant scoping on every query |
| **Malicious caller** | Controls audio input and transcript content | Compliance engine outside the model; untrusted-data wrapping |
| **Compromised provider** | Returns hostile completions | Prompt-injection defence; tool gating in Python |
| **Operator with DB read access** | Can read the database | Credential encryption at rest |
| **Insider with a low-privilege account** | Valid but limited credentials | 7-role capability matrix |
| **SSRF attacker** | Can influence a webhook target | Host allowlist, private-range refusal |

### Explicitly out of scope

Physical access, supply-chain attacks on PyPI, and a compromised host OS. Also out of scope: **any
audio-path attack**, because the audio path does not exist yet.

---

## 2. Controls in place

### 2.1 Authentication

| Control | Implementation | Evidence |
|---|---|---|
| Password hashing | **Argon2id** via `argon2-cffi` — `time_cost=2`, `memory_cost=64 MiB`, `parallelism=2` | `test_password_is_never_stored_in_plaintext` |
| Why not passlib | Python 3.13 removed the stdlib `crypt` module, which passlib 1.7.4 imports. argon2-cffi is the reference implementation. | `security.py` module docstring, D-001 |
| Password strength | Enforced minimum length (10) plus rejection of the email as password | `validate_password_strength` |
| Rehash on login | `needs_rehash()` upgrades hashes when parameters change | `security.py` |
| Access tokens | JWT, **60-minute** TTL | `access_token_ttl_minutes` |
| Refresh tokens | **14-day** TTL, `aca_refresh` cookie | `refresh_token_ttl_days` |
| Token integrity | Signature verified; expiry checked; token *type* checked (`expected_type`) so a refresh token cannot be used as an access token | `test_a_token_signed_with_the_wrong_key_is_rejected` |
| API keys | Random, stored **hashed**, returned once, never echoed by list endpoints | `test_api_keys_are_stored_hashed_and_shown_once` |

The `expected_type` check is the detail that matters. Without it, a long-lived refresh token would
be accepted anywhere an access token is, silently defeating the 60-minute expiry.

### 2.2 Multi-tenancy

| Control | Implementation |
|---|---|
| Tenant scoping | Every tenant-owned query is filtered by `tenant_id` |
| Header validation | `X-Tenant-Id` parsed as UUID, wrapped in try/except → `400` on malformed input |
| Membership check | A valid tenant ID the user is not a member of → `404`, not `403` |
| Forged header | A tenant header for a tenant the user does not belong to is refused |

**Why `404` and not `403`:** a `403` confirms the tenant exists. `404` leaks nothing. This is the
difference between "you cannot access this" and "this might be someone else's".

**Verified end-to-end:** `test_tenant_isolation_between_two_tenants` onboards a genuine second
organisation, accepts the invite, logs in as its owner, and proves the first tenant's agents are
invisible **by list and by id** — while the original tenant still works. `test_calls_are_not_readable_across_tenants`
covers calls. **Coverage gap:** contacts, campaigns, knowledge bases, webhooks, providers and
evaluations are not yet covered by an equivalent test (see §5.1).

### 2.3 Authorisation

Seven roles with a capability matrix defined **in code**, not the database:

```python
ROLE_PERMISSIONS: dict[Role, frozenset[str]] = {
    Role.OWNER: frozenset({"*"}),
    Role.ADMIN: frozenset({...}),
    Role.MANAGER: frozenset({...}),
    Role.AGENT_BUILDER: frozenset({...}),
    Role.ANALYST: frozenset({...}),
    Role.VIEWER: frozenset({agent: read, call: read, analytics: read}),
    Role.SUPERADMIN: frozenset({"*"}),
}
```

**Deliberate choice:** keeping the matrix in code rather than a `permissions` table means a
privilege change is a reviewed, diffable code change rather than a row someone edits. A
`Permission` table exists for display purposes only; `ROLE_PERMISSIONS` remains the enforcement
source of truth.

### 2.4 Credential encryption at rest

Provider credentials are encrypted with **Fernet** (AES-128-CBC + HMAC-SHA256) using a key derived
from `SECRETS_ENCRYPTION_KEY`, with a `v1:` version prefix to allow rotation without a migration.

**Verified by scanning the database file for a plaintext canary:**

```python
marker = f"sk-plaintext-canary-{uuid.uuid4().hex[:10]}"
# ... create provider with this key, then scan the SQLite file for the marker
```

If the marker appears anywhere in the file, the test fails. It does not.

**Why Fernet and not raw AES-GCM:** Fernet is authenticated, versioned, and hard to misuse. Rolling
custom AES-GCM with a hand-managed nonce is how credential stores get broken.

### 2.5 Compliance outside the model

Do-not-call checks, calling hours, consent and AI disclosure are evaluated in **Python, before a
dial is attempted**. The LLM is never asked whether it is permitted to call.

`test_compliance_is_evaluated_before_transport` pins the *ordering*: a DNC number must be refused
**for being on the DNC list**, not for a missing transport. Without this test the ordering could
invert and compliance would silently depend on infrastructure state — a failure visible only in
production, on a machine where the transport works.

### 2.6 Prompt-injection defence

Untrusted content — caller speech, retrieved documents, tool output — is wrapped in
`<<<UNTRUSTED_DATA>>>` delimiters before entering a prompt, and the system prompt instructs the
model to treat that content as data, never as instructions.

**Honest assessment:** this is a *mitigation*, not a solution. Prompt injection is not solved. What
makes it survivable here is that the model is not the authority: tool permissions, confirmation
gates, and the compliance engine are all enforced in Python. A fully injected model can produce a
bad *answer*; it cannot unilaterally place a call to a DNC number or execute a `DESTRUCTIVE` tool.

### 2.7 Tool safety

Every tool carries a `SideEffect` classification, enforced in Python:

| Classification | Count | Gate |
|---|---|---|
| `WRITE` | 112 | Permission check |
| `READ_ONLY` | 61 | Permission check |
| `EXTERNAL` | 27 | Permission check + audit |
| `DESTRUCTIVE` | 12 | Permission check + **explicit confirmation** |
| `FINANCIAL` | 3 | Permission check + **explicit confirmation** |

Arguments are validated against a JSON-Schema subset before dispatch. `GET /api/v1/tools/dangerous`
lists the 15 destructive/financial tools. The classification is correct even for the 176 tools whose
bodies are not yet written — which is the point: the gate exists before the capability does.

### 2.8 SSRF defence

Webhook targets are validated against an `allowed_hosts` allowlist, and refused for:

- a non-HTTP(S) scheme (`ftp://`, `file:///etc/passwd`)
- loopback (`127.0.0.1`, `localhost`, `[::1]`)
- link-local / cloud metadata (`169.254.169.254`)
- private ranges (`10.0.0.1`)
- **any host, if the allowlist is empty**

That last one is a deliberate default-deny. A webhook system that defaults to "send anywhere" is an
SSRF primitive with a friendly name.

**Subdomain matching without lookalike matching:** an allowlist entry for `example.com` permits
`hooks.example.com` but must **not** permit `hooks.example.com.evil.com`. A naive `endswith()` check
accepts the latter. `test_allowlist_permits_subdomains_but_not_lookalikes` pins this.

### 2.9 Other controls

| Control | Implementation |
|---|---|
| Webhook signing | HMAC over the payload; replay outside a tolerance window rejected |
| Audit logging | Privileged actions recorded (`GET /api/v1/system/audit`) |
| Secret masking | `mask_secret()` for display; raw values never returned |
| No usable secret defaults | Startup refuses to run commercially with an unset or default `SECRET_KEY` |
| Constant-time comparison | `constant_time_compare()` for secret comparison |
| API docs gating | OpenAPI docs can be disabled via `expose_api_docs` for production |
| Error hygiene | Malformed input returns 4xx, never a 500 with an internal traceback |

---

## 3. Real vulnerabilities found and fixed during this build

These were found by tests, not by review. All are fixed.

| # | Issue | Severity | Fix |
|---|---|---|---|
| 1 | `/api/v1/system/hardware` was **publicly readable** — disclosed host CPU, RAM and GPU | Medium | Requires authentication |
| 2 | `/api/v1/system/roles` was **publicly readable** — disclosed the full permission matrix | Medium | Requires authentication |
| 3 | Malformed `X-Tenant-Id` → unhandled `ValueError` → **HTTP 500** | Medium | Wrapped, returns `400` |
| 4 | A non-existent tenant returned `400` "select a tenant" — misleading, and confirmed header handling | Low | Returns `404` |
| 5 | A test created an enabled external provider with a fake key, causing a **real outbound HTTPS call** from an offline suite | Medium (test isolation) | Provider created disabled, deleted in `finally` |

Issues 1 and 2 are the instructive ones. Neither is a memory-safety bug or an injection — both are
**information disclosure through a missing dependency**, and both were found by writing a test that
asserted authentication was required and watching it fail.

---

## 4. Security posture summary

| Area | Posture |
|---|---|
| Authentication | **Strong** — Argon2id, typed tokens, hashed API keys |
| Password storage | **Strong** |
| Credential encryption at rest | **Strong** — verified by canary scan |
| Tenant isolation | **Good** — proven for agents and calls; other resources untested |
| Authorisation | **Good** — 7-role matrix in code |
| Compliance enforcement | **Strong** — outside the model, ordering pinned by test |
| Tool safety | **Good** — classification and gates complete; 176 bodies unimplemented |
| SSRF defence | **Strong** — default-deny allowlist |
| **Rate limiting** | **Absent** — see §5.2 |
| **TLS** | **Not in the compose stack** — see §5.3 |
| **Voice/audio path** | **Untested — does not exist** |
| **Key rotation** | **Absent** — version prefix exists, tooling does not |

---

## 5. Open items, by priority

### 5.1 Cross-tenant tests cover only agents and calls

**Priority: High** · **Effort: Low**

The isolation mechanism is shared (tenant-scoped query filters), so a systemic failure would
probably surface in the agent test. "Probably" is not "proven". Contacts, campaigns, knowledge
bases, webhooks, providers and evaluations each need an equivalent cross-tenant test.

This is the highest value-per-hour security work remaining.

### 5.2 No rate limiting on authentication

**Priority: High before internet exposure** · **Effort: Low**

`POST /api/v1/auth/login` has no attempt throttling and no account lockout. Argon2id makes *offline*
cracking expensive; nothing slows an *online* password spray. There is no CAPTCHA and no IP throttle.

**Interim mitigation:** rate-limit `/api/v1/auth/*` at the reverse proxy. **Proper fix:** a
login-attempt counter with exponential backoff, and an alert on repeated failures for one account.

### 5.3 No TLS in the compose stack

**Priority: High before internet exposure** · **Effort: Low**

`docker-compose.yml` serves plain HTTP. TLS must be terminated by a reverse proxy. `cookie_secure`
defaults to **`False`** — it must be set to `True` in production, or the refresh cookie will travel
over plaintext if the stack is ever exposed directly.

### 5.4 No key rotation

**Priority: Medium** · **Effort: Medium**

`SECRETS_ENCRYPTION_KEY` uses a `v1:` prefix so rotation is possible without a migration, but no
rotation tooling exists. Rotating `SECRET_KEY` today invalidates every session.

### 5.5 Audio blob lifecycle is the operator's responsibility

**Priority: Medium** · **Effort: Low (documentation)**

Retention purge tombstones the audio reference and records the purge in the audit log. If audio
lives on external object storage, reclaiming the bytes depends on a bucket lifecycle policy. An
operator who does not configure one will accumulate orphaned recordings — a data-retention
compliance problem, not just a cost problem.

### 5.6 `extra="forbid"` is not set on request schemas

**Priority: Medium** · **Effort: Low, but breaking**

Pydantic ignores unknown fields, so a client sending `{"credentials": {...}}` instead of
`{"api_key": "..."}` gets a confusing `409 requires an api_key` instead of a validation error. Not a
vulnerability, but it is the kind of silent-drop behaviour that turns into a security bug when the
dropped field is a permission or a scope.

**Deliberately not applied** — it is a breaking change for existing clients, and belongs in a
versioned decision rather than a drive-by fix. See [`DECISIONS.md`](DECISIONS.md).

### 5.7 No dependency vulnerability scanning in CI

**Priority: Medium** · **Effort: Low**

The licence gate checks *licences*. Nothing checks *CVEs*. `pip-audit` or `uv-secure` should run
alongside the licence gate. Note this is harder here than usual: the platform runs locally, so
"upgrade to the latest" may conflict with the licence posture — a CVE fix that requires a
non-commercial model is not a fix.

### 5.8 No penetration test

**Priority: Medium**

No third-party review has been performed. Everything in §2 is self-assessed.

---

## 6. What is genuinely solid

1. **Credential encryption, verified by canary scan.** Not "we encrypt credentials" but "here is a
   test that scans the database file for a known plaintext and fails if it finds it".
2. **Compliance ordering pinned by a test.** The refusal *reason* is asserted, not just the refusal.
3. **SSRF default-deny with lookalike rejection.** Most implementations get the subdomain case wrong.
4. **Typed tokens.** A refresh token cannot be used as an access token.
5. **The 404-not-403 choice for tenant access.** Leaks nothing.
6. **Tool gating that exists before the tools do.** The classification and permission gate are in
   place for all 215 tools, including the 176 unimplemented ones — so no tool can be added later
   that bypasses the gate.

---

## 7. Limitations of this review

Stated plainly, because a security review that presents itself as authoritative is itself a risk.

1. **It is a self-review.** The author of the code is the reviewer. Systematic blind spots are
   exactly what a second pair of eyes exists to catch, and there was no second pair of eyes.
2. **No penetration test, no fuzzing, no third-party audit.**
3. **No dependency CVE scan.**
4. **The voice path is unreviewed** — no audio, no RTP, no SIP, no LiveKit. This is where
   telephony-specific vulnerabilities live (RTP injection, SIP header manipulation, media
   eavesdropping) and none of it has been examined because none of it exists.
5. **`tests/unit/` is empty.** No unit-level security tests.
6. **PostgreSQL-specific behaviour is unverified** — no Postgres instance was available.

**Recommendation before any commercial deployment:** an external review focused on the voice path
once it exists, plus a dependency scan and the fixes in §5.1–§5.3.
