# Postman Testing Guide - Sales & Support Bot API

## 🚀 Getting Started

### Base URL
```
http://localhost:8000
```

### Import into Postman

You can import the OpenAPI spec directly into Postman:
1. Open Postman
2. Click **Import** button
3. Enter URL: `http://localhost:8000/api/v1/openapi.json`
4. Click **Import**

Or use the Swagger UI to explore endpoints:
- Open: http://localhost:8000/api/v1/docs

---

## 📋 Test Scenarios

### 1. Health Check Endpoints

#### 1.1 Basic Health Check
```
GET http://localhost:8000/health
```

**Expected Response:**
```json
{
  "status": "healthy",
  "version": "1.0.0"
}
```

#### 1.2 Readiness Check (Database + Redis)
```
GET http://localhost:8000/ready
```

**Expected Response:**
```json
{
  "status": "ready",
  "database": "connected",
  "redis": "connected"
}
```

---

## 🎯 Engine Room API Tests

### 2. Pricing Endpoints

#### 2.1 Calculate Pricing
```
POST http://localhost:8000/api/v1/engine-room/pricing/calculate
Content-Type: application/json

{
  "client_region": "UAE",
  "university": "University of Dubai",
  "degree": "MBA",
  "task_name": "Assignment 1",
  "is_recurring": false
}
```

**Expected Response:**
```json
{
  "base_price": 150.0,
  "vat_amount": 7.5,
  "transaction_fee": 6.0,
  "total_price": 163.5,
  "currency": "AED",
  "break_even_price": 120.0,
  "pricing_rule_id": "uuid-here"
}
```

#### 2.2 Upload Pricing Excel
```
POST http://localhost:8000/api/v1/engine-room/pricing/upload
Content-Type: multipart/form-data

[Body]
- Key: file
- Type: File
- Value: [Select your Excel file]
```

**Expected Response:**
```json
{
  "message": "Pricing rules imported successfully",
  "imported_count": 45,
  "failed_count": 0
}
```

#### 2.3 List Pricing Rules
```
GET http://localhost:8000/api/v1/engine-room/pricing/rules?skip=0&limit=10
```

#### 2.4 Get Pricing Rule by ID
```
GET http://localhost:8000/api/v1/engine-room/pricing/rules/{rule_id}
```

#### 2.5 Update Pricing Rule
```
PUT http://localhost:8000/api/v1/engine-room/pricing/rules/{rule_id}
Content-Type: application/json

{
  "fixed_cost": 200.0,
  "first_discount": 15.0,
  "second_discount": 25.0,
  "is_active": true
}
```

#### 2.6 Delete Pricing Rule
```
DELETE http://localhost:8000/api/v1/engine-room/pricing/rules/{rule_id}
```

---

### 3. Negotiation Endpoints

#### 3.1 Start Negotiation
```
POST http://localhost:8000/api/v1/engine-room/negotiation/start
Content-Type: application/json

{
  "conversation_id": "conv-001",
  "client_id": "client-001",
  "client_region": "UAE",
  "university": "University of Dubai",
  "degree": "MBA",
  "task_name": "Assignment 1",
  "is_recurring": false,
  "is_urgent": false
}
```

**Expected Response:**
```json
{
  "negotiation_id": "uuid-here",
  "current_price": 163.5,
  "break_even_price": 120.0,
  "current_stage": 1,
  "max_stage": 13,
  "discount_valid_until": "2026-07-09T12:00:00Z",
  "status": "active"
}
```

#### 3.2 Counter Offer
```
POST http://localhost:8000/api/v1/engine-room/negotiation/{negotiation_id}/counter
Content-Type: application/json

{
  "client_budget": 140.0,
  "client_reason": "Budget constraint"
}
```

**Expected Response:**
```json
{
  "negotiation_id": "uuid-here",
  "offered_price": 145.0,
  "discount_percentage": 11.3,
  "current_stage": 2,
  "message": "We can offer you a special discount",
  "discount_valid_until": "2026-07-09T12:00:00Z"
}
```

#### 3.3 Accept Price
```
POST http://localhost:8000/api/v1/engine-room/negotiation/{negotiation_id}/accept
```

