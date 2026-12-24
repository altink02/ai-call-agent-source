# Cloud & Linux deployment (V2.2 Phase F)

The provider-neutral workflow for running this platform on a Linux host —
your own machine, a rack server, or any VM you already have. **No cloud
account is required, created or referenced anywhere in this guide; nothing
here activates an external service.** Everything runs from the repository
plus distro packages.

Deep detail lives in [`DEPLOYMENT.md`](DEPLOYMENT.md) (TLS configs, the
upgrade/rollback contract, troubleshooting); this document is the Phase F
end-to-end owner workflow and the honest record of what has and has not
been run.

**Evidence class:** the compose/Dockerfile contracts are enforced by
`tests/test_v22_deploy_contract.py` (12 tests — port binding, healthchecks,
volumes, limits, profile exclusivity, backup script). **Docker itself is
NOT available in this build environment, so no container has been started
here** — §13 lists exactly what WorkBuddy must run, command by command.
Nothing in this document is a production-readiness claim.

---

## 1. Deployment modes

| Mode | Data flow | When to use |
| --- | --- | --- |
| **local-only** | Everything on one host: API, DB, LLM, STT, TTS. Zero off-host traffic. | The default. Owner workstation, air-gapped box, evaluation. |
| **hybrid** | Core on one host; an authorized inference server on the LAN (or a single paid API you switch on deliberately). | Bigger model than the box can run, still no data leaving the site except to a endpoint you named. |
| **full-cloud** | LLM routes are external paid APIs (credentials required, `external_ai` flag ON). STT/TTS can stay local. | Only when you accept the cost and the data flow — the manifest's disclosure statement says exactly what is authorized. |

The modes map to the runtime profiles in
[`MODEL_RUNTIME_PROFILES.md`](MODEL_RUNTIME_PROFILES.md) §4. The switch
between them is configuration, not a rebuild: provider rows + the
`external_ai` feature flag + `RUNTIME_PROFILE`.

---

## 2. Ubuntu host install (provider-neutral)

```bash
# 1. Base packages (distro repositories only — no vendor account, no sign-up)
sudo apt-get update
sudo apt-get install -y ca-certificates curl git ufw

# 2. Docker Engine from the distro/official apt repos (pick ONE you trust;
#    both are package installs, neither creates a cloud account)
#    - distro:   sudo apt-get install -y docker.io docker-compose-v2
#    - official: follow docs.docker.com engine install for your Ubuntu LTS
sudo usermod -aG docker "$USER"   # then re-login

# 3. Source
git clone <your-clone-url> ai-call-agent && cd ai-call-agent

# 4. Secrets (see §5) and the compose env
cp infra/docker/.env.example infra/docker/.env
cp infra/docker/app.env.example infra/docker/app.env
```

Python-only path (no Docker at all — the **dev-lite** profile):

```bash
sudo apt-get install -y python3.12 python3-venv
python scripts/dev.py setup && python scripts/dev.py migrate && python scripts/dev.py dev
```

dev-lite is SQLite, single-process, loopback-only — ideal for the owner's
Windows workstation too (`docs/DEPLOYMENT.md` §2).

---

## 3. Stack bring-up (profiles)

The compose file (`infra/docker/docker-compose.yml`) is profile-driven;
every published port binds **`127.0.0.1` unless `BIND_ADDRESS` says
otherwise** (contract-tested):

```bash
# Database only — always safe
docker compose -f infra/docker/docker-compose.yml up -d

# Local-first owner workflow (recommended): app + CPU inference
./scripts/docker/start.sh

# Or explicitly:
docker compose -f infra/docker/docker-compose.yml \
  --profile local --profile app up -d --build     # CPU-only Ollama
docker compose -f infra/docker/docker-compose.yml \
  --profile gpu   --profile app up -d --build     # NVIDIA host only
```

| Profile | Runs | Needs |
| --- | --- | --- |
| *(default)* | postgres | nothing else |
| `cache` | valkey (queue/rate-limit) | — |
| `voice` | livekit + coturn | UDP 7882/3478 reachable for WebRTC callers |
| `sip` | livekit-sip | a carrier trunk (never configured by this guide) |
| `app` | api + worker + web | `cache` implied via depends |
| `local` | ollama-cpu | CPU only — the owner's 16 GB / no-GPU box |
| `gpu` | ollama (NVIDIA) | NVIDIA GPU + container toolkit |

