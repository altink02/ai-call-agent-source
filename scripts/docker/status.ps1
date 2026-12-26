# Read-only status report (Windows twin of scripts/docker/status.sh).
# Usage:  powershell -ExecutionPolicy Bypass -File scripts\docker\status.ps1
$ErrorActionPreference = "Continue"
Set-Location (Join-Path $PSScriptRoot "..\..")

Write-Host "== ai-call-agent status =="
Write-Host "`n-- source --"
Write-Host "branch:   $(git rev-parse --abbrev-ref HEAD 2>$null)"
Write-Host "commit:   $(git rev-parse HEAD 2>$null)"
Write-Host "dirty:    $((git status --porcelain 2>$null | Measure-Object -Line).Lines) file(s)"

Write-Host "`n-- containers --"
& docker compose -f "infra/docker/docker-compose.yml" --profile local --profile app ps

Write-Host "`n-- running image revision --"
try {
    $v = Invoke-WebRequest -Uri "http://127.0.0.1:8000/api/v1/version" -TimeoutSec 3 -UseBasicParsing
    Write-Host $v.Content
    Write-Host "aica-api image: $(docker inspect aica-api --format '{{.Image}}' 2>$null)"
    Write-Host "(a restart reuses the old image — only start.ps1 bakes a new commit)"
} catch {
    Write-Host "API not answering on 127.0.0.1:8000 (not running, or still starting)."
}

Write-Host "`n-- resources --"
Get-PSDrive -PSProvider FileSystem | Where-Object { $_.Used -ne $null } |
    Select-Object Name, @{n="FreeGB";e={[math]::Round($_.Free/1GB,1)}} | Format-Table -AutoSize
try {
    $info = docker info --format '{{.MemTotal}}|{{.NCPU}}' 2>$null
    if ($info) {
        $mem, $cpu = $info -split '\|'
        Write-Host "docker memory limit: $([math]::Round([int64]$mem/1GB,1)) GB · cpus: $cpu"
    }
} catch { Write-Host "docker daemon: not reachable" }
