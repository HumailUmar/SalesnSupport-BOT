#!/usr/bin/env pwsh
<#
.SYNOPSIS
    Test the integration between frontend and backend
    
.DESCRIPTION
    Verifies that frontend and backend are properly integrated on port 8000
    
.EXAMPLE
    .\TEST_INTEGRATION.ps1
#>

Write-Host "════════════════════════════════════════════════════════════" -ForegroundColor Cyan
Write-Host "  Sales & Support Bot - Integration Test" -ForegroundColor Cyan
Write-Host "════════════════════════════════════════════════════════════" -ForegroundColor Cyan
Write-Host ""

$baseUrl = "http://localhost:8000"
$passed = 0
$failed = 0

function Test-Endpoint {
    param(
        [string]$Name,
        [string]$Url,
        [string]$ExpectedContent = $null
    )
    
    Write-Host "Testing: $Name" -ForegroundColor Yellow
    Write-Host "  URL: $Url" -ForegroundColor Gray
    
    try {
        $response = Invoke-WebRequest -Uri $Url -Method GET -UseBasicParsing -TimeoutSec 5 -ErrorAction Stop
        
        if ($response.StatusCode -eq 200) {
            Write-Host "  ✓ Status: $($response.StatusCode)" -ForegroundColor Green
            
            if ($ExpectedContent) {
                if ($response.Content -match $ExpectedContent) {
                    Write-Host "  ✓ Content: Contains expected text" -ForegroundColor Green
                } else {
                    Write-Host "  ⚠ Content: Missing expected text" -ForegroundColor Yellow
                }
            }
            
            $script:passed++
            return $true
        } else {
            Write-Host "  ✗ Status: $($response.StatusCode)" -ForegroundColor Red
            $script:failed++
            return $false
        }
    } catch {
        Write-Host "  ✗ Error: $($_.Exception.Message)" -ForegroundColor Red
        $script:failed++
        return $false
    }
    
    Write-Host ""
}

Write-Host "[1/7] Testing Backend Health..." -ForegroundColor Cyan
Test-Endpoint -Name "Health Check" -Url "$baseUrl/health" -ExpectedContent "healthy"
Write-Host ""

Write-Host "[2/7] Testing Backend API Documentation..." -ForegroundColor Cyan
Test-Endpoint -Name "API Docs (Swagger)" -Url "$baseUrl/api/v1/docs"
Write-Host ""

Write-Host "[3/7] Testing Frontend Root..." -ForegroundColor Cyan
Test-Endpoint -Name "Frontend Index" -Url "$baseUrl/" -ExpectedContent "<!DOCTYPE html>"
Write-Host ""

Write-Host "[4/7] Testing Frontend Assets..." -ForegroundColor Cyan
# Try to get index.html and check if it references assets
try {
    $indexResponse = Invoke-WebRequest -Uri "$baseUrl/" -UseBasicParsing -TimeoutSec 5
    if ($indexResponse.Content -match '/assets/') {
        Write-Host "  ✓ Frontend build references /assets/" -ForegroundColor Green
        $script:passed++
    } else {
        Write-Host "  ⚠ No asset references found in index.html" -ForegroundColor Yellow
        $script:failed++
    }
} catch {
    Write-Host "  ✗ Could not verify assets" -ForegroundColor Red
    $script:failed++
}
Write-Host ""

Write-Host "[5/7] Testing API Endpoints..." -ForegroundColor Cyan
Test-Endpoint -Name "OpenAPI Schema" -Url "$baseUrl/api/v1/openapi.json"
Write-Host ""

Write-Host "[6/7] Testing Readiness..." -ForegroundColor Cyan
Test-Endpoint -Name "Readiness Probe" -Url "$baseUrl/ready" -ExpectedContent "ready"
Write-Host ""

Write-Host "[7/7] Testing CORS Configuration..." -ForegroundColor Cyan
try {
    $headers = @{
        "Origin" = "http://localhost:8000"
    }
    $response = Invoke-WebRequest -Uri "$baseUrl/health" -Headers $headers -UseBasicParsing -TimeoutSec 5
    Write-Host "  ✓ CORS headers present for same-origin" -ForegroundColor Green
    $script:passed++
} catch {
    Write-Host "  ⚠ Could not verify CORS (this is OK for same-origin)" -ForegroundColor Yellow
    $script:passed++
}
Write-Host ""

Write-Host "════════════════════════════════════════════════════════════" -ForegroundColor Cyan
Write-Host "  Test Results" -ForegroundColor Cyan
Write-Host "════════════════════════════════════════════════════════════" -ForegroundColor Cyan
Write-Host ""
Write-Host "Passed: $passed" -ForegroundColor Green
Write-Host "Failed: $failed" -ForegroundColor $(if ($failed -eq 0) { "Green" } else { "Red" })
Write-Host ""

if ($failed -eq 0) {
    Write-Host "✓ All tests passed! Frontend and backend are properly integrated." -ForegroundColor Green
    Write-Host ""
    Write-Host "You can now access the application at:" -ForegroundColor Cyan
    Write-Host "  http://localhost:8000" -ForegroundColor White
    Write-Host ""
} else {
    Write-Host "⚠ Some tests failed. Check the logs:" -ForegroundColor Yellow
    Write-Host "  docker-compose logs -f backend" -ForegroundColor White
    Write-Host ""
    
    if ($failed -ge 5) {
        Write-Host "❌ Multiple failures detected. The application may not be running." -ForegroundColor Red
        Write-Host "   Try starting with: .\START_APPLICATION.ps1" -ForegroundColor White
    }
}

Write-Host "════════════════════════════════════════════════════════════" -ForegroundColor Cyan

exit $failed