**Expected Response:**
```json
{
  "negotiation_id": "uuid-here",
  "final_price": 145.0,
  "status": "completed",
  "payment_required": true
}
```

#### 3.4 Get Negotiation State
```
GET http://localhost:8000/api/v1/engine-room/negotiation/{negotiation_id}
```

#### 3.5 List Active Negotiations
```
GET http://localhost:8000/api/v1/engine-room/negotiation/active?skip=0&limit=10
```

---

### 4. Payment Endpoints

#### 4.1 Create Payment Link
```
POST http://localhost:8000/api/v1/engine-room/payment/link
Content-Type: application/json

{
  "conversation_id": "conv-001",
  "client_id": "client-001",
  "negotiation_id": "uuid-here",
  "amount": 145.0,
  "currency": "AED",
  "payment_provider": "stripe"
}
```

**Expected Response:**
```json
{
  "payment_id": "uuid-here",
  "payment_link": "https://checkout.stripe.com/pay/...",
  "amount": 145.0,
  "vat_amount": 7.25,
  "transaction_fee": 5.8,
  "total_amount": 158.05,
  "status": "pending",
  "expires_at": "2026-07-09T12:00:00Z"
}
```

#### 4.2 Get Payment Status
```
GET http://localhost:8000/api/v1/engine-room/payment/{payment_id}
```

#### 4.3 List Payments
```
GET http://localhost:8000/api/v1/engine-room/payment/list?status=pending&skip=0&limit=10
```

#### 4.4 Webhook Handler (Stripe)
```
POST http://localhost:8000/api/v1/engine-room/payment/webhook/stripe
Content-Type: application/json
Stripe-Signature: [Webhook signature]

{
  "type": "checkout.session.completed",
  "data": {
    "object": {
      "id": "cs_test_...",
      "payment_status": "paid"
    }
  }
}
```

---

### 5. Instalment Endpoints

#### 5.1 Create Instalment Plan
```
POST http://localhost:8000/api/v1/engine-room/instalment/plan
Content-Type: application/json

{
  "conversation_id": "conv-001",
  "client_id": "client-001",
  "order_id": "order-001",
  "order_type": "dba_thesis",
  "total_amount": 5000.0,
  "plan_type": "monthly",
  "order_deadline": "2026-12-31",
  "sale_date": "2026-07-08"
}
```

**Expected Response:**
```json
{
  "plan_id": "uuid-here",
  "total_instalments": 5,
  "instalment_amount": 1000.0,
  "schedule": [
    {
      "instalment_number": 1,
      "amount": 1000.0,
      "due_date": "2026-08-08",
      "status": "pending"
    }
  ],
  "status": "active"
}
```

#### 5.2 Get Instalment Plan
```
GET http://localhost:8000/api/v1/engine-room/instalment/plan/{plan_id}
```

#### 5.3 Record Instalment Payment
```
POST http://localhost:8000/api/v1/engine-room/instalment/{schedule_id}/pay
Content-Type: application/json

{
  "payment_id": "uuid-here",
  "paid_date": "2026-07-08"
}
```

#### 5.4 Check Overdue Instalments
```
GET http://localhost:8000/api/v1/engine-room/instalment/overdue
```

#### 5.5 List Instalment Plans
```
GET http://localhost:8000/api/v1/engine-room/instalment/plans?status=active&skip=0&limit=10
```

---

### 6. Automation Endpoints

#### 6.1 Create Automation Sequence
```
POST http://localhost:8000/api/v1/engine-room/automation/sequence
Content-Type: application/json

{
  "name": "Payment Follow-up",
  "trigger_event": "payment_link_sent",
  "client_type": "all",
  "description": "Automated follow-up after payment link",
  "steps": [
    {
      "step_number": 1,
      "delay_hours": 2,
      "message_template": "Hi! Just checking if you received the payment link.",
      "is_final_step": false
    },
    {
      "step_number": 2,
      "delay_hours": 24,
      "message_template": "This is a reminder about your pending payment.",
      "is_final_step": true,
      "escalate_if_no_response": true
    }
  ]
}
```

