# Administrator Guide

For platform operators: configuration, tenant management, providers, monitoring and troubleshooting.

---

## 1. Architecture at a glance

```
                    ┌──────────────┐
   browser / API ──▶│   FastAPI    │──▶ PostgreSQL + pgvector
                    │   (api)      │──▶ Valkey
                    └──────┬───────┘
                           │
                    ┌──────▼───────┐
                    │   worker     │──▶ scheduled_jobs, webhook_deliveries
                    │ (same image) │
                    └──────┬───────┘
                           │
              ┌────────────┼────────────┐
              ▼            ▼            ▼
         LiveKit       livekit-sip   provider SDK
        (WebRTC)         (PSTN)     (LLM/STT/TTS)
              │
           coturn (TURN relay)
```

**Key design points:**

- **The database is the queue.** `scheduled_jobs` and `webhook_deliveries` are queue tables. Jobs
  survive restarts, and claiming is an atomic conditional `UPDATE`, so two workers cannot run the
  same job twice.
- **The API and the worker are the same image**, run with different commands. One artifact to
  version and deploy.
- **Compliance is enforced in Python, before a dial.** The model is never asked whether it may call.

---

## 2. Configuration reference

All settings come from the environment. Nothing has a usable default for a secret.

### Secrets — required in production

| Variable | Purpose | How to generate |
|---|---|---|
| `SECRET_KEY` | Signs JWTs and session tokens | `openssl rand -hex 32` |
| `SECRETS_ENCRYPTION_KEY` | Encrypts provider credentials at rest | `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` |

The application **refuses to start** in commercial mode with either unset. Back up
`SECRETS_ENCRYPTION_KEY` **separately from the database** — a dump without it contains credentials
that can never be decrypted.

### Modes

| Variable | Default | Effect |
|---|---|---|
| `ENVIRONMENT` | `development` | `production` disables ephemeral secrets and dev conveniences |
| `COMMERCIAL_MODE` | `false` | `true` enforces the licence gate at runtime |
| `DEVELOPMENT_MODE` | `false` | Cannot be combined with commercial mode |

**Note:** setting `COMMERCIAL_MODE=true` silently forces `DEVELOPMENT_MODE=false`. This is
deliberate — the two are mutually exclusive — but it means the licence gate reads the **raw
environment**, not the parsed settings, to detect misconfiguration. See `scripts/licence_gate.py`.

### Security

| Variable | Default | Set to |
|---|---|---|
| `ALLOWED_ORIGINS` | empty | Your dashboard origin. **Not `*`.** |
| `cookie_secure` | `False` | **`True`** once TLS is working |
| `password_min_length` | `10` | Leave unless policy requires more |
| `access_token_ttl_minutes` | `60` | — |
| `refresh_token_ttl_days` | `14` | — |
| `expose_api_docs` | `false` in production | Keep off in production |

### Data protection

| Variable | Default | Notes |
|---|---|---|
| `PII_REDACTION_ENABLED` | `true` | Leave on |
| `DEFAULT_RETENTION_DAYS` | `90` | Match your jurisdiction |
| `DEFAULT_RECORDING_ENABLED` | `false` | Only enable with a consent flow |
| `DEFAULT_DISCLOSURE_REQUIRED` | `true` | Leave on |

### Webhooks

| Variable | Default | Notes |
|---|---|---|
| `WEBHOOK_ALLOWED_HOSTS` | empty | **Default deny.** Empty means *all* deliveries are refused. |

This is intentional: a webhook system that defaults to "send anywhere" is an SSRF primitive. Add
your hosts explicitly. Subdomains of an allowlisted host are permitted; lookalikes
(`hooks.example.com.evil.com`) are not.

### Providers

`DEEPSEEK_API_KEY`, `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `MISTRAL_API_KEY` — all optional and all
**empty by default**. The platform is designed to run with zero paid AI APIs. Paid providers are
admin-configured fallbacks, never requirements.

---

## 3. Tenant management

### Onboard a tenant

```bash
curl -X POST http://127.0.0.1:8000/api/v1/system/superadmin/tenants \
  -H "Authorization: Bearer $SUPERADMIN_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"name":"Acme GmbH","slug":"acme","owner_email":"owner@acme.example"}'
```

This creates the organisation, sets up the plan and **invites the owner** rather than setting a
password for them.

**The invite token is returned in the API response — no email is sent.** There is no mail provider
configured. Deliver it out-of-band. See [`KNOWN_ISSUES.md`](KNOWN_ISSUES.md) §6.1.

The owner accepts with:

```bash
curl -X POST http://127.0.0.1:8000/api/v1/auth/invites/accept \
  -H "Content-Type: application/json" \
  -d '{"token":"...","password":"a-long-password"}'
```

### List tenants

```bash
curl http://127.0.0.1:8000/api/v1/system/superadmin/tenants \
  -H "Authorization: Bearer $SUPERADMIN_TOKEN"
