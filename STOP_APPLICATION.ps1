#!/usr/bin/env pwsh
<#
.SYNOPSIS
    Stop the Sales & Support Bot application
    
.DESCRIPTION
    Stops all Docker containers for the application
    
.PARAMETER RemoveVolumes
    If specified, also removes volumes (clears database data)
    
.EXAMPLE
    .\STOP_APPLICATION.ps1
    
.EXAMPLE
    .\STOP_APPLICATION.ps1 -RemoveVolumes
#>

param(
    [switch]$RemoveVolumes
)

Write-Host "════════════════════════════════════════════════════════════" -ForegroundColor Cyan
Write-Host "  Sales & Support Bot - Stopping Application" -ForegroundColor Cyan
Write-Host "════════════════════════════════════════════════════════════" -ForegroundColor Cyan
Write-Host ""

if ($RemoveVolumes) {
    Write-Host "⚠️  Stopping services and removing volumes (database will be cleared)..." -ForegroundColor Yellow
    docker-compose down -v
} else {
    Write-Host "Stopping services (keeping data)..." -ForegroundColor Yellow
    docker-compose down
}

if ($LASTEXITCODE -eq 0) {
    Write-Host ""
    Write-Host "✓ Application stopped successfully" -ForegroundColor Green
    Write-Host ""
    
    if (-not $RemoveVolumes) {
        Write-Host "💡 Tip: Data is preserved. To remove all data, run:" -ForegroundColor Cyan
        Write-Host "   .\STOP_APPLICATION.ps1 -RemoveVolumes" -ForegroundColor White
    }
} else {
    Write-Host ""
    Write-Host "❌ Failed to stop application" -ForegroundColor Red
    exit 1
}

Write-Host "════════════════════════════════════════════════════════════" -ForegroundColor Cyan
