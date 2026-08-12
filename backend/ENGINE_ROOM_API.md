# Engine Room API Documentation

## Overview

The Engine Room module provides a complete sales and support automation system for academic writing services. It handles pricing, negotiation, payments, instalments, automation, and CRM integration.

**Base URL:** `/api/v1/engine-room`

**Authentication:** All endpoints require JWT authentication via `Authorization: Bearer <token>` header

**Content Type:** `application/json`

---

## Table of Contents

1. [Pricing Endpoints](#pricing-endpoints)
2. [Negotiation Endpoints](#negotiation-endpoints)
3. [Payment Endpoints](#payment-endpoints)
4. [Instalment Endpoints](#instalment-endpoints)
5. [Automation Endpoints](#automation-endpoints)
6. [CRM Bridge Endpoints](#crm-bridge-endpoints)
7. [Webhook Endpoints](#webhook-endpoints)
8. [Error Responses](#error-responses)

---

## Pricing Endpoints

### Calculate Single Task Price

**Endpoint:** `POST /api/v1/engine-room/pricing/calculate`

**Description:** Get pricing for a single task with all negotiation stages

**Request Body:**
```json
{
  "tenant_id": "uuid",
  "client_region": "UAE",
  "task_name": "Research Proposal",
  "university": "University of Leicester",
  "degree": "DBA"
}
```

**Response:** `200 OK`
```json
{
  "pricing_rule_id": "uuid",
  "task_name": "Research Proposal",
  "client_region": "UAE",
  "university": "University of Leicester",
  "degree": "DBA",
  "opening_price": 5000.0,
  "second_offer": 4500.0,
  "third_offer": 4000.0,
  "first_discount": 5.0,
  "second_discount": 10.0,
  "break_even_cost": 3000.0,
  "opening_total": 5460.0,
  "second_total": 4914.0,
  "third_total": 4368.0,
  "break_even_total": 3276.0
}
```

**Errors:**
- `404 Not Found`: Pricing not found (escalated to human agent automatically)
- `400 Bad Request`: Invalid request parameters

---

### Calculate Module/Bundle Price

**Endpoint:** `POST /api/v1/engine-room/pricing/bundle`

**Description:** Get pricing for a bundle of tasks (uses fixed cost for each)

**Request Body:**
```json
{
  "tenant_id": "uuid",
  "client_region": "UAE",
  "task_names": ["Chapter 1", "Chapter 2", "Chapter 3"],
  "university": "University of Leicester",
  "degree": "DBA"
}
```

**Response:** `200 OK`
```json
{
  "tasks": [
    {
      "task_name": "Chapter 1",
      "third_offer": 3000.0,
      "third_total": 3276.0
    }
  ],
  "bundle_base_price": 9000.0,
  "bundle_total": 9828.0,
  "task_count": 3
}
```

---

### Upload Pricing Excel

**Endpoint:** `POST /api/v1/engine-room/pricing/upload`

**Description:** Bulk upload pricing from Excel file

**Content Type:** `multipart/form-data`

**Form Data:**
- `file`: Excel file with UAE and International sheets
- `replace_existing`: boolean (default: true)

**Response:** `200 OK`
```json
{
  "success": true,
  "rules_created": 150,
  "rules_updated": 0,
  "rules_deactivated": 120,
  "errors": [],
  "file_name": "pricing_2024.xlsx",
  "uploaded_at": "2024-01-01T12:00:00Z"
}
```

---

## Negotiation Endpoints

### Start Negotiation

**Endpoint:** `POST /api/v1/engine-room/negotiation/start`

**Description:** Start a new price negotiation (13-stage flow)

**Request Body:**
```json
{
  "tenant_id": "uuid",
  "conversation_id": "conv_123",
  "client_id": "client_456",
  "task_name": "DBA Thesis",
  "client_region": "UAE",
  "is_recurring_client": false,
  "is_urgent": false,
  "client_stated_budget": 8000.0
}
```

**Response:** `201 Created`
```json
{
  "negotiation_id": "uuid",
  "conversation_id": "conv_123",
  "current_stage": 1,
  "current_price": 12000.0,
  "break_even_price": 7000.0,
  "recommendation": {
    "stage": 1,
    "action": "present_opening_price",
    "message_template": "Thank you for your interest in our DBA Thesis service!...",
    "price_to_offer": 12000.0
  }
}
```

---

### Advance Negotiation Stage

**Endpoint:** `POST /api/v1/engine-room/negotiation/advance`

**Description:** Advance negotiation to next stage (one stage per objection)

**Request Body:**
```json
{
  "conversation_id": "conv_123",
  "client_objection": "Price is too high"
}
```

**Response:** `200 OK`
```json
{
  "success": true,
  "message": "Advanced from stage 1 to 2",
  "new_stage": 2,
  "new_price": 12000.0,
  "discount_applied": null,
  "discount_valid_until": null,
  "recommendation": "We guarantee top-quality work...",
  "can_offer_instalment": false,
  "is_at_break_even": false
}
```

---

### Get Negotiation Status

**Endpoint:** `GET /api/v1/engine-room/negotiation/status/{conversation_id}`

**Description:** Get current negotiation state

**Response:** `200 OK`
```json
{
  "negotiation_id": "uuid",
  "conversation_id": "conv_123",
  "current_stage": 3,
  "current_price": 11000.0,
  "initial_price": 12000.0,
  "break_even_price": 7000.0,
  "status": "active",
  "last_discount_offered": null,
  "discount_valid_until": null
}
```

---

## Payment Endpoints

### Create Payment Link

**Endpoint:** `POST /api/v1/engine-room/payments/create-link`

**Description:** Generate payment link via Stripe or Meezan Bank

**Request Body:**
```json
{
  "tenant_id": "uuid",
  "conversation_id": "conv_123",
  "client_id": "client_456",
  "client_name": "John Doe",
  "client_email": "john@example.com",
  "client_phone": "+971501234567",
  "amount": 10000.0,
  "currency": "AED",
  "description": "DBA Thesis Payment"
}
```

**Response:** `201 Created`
```json
{
  "payment_id": "uuid",
  "payment_link": "https://checkout.stripe.com/...",
  "payment_provider": "stripe",
  "amount": 10000.0,
  "vat_amount": 500.0,
  "transaction_fee_amount": 400.0,
  "total_amount": 10900.0,
  "currency": "AED",
  "expires_at": "2024-01-02T12:00:00Z"
}
```

---

### Get Payment Status

**Endpoint:** `GET /api/v1/engine-room/payments/status/{payment_id}`

**Description:** Check payment status

**Response:** `200 OK`
```json
{
  "payment_id": "uuid",
  "external_payment_id": "pi_xxx",
  "provider": "stripe",
  "amount": 10000.0,
  "total_amount": 10900.0,
  "status": "payment_succeeded",
  "payment_link": "https://checkout.stripe.com/...",
  "webhook_received": true,
  "payment_completed_at": "2024-01-01T14:30:00Z"
}
```

**Payment Statuses:**
- `pending`: Payment not yet initiated
- `link_generated`: Payment link created
- `payment_pending`: Customer started payment process
- `payment_succeeded`: Payment successful
- `payment_failed`: Payment failed

---

## Instalment Endpoints

### Calculate Instalment Schedule

**Endpoint:** `POST /api/v1/engine-room/instalments/calculate`

**Description:** Preview instalment schedule without creating it

**Request Body:**
```json
{
  "tenant_id": "uuid",
  "order_type": "dba_thesis",
  "plan_type": "monthly",
  "total_amount": 15000.0,
  "order_deadline": "2024-12-31",
  "sale_date": "2024-01-01"
}
```

**Response:** `200 OK`
```json
{
  "schedule": [
    {
      "instalment_number": 1,
      "amount": 3000.0,
      "due_date": "2024-01-01",
      "description": "First instalment (on sale)"
    },
    {
      "instalment_number": 2,
      "amount": 3000.0,
      "due_date": "2024-02-01",
      "description": "Second instalment (monthly)"
    }
  ],
  "total_instalments": 5,
  "total_amount": 15000.0
}
```

**Order Types:**
- `dba_thesis`: Up to 5 monthly or 4 chapter-wise instalments
- `mba_dissertation`: Up to 3 monthly instalments
- `single_assignment`: 50/50 split payment

**Plan Types:**
- `monthly`: Equal monthly instalments
- `chapter_wise`: Tied to chapter delivery dates
- `split`: 50% upfront, 50% before delivery

---

### Create Instalment Plan

**Endpoint:** `POST /api/v1/engine-room/instalments/create`

**Description:** Create instalment plan with schedule

**Request Body:**
```json
{
  "tenant_id": "uuid",
  "conversation_id": "conv_123",
  "client_id": "client_456",
  "order_id": "order_789",
  "order_type": "dba_thesis",
  "plan_type": "chapter_wise",
  "total_amount": 15000.0,
  "order_deadline": "2024-12-31",
  "chapter_delivery_dates": [
    {"chapter_number": 1, "due_date": "2024-03-01"},
    {"chapter_number": 2, "due_date": "2024-06-01"}
  ]
}
```

**Response:** `201 Created`
```json
{
  "plan_id": "uuid",
  "total_instalments": 4,
  "instalments_paid": 0,
  "amount_paid": 0.0,
  "amount_pending": 15000.0,
  "status": "active",
  "schedule": [...]
}
```

---

## Automation Endpoints

### Trigger Automation Sequence

**Endpoint:** `POST /api/v1/engine-room/automation/trigger`

**Description:** Start automated follow-up sequence

**Request Body:**
```json
{
  "tenant_id": "uuid",
  "conversation_id": "conv_123",
  "client_id": "client_456",
  "trigger_event": "post_quote_silence",
  "client_type": "new"
}
```

**Trigger Events:**
- `mid_negotiation_silence`: Client stops responding during negotiation
- `post_quote_silence`: No response after quote
- `post_agreement_silence`: Agreed but didn't pay
- `payment_link_sent_standard`: Standard payment follow-up
- `payment_link_sent_urgent`: Urgent payment follow-up
- `missed_instalment`: Overdue instalment reminder

**Response:** `201 Created`
```json
{
  "execution_id": "uuid",
  "sequence_id": "uuid",
  "trigger_event": "post_quote_silence",
  "next_run_at": "2024-01-01T13:00:00Z",
  "total_steps": 5,
  "message": "Automation sequence started successfully"
}
```

---

### Stop Automation

**Endpoint:** `POST /api/v1/engine-room/automation/stop/{conversation_id}`

**Description:** Stop active automation (called when client responds)

**Response:** `200 OK`
```json
{
  "success": true,
  "message": "Automation stopped for conversation: conv_123"
}
```

---

## CRM Bridge Endpoints

### Find Client

**Endpoint:** `GET /api/v1/engine-room/crm/client?phone_number=+971501234567`

**Description:** Find client by phone number

**Response:** `200 OK`
```json
{
  "client_id": "client_456",
  "name": "John Doe",
  "email": "john@example.com",
  "phone_number": "+971501234567",
  "is_recurring": false,
  "total_orders": 0
}
```

---

### Create Client

**Endpoint:** `POST /api/v1/engine-room/crm/client`

**Description:** Create new client profile in CRM

**Request Body:**
```json
{
  "tenant_id": "uuid",
  "name": "John Doe",
  "email": "john@example.com",
  "phone_number": "+971501234567",
  "university": "University of Leicester",
  "degree": "DBA"
}
```

**Response:** `201 Created`
```json
{
  "client_id": "client_456",
  "name": "John Doe",
  "email": "john@example.com",
  "phone_number": "+971501234567"
}
```

---

### Create Order

**Endpoint:** `POST /api/v1/engine-room/crm/order`

**Description:** Create order in CRM (called after successful payment)

**Request Body:**
```json
{
  "tenant_id": "uuid",
  "client_id": "client_456",
  "conversation_id": "conv_123",
  "task_name": "DBA Thesis",
  "university": "University of Leicester",
  "degree": "DBA",
  "agreed_price": 10000.0,
  "vat": 500.0,
  "transaction_fee": 400.0,
  "total_amount": 10900.0,
  "payment_method": "stripe",
  "payment_status": "paid"
}
```

**Response:** `201 Created`
```json
{
  "order_id": "order_789",
  "username": "john_doe_123",
  "password": "SecurePass123!",
  "portal_url": "https://portal.example.com"
}
```

---

## Webhook Endpoints

### Stripe Webhook

**Endpoint:** `POST /api/v1/engine-room/webhooks/stripe`

**Description:** Receive payment confirmations from Stripe

**Headers:**
- `Stripe-Signature`: Webhook signature for verification

**Events Handled:**
- `checkout.session.completed`
- `payment_intent.succeeded`
- `payment_intent.payment_failed`

**Response:** `200 OK`
```json
{
  "status": "success",
  "event_type": "payment_intent.succeeded"
}
```

---

### Meezan Bank Webhook

**Endpoint:** `POST /api/v1/engine-room/webhooks/meezan`

**Description:** Receive payment confirmations from Meezan Bank

**Request Body:**
```json
{
  "transaction_id": "txn_xxx",
  "merchant_id": "merchant_123",
  "amount": 10900.0,
  "currency": "AED",
  "status": "success",
  "timestamp": "2024-01-01T12:00:00Z",
  "signature": "hmac_signature"
}
```

**Response:** `200 OK`
```json
{
  "status": "success",
  "transaction_id": "txn_xxx",
  "message": "Webhook processed successfully"
}
```

---

## Error Responses

All endpoints follow standard HTTP status codes and return errors in this format:

```json
{
  "detail": "Error message describing what went wrong"
}
```

### Common Status Codes

- `200 OK`: Request successful
- `201 Created`: Resource created successfully
- `400 Bad Request`: Invalid request parameters
- `401 Unauthorized`: Missing or invalid authentication
- `403 Forbidden`: Insufficient permissions
- `404 Not Found`: Resource not found
- `422 Unprocessable Entity`: Validation error
- `500 Internal Server Error`: Server error

### Validation Error Format

```json
{
  "detail": [
    {
      "loc": ["body", "amount"],
      "msg": "field required",
      "type": "value_error.missing"
    }
  ]
}
```

---

## Rate Limiting

All endpoints are rate-limited to prevent abuse:
- **General endpoints:** 100 requests per minute per tenant
- **Webhook endpoints:** 1000 requests per minute (no authentication required)

Rate limit headers are included in responses:
- `X-RateLimit-Limit`: Total requests allowed
- `X-RateLimit-Remaining`: Requests remaining
- `X-RateLimit-Reset`: Timestamp when limit resets

---

## Environment Variables

Configure Engine Room module with these environment variables:

```bash
# Stripe Payment Gateway
STRIPE_API_KEY=sk_live_xxx
STRIPE_WEBHOOK_SECRET=whsec_xxx

# Meezan Bank Payment Gateway
MEEZAN_API_KEY=xxx
MEEZAN_MERCHANT_ID=merchant_xxx
MEEZAN_WEBHOOK_SECRET=xxx
MEEZAN_API_URL=https://api.meezanbank.com

# CRM Bridge
CRM_API_URL=http://crm.example.com/api
CRM_API_KEY=xxx

# Engine Room Settings
ENGINE_ROOM_VAT_PERCENTAGE=5.0
ENGINE_ROOM_TRANSACTION_FEE_PERCENTAGE=4.0
ENGINE_ROOM_NEGOTIATION_MAX_STAGES=13
ENGINE_ROOM_DISCOUNT_VALIDITY_HOURS=24
```

---

## Testing

Use the included Postman collection for testing:

1. Import `ENGINE_ROOM_API.postman_collection.json`
2. Set environment variables (base_url, auth_token)
3. Run collection tests

Or use cURL:

```bash
# Example: Calculate pricing
curl -X POST https://api.example.com/api/v1/engine-room/pricing/calculate \
  -H "Authorization: Bearer YOUR_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "tenant_id": "uuid",
    "client_region": "UAE",
    "task_name": "DBA Thesis"
  }'
```

---

## Support

For API support or issues:
- Documentation: `/docs` (Swagger UI)
- Email: support@example.com
- Slack: #engine-room-support
