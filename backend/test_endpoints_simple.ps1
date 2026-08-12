# Simple API Endpoint Testing
$ErrorActionPreference = "Continue"
$baseUrl = "http://localhost:8000"

# Generate fresh token
Write-Host "Generating fresh authentication token..." -ForegroundColor Gray
$seedOutput = docker exec sales-bot-api python /app/seed_test_data.py 2>&1 | Out-String
if ($seedOutput -match 'eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+') {
    $token = $matches[0]
    Write-Host "Token generated successfully`n" -ForegroundColor Green
} else {
    Write-Host "Failed to generate token. Using fallback (may be expired)`n" -ForegroundColor Red
    $token = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIwNmEyYjIzYy02NDI1LTRiMGYtOWFhYy0zMTNjYTQ3OTVhNzYiLCJpYXQiOjE3ODM1OTg0NzcsImV4cCI6MTc4MzU5OTM3NywidHlwZSI6ImFjY2VzcyIsImlzcyI6InN5bmtvcmEtYXBpIiwiYXVkIjoic3lub2tvcmEtYXBwIiwidmVyIjowLCJ0ZW5hbnRfaWQiOiIyMTgyZGJkYy0wOTY5LTRmMjItOGVkMy02Yjg0MDY4NDVhMmMiLCJyb2xlIjoiT1dORVIifQ.CqU5mqsCEn4gK_hUfRoJ4Z23EkKk-dFB6kJbPWfr11g"
}
$tenantId = "2182dbdc-0969-4f22-8ed3-6b8406845a2c"

$headers = @{
    "Authorization" = "Bearer $token"
    "Content-Type" = "application/json"
}

Write-Host "`n=== API ENDPOINT TESTING ===`n" -ForegroundColor Cyan

$results = @()
$conversationId = $null
$planId = $null

function Test-API {
    param([string]$Name, [string]$Method, [string]$Url, [string]$Body = $null, [bool]$NoAuth = $false)
    
    Write-Host "Testing: $Name" -ForegroundColor Yellow
    
    try {
        $h = if ($NoAuth) { @{"Content-Type" = "application/json"} } else { $headers }
        $p = @{ Uri = $Url; Method = $Method; Headers = $h; UseBasicParsing = $true }
        if ($Body) { $p.Body = $Body }
        
        $response = Invoke-WebRequest @p
        Write-Host "  [OK] Status: $($response.StatusCode)" -ForegroundColor Green
        
        $script:results += [PSCustomObject]@{ Name = $Name; Status = $response.StatusCode; Success = $true }
        return $response.Content | ConvertFrom-Json
    }
    catch {
        $status = if ($_.Exception.Response) { $_.Exception.Response.StatusCode.value__ } else { "Error" }
        Write-Host "  [FAIL] Status: $status" -ForegroundColor Red
        
        try {
            $stream = $_.Exception.Response.GetResponseStream()
            $reader = New-Object System.IO.StreamReader($stream)
            $errorMsg = $reader.ReadToEnd()
            Write-Host "  Error: $errorMsg" -ForegroundColor DarkRed
            $reader.Close(); $stream.Close()
        } catch {}
        
        $script:results += [PSCustomObject]@{ Name = $Name; Status = $status; Success = $false }
        return $null
    }
}

# HEALTH CHECKS
Write-Host "`n=== HEALTH CHECKS ===`n" -ForegroundColor Cyan
Test-API "Health Check" "GET" "$baseUrl/health" -NoAuth $true
Test-API "Engine Room Health" "GET" "$baseUrl/api/v1/engine-room/health" -NoAuth $true
Test-API "Pricing Health" "GET" "$baseUrl/api/v1/engine-room/pricing/health"

# PRICING
Write-Host "`n=== PRICING ===`n" -ForegroundColor Cyan

$body1 = @{ tenant_id = $tenantId; client_region = "UAE"; university = "University of Leicester"; degree = "BSc"; task_name = "Business Management Assignment"; is_recurring = $false } | ConvertTo-Json
Test-API "Calculate Single Price" "POST" "$baseUrl/api/v1/engine-room/pricing/calculate" $body1

$body2 = @{ tenant_id = $tenantId; client_region = "UAE"; university = "University of Leicester"; degree = "BSc"; task_names = @("Business Management Assignment", "Research Methods Assignment") } | ConvertTo-Json
Test-API "Calculate Bundle Price" "POST" "$baseUrl/api/v1/engine-room/pricing/bundle" $body2

# NEGOTIATION
Write-Host "`n=== NEGOTIATION ===`n" -ForegroundColor Cyan

