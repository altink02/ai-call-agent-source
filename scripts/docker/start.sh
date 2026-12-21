#!/usr/bin/env bash
# Start the local-first stack: PostgreSQL + API + worker + web + CPU-only Ollama.
#
# Idempotent: safe to run when everything is already up (builds are cached,
# migrations are a no-op at head, secrets are generated only when missing).
#
# Usage:
#   ./scripts/docker/start.sh              # full local workflow (profiles: local, app)
#   ./scripts/docker/start.sh --no-ollama  # app only, no model backend
#   ./scripts/docker/start.sh --no-build   # skip image rebuild (faster restart)
#
# Never deletes volumes, never prints secrets, never pulls a GPU profile.
set -euo pipefail

cd "$(dirname "$0")/../.."
COMPOSE_FILE="infra/docker/docker-compose.yml"
COMPOSE=(docker compose -f "$COMPOSE_FILE")

PROFILE_ARGS=(--profile local --profile app)
NO_OLLAMA=0
NO_BUILD=0
for arg in "$@"; do
  case "$arg" in
    --no-ollama) PROFILE_ARGS=(--profile app); NO_OLLAMA=1 ;;
    --no-build)  NO_BUILD=1 ;;
    *) echo "unknown option: $arg" >&2; exit 2 ;;
  esac
done

echo "== ai-call-agent local start =="

# --------------------------------------------------------------------------
# 1. Prerequisites — fail with instructions, never silently continue.
# --------------------------------------------------------------------------
command -v docker >/dev/null 2>&1 || {
  echo "FAIL: docker is not installed or not on PATH." >&2
  echo "      Install Docker Desktop (Windows/macOS) or Docker Engine (Linux)," >&2
  echo "      then re-run this script." >&2
  exit 1
}
docker info >/dev/null 2>&1 || {
  echo "FAIL: the Docker daemon is not running (or this user cannot reach it)." >&2
  echo "      Start Docker Desktop / the docker service, then re-run." >&2
  exit 1
}

# --------------------------------------------------------------------------
# 2. Secrets — generate ONCE, into infra/docker/app.env only. Never echoed.
# --------------------------------------------------------------------------
ENV_FILE="infra/docker/app.env"
if [ ! -f "$ENV_FILE" ]; then
  cp infra/docker/app.env.example "$ENV_FILE"
  echo "created $ENV_FILE from the example (secrets still empty)."
fi
if ! grep -q '^SECRET_KEY=..*' "$ENV_FILE" || ! grep -q '^SECRETS_ENCRYPTION_KEY=..*' "$ENV_FILE"; then
  gen() { python3 -c 'import secrets; print(secrets.token_urlsafe(48))' 2>/dev/null \
       || openssl rand -base64 48 | tr -d '\n'; }
  SECRET=$(gen); ENC=$(gen)
  [ -n "$SECRET" ] && [ -n "$ENC" ] || { echo "FAIL: could not generate secrets." >&2; exit 1; }
  # Only fill what is empty; never overwrite an existing key (rotation locks sessions out).
  grep -q '^SECRET_KEY=..*' "$ENV_FILE" || sed -i.bak "s|^SECRET_KEY=.*|SECRET_KEY=$SECRET|" "$ENV_FILE"
  grep -q '^SECRETS_ENCRYPTION_KEY=..*' "$ENV_FILE" || sed -i.bak "s|^SECRETS_ENCRYPTION_KEY=.*|SECRETS_ENCRYPTION_KEY=$ENC|" "$ENV_FILE"
  rm -f "$ENV_FILE.bak"
  echo "generated missing secrets in $ENV_FILE (values not displayed)."
fi

# POSTGRES_PASSWORD is required by compose interpolation (postgres is stateful).
if ! grep -q '^POSTGRES_PASSWORD=..*' "$ENV_FILE"; then
  PG=$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))' 2>/dev/null || openssl rand -base64 32 | tr -d '\n')
  printf '\nPOSTGRES_PASSWORD=%s\n' "$PG" >> "$ENV_FILE"
  echo "generated POSTGRES_PASSWORD in $ENV_FILE (value not displayed)."
fi

# ---------------------------------------------------------------------------
# 3. Source revision baked into the images (restart ≠ rebuild; see /version).
# ---------------------------------------------------------------------------
export BUILD_REVISION="${BUILD_REVISION:-$(git rev-parse HEAD 2>/dev/null || echo unknown)}"
echo "source commit: $BUILD_REVISION"

# --------------------------------------------------------------------------
# 4. Build + start.
# --------------------------------------------------------------------------
UP_ARGS=("${PROFILE_ARGS[@]}")
[ "$NO_BUILD" -eq 1 ] || UP_ARGS+=(--build)
echo "running: docker compose up -d ${UP_ARGS[*]}"
"${COMPOSE[@]}" up -d "${UP_ARGS[@]}"

# --------------------------------------------------------------------------
# 5. Migrations — exactly once per start, with useful failure output.
#    (RUN_MIGRATIONS=false in compose: migrations are never implicit.)
# --------------------------------------------------------------------------
echo "applying database migrations (alembic upgrade head)..."
if ! MIG_OUT=$("${COMPOSE[@]}" run --rm api alembic upgrade head 2>&1); then
  echo "FAIL: migrations did not apply. Output:" >&2
  echo "$MIG_OUT" >&2
  echo "The database volume was NOT modified beyond what alembic already applied." >&2
  echo "Inspect with: ./scripts/docker/status.sh   then   ./scripts/docker/diagnose.sh" >&2
  exit 1
fi
echo "migrations at head."

# --------------------------------------------------------------------------
# 6. Wait for health, then report — no secrets, no false success.
# --------------------------------------------------------------------------
echo "waiting for services (max 90s)..."
READY=0
for _ in $(seq 1 45); do
  API_OK=$(curl -fsS -m 3 http://127.0.0.1:8000/healthz >/dev/null 2>&1 && echo 1 || echo 0)
  WEB_OK=$(curl -fsS -m 3 http://127.0.0.1:3000/ >/dev/null 2>&1 && echo 1 || echo 0)
  if [ "$API_OK" = 1 ] && [ "$WEB_OK" = 1 ]; then READY=1; break; fi
  sleep 2
done

"${COMPOSE[@]}" ps
echo
if [ "$READY" = 1 ]; then
  echo "OK: API http://127.0.0.1:8000  ·  dashboard http://127.0.0.1:3000"
  echo "    model backend: $([ "$NO_OLLAMA" = 1 ] && echo 'not started (--no-ollama)' || echo 'http://127.0.0.1:11434 (Ollama, CPU profile)')"
  echo "    next: open http://127.0.0.1:3000 and sign in."
else
  echo "PARTIAL: not every service answered within 90s." >&2
  echo "         Run ./scripts/docker/diagnose.sh and check the api/web log excerpts." >&2
  exit 1
fi