**Expected Response:**
```json
{
  "sequence_id": "uuid-here",
  "name": "Payment Follow-up",
  "is_active": true,
  "created_at": "2026-07-08T12:00:00Z"
}
```

#### 6.2 Trigger Automation
```
POST http://localhost:8000/api/v1/engine-room/automation/trigger
Content-Type: application/json

{
  "sequence_id": "uuid-here",
  "conversation_id": "conv-001",
  "client_id": "client-001",
  "trigger_event": "payment_link_sent"
}
```

#### 6.3 Get Automation Execution Status
```
GET http://localhost:8000/api/v1/engine-room/automation/execution/{execution_id}
```

#### 6.4 List Automation Sequences
```
GET http://localhost:8000/api/v1/engine-room/automation/sequences?is_active=true
```

#### 6.5 Pause Automation Execution
```
POST http://localhost:8000/api/v1/engine-room/automation/execution/{execution_id}/pause
```

---

### 7. CRM Integration Endpoints

#### 7.1 Create CRM Order
```
POST http://localhost:8000/api/v1/engine-room/crm/order
Content-Type: application/json

{
  "conversation_id": "conv-001",
  "client_id": "client-001",
  "client_name": "John Doe",
  "client_email": "john@example.com",
  "client_phone": "+971501234567",
  "service_details": "MBA Assignment 1",
  "amount": 145.0,
  "deadline": "2026-08-15",
  "crm_provider": "zoho"
}
```

**Expected Response:**
```json
{
  "order_id": "order-001",
  "crm_order_id": "zoho-123456",
  "status": "created",
  "created_at": "2026-07-08T12:00:00Z"
}
```

#### 7.2 Update CRM Order Status
```
PUT http://localhost:8000/api/v1/engine-room/crm/order/{order_id}
Content-Type: application/json

{
  "status": "in_progress",
  "notes": "Writer assigned"
}
```

#### 7.3 Sync CRM Data
```
POST http://localhost:8000/api/v1/engine-room/crm/sync
Content-Type: application/json

{
  "crm_provider": "zoho",
  "sync_type": "full"
}
```

---

### 8. Escalation Endpoints

#### 8.1 Create Escalation
```
POST http://localhost:8000/api/v1/engine-room/escalation
Content-Type: application/json

{
  "conversation_id": "conv-001",
  "client_id": "client-001",
  "escalation_type": "complex_query",
  "reason": "Client has technical questions about the service",
  "priority": "high",
  "department": "sales"
}
```

**Expected Response:**
```json
{
  "escalation_id": "uuid-here",
  "ticket_number": "ESC-001",
  "status": "pending",
  "assigned_to": null,
  "created_at": "2026-07-08T12:00:00Z"
}
```

#### 8.2 Assign Escalation
```
POST http://localhost:8000/api/v1/engine-room/escalation/{escalation_id}/assign
Content-Type: application/json

{
  "agent_id": "agent-001",
  "agent_email": "support@example.com"
}
```

#### 8.3 Resolve Escalation
```
POST http://localhost:8000/api/v1/engine-room/escalation/{escalation_id}/resolve
Content-Type: application/json

{
  "resolution": "Issue resolved by providing detailed explanation",
  "auto_release": false
}
```

#### 8.4 List Escalations
```
GET http://localhost:8000/api/v1/engine-room/escalation/list?status=pending&priority=high
```

---

### 9. Product Configuration Endpoints

#### 9.1 Get Product Config
```
GET http://localhost:8000/api/v1/engine-room/config/{tenant_id}/{product_id}
```

#### 9.2 Update Product Config
```
PUT http://localhost:8000/api/v1/engine-room/config/{tenant_id}/{product_id}
Content-Type: application/json

{
  "negotiation_max_stages": 15,
  "instalment_dba_max_monthly": 6,
  "automation_check_interval_minutes": 5,
  "va_engine_enabled": true
}
```

#### 9.3 Create Product Config
```
POST http://localhost:8000/api/v1/engine-room/config
Content-Type: application/json

{
  "tenant_id": "uuid-here",
  "product_id": "sales-bot-001",
  "product_name": "Sales Bot Pro",
  "negotiation_max_stages": 13,
  "instalment_dba_max_monthly": 5,
  "stripe_enabled": true,
  "meezan_enabled": true
}
```

