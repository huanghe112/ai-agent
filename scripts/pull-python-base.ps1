# One-time: pull python base image (needs Docker Hub or registry mirror)
# After success: docker images python should show python:3.11-slim

$ErrorActionPreference = "Stop"
Write-Host "Pulling python:3.11-slim ..."
docker pull python:3.11-slim
if ($LASTEXITCODE -ne 0) {
    Write-Host ""
    Write-Host "Pull failed. Options:" -ForegroundColor Yellow
    Write-Host "  1. Docker Desktop -> Settings -> Docker Engine -> add registry-mirrors, then retry"
    Write-Host "  2. Ask ops to mirror python:3.11-slim to Harbor, then set in .env:"
    Write-Host "     DOCKER_BASE_IMAGE=registry.example.invalid/demo/python:3.11-slim"
    Write-Host "  3. If you already have ci-hello image locally, BUILD_REUSE_LOCAL=true skips rebuild"
    exit 1
}
Write-Host "OK. You can now run: python deploy.py ci-hello --env staging" -ForegroundColor Green
