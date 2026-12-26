#!/usr/bin/env bash
# Show the stack's true state: containers, health, source vs running-image revision,
# disk, and Docker's memory limit. Read-only — starts nothing, stops nothing.
set -euo pipefail

cd "$(dirname "$0")/../.."
COMPOSE_FILE="infra/docker/docker-compose.yml"

echo "== ai-call-agent status =="
echo
echo "-- source --"
echo "branch:   $(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo '?')"
echo "commit:   $(git rev-parse HEAD 2>/dev/null || echo '?')"
DIRTY=$(git status --porcelain 2>/dev/null | wc -l | tr -d ' ')
echo "dirty:    $DIRTY file(s)"

echo
echo "-- containers --"
docker compose -f "$COMPOSE_FILE" --profile local --profile app ps 2>/dev/null || \
  echo "(compose not resolvable — is docker running?)"

echo
echo "-- running image revision (GET /api/v1/version) --"
if curl -fsS -m 3 http://127.0.0.1:8000/api/v1/version >/dev/null 2>&1; then
  curl -fsS -m 3 http://127.0.0.1:8000/api/v1/version
  echo
  IMG=$(docker inspect aica-api --format '{{.Image}}' 2>/dev/null || echo '?')
  echo "aica-api image id: $IMG"
  echo "(a restart reuses the old image — only 'start.sh --build' bakes a new commit)"
else
  echo "API not answering on 127.0.0.1:8000 (not running, or still starting)."
fi

echo
echo "-- resources --"
df -h . | tail -1 | awk '{print "workspace disk: "$4" free of "$2" ("$5" used)"}'
if docker info >/dev/null 2>&1; then
  docker info --format 'docker memory limit: {{.MemTotal}} bytes' 2>/dev/null || true
  docker info --format 'cpus: {{.NCPU}}' 2>/dev/null || true
else
  echo "docker daemon: not reachable"
fi
