# Quick preflight before staging demo
$ErrorActionPreference = "Continue"
Write-Host "=== AI Agent Preflight ===" -ForegroundColor Cyan

$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

if (-not (Test-Path ".env")) {
    Write-Host "WARN: .env missing — copy from .env.example" -ForegroundColor Yellow
}

$ns = $env:K8S_NAMESPACE_STAGING
if (-not $ns) {
    $line = Get-Content ".env" -ErrorAction SilentlyContinue | Where-Object { $_ -match '^K8S_NAMESPACE_STAGING=' }
    if ($line) { $ns = ($line -split '=', 2)[1].Trim() }
}
if (-not $ns) { $ns = "agent-demo" }

Write-Host "K8S_NAMESPACE_STAGING (expect agent-demo): $ns"

Write-Host "`n--- docker ---"
docker version --format "client={{.Client.Version}}"

Write-Host "`n--- kubectl ---"
kubectl config current-context 2>&1
kubectl get deployment ci-hello -n $ns 2>&1

Write-Host "`n--- local images ci-hello ---"
docker images ci-hello --format "{{.Repository}}:{{.Tag}}" 2>&1 | Select-Object -First 5

Write-Host "`nRun: python deploy.py ci-hello --env staging" -ForegroundColor Green