`local` and `gpu` share one host port and one model volume on purpose:
enabling both fails loudly instead of silently splitting weights
(contract-tested). Migrations are **never** run at boot
(`RUN_MIGRATIONS=false`, contract-tested) — run them explicitly:

```bash
docker compose -f infra/docker/docker-compose.yml --profile app run --rm api alembic upgrade head
```

Helper scripts: `./scripts/docker/start.sh | status.sh | stop.sh | diagnose.sh`
(the last one is read-only and redacts secrets).

---

## 4. Persistent storage

| What | Where it lives | Survives rebuilds |
| --- | --- | --- |
| PostgreSQL data | volume `postgres-data` | ✓ |
| Queue/rate-limit state | volume `valkey-data` | ✓ |
| LLM weights (Ollama) | volume `ollama-models` | ✓ |
| STT/TTS weights (Whisper, Piper voices, Silero) | volume `model-data` → `/models` in api+worker (`MODEL_DIR`, `PIPER_VOICES_DIR`) | ✓ (contract-tested) |
| Uploads, knowledge files, recordings | image `/app/data/**` — **mount a host volume here for real deployments** (see below) | only if mounted |
| Backups (`aca-backup-*.zip`) | host `data/backups/` (git-ignored) — copy off-host yourself | host-side |

Model files are **never downloaded by the platform**. After the first
start, copy weights in:

```bash
# example: whisper-small + one piper voice into the shared model volume
docker compose -f infra/docker/docker-compose.yml --profile app run --rm api \
  ls -la /models            # see what is already there
# copy from your existing machine (see §12 for the Windows side)
```

For uploads/recordings on a real host, add a bind mount to the `api` and
`worker` services (documented change, kept out of the default file so the
example stays copy-paste safe):

```yaml
    volumes:
      - model-data:/models
      - /srv/aica/data:/app/data   # host-persistent uploads + recordings
```

---

## 5. Environment and secrets

Two files, never committed (both `.env` files are git-ignored):

