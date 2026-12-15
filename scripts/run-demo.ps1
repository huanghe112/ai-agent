# Stable demo runner — target: N/N successful pipeline runs (no LLM roulette).
#
# Usage:
#   .\scripts\run-demo.ps1                    # 10x staging (default)
#   .\scripts\run-demo.ps1 -Mode dev          # 10x dev (clean container each run)
#   .\scripts\run-demo.ps1 -Mode dev-healing  # 1x dev with port pre-occupied (rule layer)
#   .\scripts\run-demo.ps1 -Runs 5 -Mode all  # staging + dev

param(
    [ValidateSet('staging', 'dev', 'dev-healing', 'all')]
    [string]$Mode = 'staging',
    [int]$Runs = 10
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

if (-not (Test-Path '.env')) {
    Write-Host 'WARN: copy .env.example -> .env before demo' -ForegroundColor Yellow
}

function Invoke-Pipeline {
    param([string]$EnvName)
    $log = Join-Path $env:TEMP "ai-agent-demo-$EnvName-$(Get-Date -Format 'yyyyMMddHHmmssfff').log"
    & python deploy.py ci-hello --env $EnvName 2>&1 | Tee-Object -FilePath $log
    return @{ Ok = ($LASTEXITCODE -eq 0); Log = $log }
}

function Clear-DevContainer {
    docker rm -f ci-hello-app 2>$null | Out-Null
}

function Occupy-DevPort {
    param([string]$ImageTag = 'ci-hello:latest')
    Clear-DevContainer
    $img = docker images ci-hello --format '{{.Repository}}:{{.Tag}}' 2>$null | Select-Object -First 1
    if (-not $img) { $img = $ImageTag }
    docker run -d --name ci-hello-app -p 8000:8000 $img 2>&1 | Out-Null
    if ($LASTEXITCODE -ne 0) {
        throw "could not start blocker container on :8000 (need local ci-hello image)"
    }
}

function Run-Suite {
    param([string]$EnvName, [int]$Count, [switch]$PreOccupyPort)
    $ok = 0
    for ($i = 1; $i -le $Count; $i++) {
        if ($PreOccupyPort) { Occupy-DevPort } else { Clear-DevContainer }
        Write-Host "`n=== [$EnvName] run $i / $Count ===" -ForegroundColor Cyan
        $r = Invoke-Pipeline -EnvName $EnvName
        if ($r.Ok) {
            $ok++
            Write-Host "OK ($ok/$i)" -ForegroundColor Green
        } else {
            Write-Host "FAIL — log: $($r.Log)" -ForegroundColor Red
        }
    }
    return @{ Ok = $ok; Total = $Count }
}

Write-Host "=== AI Agent demo runner (Mode=$Mode Runs=$Runs) ===" -ForegroundColor Cyan
Write-Host "HEALING: rules first, LLM only for unknown/build/Dockerfile issues (.env HEALING_USE_*)"

$results = @()

switch ($Mode) {
    'staging' {
        $results += Run-Suite -EnvName staging -Count $Runs
    }
    'dev' {
        $results += Run-Suite -EnvName dev -Count $Runs
    }
    'dev-healing' {
        $results += Run-Suite -EnvName dev -Count 1 -PreOccupyPort
    }
    'all' {
        $results += Run-Suite -EnvName staging -Count $Runs
        $results += Run-Suite -EnvName dev -Count $Runs
    }
}

$totalOk = ($results | ForEach-Object { $_.Ok } | Measure-Object -Sum).Sum
$totalRuns = ($results | ForEach-Object { $_.Total } | Measure-Object -Sum).Sum

Write-Host "`n=== SUMMARY: $totalOk / $totalRuns succeeded ===" -ForegroundColor $(if ($totalOk -eq $totalRuns) { 'Green' } else { 'Red' })
if ($totalOk -ne $totalRuns) { exit 1 }
exit 0
