#!/usr/bin/env pwsh
<#
.SYNOPSIS
    Test MongoDB Atlas connection and Beanie initialization
.DESCRIPTION
    Validates that MongoDB Atlas is properly configured and all Beanie models
    can be initialized without errors. Runs basic CRUD tests.
.EXAMPLE
    .\TEST_MONGODB.ps1
#>

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

Write-Host ""
Write-Host "=====================================================================" -ForegroundColor Cyan
Write-Host " MongoDB Atlas Connection Test" -ForegroundColor Cyan
Write-Host "=====================================================================" -ForegroundColor Cyan
Write-Host ""

# Check if .env file exists
if (-not (Test-Path ".env")) {
    Write-Host "ERROR: .env file not found" -ForegroundColor Red
    Write-Host ""
    Write-Host "Please create a .env file with your MongoDB connection details:" -ForegroundColor Yellow
    Write-Host "  1. Copy .env.example to .env" -ForegroundColor Yellow
    Write-Host "  2. Set MONGODB_URI to your Atlas connection string" -ForegroundColor Yellow
    Write-Host ""
    exit 1
}

# Check if virtual environment exists
if (-not (Test-Path ".venv")) {
    Write-Host "ERROR: Python virtual environment not found" -ForegroundColor Red
    Write-Host ""
    Write-Host "Please run setup first:" -ForegroundColor Yellow
    Write-Host "  python -m venv .venv" -ForegroundColor Yellow
    Write-Host "  .\.venv\Scripts\Activate.ps1" -ForegroundColor Yellow
    Write-Host "  pip install -r requirements.txt" -ForegroundColor Yellow
    Write-Host ""
    exit 1
}

# Activate virtual environment
Write-Host "Activating Python virtual environment..." -ForegroundColor Green
& ".\.venv\Scripts\Activate.ps1"

# Check if Motor and Beanie are installed
Write-Host "Checking dependencies..." -ForegroundColor Green
$motorInstalled = python -c "import motor; print('OK')" 2>$null
$beanieInstalled = python -c "import beanie; print('OK')" 2>$null

if (-not $motorInstalled) {
    Write-Host "ERROR: motor package not installed" -ForegroundColor Red
    Write-Host "Run: pip install -r requirements.txt" -ForegroundColor Yellow
    exit 1
}

if (-not $beanieInstalled) {
    Write-Host "ERROR: beanie package not installed" -ForegroundColor Red
    Write-Host "Run: pip install -r requirements.txt" -ForegroundColor Yellow
    exit 1
}

Write-Host "Dependencies OK" -ForegroundColor Green
Write-Host ""

# Run the test script
Write-Host "Running MongoDB initialization test..." -ForegroundColor Green
Write-Host ""

try {
    python test_mongo_init.py
    $exitCode = $LASTEXITCODE
    
    if ($exitCode -eq 0) {
        Write-Host ""
        Write-Host "=====================================================================" -ForegroundColor Green
        Write-Host " MongoDB Test: SUCCESS" -ForegroundColor Green
        Write-Host "=====================================================================" -ForegroundColor Green
        Write-Host ""
        Write-Host "Next steps:" -ForegroundColor Cyan
        Write-Host "  1. Update MONGODB_URI in .env with your production Atlas URI" -ForegroundColor White
        Write-Host "  2. Start the application: .\RUN_COMPLETE_DEMO.ps1" -ForegroundColor White
        Write-Host "  3. MongoDB will initialize automatically on startup" -ForegroundColor White
        Write-Host ""
    } else {
        Write-Host ""
        Write-Host "=====================================================================" -ForegroundColor Red
        Write-Host " MongoDB Test: FAILED" -ForegroundColor Red
        Write-Host "=====================================================================" -ForegroundColor Red
        Write-Host ""
        Write-Host "Troubleshooting:" -ForegroundColor Yellow
        Write-Host "  1. Check that MONGODB_URI is correct in .env" -ForegroundColor White
        Write-Host "  2. Verify network connectivity to MongoDB Atlas" -ForegroundColor White
        Write-Host "  3. Check Atlas IP whitelist includes your IP" -ForegroundColor White
        Write-Host "  4. Verify database user credentials are correct" -ForegroundColor White
        Write-Host ""
        exit 1
    }
}
catch {
    Write-Host ""
    Write-Host "=====================================================================" -ForegroundColor Red
    Write-Host " MongoDB Test: ERROR" -ForegroundColor Red
    Write-Host "=====================================================================" -ForegroundColor Red
    Write-Host ""
    Write-Host $_.Exception.Message -ForegroundColor Red
    Write-Host ""
    exit 1
}
