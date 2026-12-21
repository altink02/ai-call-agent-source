#!/usr/bin/env bash
# Sanitized diagnostics for the local helper / owner.
#
# Collects everything needed to correlate an HTTP 500 or a React error digest with
# the originating server exception — WITHOUT printing secrets.
#
# Usage:  ./scripts/docker/diagnose.sh            # report to stdout
#         ./scripts/docker/diagnose.sh > diag.txt # save for sharing
#
# Redaction: any line containing SECRET/PASSWORD/TOKEN/API_KEY/BEARER and all
# JWT-looking strings (eyJ…) are replaced with [REDACTED] before output.
# This script is read-only: it starts nothing, stops nothing, deletes nothing.
set -uo pipefail

cd "$(dirname "$0")/../.."
COMPOSE_FILE="infra/docker/docker-compose.yml"

redact() {
  sed -E \
    -e 's/((SECRET|SECRET_KEY|SECRETS_ENCRYPTION_KEY|PASSWORD|TOKEN|API_KEY|BEARER|COOKIE)[A-Z_]*[=: ]+)[^"[:space:]]+/\1[REDACTED]/Ig' \
    -e 's/eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]*/[REDACTED-JWT]/g'
}

echo "=== ai-call-agent diagnostics (sanitized) ==="
echo "generated: $(date -u +%Y-%m-%dT%H:%M:%SZ)"

echo
echo "-- 1. source --"
echo "branch:  $(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo '?')"
echo "commit:  $(git rev-parse HEAD 2>/dev/null || echo '?')"
echo "remote:  $(git remote get-url origin 2>/dev/null || echo '?')"
echo "dirty files: $(git status --porcelain 2>/dev/null | wc -l | tr -d ' ')"
git status --porcelain 2>/dev/null | head -30

echo
echo "-- 2. host --"
uname -a 2>/dev/null || true
echo "disk:"
df -h . 2>/dev/null | sed -n '1,3p'

echo
echo "-- 3. docker --"
docker version --format 'client {{.Client.Version}} / server {{.Server.Version}}' 2>&1 | head -2
docker info --format 'mem_limit={{.MemTotal}} cpus={{.NCPU}}' 2>/dev/null || echo "daemon unreachable"
echo "images (ai-call-agent):"
docker images --format '{{.Repository}}:{{.Tag}}  {{.ID}}  created {{.CreatedSince}}' 2>/dev/null \
  | grep -Ei 'aica|ai-call|ollama|pgvector|valkey|livekit' || echo "  (none)"
echo "containers:"
docker ps -a --format '{{.Names}}  {{.Status}}  {{.Image}}' 2>/dev/null | grep -Ei 'aica' || echo "  (none)"

echo
echo "-- 4. compose config check (secrets redacted) --"
docker compose -f "$COMPOSE_FILE" --profile local --profile app config 2>&1 | redact | \
  grep -E 'API_BASE_URL|API_INTERNAL_URL|DATABASE_URL|profiles|BUILD_REVISION|image:' | head -40

echo
echo "-- 5. source vs running image --"
echo "source commit: $(git rev-parse HEAD 2>/dev/null || echo '?')"
IMG_SHA=$(docker inspect aica-api --format '{{.Config.Image}}|{{.Created}}' 2>/dev/null || echo 'n/a')
echo "aica-api image: $IMG_SHA"
if curl -fsS -m 3 http://127.0.0.1:8000/api/v1/version 2>/dev/null | redact; then echo; fi
echo "(a restart reuses the old image — a new commit is only live after start.sh --build)"

echo
echo "-- 6. API log excerpt (errors, redacted, last 60 matching lines) --"
docker logs aica-api --since 24h 2>&1 | redact | grep -Ei 'error|exception|traceback|500 |critical' \
  | tail -60 || echo "  (no api container / no matches)"

echo
echo "-- 7. WEB log excerpt — React digest correlation (redacted) --"
echo "React #441 is a wrapper; the digest below keys into the web log and the api log above."
docker logs aica-web --since 24h 2>&1 | redact | grep -Ei 'digest|error|exception|unhandled|fetch failed|ECONNREFUSED|441' \
  | tail -60 || echo "  (no web container / no matches)"

echo
echo "-- 8. worker log excerpt (redacted) --"
docker logs aica-worker --since 24h 2>&1 | redact | grep -Ei 'error|exception|traceback' \
  | tail -30 || echo "  (no worker container / no matches)"

echo
echo "-- 9. endpoint probes --"
probe() { printf '%-42s' "$1"; curl -s -o /dev/null -w '%{http_code}\n' -m 4 "$1" 2>/dev/null || echo "unreachable"; }
probe http://127.0.0.1:8000/healthz
probe http://127.0.0.1:8000/api/v1/version
probe http://127.0.0.1:8000/api/v1/auth/setup-status
probe http://127.0.0.1:3000/login
probe http://127.0.0.1:3000/

echo
echo "-- 10. known Phase-1 findings still present? --"
grep -q 'API_BASE_URL: http://api:8000' "$COMPOSE_FILE" \
  && echo "compose sets API_BASE_URL: OK (web reads it)" \
  || echo "compose sets API_BASE_URL: MISSING — SSR will default to 127.0.0.1:8000 inside the container"
grep -q 'output: "standalone"' apps/web/next.config.ts \
  && echo "next standalone output: OK" \
  || echo "next standalone output: MISSING — Dockerfile.web build will fail"
[ -f apps/web/app/error.tsx ] && echo "error boundary (app/error.tsx): OK" \
  || echo "error boundary (app/error.tsx): MISSING — SSR exceptions surface as raw React digests"
grep -q 'profiles: \["local"\]' "$COMPOSE_FILE" \
  && echo "CPU-only ollama profile (local): OK" \
  || echo "CPU-only ollama profile (local): MISSING"

echo
echo "=== end of report ==="
echo "Share this file after a redaction spot-check. Next command after fixing:"
echo "  ./scripts/docker/start.sh && ./scripts/docker/status.sh"
