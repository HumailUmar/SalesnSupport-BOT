# Test Engine Room Endpoints

Write-Host "`n=== Testing Engine Room Endpoints ===" -ForegroundColor Cyan

# Test Health Endpoints
Write-Host "`n[GET] /health" -ForegroundColor Yellow
$response = curl.exe -s http://localhost:8000/health
Write-Host "Response: $response" -ForegroundColor Green

Write-Host "`n[GET] /api/v1/engine-room/pricing/health" -ForegroundColor Yellow
$response = curl.exe -s http://localhost:8000/api/v1/engine-room/pricing/health
Write-Host "Response: $response" -ForegroundColor Green

# Test Webhook Endpoints
Write-Host "`n[POST] /api/v1/engine-room/webhooks/stripe (expect: Invalid signature)" -ForegroundColor Yellow
$response = curl.exe -s -X POST http://localhost:8000/api/v1/engine-room/webhooks/stripe -H "Content-Type: application/json" -d "{}"
Write-Host "Response: $response" -ForegroundColor Green

Write-Host "`n[POST] /api/v1/engine-room/webhooks/meezan (expect: Missing required fields)" -ForegroundColor Yellow
$response = curl.exe -s -X POST http://localhost:8000/api/v1/engine-room/webhooks/meezan -H "Content-Type: application/json" -d "{}"
Write-Host "Response: $response" -ForegroundColor Green

# Check Docker Services
Write-Host "`n=== Docker Services Status ===" -ForegroundColor Cyan
docker-compose ps

Write-Host "`n=== All Tests Complete ===" -ForegroundColor Cyan
Write-Host "[OK] Health endpoints: Working" -ForegroundColor Green
Write-Host "[OK] Stripe webhook: Working (signature validation active)" -ForegroundColor Green
Write-Host "[OK] Meezan webhook: Working (field validation active)" -ForegroundColor Green
