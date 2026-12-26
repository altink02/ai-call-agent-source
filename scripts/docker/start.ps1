# Start the local-first stack (Windows PowerShell twin of scripts/docker/start.sh).
# Idempotent · never deletes volumes · never prints secrets · CPU profile only.
# Usage:  powershell -ExecutionPolicy Bypass -File scripts\docker\start.ps1 [-NoOllama] [-NoBuild]
param(
    [switch]$NoOllama,
    [switch]$NoBuild
)
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..\..")
$Compose = @("compose", "-f", "infra/docker/docker-compose.yml")

Write-Host "== ai-call-agent local start =="

# 1. Prerequisites
try { docker info 2>$null | Out-Null } catch {
    Write-Error "Docker is not running or not installed. Start Docker Desktop, then re-run."
    exit 1
}

# 2. Secrets — generated once, into app.env only, never displayed.
$EnvFile = "infra/docker/app.env"
if (-not (Test-Path $EnvFile)) {
    Copy-Item "infra/docker/app.env.example" $EnvFile
    Write-Host "created $EnvFile from the example."
}
function New-Secret {
    $bytes = New-Object byte[] 48
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    [Convert]::ToBase64String($bytes)
}
$content = Get-Content $EnvFile -Raw
if ($content -notmatch '(?m)^SECRET_KEY=.+') {
    $content = $content -replace '(?m)^SECRET_KEY=.*$', "SECRET_KEY=$(New-Secret)"
    Write-Host "generated SECRET_KEY (value not displayed)."
}
if ($content -notmatch '(?m)^SECRETS_ENCRYPTION_KEY=.+') {
    $content = $content -replace '(?m)^SECRETS_ENCRYPTION_KEY=.*$', "SECRETS_ENCRYPTION_KEY=$(New-Secret)"
    Write-Host "generated SECRETS_ENCRYPTION_KEY (value not displayed)."
}
if ($content -notmatch '(?m)^POSTGRES_PASSWORD=.+') {
    $content += "`nPOSTGRES_PASSWORD=$(New-Secret)"
    Write-Host "generated POSTGRES_PASSWORD (value not displayed)."
}
Set-Content -Path $EnvFile -Value $content -NoNewline

# 3. Source revision baked into images.
$Revision = git rev-parse HEAD 2>$null
if (-not $Revision) { $Revision = "unknown" }
$env:BUILD_REVISION = $Revision
Write-Host "source commit: $Revision"

# 4. Build + start (profiles: local + app — never gpu).
# -NoOllama must drop the "local" profile (it only contains the Ollama model backend),
# matching scripts/docker/start.sh --no-ollama. Previously the switch was declared but
# ignored, so -NoOllama still started Ollama.
$profileArgs = @("--profile", "app")
if (-not $NoOllama) { $profileArgs = @("--profile", "local") + $profileArgs }
$upArgs = $profileArgs + @("up", "-d")
if (-not $NoBuild) { $upArgs += "--build" }
& docker @Compose @upArgs
if ($LASTEXITCODE -ne 0) { Write-Error "docker compose up failed."; exit 1 }
if ($NoOllama) { Write-Host "model backend: not started (-NoOllama)" } else { Write-Host "model backend: Ollama (profile local)" }

# 5. Migrations once, with output.
Write-Host "applying database migrations..."
& docker @Compose run --rm api alembic upgrade head
if ($LASTEXITCODE -ne 0) {
    Write-Error "migrations failed — run .\scripts\docker\diagnose.ps1 and read section 6."
    exit 1
}

# 6. Health wait (max 90s).
$ready = $false
for ($i = 0; $i -lt 45; $i++) {
    $api = try { (Invoke-WebRequest -Uri "http://127.0.0.1:8000/healthz" -TimeoutSec 3 -UseBasicParsing).StatusCode } catch { 0 }
    $web = try { (Invoke-WebRequest -Uri "http://127.0.0.1:3000/" -TimeoutSec 3 -UseBasicParsing).StatusCode } catch { 0 }
    if ($api -eq 200 -and $web -eq 200) { $ready = $true; break }
    Start-Sleep -Seconds 2
}
& docker @Compose ps
if ($ready) {
    Write-Host "OK: API http://127.0.0.1:8000  ·  dashboard http://127.0.0.1:3000"
} else {
    Write-Error "not every service answered within 90s — run .\scripts\docker\diagnose.ps1"
    exit 1
}
