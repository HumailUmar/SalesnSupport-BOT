# Diagnose Failed Endpoints
$token = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIwNmEyYjIzYy02NDI1LTRiMGYtOWFhYy0zMTNjYTQ3OTVhNzYiLCJpYXQiOjE3ODM1OTU2MjQsImV4cCI6MTc4MzU5NjUyNCwidHlwZSI6ImFjY2VzcyIsImlzcyI6InN5bmtvcmEtYXBpIiwiYXVkIjoic3lua29yYS1hcHAiLCJ2ZXIiOjAsInRlbmFudF9pZCI6IjIxODJkYmRjLTA5NjktNGYyMi04ZWQzLTZiODQwNjg0NWEyYyIsInJvbGUiOiJPV05FUiJ9.CZCLIUOD1g22-1Fsx1CtC5FDjvvl69HGu3_rin1-3oI"
$tenantId = "2182dbdc-0969-4f22-8ed3-6b8406845a2c"
$headers = @{"Authorization"="Bearer $token"; "Content-Type"="application/json"}

Write-Host "`n=== DIAGNOSING FAILED ENDPOINTS ===`n" -ForegroundColor Cyan

# First, create test data
$convId = "conv-test-$(New-Guid)"
Write-Host "Creating negotiation with ID: $convId" -ForegroundColor Gray
$negBody = @{
    tenant_id = $tenantId
    conversation_id = $convId
    client_id = "client-001"
    client_region = "UAE"
    task_name = "Business Management Assignment"
    university = "University of Leicester"
    degree = "BSc"
    is_urgent = $false
    is_recurring_client = $false
    is_module_pricing = $false
} | ConvertTo-Json

try {
    $negResult = Invoke-RestMethod -Uri "http://localhost:8000/api/v1/engine-room/negotiation/start" -Method POST -Headers $headers -Body $negBody -UseBasicParsing
    $convId = $negResult.conversation_id
    Write-Host "Negotiation created: $convId`n" -ForegroundColor Green
} catch {
    Write-Host "Failed to create negotiation`n" -ForegroundColor Red
}

# Create instalment plan
$planBody = @{
    tenant_id = $tenantId
    conversation_id = $convId
    client_id = "client-001"
    order_id = "order-$(New-Guid)"
    order_type = "dba_thesis"
    plan_type = "monthly"
    total_amount = 15000.0
    order_deadline = "2025-12-31"
    sale_date = "2025-01-10"
} | ConvertTo-Json

try {
    $planResult = Invoke-RestMethod -Uri "http://localhost:8000/api/v1/engine-room/instalments/create" -Method POST -Headers $headers -Body $planBody -UseBasicParsing
    $planId = $planResult.id
    Write-Host "Instalment plan created: $planId`n" -ForegroundColor Green
} catch {
    Write-Host "Failed to create plan`n" -ForegroundColor Red
}

# Now test each failing endpoint
Write-Host "=== 1. Calculate Bundle Price ===" -ForegroundColor Yellow
try {
    $body = '{"tenant_id":"' + $tenantId + '","client_region":"UAE","university":"University of Leicester","degree":"BSc","task_names":["Business Management Assignment","Research Methods Assignment"]}'
    Invoke-RestMethod -Uri "http://localhost:8000/api/v1/engine-room/pricing/bundle" -Method POST -Headers $headers -Body $body -UseBasicParsing | ConvertTo-Json
    Write-Host "[OK] Bundle pricing works" -ForegroundColor Green
} catch {
    Write-Host "[FAIL] $($_.Exception.Message)" -ForegroundColor Red
    if ($_.ErrorDetails.Message) { Write-Host "Details: $($_.ErrorDetails.Message)" -ForegroundColor DarkRed }
}

Write-Host "`n=== 2. Get Negotiation Status ===" -ForegroundColor Yellow
try {
    Invoke-RestMethod -Uri "http://localhost:8000/api/v1/engine-room/negotiation/status/$convId" -Method GET -Headers $headers -UseBasicParsing | ConvertTo-Json -Depth 3
    Write-Host "[OK] Get negotiation status works" -ForegroundColor Green
} catch {
    Write-Host "[FAIL] $($_.Exception.Message)" -ForegroundColor Red
    if ($_.ErrorDetails.Message) { Write-Host "Details: $($_.ErrorDetails.Message)" -ForegroundColor DarkRed }
}