```

### Platform overview

```bash
curl http://127.0.0.1:8000/api/v1/system/superadmin/overview -H "Authorization: Bearer $SUPERADMIN_TOKEN"
```

### Cross-tenant events

```bash
curl http://127.0.0.1:8000/api/v1/system/superadmin/events -H "Authorization: Bearer $SUPERADMIN_TOKEN"
```

**Every superadmin action is audited.** Superadmin access spans tenant boundaries; that is exactly
the kind of access that should leave a trail.

### Tenant settings

```bash
curl http://127.0.0.1:8000/api/v1/system/tenant -H "Authorization: Bearer $TOKEN" -H "X-Tenant-Id: $TENANT_ID"
curl -X PATCH http://127.0.0.1:8000/api/v1/system/tenant -H "Authorization: Bearer $TOKEN" \
  -H "X-Tenant-Id: $TENANT_ID" -H "Content-Type: application/json" -d '{"timezone":"Europe/Berlin"}'
```

---

## 4. Users and roles

### List users

```bash
curl http://127.0.0.1:8000/api/v1/system/users -H "Authorization: Bearer $TOKEN" -H "X-Tenant-Id: $TENANT_ID"
```

### Invite a user

```bash
curl -X POST http://127.0.0.1:8000/api/v1/auth/invites \
  -H "Authorization: Bearer $TOKEN" -H "X-Tenant-Id: $TENANT_ID" \
  -H "Content-Type: application/json" \
  -d '{"email":"user@acme.example","role":"manager"}'
```

### Change a role

```bash
curl -X PATCH http://127.0.0.1:8000/api/v1/system/users/$USER_ID/role \
  -H "Authorization: Bearer $TOKEN" -H "X-Tenant-Id: $TENANT_ID" \
  -H "Content-Type: application/json" -d '{"role":"analyst"}'
```

### Inspect the permission matrix

```bash
curl http://127.0.0.1:8000/api/v1/system/roles -H "Authorization: Bearer $TOKEN"
```

The matrix lives **in code** (`ROLE_PERMISSIONS` in `app/models/tenant.py`), so a privilege change is
a reviewed code change rather than a row someone edits. The `Permission` table exists for display
only.

| Role | Scope |
|---|---|
| `owner` | `*` |
| `admin` | All tenant operations except ownership transfer |
| `manager` | Agents, campaigns, calls, contacts; read knowledge |
| `agent_builder` | Build/test agents and knowledge; no calls |
| `analyst` | Read-only |
| `viewer` | Read agents, calls, analytics |
| `superadmin` | `*` across all tenants |

### Remove a user

```bash
curl -X DELETE http://127.0.0.1:8000/api/v1/system/users/$USER_ID \
  -H "Authorization: Bearer $TOKEN" -H "X-Tenant-Id: $TENANT_ID"
```

### API keys

```bash
curl -X POST http://127.0.0.1:8000/api/v1/auth/api-keys \
  -H "Authorization: Bearer $TOKEN" -H "X-Tenant-Id: $TENANT_ID" \
  -H "Content-Type: application/json" -d '{"name":"ci-deploy"}'
```

The raw key is returned **once**. Only a hash is stored; it cannot be recovered. If it is lost,
revoke and reissue.

---

## 5. Providers

### What is registered

```bash
curl http://127.0.0.1:8000/api/v1/providers/kinds    -H "Authorization: Bearer $TOKEN"
curl http://127.0.0.1:8000/api/v1/providers/types    -H "Authorization: Bearer $TOKEN"
curl http://127.0.0.1:8000/api/v1/providers/defaults -H "Authorization: Bearer $TOKEN"
```

### Add a provider

```bash
curl -X POST http://127.0.0.1:8000/api/v1/providers \
  -H "Authorization: Bearer $TOKEN" -H "X-Tenant-Id: $TENANT_ID" \
  -H "Content-Type: application/json" \
  -d '{"kind":"llm","provider_type":"deepseek","display_name":"DeepSeek","api_key":"sk-...","enabled":true}'
```

**The credential field is a top-level `api_key`.** It is *not* a `credentials` object — unknown
fields are silently ignored by the request schema, so `credentials: {...}` produces a confusing
`409 requires an api_key` instead of a validation error. See
[`KNOWN_ISSUES.md`](KNOWN_ISSUES.md) §4.1.

### Test it

```bash
curl -X POST http://127.0.0.1:8000/api/v1/providers/$PROVIDER_ID/test \
  -H "Authorization: Bearer $TOKEN" -H "X-Tenant-Id: $TENANT_ID"
