# Stop the stack WITHOUT touching data (Windows twin of scripts/docker/stop.sh).
# Never deletes volumes, never prunes, never removes images.
# Usage:  powershell -ExecutionPolicy Bypass -File scripts\docker\stop.ps1
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..\..")
& docker compose -f "infra/docker/docker-compose.yml" --profile local --profile app down
exit $LASTEXITCODE