Write-Host "`n=== 3. Reset Negotiation ===" -ForegroundColor Yellow
try {
    Invoke-RestMethod -Uri "http://localhost:8000/api/v1/engine-room/negotiation/reset/$convId" -Method POST -Headers $headers -UseBasicParsing | ConvertTo-Json
    Write-Host "[OK] Reset negotiation works" -ForegroundColor Green
} catch {
    Write-Host "[FAIL] $($_.Exception.Message)" -ForegroundColor Red
    if ($_.ErrorDetails.Message) { Write-Host "Details: $($_.ErrorDetails.Message)" -ForegroundColor DarkRed }
}

Write-Host "`n=== 4. Calculate Instalment ===" -ForegroundColor Yellow
try {
    $body = @{
        tenant_id = $tenantId
        order_type = "dba_thesis"
        plan_type = "monthly"
        total_amount = 15000.0
        order_deadline = "2025-12-31"
        sale_date = "2025-01-10"
    } | ConvertTo-Json
    Invoke-RestMethod -Uri "http://localhost:8000/api/v1/engine-room/instalments/calculate" -Method POST -Headers $headers -Body $body -UseBasicParsing | ConvertTo-Json
    Write-Host "[OK] Calculate instalment works" -ForegroundColor Green
} catch {
    Write-Host "[FAIL] $($_.Exception.Message)" -ForegroundColor Red
    if ($_.ErrorDetails.Message) { Write-Host "Details: $($_.ErrorDetails.Message)" -ForegroundColor DarkRed }
}

Write-Host "`n=== 5. Get Instalment Plan ===" -ForegroundColor Yellow
try {
    Invoke-RestMethod -Uri "http://localhost:8000/api/v1/engine-room/instalments/$planId" -Method GET -Headers $headers -UseBasicParsing | ConvertTo-Json -Depth 3
    Write-Host "[OK] Get instalment plan works" -ForegroundColor Green
} catch {
    Write-Host "[FAIL] $($_.Exception.Message)" -ForegroundColor Red
    if ($_.ErrorDetails.Message) { Write-Host "Details: $($_.ErrorDetails.Message)" -ForegroundColor DarkRed }
}

Write-Host "`n=== 6. Get Instalment Schedule ===" -ForegroundColor Yellow
try {
    Invoke-RestMethod -Uri "http://localhost:8000/api/v1/engine-room/instalments/$planId/schedule" -Method GET -Headers $headers -UseBasicParsing | ConvertTo-Json -Depth 3
    Write-Host "[OK] Get instalment schedule works" -ForegroundColor Green
} catch {
    Write-Host "[FAIL] $($_.Exception.Message)" -ForegroundColor Red
    if ($_.ErrorDetails.Message) { Write-Host "Details: $($_.ErrorDetails.Message)" -ForegroundColor DarkRed }
}

Write-Host "`n=== 7. Get Automation Status ===" -ForegroundColor Yellow
try {
    Invoke-RestMethod -Uri "http://localhost:8000/api/v1/engine-room/automation/status/$convId" -Method GET -Headers $headers -UseBasicParsing | ConvertTo-Json
    Write-Host "[OK] Get automation status works" -ForegroundColor Green
} catch {
    Write-Host "[FAIL] $($_.Exception.Message)" -ForegroundColor Red
    if ($_.ErrorDetails.Message) { Write-Host "Details: $($_.ErrorDetails.Message)" -ForegroundColor DarkRed }
}

Write-Host "`n=== 8. Create Payment Link ===" -ForegroundColor Yellow
try {
    $body = @{
        tenant_id = $tenantId
        conversation_id = $convId
        client_id = "client-001"
        client_name = "Demo Client"
        client_email = "demo@example.com"
        client_phone = "+971501234567"
        provider = "stripe"
        amount = 1090.00
        currency = "AED"
        description = "Test Payment"
    } | ConvertTo-Json
    Invoke-RestMethod -Uri "http://localhost:8000/api/v1/engine-room/payments/create-link" -Method POST -Headers $headers -Body $body -UseBasicParsing | ConvertTo-Json
    Write-Host "[OK] Create payment link works" -ForegroundColor Green
} catch {
    Write-Host "[FAIL] $($_.Exception.Message)" -ForegroundColor Red
    if ($_.ErrorDetails.Message) { Write-Host "Details: $($_.ErrorDetails.Message)" -ForegroundColor DarkRed }
}

Write-Host "`n=== DIAGNOSIS COMPLETE ===`n" -ForegroundColor Cyan