```

### Credential storage

Credentials are encrypted with **Fernet** using a key derived from `SECRETS_ENCRYPTION_KEY`, with a
`v1:` version prefix. A test scans the database file for a plaintext canary and fails if it finds
one — so "credentials are encrypted" is verified, not asserted.

**Rotating `SECRETS_ENCRYPTION_KEY` today requires re-entering every credential.** The `v1:` prefix
exists so rotation can be added later without a migration; no rotation tooling exists yet.

### Provider health

```bash
curl http://127.0.0.1:8000/api/v1/providers/live -H "Authorization: Bearer $TOKEN"
```

### Licence status per model

```bash
curl http://127.0.0.1:8000/api/v1/providers/models/licence-audit -H "Authorization: Bearer $TOKEN"
```

**Seven models are refused.** Attempting to attach one to an agent returns `403`:

`ten-vad`, `f5-tts`, `xtts-v2`, `mms-tts-sqi`, `mms-tts-deu`, `jina-embeddings-v3`, `kokoro-82m`.

Note that `kokoro-82m` is **Apache-2.0** — it is refused on *capability* (no German or Albanian
voice), not licence. The gate distinguishes the two so a capability decision is never misreported as
a legal one. Full detail: [`THIRD_PARTY_LICENSE_AUDIT.md`](THIRD_PARTY_LICENSE_AUDIT.md).

---

## 6. Licence compliance

This is a **build gate**, not a document.

```bash
python scripts/licence_gate.py
```

Four independent checks:

| Check | Fails if |
|---|---|
| `denylist` | A licence-blocked model becomes usable |
| `dependencies` | A copyleft dependency appears in the tree |
| `modes` | `COMMERCIAL_MODE` and `DEVELOPMENT_MODE` are misconfigured |
| `documentation` | The written audit falls behind the code |

Run it in CI. It is also part of `python scripts/dev.py verify`.

```bash
python scripts/gen_licenses.py    # regenerate THIRD_PARTY_NOTICES.md
```

**Before any commercial release:** run both, and read
[`THIRD_PARTY_LICENSE_AUDIT.md`](THIRD_PARTY_LICENSE_AUDIT.md).

---

## 7. Monitoring

### Health endpoints

| Endpoint | Auth | Purpose |
|---|---|---|
| `/healthz` | None | Liveness — cheap, no dependencies |
| `/readyz` | None | Readiness — checks the database |
| `/api/v1/system/health` | None | Full health **with degraded reasons** |
| `/api/v1/system/version` | None | Build info |

```bash
curl -s http://127.0.0.1:8000/api/v1/system/health | jq
```

```jsonc
{
  "status": "degraded",
  "degraded_reasons": [
    "livekit: not configured — real-time voice transport is unavailable",
    "sip: not configured — PSTN calling is unavailable"
  ]
}
```

**Alert on `degraded_reasons` being non-empty, not on the HTTP status.** The endpoint returns `200`
while degraded — a degraded platform is still serving traffic.

`/healthz` and `/version` are public **by design** (a health check needing credentials is useless to
a load balancer) and leak no tenant data. `/system/hardware` and `/system/roles` **require
authentication** — they disclose host specifications and the permission matrix.

### Hardware

```bash
curl http://127.0.0.1:8000/api/v1/system/hardware -H "Authorization: Bearer $TOKEN"
```

Reports CPU, RAM, GPU, the detected profile, warnings, and `recommended_concurrent_calls`. **Use
this number as your concurrency ceiling** — it is derived from actual measurements, not a guess.

### Capabilities

```bash
curl http://127.0.0.1:8000/api/v1/system/capabilities -H "Authorization: Bearer $TOKEN"
```

What this deployment can and cannot do, and why. The honest counterpart to the health endpoint.

### Dashboard data

```bash
curl http://127.0.0.1:8000/api/v1/system/dashboard -H "Authorization: Bearer $TOKEN"
curl http://127.0.0.1:8000/api/v1/system/analytics -H "Authorization: Bearer $TOKEN"
```

### Audit log

```bash
curl http://127.0.0.1:8000/api/v1/system/audit -H "Authorization: Bearer $TOKEN"
```

### Jobs and deliveries

```bash
curl http://127.0.0.1:8000/api/v1/integrations/jobs      -H "Authorization: Bearer $TOKEN"
curl http://127.0.0.1:8000/api/v1/integrations/deliveries -H "Authorization: Bearer $TOKEN"
```

### Feature flags and plans

```bash
curl http://127.0.0.1:8000/api/v1/system/feature-flags -H "Authorization: Bearer $TOKEN"
curl http://127.0.0.1:8000/api/v1/system/plans -H "Authorization: Bearer $TOKEN"
```

---

## 8. The worker

Runs periodic and queued jobs. Same image as the API.

```bash
python -m app.worker            # continuous
python -m app.worker --once     # single pass, then exit
```

| Job | Interval | Purpose |
|---|---|---|
| `webhook.retry` | 30 s | Retry failed deliveries with backoff |
| `calls.reap_stale` | 900 s | Close calls abandoned mid-flight |
| `retention.purge` | 86400 s | Tombstone expired audio |

Retry backoff: **5 s, 30 s, 120 s, 600 s, 1800 s, 7200 s**, then dead-letter.

**Run exactly one worker** unless you have verified that claim semantics scale. Job claiming is
atomic, so multiple workers are safe in principle — but this has not been tested under real
concurrency.

```bash
curl http://127.0.0.1:8000/api/v1/integrations/jobs -H "Authorization: Bearer $TOKEN"
```

---

## 9. Webhooks

### Register

```bash
curl -X POST http://127.0.0.1:8000/api/v1/integrations/webhooks \
  -H "Authorization: Bearer $TOKEN" -H "X-Tenant-Id: $TENANT_ID" \
  -H "Content-Type: application/json" \
  -d '{"url":"https://hooks.example.com/calls","events":["call.completed"],"secret":"..."}'
