# Deployment

How to run this platform for real. Two paths: the **dev-lite** profile (no containers, no models)
and the **container stack** (PostgreSQL, LiveKit, SIP, the app).

> **V2.2 Phase F:** the end-to-end owner workflow (Ubuntu install, firewall,
> backup scheduling, Windows↔Linux migration, honest NOT_RUN matrix) lives in
> [`CLOUD_DEPLOYMENT.md`](CLOUD_DEPLOYMENT.md) — this document remains the
> deep-dive reference it points to.

Read [`KNOWN_ISSUES.md`](KNOWN_ISSUES.md) §1 first. If you are deploying on a machine without a
CUDA GPU, you are deploying a **text-mode platform** — the voice stack will not run at
conversational latency, and no amount of configuration changes that.

---

## 1. Which path do I want?

| | dev-lite | container stack |
|---|---|---|
| **Use for** | Development, evaluation, CI, demos | Real deployment |
| **Database** | SQLite (`data/dev.db`) | PostgreSQL + pgvector |
| **Setup** | `python scripts/dev.py setup` | Docker Compose |
| **Requirements** | Python 3.12–3.13 | Docker, 16 GB+ RAM, ideally a GPU |
| **Migrations** | Automatic (`create_all`) | Explicit (`alembic upgrade head`) |
| **Voice** | Simulation providers only | Real, if the hardware supports it |
| **Data safety** | Throwaway | Persistent volumes |

---

## 2. dev-lite — the zero-setup path

```bash
python scripts/dev.py setup     # create .venv, install workspace packages
python scripts/dev.py migrate   # create the SQLite schema
python scripts/dev.py dev       # http://127.0.0.1:8000
```

Then open `http://127.0.0.1:8000/docs`.

**First-run bootstrap.** `POST /api/v1/auth/setup` creates the organisation and the owner account.
It works **once** — after that it returns a conflict. Additional organisations are onboarded by a
platform operator via `POST /api/v1/system/superadmin/tenants`, which sends an invite rather than
setting a password for someone.

```bash
curl -X POST http://127.0.0.1:8000/api/v1/auth/setup \
  -H "Content-Type: application/json" \
  -d '{"organisation_name":"Acme","email":"you@example.com","password":"a-long-password"}'
```

**Needs:** Python 3.12 or 3.13, nothing else. No Docker, no Postgres, no Redis, no model downloads.
`uv` is used when present, `pip` otherwise.

**Limitations to accept:** SQLite schema comes from `create_all`, not migrations; vector search is
brute force; there is no voice. All documented in [`KNOWN_ISSUES.md`](KNOWN_ISSUES.md) §2.

---

## 3. Container stack

### 3.1 Prerequisites

| Requirement | Minimum | Notes |
|---|---|---|
| Docker Engine | 24+ | Compose v2 |
| RAM | 16 GB | 32 GB if you run local LLM + STT + TTS |
| GPU | NVIDIA with CUDA | **Only** if you want local inference. The stack runs without it. |
| Disk | 50 GB | Model weights dominate |

### 3.2 Configure

```bash
cp infra/docker/.env.example infra/docker/.env
cp infra/docker/app.env.example infra/docker/app.env
```

**Generate the two secrets. Do not invent them, do not reuse them.**

```bash
# SECRET_KEY — signs JWTs and session tokens
openssl rand -hex 32

# SECRETS_ENCRYPTION_KEY — encrypts provider credentials at rest.
# This must be a Fernet key, i.e. base64 of exactly 32 bytes:
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Put them in `infra/docker/app.env`. The application **refuses to start** in commercial mode with
either unset — that refusal is a feature, and it means a first deploy hits a startup error rather
than silently running with a guessable secret.

**Set a real `POSTGRES_PASSWORD` in `infra/docker/.env`.** Compose uses
`${POSTGRES_PASSWORD:?}` — unset aborts the start rather than creating a database with a default
credential.

Then review these in `app.env`:

| Variable | Default | Set it to |
|---|---|---|
| `ENVIRONMENT` | `production` | `production` |
| `COMMERCIAL_MODE` | `false` | `true` when you intend to sell. Enforces the licence gate. |
| `ALLOWED_ORIGINS` | — | Your dashboard origin. CORS is empty by default. |
| `WEBHOOK_ALLOWED_HOSTS` | empty | **Required for webhooks to work at all** — empty means all deliveries are refused. |
| `DEFAULT_DISCLOSURE_REQUIRED` | `true` | Leave on unless you have a legal reason. |
| `PII_REDACTION_ENABLED` | `true` | Leave on. |
| `DEFAULT_RETENTION_DAYS` | `90` | Match your jurisdiction. |

### 3.3 Start

Profiles are composable — run exactly what you need.

```bash
cd infra/docker

# Database only — always safe
docker compose up -d