$conversationId = "conv-test-$(New-Guid)"
$body3 = @{ tenant_id = $tenantId; conversation_id = $conversationId; client_id = "client-001"; client_region = "UAE"; task_name = "Business Management Assignment"; university = "University of Leicester"; degree = "BSc"; is_urgent = $false; is_recurring_client = $false; is_module_pricing = $false } | ConvertTo-Json

$negResult = Test-API "Start Negotiation" "POST" "$baseUrl/api/v1/engine-room/negotiation/start" $body3
if ($negResult) { $conversationId = $negResult.conversation_id; Write-Host "  Using conversation_id: $conversationId`n" -ForegroundColor Gray }

$body4 = @{ conversation_id = $conversationId } | ConvertTo-Json
Test-API "Advance Negotiation" "POST" "$baseUrl/api/v1/engine-room/negotiation/advance" $body4
Test-API "Get Negotiation Status" "GET" "$baseUrl/api/v1/engine-room/negotiation/status/$conversationId"
Test-API "Reset Negotiation" "POST" "$baseUrl/api/v1/engine-room/negotiation/reset/$conversationId"

# INSTALMENT
Write-Host "`n=== INSTALMENT ===`n" -ForegroundColor Cyan

$body5 = @{ tenant_id = $tenantId; order_type = "dba_thesis"; plan_type = "monthly"; total_amount = 15000.0; order_deadline = "2025-12-31"; sale_date = "2025-01-10" } | ConvertTo-Json
Test-API "Calculate Instalment" "POST" "$baseUrl/api/v1/engine-room/instalments/calculate" $body5

$body6 = @{ tenant_id = $tenantId; conversation_id = $conversationId; client_id = "client-001"; order_id = "order-$(New-Guid)"; order_type = "dba_thesis"; plan_type = "monthly"; total_amount = 15000.0; order_deadline = "2025-12-31"; sale_date = "2025-01-10" } | ConvertTo-Json
$planResult = Test-API "Create Instalment Plan" "POST" "$baseUrl/api/v1/engine-room/instalments/create" $body6

if ($planResult) {
    $planId = $planResult.id
    Write-Host "  Using plan_id: $planId`n" -ForegroundColor Gray
    Test-API "Get Instalment Plan" "GET" "$baseUrl/api/v1/engine-room/instalments/$planId"
    Test-API "Get Instalment Schedule" "GET" "$baseUrl/api/v1/engine-room/instalments/$planId/schedule"
}

# AUTOMATION
Write-Host "`n=== AUTOMATION ===`n" -ForegroundColor Cyan

$body7 = @{ tenant_id = $tenantId; trigger_event = "post_quote_silence"; conversation_id = $conversationId; client_id = "client-001"; is_recurring_client = $false; context_data = @{ client_name = "Demo"; amount = "1200" } } | ConvertTo-Json
Test-API "Trigger Automation" "POST" "$baseUrl/api/v1/engine-room/automation/trigger" $body7
Test-API "Get Automation Status" "GET" "$baseUrl/api/v1/engine-room/automation/status/$conversationId"
Test-API "Stop Automation" "POST" "$baseUrl/api/v1/engine-room/automation/stop/$conversationId"
Test-API "List Sequences" "GET" "$baseUrl/api/v1/engine-room/automation/sequences"

# PAYMENT
Write-Host "`n=== PAYMENT ===`n" -ForegroundColor Cyan
$body8 = @{ tenant_id = $tenantId; conversation_id = $conversationId; client_id = "client-001"; client_name = "Demo"; client_email = "demo@example.com"; client_phone = "+971501234567"; provider = "stripe"; amount = 1090.00; currency = "AED"; description = "Test" } | ConvertTo-Json
$payResult = Test-API "Create Payment Link" "POST" "$baseUrl/api/v1/engine-room/payments/create-link" $body8

# SUMMARY
Write-Host "`n=== SUMMARY ===`n" -ForegroundColor Cyan
$total = $results.Count
$passed = ($results | Where-Object { $_.Success }).Count
$failed = $total - $passed

Write-Host "Total: $total | Passed: $passed | Failed: $failed" -ForegroundColor $(if ($failed -eq 0) { "Green" } else { "Yellow" })

if ($failed -gt 0) {
    Write-Host "`nFailed Tests:" -ForegroundColor Red
    $results | Where-Object { -not $_.Success } | ForEach-Object {
        Write-Host "  - $($_.Name) (Status: $($_.Status))" -ForegroundColor DarkRed
    }
}

Write-Host "`n=== POSTMAN VARIABLES ===`n" -ForegroundColor Cyan
Write-Host "conversation_id: $conversationId"
Write-Host "plan_id: $planId"
Write-Host ""