---

## 🧪 Sample Test Flow

### Complete Sales Cycle Test

```javascript
// 1. Calculate pricing
POST /api/v1/engine-room/pricing/calculate
{
  "client_region": "UAE",
  "university": "University of Dubai",
  "degree": "MBA",
  "task_name": "Assignment 1",
  "is_recurring": false
}
// Save: pricing_rule_id, total_price

// 2. Start negotiation
POST /api/v1/engine-room/negotiation/start
{
  "conversation_id": "test-conv-001",
  "client_id": "test-client-001",
  "client_region": "UAE",
  "university": "University of Dubai",
  "degree": "MBA",
  "task_name": "Assignment 1"
}
// Save: negotiation_id

// 3. Counter offer (optional)
POST /api/v1/engine-room/negotiation/{negotiation_id}/counter
{
  "client_budget": 140.0,
  "client_reason": "Student discount please"
}
// Check: offered_price

// 4. Accept price
POST /api/v1/engine-room/negotiation/{negotiation_id}/accept
// Save: final_price

// 5. Create payment link
POST /api/v1/engine-room/payment/link
{
  "conversation_id": "test-conv-001",
  "client_id": "test-client-001",
  "negotiation_id": "{negotiation_id}",
  "amount": 145.0,
  "currency": "AED",
  "payment_provider": "stripe"
}
// Save: payment_id, payment_link

// 6. Check payment status
GET /api/v1/engine-room/payment/{payment_id}
// Expected: status = "pending"

// 7. Simulate webhook (payment completed)
POST /api/v1/engine-room/payment/webhook/stripe
// Stripe webhook payload

// 8. Verify payment completed
GET /api/v1/engine-room/payment/{payment_id}
// Expected: status = "completed"

// 9. Create CRM order
POST /api/v1/engine-room/crm/order
{
  "conversation_id": "test-conv-001",
  "client_id": "test-client-001",
  "client_name": "Test User",
  "client_email": "test@example.com",
  "service_details": "MBA Assignment 1",
  "amount": 145.0,
  "deadline": "2026-08-15"
}
// Save: order_id
```

---

## 🔐 Authentication

Most endpoints require authentication. Add this header to authenticated requests:

```
Authorization: Bearer {your_jwt_token}
```

To get a token (if auth is enabled):
```
POST http://localhost:8000/api/v1/auth/login
Content-Type: application/json

{
  "email": "admin@example.com",
  "password": "your_password"
}
```

---

## 📊 Monitoring Endpoints

### Metrics (Prometheus format)
```
GET http://localhost:8000/metrics
```

### Celery Task Status
Check Celery worker logs:
```bash
docker-compose logs -f celery-worker
```

---

## 🐛 Troubleshooting

### Common Issues

1. **404 Not Found**
   - Check the endpoint URL is correct
   - Verify the API is running: `http://localhost:8000/health`

2. **422 Validation Error**
   - Check request body matches the schema
   - Verify all required fields are present
   - Check data types (string vs number)

3. **500 Internal Server Error**
   - Check API logs: `docker-compose logs api`
   - Verify database connection
   - Check if migrations ran successfully

4. **Connection Refused**
   - Ensure Docker containers are running: `docker ps`
   - Restart services: `docker-compose restart`

---

## 📚 Additional Resources

- **Swagger UI**: http://localhost:8000/api/v1/docs
- **ReDoc**: http://localhost:8000/api/v1/redoc
- **OpenAPI Spec**: http://localhost:8000/api/v1/openapi.json

---

## ✅ Quick Test Checklist

- [ ] Health check works
- [ ] Pricing calculation works
- [ ] Can start negotiation
- [ ] Can create payment link
- [ ] Can create instalment plan
- [ ] Can create automation sequence
- [ ] Can create CRM order
- [ ] Can create escalation
- [ ] All endpoints return expected status codes
- [ ] Error messages are clear and helpful

---

**Happy Testing! 🚀**