# + WebRTC transport (LiveKit + coturn)
docker compose --profile voice up -d

# + PSTN (needs a carrier trunk to be useful)
docker compose --profile sip up -d

# + the application (api, worker, web)
docker compose --profile app up -d

# + local LLM (requires an NVIDIA GPU)
docker compose --profile gpu up -d
```

`--profile sip` pulls in `livekit` automatically. Without that, the SIP gateway would resolve to an
empty service set and the command would silently do nothing.

### 3.4 Migrate — explicitly, never automatically

```bash
docker compose --profile app run --rm api alembic upgrade head
```

**Migrations do not run at container boot.** `RUN_MIGRATIONS` is `"false"` in the compose file, and
that is deliberate: two API replicas starting simultaneously would race on the same migration, and
the loser can leave the schema half-applied.

Verify before starting the app:

```bash
docker compose --profile app run --rm api alembic current   # should print the head revision
```

On PostgreSQL the application **refuses to create its own schema**. If the database is unmigrated,
startup fails with:

```
Refusing to create the schema on PostgreSQL with metadata.create_all.
This database has no alembic_version row, so it has never been migrated.
Run:  alembic upgrade head    (expected head revision: <rev>)
```

This is intentional. An application that creates its own tables leaves the database with no revision
history — a state that is neither migrated nor un-migrated, fixable only by hand.

### 3.5 Verify

```bash
curl -s http://127.0.0.1:8000/api/v1/system/health | jq
```

#### Fresh-clone verification gates (exact order)

On a **fresh clone** the web gate order matters: `npx tsc --noEmit` reads
`.next/types`, which only exists after a build. Running `tsc` first on a
clean checkout fails with missing generated route types — that is an
ordering artefact, not a type error. Always:

```bash
# backend
.venv/bin/ruff check apps/api tests packages
.venv/bin/python scripts/dev.py typecheck
.venv/bin/python -m pytest tests/ -q -o addopts= -p no:randomly
.venv/bin/python -m alembic upgrade head && .venv/bin/python -m alembic check

# web — BUILD FIRST, then types, then tests
cd apps/web && npm ci
npm run build          # generates .next/types (and type-checks the app)
npx tsc --noEmit       # clean only AFTER a build on a fresh clone
npm test               # vitest run
cd ../..
```

`python scripts/release_check_v2.py --revision <full-sha>` runs this same
order for you (web: build → tsc → vitest) and records per-suite commands,
timestamps, exit codes and test counts in the evidence JSON.

A correctly-degraded deployment looks like this — and the reasons are the point:

```jsonc
{
  "status": "degraded",
  "degraded_reasons": [
    "livekit: not configured — real-time voice transport is unavailable",
    "sip: not configured — PSTN calling is unavailable"
  ]
}
```

`degraded` is not a failure. It means "running, with these specific capabilities missing". A
`200` with no reasons means everything is wired.

Then create the first organisation:

```bash
curl -X POST http://127.0.0.1:8000/api/v1/auth/setup -H "Content-Type: application/json" \
  -d '{"organisation_name":"Acme","email":"you@example.com","password":"a-long-password"}'
