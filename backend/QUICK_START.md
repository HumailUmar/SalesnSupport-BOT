# Engine Room - Quick Start Guide

## 1. Start Application

```powershell
docker-compose up -d
```

Wait 30 seconds for services to initialize.

## 2. Seed Test Data

Generate authentication token and test data:

```powershell
docker exec sales-bot-api python /app/seed_test_data.py
```

**Important:** Save the JWT token and Tenant ID from the output. The token is valid for **15 minutes**.

### If Token Expires (401 Unauthorized Error)

Run the seed command again to generate a new token:

```powershell
docker exec sales-bot-api python /app/seed_test_data.py
```

Copy the new JWT token and update it in:
- Postman collection (Authorization header)
- PowerShell scripts (if testing manually)
- Your API client

## 3. Run Complete Demo

```powershell
.\RUN_COMPLETE_DEMO.ps1
```

**Expected:** 9/10 tests passing (90%)

## 4. Run All Test Cases

```powershell
python -m pytest tests/ -v
```

**Expected:** 76/76 tests passing (100%)

## 5. Verify All Services Health

### Check Engine Room Health Endpoint

Test all Engine Room components in one command:

```powershell
curl -UseBasicParsing http://localhost:8000/api/v1/engine-room/health
```

**Expected Response:**
```json
{
  "status": "healthy",
  "components": {
    "pricing": "operational",
    "negotiation": "operational", 
    "instalments": "operational",
    "automation": "operational"
  },
  "timestamp": "2026-07-09T12:00:00Z"
}
```

### Test All Endpoints

Run comprehensive endpoint tests (automatically generates fresh token):

```powershell
.\test_endpoints_simple.ps1
```

**Expected:** 17/18 endpoints passing (~94%)
- Payment endpoint requires `STRIPE_API_KEY` and `MEEZAN_API_KEY` (expected failure)

### Check All Docker Services

```powershell
docker ps --filter name=sales-bot --format "table {{.Names}}\t{{.Status}}"
```

**Expected Services:**
- `sales-bot-api` (Up)
- `sales-bot-postgres` (Up)
- `sales-bot-redis` (Up)
- `sales-bot-celery-worker` (Up)
- `sales-bot-celery-beat` (Up)

---

## Troubleshooting

### Token Expired (401 Unauthorized)

If you see 401 errors, your JWT token has expired (valid for 15 minutes). Generate a new one:

```powershell
docker exec sales-bot-api python /app/seed_test_data.py
```

Copy the new token and use it in your API requests.

### Get Fresh Token Programmatically

```powershell
$output = docker exec sales-bot-api python /app/seed_test_data.py 2>&1 | Out-String
if ($output -match 'eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+') {
    $token = $matches[0]
    Write-Host "Token: $token"
}
```
