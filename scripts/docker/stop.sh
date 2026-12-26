#!/usr/bin/env bash
# Stop the stack WITHOUT touching data.
#
# Idempotent. Never uses -v/--volumes, never prunes, never removes images:
# postgres-data / valkey-data / ollama-models all survive `stop`.
set -euo pipefail

cd "$(dirname "$0")/../.."
COMPOSE_FILE="infra/docker/docker-compose.yml"

# Same profile set as start.sh so compose can resolve every service definition;
# `down` then stops whatever is running regardless of profile.
exec docker compose -f "$COMPOSE_FILE" --profile local --profile app down "$@"