```

---

## 4. TLS

**The compose stack serves plain HTTP.** Terminate TLS at a reverse proxy.

`cookie_secure` defaults to **`False`**. Set it to `True` in `app.env` once you are behind TLS, or
the refresh cookie will travel in the clear if the stack is ever exposed directly.

### Caddy (simplest — automatic certificates)

```
calls.example.com {
    reverse_proxy /api/* 127.0.0.1:8000
    reverse_proxy /docs* 127.0.0.1:8000
    reverse_proxy /healthz 127.0.0.1:8000
    reverse_proxy /readyz 127.0.0.1:8000
    reverse_proxy * 127.0.0.1:3000
}
```

### nginx

```nginx
server {
    listen 443 ssl http2;
    server_name calls.example.com;

    ssl_certificate     /etc/letsencrypt/live/calls.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/calls.example.com/privkey.pem;

    # Rate-limit authentication. There is no built-in throttle (see KNOWN_ISSUES §5.1),
    # so this is not optional if the API is reachable from the internet.
    location /api/v1/auth/ {
        limit_req zone=auth burst=5 nodelay;
        proxy_pass http://127.0.0.1:8000;
    }

    location /api/ { proxy_pass http://127.0.0.1:8000; }
    location /      { proxy_pass http://127.0.0.1:3000; }
}
```

### WebRTC needs more than 443

LiveKit requires these reachable **directly**, not proxied:

| Port | Protocol | Purpose |
|---|---|---|
| 7880 | TCP | Signalling (can be proxied) |
| 7881 | TCP | ICE over TCP |
| 7882 | UDP | ICE over UDP |
| 3478 | UDP/TCP | TURN (coturn) |
| 5060 | UDP/TCP | SIP (if enabled) |

---

## 5. Operations

### Backups

```bash
# Database
docker compose exec postgres pg_dump -U aica aica | gzip > backup-$(date +%F).sql.gz

# Restore
gunzip -c backup-2026-09-18.sql.gz | docker compose exec -T postgres psql -U aica aica
```

`SECRETS_ENCRYPTION_KEY` **must** be backed up separately. A database dump without it contains
credentials that can never be decrypted.

#### Scheduled `aca-backup` archives (cron)

The portable full-instance archive (SQLite + knowledge files + manifests, see
[`PORTABLE_BACKUP_AND_RESTORE.md`](PORTABLE_BACKUP_AND_RESTORE.md)) is created by
`scripts/scheduled_backup.py` — the same service path as the console button, so a
cron job and a manual backup are byte-comparable:

```cron
# /etc/cron.d/aica-backup — daily 03:17, keep 14 archives, alert on failure
17 3 * * * aica cd /opt/ai-call-agent && .venv/bin/python scripts/scheduled_backup.py --keep 14 >> /var/log/aica-backup.log 2>&1
```

* `--keep N` prunes older `aca-backup-*.zip` files after a successful creation.
* The script exits non-zero on failure so cron mail/monitoring sees it.
* **Restore-test on a schedule too** — an untested backup is a rumour
  (a dry-run restore against a scratch copy; see CLOUD_DEPLOYMENT §11).
* Container deployments: run the same command on the host (the archive is
  written to the mounted `data/backups/` volume) or schedule it inside the
  `api` container — but never from two places at once (the restore/recreate
  path takes a single-run lock).

### Retention

`DEFAULT_RETENTION_DAYS=90` drives the retention purge job, which tombstones expired call audio and
records the purge in the audit log.

**If audio is stored on external object storage, the purge removes the reference, not the bytes.**
Configure a bucket lifecycle rule matching your retention window, or you will accumulate orphaned
recordings. See [`KNOWN_ISSUES.md`](KNOWN_ISSUES.md) §5.4.

### Piper TTS worker temp directory

Persistent-mode Piper synthesis streams WAV files through a **private temp
root** (`PIPER_WORKER_TEMP_DIR`, settings `piper_worker_temp_dir`):

* Empty (default) → the system temp directory.
* Set it to a **local** disk path (never a network or synced drive such as
  LucidLink/OneDrive): synthesis latency and file locking both suffer on
  network mounts, and the worker only ever cleans up its own files there.
* The directory is created on demand; give it the same free space you would
  give the audio cache (a long call's phrases are kilobytes each).
* `PIPER_TTS_MODE=legacy` (one process per phrase, no shared temp files)
  remains the documented rollback path — see `docs/VOICE_PROFILING.md`.

### Logs

```bash
docker compose logs -f api
docker compose logs -f worker
docker compose logs --tail=200 api | grep -i error
```

Containers use the `json-file` driver with `max-size: 10m, max-file: 3`.

### Monitoring

| Endpoint | Purpose |
|---|---|
| `/healthz` | Liveness — cheap, no dependencies |
| `/readyz` | Readiness — checks the database |
| `/api/v1/system/health` | Full health **with degraded reasons** |

**Alert on `degraded_reasons` being non-empty**, not on the HTTP status. The endpoint returns `200`
while degraded, because a degraded platform is still serving.

### Upgrades

```bash
git pull
docker compose --profile app build
docker compose --profile app run --rm api alembic upgrade head
docker compose --profile app up -d
```

Roll back the application with the previous image tag. **Migrations are not automatically
reversible** — test `alembic downgrade` on a copy first.

---

## 6. Production checklist

Before exposing this to the internet:

- [ ] `POSTGRES_PASSWORD` is a real password, not `change-me-before-first-start`
- [ ] `SECRET_KEY` generated with `openssl rand -hex 32`
- [ ] `SECRETS_ENCRYPTION_KEY` is a valid Fernet key, and is backed up separately
- [ ] `SECRETS_ENCRYPTION_KEY` backup verified by actually decrypting something
- [ ] `ENVIRONMENT=production`
- [ ] `COMMERCIAL_MODE` set correctly — `true` enforces the licence gate
- [ ] `cookie_secure=True` (only after TLS is actually working)
- [ ] `ALLOWED_ORIGINS` set to your real dashboard origin — not `*`
- [ ] `WEBHOOK_ALLOWED_HOSTS` set, or webhooks silently do nothing
- [ ] TLS terminated at a reverse proxy
- [ ] **Rate limiting on `/api/v1/auth/*`** — there is none built in
- [ ] `alembic current` matches the head revision
- [ ] `/api/v1/system/health` returns no unexpected `degraded_reasons`
- [ ] Backup job scheduled **and a restore actually tested**
- [ ] Object-store lifecycle rule matches `DEFAULT_RETENTION_DAYS`
- [ ] `python scripts/licence_gate.py` passes
- [ ] `python scripts/gen_licenses.py` regenerated `THIRD_PARTY_NOTICES.md`
- [ ] Reviewed [`SECURITY_REVIEW.md`](SECURITY_REVIEW.md) §5 open items

---

## 7. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| Startup: "Refusing to create the schema on PostgreSQL" | Database never migrated | `docker compose --profile app run --rm api alembic upgrade head` |
| Startup: "Database is at revision X but the code expects Y" | Migrations behind the code | Same as above |
| Startup: secret-related refusal | `SECRET_KEY` or `SECRETS_ENCRYPTION_KEY` unset | Generate both (§3.2) |
| `--profile sip up` starts nothing | SIP needs LiveKit | The `livekit` service is in the `sip` profile — check `docker compose --profile sip config` |
| `/health` reports `pgvector MISSING` | The Postgres `vector` extension is absent | Use the `pgvector/pgvector` image, or `CREATE EXTENSION vector` |
| Webhooks never fire | `WEBHOOK_ALLOWED_HOSTS` is empty | **Default-deny.** Add your hosts. |
| 429 / auth errors under load | No built-in rate limiting | Not the cause — check the reverse proxy |
| `uv` cache errors | Sandbox denies cache writes | `export UV_CACHE_DIR=<writable path>` |

---

## 8. What has and has not been tested

Being explicit, because a deployment guide that implies more testing than happened is worse than no
guide.

**Tested:** the dev-lite path end-to-end (146 tests); migration upgrade/downgrade/re-upgrade on
SQLite; the licence gate; lint and formatting.

**Not tested:** the Docker images have **never been built** (no Docker on the build machine);
LiveKit, coturn and the SIP gateway have **never been started**; PostgreSQL has **never been
connected to**; TLS termination is documented but unverified; the dashboard does not exist.

The compose file's image tags were resolved against live registries rather than guessed, and the
configuration is written from the upstream documentation — but **the stack has not been run**. Treat
§3 as a careful design, not a rehearsal.

---

## 9. Upgrade and rollback (V2 release contract)

Every release is a git revision plus an alembic head. Upgrade and rollback
are both rehearsed operations — never improvise one under pressure.

### Upgrade (previous release → new release)

1. **Stop writes.** Stop the app containers / dev servers so no migration
   runs against live traffic.
2. **Back up the database first** (Section 5 → Backups). For SQLite copy the
   file while WAL-safe; for Postgres take a logical dump. Name it with the
   OLD revision: `<db>.pre-<old-sha>`.
3. **Fetch the new revision** and check out the release tag/SHA:
   `git fetch origin && git checkout <new-sha>` — never force-push over a
   release; never `git checkout` a dirty tree (commit or stash first).
4. **Install dependencies** exactly as the release records them
   (`uv sync` / `npm ci` — lockfiles are part of the release).
5. **Run migrations:** `alembic upgrade head`. Read the migration list first
   (`alembic history`) — migrations are additive; destructive ones require a
   note in the release manifest.
6. **Start the stack** and run the release gate:
   `python scripts/release_check_v2.py --revision <new-sha>`
   The runner executes the suites itself — required: `lint`, `types`,
   `tests` (backend pytest, test count parsed from its output), `alembic`;
   the web suites (`build` → `tsc` → `vitest`) run by default
   (`--no-web` skips them and records the skip); `--suite api` adds live
   HTTP probes. Evidence is written only after every suite finished, and
   `all_ok` requires HEAD == expected, a clean tree, remote HEAD == tested
   HEAD, all required suites green and a non-zero test count.
7. **Smoke:** `/system/health` ok, login works, one agent opens in Studio,
   one evaluation run lists.

### Rollback (new → previous known-good)

1. **Stop the app** (same as upgrade step 1).
2. **Check out the previous revision:** `git checkout <old-sha>`.
3. **Restore dependencies** for that revision (`uv sync` / `npm ci`).
4. **Migrate DOWN only if the release shipped a downgrade script:**
   `alembic downgrade -1` per step back to the old head. If a migration has
   no `downgrade()` (data-destructive forward steps), do NOT run blind
   downgrades — restore the pre-upgrade database backup from step 2 of the
   upgrade instead. The backup is the guaranteed rollback path.
5. **Start the stack**, rerun `release_check_v2.py --revision <old-sha>`.
6. Record the incident: which revision, why, whether the DB was restored.

### Rules

* The **database backup is the only guaranteed data rollback**; alembic
  downgrades are best-effort and must be listed in the release manifest.
* Never mix revisions between API and web — they deploy as one unit.
* Never run migrations from two releases at once (rolling deploys are out of
  scope for this single-host product).