| File | Holds |
| --- | --- |
| `infra/docker/.env` | compose-level: `POSTGRES_PASSWORD` (no default on purpose — unset aborts the start), ports, `BIND_ADDRESS` |
| `infra/docker/app.env` | application: `SECRET_KEY`, `SECRETS_ENCRYPTION_KEY` (Fernet, base64 of 32 bytes), `ALLOWED_ORIGINS`, optional provider keys |

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"   # SECRET_KEY
python -c "import base64,os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())"  # SECRETS_ENCRYPTION_KEY
```

Rules that are enforced, not just advised:

* `COMMERCIAL_MODE=true` + `DEVELOPMENT_MODE=true` fails the licence gate
  (`scripts/licence_gate.py`) — simulated stand-ins must be off in
  commercial mode.
* `ALLOWED_ORIGINS` may not be `*` (the API refuses to start).
* Rotating `SECRETS_ENCRYPTION_KEY` makes stored provider credentials
  undecryptable — rotate credentials instead, or keep the key with the
  backups (see `PORTABLE_BACKUP_AND_RESTORE.md` §8).
* Webhooks are refused unless the target host is in `WEBHOOK_ALLOWED_HOSTS`
  (empty = deliver nowhere = safe default).
* Backups and customer data are git-ignored by construction
  (`data/backups/`, `data/*.db`); nothing in this workflow writes secrets
  into the repository.

Optional provider keys (`OPENAI_API_KEY`, …) stay empty for a fully-local,
zero-cost deployment.

---

## 6. HTTPS / reverse proxy

The stack speaks plain HTTP internally; terminate TLS at a reverse proxy
in front (configs in `DEPLOYMENT.md` §4 — Caddy with automatic
certificates, or nginx + certbot). After TLS:

* set `COOKIE_SECURE=true` in `app.env` (the refresh cookie must not
  travel in the clear),
* set `ALLOWED_ORIGINS=https://your-domain`,
* keep `NEXT_PUBLIC_API_URL` pointing at the browser-reachable URL.

WebRTC/SIP ports (7880–7882/udp, 3478, 5060) are direct-serve, not
proxied — firewall them per §7.

---

## 7. Firewall and exposure policy

```bash
sudo ufw default deny incoming
sudo ufw allow OpenSSH
sudo ufw allow 443/tcp          # HTTPS (dashboard + API via proxy)
sudo ufw allow 7881/tcp          # LiveKit ICE/TCP   — voice deployments only
sudo ufw allow 7882/udp          # LiveKit ICE/UDP   — voice deployments only
sudo ufw allow 3478/udp 3478/tcp # TURN              — voice deployments only
sudo ufw allow 5060/udp 5060/tcp # SIP               — only if telephony is on
sudo ufw enable
```

**Never expose** (all default to loopback — contract-tested; `BIND_ADDRESS`
exists precisely so exposure is a deliberate act):

| Service | Port | Why it must stay private |
| --- | --- | --- |
| PostgreSQL | 5432 | the entire customer database |
| Valkey | 6379 | queue + rate-limit state |
| API | 8000 | admin surface; only the proxy reaches it |
| llama.cpp / Ollama / vLLM | 8080/11434/8001 | inference endpoints — prompts would be one open port away |
| LiveKit signalling | 7880 | only if the proxy fronts it; never raw on the internet |
| SQLite file / model volumes | — | filesystem, not ports: never a shared/world-readable path |

Internal speech services (STT/TTS workers) have no published ports at all —
they run inside the api/worker containers.

Auth: argon2 password hashing, short-lived JWTs in httpOnly cookies, and
the owner-only surfaces (backups, restore, model manifest) additionally
require the **superadmin** role — contract-tested at the API layer
(`tests/test_v22_backup.py`, `tests/test_v22_model_manifest.py`).

---

## 8. Private inference endpoints

* **Same host:** register the provider with a loopback URL
  (`http://127.0.0.1:8080/v1`) — the write path rejects any "local" row
  that targets a public address (`core/local_endpoints.py`).
* **Inside compose:** service names resolve on the compose network
  (e.g. `http://ollama-cpu:11434/v1`); vouch for extra names with
  `LOCAL_PROVIDER_EXTRA_HOSTS` if DNS is not yet up when the row is saved.
* **Host-run runtime from a container:** `host.docker.internal` is
  pre-wired (`extra_hosts` in compose).
* **Another machine (LAN):** `is_local=False` + flip the `external_ai`
  feature flag — that flag **is** the owner authorization, and the model
  manifest's `authorization.statement` is the data-flow disclosure
  (`MODEL_RUNTIME_PROFILES.md` §5). With the flag off, remote rows are not
  registered, not decrypted and not probed.

Nothing in the platform sends data anywhere the owner has not configured
and authorized; the manifest proves it entry by entry.

---

## 9. Health checks and resource limits

* `GET /healthz` (liveness) and the readiness endpoint report `degraded`
  honestly when optional subsystems are missing — the api container's
  Docker healthcheck uses `/healthz` (contract-tested).
* postgres, valkey, livekit and api all carry compose healthchecks; api and
  worker wait for `service_healthy` dependencies.
* Resource ceilings on `api` (2 CPU / 3 GB), `worker` (1 CPU / 1 GB) and
  `web` (1 CPU / 1 GB) are set via `deploy.resources.limits`
  (contract-tested). They are ceilings for a 16 GB host — tune them in the
  compose file; `valkey` already caps at `VALKEY_MAXMEMORY` with
  `noeviction` so a queue never silently drops work.
* JSON log rotation is on for every service (10 MB × 3).

---

## 10. Backup scheduling

**SQLite (dev-lite / single host)** — cron + the same code path the
dashboard button uses:

```cron
# /etc/cron.d/aica-backup — daily 03:17, keep 14 archives, alert on failure
17 3 * * * aica cd /opt/ai-call-agent && .venv/bin/python scripts/scheduled_backup.py --keep 14 >> /var/log/aica-backup.log 2>&1
```

`scripts/scheduled_backup.py` creates an `aca-backup` archive (WAL-safe
snapshot + checksums + secret-leak scan), prunes to `--keep`, and prints
one JSON line per run (`ok`, `archive`, `bytes`, `rows`, `pruned`);
non-zero exit on failure so cron mail/monitoring sees it. Contract-tested
in `tests/test_v22_deploy_contract.py`.

**PostgreSQL (container stack)** — logical dumps, per `DEPLOYMENT.md` §5:

```cron
17 3 * * * aica cd /opt/ai-call-agent && docker compose -f infra/docker/docker-compose.yml exec -T postgres pg_dump -U aica aica | gzip > /srv/aica/backups/aica-$(date +\%F).sql.gz
```

Verify restores on a schedule too — an untested backup is a rumour
(`PORTABLE_BACKUP_AND_RESTORE.md` §10). Copy archives/dumps **off the
host**; the archive contains the whole database.

---

## 11. Upgrade and rollback

Follow the release contract in `DEPLOYMENT.md` §9 verbatim (stop writes →
backup → checkout → sync → `alembic upgrade head` → release gate → smoke;
rollback = previous revision + restore, never blind downgrades). Phase F
additions for containers:

```bash
# confirm what is actually running vs what you checked out
docker compose -f infra/docker/docker-compose.yml --profile app exec api \
  python -c "import os; print(os.environ.get('BUILD_REVISION'))"
# GET /api/v1/version returns the same value — restart without rebuild is visible
```

* API and web deploy **as one unit** (never mix revisions).
* `model-data`, `postgres-data`, `valkey-data` volumes are untouched by
  rebuilds — `docker compose down` (without `-v`) preserves them;
  `down -v` is data destruction and is never part of an upgrade.
* Windows ↔ Linux migration (a move, not an upgrade) is §12.

---

## 12. Windows ↔ Linux migration

1. **On Windows:** System → Backups → Create (include recordings only if
   needed) → download the zip. Note the source paths from
   `config/model_manifest.json` inside it.
2. **On Linux:** bring up the stack (§3), run migrations, then
   System → Backups → Validate → Preview → type the token → Restore —
   or use the API directly (`PORTABLE_BACKUP_AND_RESTORE.md` §4).
3. **Remap paths:** set `MODEL_DIR`, `PIPER_VOICES_DIR`, and the endpoint
   base URLs to the Linux locations (table in
   `MODEL_RUNTIME_PROFILES.md` §3); copy the actual weight files into
   `model-data` (`docker cp` or direct copy into the volume).
4. **Secrets travel separately:** `SECRET_KEY` and
   `SECRETS_ENCRYPTION_KEY` must be set on the target *before* restore, or
   sessions break and provider credentials stay undecryptable.
5. **Verify:** manifest shows the new locations with
   `files_present: true` / `reachable: true`; row counts match the archive;
   run the same baseline scenarios (Phase I does this formally).

Same-machine restore (disaster recovery) skips steps 1–3: the archive
never left the host.

---

## 13. What has NOT been run here (honest matrix)

| Item | Status in this build environment | Reproduce on real hardware (WorkBuddy) |
| --- | --- | --- |
| Docker image build (`Dockerfile.api`, `Dockerfile.web`) | **NOT_RUN** — no Docker daemon in this sandbox | `docker compose -f infra/docker/docker-compose.yml --profile app build` |
| Compose stack start (postgres/api/worker/web) | **NOT_RUN** | `./scripts/docker/start.sh` then `./scripts/docker/status.sh` |
| `local` (ollama-cpu) / `gpu` profiles | **NOT_RUN** — no Docker; no GPU here | `./scripts/docker/start.sh` (CPU) / `--profile gpu` (NVIDIA host) |
| PostgreSQL migrate + `alembic upgrade head` in-container | **NOT_RUN** | `docker compose ... --profile app run --rm api alembic upgrade head && ... alembic current` |
| TLS termination (Caddy/nginx) | **NOT_RUN** — documented in `DEPLOYMENT.md` §4, unverified | issue a cert on a domain you control; set `COOKIE_SECURE=true` |
| ufw firewall activation | **NOT_RUN** — not this sandbox's host | §7 commands; confirm with `sudo ufw status` |
| Backup cron over a week | **NOT_RUN** (single-shot runs are contract-tested) | install the §10 crontab; check `/var/log/aica-backup.log` for 7 daily `ok:true` lines |
| Windows → Linux restore on two real machines | **NOT_RUN** — Phase I acceptance owns this | §12 steps on both machines |
| Voice stack under load (LiveKit/SIP/TURN) | **NOT_RUN** (unchanged from `DEPLOYMENT.md` §8) | Phase I / WorkBuddy voice acceptance |

Re-running any row means running exactly the command shown — no hidden
prerequisites beyond §2. Until a row moves to PASS on real hardware, this
document remains a carefully contract-tested design, **not** a deployment
claim.

---

## 14. Quick reference

| Task | Command / place |
| --- | --- |
| Start (owner default) | `./scripts/docker/start.sh` |
| Status / stop / diagnose | `./scripts/docker/status.sh` · `stop.sh` · `diagnose.sh` |
| Migrations | `docker compose ... run --rm api alembic upgrade head` |
| Scheduled backup (SQLite) | cron + `scripts/scheduled_backup.py` (§10) |
| Manual backup | System → Backups → Create |
| Restore | System → Backups → Validate → Preview → token → Restore |
| See what runs where | Settings → AI Models → model manifest |
| Release upgrade/rollback | `DEPLOYMENT.md` §9 |
| Full deep-dive | `DEPLOYMENT.md` |
