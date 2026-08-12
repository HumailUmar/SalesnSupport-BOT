# 🚀 Postman Quick Start Guide

## Step 1: Import Collection

### Option A: Import Collection File
1. Open Postman
2. Click **Import** button (top left)
3. Click **Upload Files**
4. Select `Sales_Support_Bot_API.postman_collection.json`
5. Click **Import**

### Option B: Import from Swagger/OpenAPI
1. Open Postman
2. Click **Import** button
3. Select **Link** tab
4. Enter: `http://localhost:8000/api/v1/openapi.json`
5. Click **Continue** → **Import**

## Step 2: Verify API is Running

Before testing, make sure Docker containers are running:

```cmd
docker ps
```

You should see:
- sales-bot-api (port 8000)
- sales-bot-postgres (port 5432)
- sales-bot-redis (port 6379)
- sales-bot-celery-worker
- sales-bot-celery-beat

If not running:
```cmd
cd "c:\Users\neww\Documents\Sales n Support BOT\backend"
docker-compose up -d
```

## Step 3: Test Basic Endpoints

### 1. Health Check
```
GET http://localhost:8000/health
```
Expected: `{"status":"healthy","version":"1.0.0"}`

### 2. API Documentation
Open in browser: http://localhost:8000/api/v1/docs

## Step 4: Run Complete Test Flow

### A. Calculate Pricing
```
POST http://localhost:8000/api/v1/engine-room/pricing/calculate

Body:
{
  "client_region": "UAE",
  "university": "University of Dubai",
  "degree": "MBA",
  "task_name": "Assignment 1",
  "is_recurring": false
}
```

**Save the response** - you'll need `pricing_rule_id`

### B. Start Negotiation
```
POST http://localhost:8000/api/v1/engine-room/negotiation/start

Body:
{
  "conversation_id": "test-conv-001",
  "client_id": "test-client-001",
  "client_region": "UAE",
  "university": "University of Dubai",
  "degree": "MBA",
  "task_name": "Assignment 1"
}
```

**Save the response** - you'll need `negotiation_id`

### C. Counter Offer (Optional)
```
POST http://localhost:8000/api/v1/engine-room/negotiation/{negotiation_id}/counter

Body:
{
  "client_budget": 140.0,
  "client_reason": "Student discount please"
}
```

### D. Accept Price
```
POST http://localhost:8000/api/v1/engine-room/negotiation/{negotiation_id}/accept
```

### E. Create Payment Link
```
POST http://localhost:8000/api/v1/engine-room/payment/link

Body:
{
  "conversation_id": "test-conv-001",
  "client_id": "test-client-001",
  "negotiation_id": "{negotiation_id}",
  "amount": 145.0,
  "currency": "AED",
  "payment_provider": "stripe"
}
```

**Save the response** - you'll need `payment_id`

### F. Check Payment Status
```
GET http://localhost:8000/api/v1/engine-room/payment/{payment_id}
```

## Step 5: Test Instalment Plans

```
POST http://localhost:8000/api/v1/engine-room/instalment/plan

Body:
{
  "conversation_id": "test-conv-002",
  "client_id": "test-client-002",
  "order_id": "order-001",
  "order_type": "dba_thesis",
  "total_amount": 5000.0,
  "plan_type": "monthly",
  "order_deadline": "2026-12-31",
  "sale_date": "2026-07-08"
}
```

## Step 6: Test Automation

```
POST http://localhost:8000/api/v1/engine-room/automation/sequence

Body:
{
  "name": "Payment Follow-up",
  "trigger_event": "payment_link_sent",
  "client_type": "all",
  "description": "Automated follow-up",
  "steps": [
    {
      "step_number": 1,
      "delay_hours": 2,
      "message_template": "Hi! Did you receive the payment link?",
      "is_final_step": false
    }
  ]
}
```

## 📊 Using Postman Collection Variables

The imported collection has variables that auto-save important IDs:

- `{{baseUrl}}` - API base URL (http://localhost:8000)
- `{{negotiation_id}}` - Auto-saved after starting negotiation
- `{{payment_id}}` - Auto-saved after creating payment link
- `{{plan_id}}` - Auto-saved after creating instalment plan

You can use these in subsequent requests!

## 🔍 Viewing Responses

After each request:
1. Check **Status Code** (200 = success, 422 = validation error, 500 = server error)
2. View **Response Body** tab for JSON data
3. Check **Headers** tab for additional info
4. View **Test Results** tab (if tests are configured)

## 📝 Tips

### 1. Save Common Requests
Right-click any request → **Add to Favorites**

### 2. Use Pre-request Scripts
For dynamic data like timestamps:
```javascript
pm.environment.set("timestamp", new Date().toISOString());
```

### 3. Add Tests
Go to **Tests** tab and add:
```javascript
pm.test("Status code is 200", function () {
    pm.response.to.have.status(200);
});

pm.test("Response has negotiation_id", function () {
    var jsonData = pm.response.json();
    pm.expect(jsonData).to.have.property('negotiation_id');
});
```

### 4. Monitor API Logs
Open a terminal and run:
```cmd
cd "c:\Users\neww\Documents\Sales n Support BOT\backend"
docker-compose logs -f api
```

## 🐛 Troubleshooting

### "Connection Refused"
```cmd
docker ps  # Check if containers are running
docker-compose up -d  # Start containers
```

### "404 Not Found"
- Verify endpoint URL in Postman
- Check Swagger docs: http://localhost:8000/api/v1/docs

### "422 Validation Error"
- Check request body format
- Verify all required fields are present
- Check data types (number vs string)

### "500 Internal Server Error"
```cmd
docker-compose logs api  # Check API logs
docker-compose logs postgres  # Check database logs
```

## 📚 Additional Resources

- **Full Testing Guide**: See `POSTMAN_TESTING_GUIDE.md`
- **Swagger UI**: http://localhost:8000/api/v1/docs
- **ReDoc**: http://localhost:8000/api/v1/redoc

## ✅ Quick Test Checklist

- [ ] Health check returns 200
- [ ] Can calculate pricing
- [ ] Can start negotiation
- [ ] Can create payment link
- [ ] Can check payment status
- [ ] Can create instalment plan
- [ ] Can create automation sequence

**You're all set! Happy testing! 🎉**