```

**`WEBHOOK_ALLOWED_HOSTS` must include the host**, or every delivery is refused. This is default-deny.

### Signatures

Payloads are signed with HMAC. **Verify the signature before trusting a payload** — an unsigned
webhook endpoint is an unauthenticated write into your system.

Replays outside the tolerance window are rejected, so a captured payload cannot be replayed
indefinitely.

### Rotate and test

```bash
curl -X POST .../webhooks/$WEBHOOK_ID/rotate -H "Authorization: Bearer $TOKEN"
curl -X POST .../webhooks/$WEBHOOK_ID/test   -H "Authorization: Bearer $TOKEN"
```

Rotation keeps the old secret valid for a grace period so you can deploy the new one without
dropping events.

### Delivery status

```bash
curl http://127.0.0.1:8000/api/v1/integrations/deliveries -H "Authorization: Bearer $TOKEN"
```

Shows attempts, next retry time and terminal failures.

---

## 10. Backup and retention

```bash
# Database
docker compose exec postgres pg_dump -U aica aica | gzip > backup-$(date +%F).sql.gz

# Restore
gunzip -c backup-2026-09-18.sql.gz | docker compose exec -T postgres psql -U aica aica
```

| Back up | Why |
|---|---|
| Database | Everything |
| `SECRETS_ENCRYPTION_KEY` | **Separately.** Without it, credentials in the dump are unrecoverable. |
| Object storage | Call recordings |

**Test a restore.** An untested backup is a hypothesis.

**Retention:** `DEFAULT_RETENTION_DAYS` drives the purge job, which tombstones expired audio. If
audio is on external object storage, **the purge removes the reference, not the bytes** — configure
a bucket lifecycle rule or you will accumulate orphaned recordings.

---

## 11. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| Startup: "Refusing to create the schema on PostgreSQL" | Database never migrated | `alembic upgrade head` |
| Startup: "Database is at revision X but code expects Y" | Migrations behind | Same |
| Startup: secret refusal | `SECRET_KEY`/`SECRETS_ENCRYPTION_KEY` unset | Generate both |
| `worker`: "no such table: scheduled_jobs" | Schema not created | Run migrations first |
| 500 on any endpoint | Should not happen — malformed input returns 4xx | Check logs; report it |
| `404 no tenant with id ...` | Wrong tenant, or not a member | Verify the UUID |
| `403 missing permission X` | Role lacks capability | Check `/system/roles` |
| Webhooks never fire | `WEBHOOK_ALLOWED_HOSTS` empty | Default deny — configure it |
| `pgvector MISSING` in health | Postgres `vector` extension absent | Use the `pgvector` image, or `CREATE EXTENSION vector` |
| Everything is `degraded` | LiveKit/SIP not configured | Expected without the voice profile |
| Models report `fits_hardware: false` | Hardware below requirement | Check `/system/hardware` |
| Licence gate fails in CI | Model, dependency, mode, or doc drift | Read the failing check — it names the cause |

### Reading the logs

```bash
docker compose logs -f api
docker compose logs --tail=200 api | grep -i error
```

Logs are structured. `extra={...}` fields carry the useful context.

---

## 12. Known gaps

Full detail in [`KNOWN_ISSUES.md`](KNOWN_ISSUES.md). The ones that affect administration:

| Gap | Impact |
|---|---|
| **No login rate limiting** | **Rate-limit `/api/v1/auth/*` at the reverse proxy before internet exposure** |
| **No TLS in compose** | Terminate at a reverse proxy; set `cookie_secure=True` after |
| **No email** | Invite tokens must be delivered manually |
| **No key rotation** | Rotating `SECRETS_ENCRYPTION_KEY` requires re-entering credentials |
| **No CVE scanning** | The licence gate checks licences, not vulnerabilities |
| **No dashboard** | All administration is API-only |
| **Voice not built** | No calls can be placed or received |
