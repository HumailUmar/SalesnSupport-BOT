#!/usr/bin/env pwsh
<#
.SYNOPSIS
    Build and start the Sales & Support Bot application with Docker
    
.DESCRIPTION
    This script builds the combined frontend+backend Docker image and starts
    all services (PostgreSQL, Redis, Backend+Frontend, Celery workers).
    The application runs on http://localhost:8000
    
.EXAMPLE
    .\START_APPLICATION.ps1
#>

Write-Host "════════════════════════════════════════════════════════════" -ForegroundColor Cyan
Write-Host "  Sales & Support Bot - Docker Startup" -ForegroundColor Cyan
Write-Host "════════════════════════════════════════════════════════════" -ForegroundColor Cyan
Write-Host ""

# Check if Docker is running
Write-Host "[1/5] Checking Docker..." -ForegroundColor Yellow
try {
    $dockerInfo = docker info 2>&1
    if ($LASTEXITCODE -ne 0) {
        Write-Host "❌ Docker is not running. Please start Docker Desktop." -ForegroundColor Red
        exit 1
    }
    Write-Host "✓ Docker is running" -ForegroundColor Green
} catch {
    Write-Host "❌ Docker is not installed or not accessible." -ForegroundColor Red
    exit 1
}

Write-Host ""

# Stop and remove existing containers
Write-Host "[2/5] Cleaning up existing containers..." -ForegroundColor Yellow
docker-compose down -v 2>&1 | Out-Null
Write-Host "✓ Cleanup complete" -ForegroundColor Green

Write-Host ""

# Build the combined image
Write-Host "[3/5] Building combined frontend+backend Docker image..." -ForegroundColor Yellow
Write-Host "    This may take several minutes on first build..." -ForegroundColor Gray

$buildOutput = docker-compose build backend 2>&1
if ($LASTEXITCODE -ne 0) {
    Write-Host "❌ Docker build failed:" -ForegroundColor Red
    Write-Host $buildOutput -ForegroundColor Red
    exit 1
}
Write-Host "✓ Docker image built successfully" -ForegroundColor Green

Write-Host ""

# Start all services
Write-Host "[4/5] Starting services..." -ForegroundColor Yellow
Write-Host "    - PostgreSQL database" -ForegroundColor Gray
Write-Host "    - Redis cache & message broker" -ForegroundColor Gray
Write-Host "    - Backend API + Frontend (port 8000)" -ForegroundColor Gray
Write-Host "    - Celery worker" -ForegroundColor Gray
Write-Host "    - Celery beat scheduler" -ForegroundColor Gray

docker-compose up -d
if ($LASTEXITCODE -ne 0) {
    Write-Host "❌ Failed to start services" -ForegroundColor Red
    exit 1
}

Write-Host "✓ All services started" -ForegroundColor Green

Write-Host ""

# Wait for services to be healthy
Write-Host "[5/5] Waiting for services to be ready..." -ForegroundColor Yellow
Write-Host "    Checking health status..." -ForegroundColor Gray

$maxAttempts = 30
$attempt = 0
$healthy = $false

while ($attempt -lt $maxAttempts -and -not $healthy) {
    Start-Sleep -Seconds 2
    $attempt++
    
    try {
        $response = Invoke-WebRequest -Uri "http://localhost:8000/health" -Method GET -UseBasicParsing -TimeoutSec 2 -ErrorAction SilentlyContinue
        if ($response.StatusCode -eq 200) {
            $healthy = $true
        }
    } catch {
        Write-Host "    Attempt $attempt/$maxAttempts..." -ForegroundColor Gray
    }
}

Write-Host ""

if ($healthy) {
    Write-Host "════════════════════════════════════════════════════════════" -ForegroundColor Green
    Write-Host "  ✓ Application is running successfully!" -ForegroundColor Green
    Write-Host "════════════════════════════════════════════════════════════" -ForegroundColor Green
    Write-Host ""
    Write-Host "🌐 Application URL:" -ForegroundColor Cyan
    Write-Host "   http://localhost:8000" -ForegroundColor White
    Write-Host ""
    Write-Host "📋 API Documentation:" -ForegroundColor Cyan
    Write-Host "   http://localhost:8000/api/v1/docs" -ForegroundColor White
    Write-Host ""
    Write-Host "🔍 View logs:" -ForegroundColor Cyan
    Write-Host "   docker-compose logs -f backend" -ForegroundColor White
    Write-Host ""
    Write-Host "🛑 Stop application:" -ForegroundColor Cyan
    Write-Host "   docker-compose down" -ForegroundColor White
    Write-Host ""
    
    # Show container status
    Write-Host "📊 Container Status:" -ForegroundColor Cyan
    docker-compose ps
    
} else {
    Write-Host "════════════════════════════════════════════════════════════" -ForegroundColor Yellow
    Write-Host "  ⚠ Services started but health check timed out" -ForegroundColor Yellow
    Write-Host "════════════════════════════════════════════════════════════" -ForegroundColor Yellow
    Write-Host ""
    Write-Host "The services are running but may still be initializing." -ForegroundColor Yellow
    Write-Host "Check the logs for more details:" -ForegroundColor Yellow
    Write-Host "   docker-compose logs -f backend" -ForegroundColor White
    Write-Host ""
    Write-Host "Try accessing the application at:" -ForegroundColor Yellow
    Write-Host "   http://localhost:8000" -ForegroundColor White
    Write-Host ""
}

Write-Host "════════════════════════════════════════════════════════════" -ForegroundColor Cyan
