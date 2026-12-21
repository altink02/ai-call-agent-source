# Sanitized diagnostics (Windows twin of scripts/docker/diagnose.sh).
# Correlates HTTP 500 / React digests with the originating server exception.
# Redacts SECRET/PASSWORD/TOKEN/API_KEY values and JWT-looking strings.
# Usage:  powershell -ExecutionPolicy Bypass -File scripts\docker\diagnose.ps1 > diag.txt
$ErrorActionPreference = "Continue"
Set-Location (Join-Path $PSScriptRoot "..\..")

function Redact([string]$text) {
    if ($null -eq $text) { return $text }
    $text = [regex]::Replace($text,
        '(?i)((SECRET|PASSWORD|TOKEN|API_KEY|BEARER|COOKIE)[A-Z_]*[=: ]+)[^\s"]+', '$1[REDACTED]')
    $text = [regex]::Replace($text, 'eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]+', '[REDACTED-JWT]')
    return $text
}

Write-Host "=== ai-call-agent diagnostics (sanitized) ==="
Write-Host "generated: $((Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ'))"

Write-Host "`n-- 1. source --"
Write-Host "branch: $(git rev-parse --abbrev-ref HEAD 2>$null)"
Write-Host "commit: $(git rev-parse HEAD 2>$null)"
Write-Host "dirty files: $((git status --porcelain 2>$null | Measure-Object -Line).Lines)"
git status --porcelain 2>$null | Select-Object -First 30

Write-Host "`n-- 2. host --"
Write-Host "$([System.Environment]::OSVersion.VersionString) · $((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory / 1GB -as [int]) GB RAM"
Get-PSDrive -PSProvider FileSystem | Where-Object {$_.Free} |
    Select-Object Name, @{n="FreeGB";e={[math]::Round($_.Free/1GB,1)}} | Format-Table -AutoSize

Write-Host "`n-- 3. docker --"
docker version --format 'client {{.Client.Version}} / server {{.Server.Version}}' 2>&1 | Select-Object -First 2
docker info --format 'mem_limit={{.MemTotal}} cpus={{.NCPU}}' 2>$null
Write-Host "images:"
docker images --format '{{.Repository}}:{{.Tag}}  {{.ID}}  {{.CreatedSince}}' 2>$null |
    Select-String -Pattern 'aica|ai-call|ollama|pgvector|valkey|livekit'
Write-Host "containers:"
docker ps -a --format '{{.Names}}  {{.Status}}  {{.Image}}' 2>$null | Select-String 'aica'

Write-Host "`n-- 4. compose config (redacted) --"
$cfg = docker compose -f "infra/docker/docker-compose.yml" --profile local --profile app config 2>&1 | Out-String
Redact $cfg -split "`n" | Select-String 'API_BASE_URL|API_INTERNAL_URL|DATABASE_URL|profiles|image:' |
    Select-Object -First 40

Write-Host "`n-- 5. source vs running image --"
Write-Host "source commit: $(git rev-parse HEAD 2>$null)"
Write-Host "aica-api image: $(docker inspect aica-api --format '{{.Config.Image}}|{{.Created}}' 2>$null)"
try {
    $v = Invoke-WebRequest "http://127.0.0.1:8000/api/v1/version" -TimeoutSec 3 -UseBasicParsing
    Redact $v.Content
} catch { Write-Host "(api not answering)" }

Write-Host "`n-- 6. API log excerpt (errors, redacted) --"
$apiLogs = docker logs aica-api --since 24h 2>&1 | Out-String
Redact $apiLogs -split "`n" | Select-String -Pattern 'error|exception|traceback|500 |critical' |
    Select-Object -Last 60

Write-Host "`n-- 7. WEB log excerpt — React digest correlation (redacted) --"
Write-Host "React #441 is a wrapper; the digest below keys into this log and the api log above."
$webLogs = docker logs aica-web --since 24h 2>&1 | Out-String
Redact $webLogs -split "`n" | Select-String -Pattern 'digest|error|exception|unhandled|fetch failed|ECONNREFUSED|441' |
    Select-Object -Last 60

Write-Host "`n-- 8. endpoint probes --"
foreach ($u in @(
    "http://127.0.0.1:8000/healthz",
    "http://127.0.0.1:8000/api/v1/version",
    "http://127.0.0.1:8000/api/v1/auth/setup-status",
    "http://127.0.0.1:3000/login",
    "http://127.0.0.1:3000/"
)) {
    $code = try { (Invoke-WebRequest $u -TimeoutSec 4 -UseBasicParsing).StatusCode } catch { "unreachable" }
    Write-Host ("{0,-48} {1}" -f $u, $code)
}

Write-Host "`n-- 9. known Phase-1 findings still present? --"
$composeText = Get-Content "infra/docker/docker-compose.yml" -Raw
if ($composeText -match 'API_BASE_URL: http://api:8000') { "compose sets API_BASE_URL: OK" }
else { "compose sets API_BASE_URL: MISSING — SSR will default to 127.0.0.1:8000 inside the container" }
if ((Get-Content "apps/web/next.config.ts" -Raw) -match 'output: "standalone"') { "next standalone output: OK" }
else { "next standalone output: MISSING — Dockerfile.web build will fail" }
if (Test-Path "apps/web/app/error.tsx") { "error boundary (app/error.tsx): OK" }
else { "error boundary (app/error.tsx): MISSING — SSR exceptions surface as raw React digests" }

Write-Host "`n=== end of report ==="
Write-Host "Next after a fix:  powershell -File scripts\docker\start.ps1  then  status.ps1"
