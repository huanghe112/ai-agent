# Harbor connectivity test (PowerShell)
# Usage:  cd "ai agent"  then  .\scripts\test-harbor.ps1
#
# Note: Does NOT require Docker Hub. Uses a local image if available.

Set-Location $PSScriptRoot\..

function Load-DotEnv {
    $envFile = Join-Path (Get-Location) ".env"
    if (-not (Test-Path $envFile)) {
        Write-Host "ERROR: .env not found" -ForegroundColor Red
        exit 1
    }
    Get-Content $envFile -Encoding UTF8 | ForEach-Object {
        $line = $_.Trim()
        if ($line -eq "" -or $line.StartsWith("#")) { return }
        $idx = $line.IndexOf("=")
        if ($idx -gt 0) {
            $k = $line.Substring(0, $idx).Trim()
            $v = $line.Substring($idx + 1).Trim()
            Set-Item -Path "env:$k" -Value $v
        }
    }
}

function Find-LocalImage {
    # Prefer ci-hello from previous deploy/build
    $all = docker images --format "{{.Repository}}:{{.Tag}}" 2>$null
    if (-not $all) { return $null }

    foreach ($pattern in @("ci-hello", "python", "alpine", "hello-world")) {
        $hit = $all | Where-Object { $_ -match $pattern -and $_ -notmatch "<none>" } | Select-Object -First 1
        if ($hit) { return $hit.Trim() }
    }
    return ($all | Where-Object { $_ -notmatch "<none>" } | Select-Object -First 1).Trim()
}

Load-DotEnv

$project = $env:HARBOR_PROJECT
$user    = $env:HARBOR_USERNAME
$pass    = $env:HARBOR_PASSWORD

if (-not $pass) {
    Write-Host "ERROR: HARBOR_PASSWORD not set in .env" -ForegroundColor Red
    exit 1
}

Write-Host ""
Write-Host "=== Config ===" -ForegroundColor Cyan
Write-Host "User:    $user"
Write-Host "Project: $project"
Write-Host "Registry: $env:HARBOR_REGISTRY"
Write-Host ""

$regHost = $env:HARBOR_REGISTRY
if (-not $regHost -or -not $project) { throw "Set HARBOR_REGISTRY and HARBOR_PROJECT first" }

Write-Host "=== docker login ===" -ForegroundColor Cyan
$loginOut = $pass | docker login $regHost -u $user --password-stdin 2>&1
$loginOut | ForEach-Object { Write-Host $_ }
if ($LASTEXITCODE -ne 0) {
    Write-Host "LOGIN FAILED" -ForegroundColor Red
    exit 1
}
Write-Host ">>> LOGIN OK" -ForegroundColor Green

Write-Host ""
Write-Host "=== pick local image (no Docker Hub needed) ===" -ForegroundColor Cyan
docker build -t ci-hello:harbor-smoke ci-hello
if ($LASTEXITCODE -ne 0) { throw "Demo image build failed" }
$local = "ci-hello:harbor-smoke"

Write-Host "Using local image: $local"

Write-Host ""
Write-Host "=== docker push test ===" -ForegroundColor Cyan
$tag    = "smoke-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
$remote = "${regHost}/${project}/ci-hello-smoke:${tag}"
docker tag $local $remote
Write-Host "Pushing $remote ..."
$pushOut = docker push $remote 2>&1
$pushOut | ForEach-Object { Write-Host $_ }

if ($LASTEXITCODE -ne 0) {
    Write-Host ""
    Write-Host "PUSH FAILED — login OK but no push permission on project '$project'?" -ForegroundColor Red
    Write-Host "Ask admin to grant <registry-user> Developer+ on project demo."
    exit 1
}

Write-Host ""
Write-Host "PUSH OK — Harbor fully ready." -ForegroundColor Green
Write-Host "Next: python deploy.py ci-hello --env staging"
Write-Host "Done." -ForegroundColor Green
