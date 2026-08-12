# Payment Webhooks Implementation Guide

**Implementation Date:** July 8, 2026  
**Status:** ✅ **COMPLETE**

---

## Overview

Payment webhooks have been fully implemented for both **Stripe** and **Meezan Bank** payment gateways. This document provides setup instructions, configuration details, and testing procedures.

---

## Implementation Summary

### What Was Implemented

1. **Unified Webhook Controller** (`src/controllers/payment_webhooks.py`)
   - Stripe webhook endpoint: `POST /api/v1/engine-room/webhooks/stripe`
   - Meezan Bank webhook endpoint: `POST /api/v1/engine-room/webhooks/meezan`
   - Signature verification for both providers
   - Idempotency handling
   - Automatic order creation on successful payment

2. **Router Registration**
   - Added webhook routes to `router_registry.py`
   - Webhooks are public endpoints (no authentication required)
   - Tagged as `engine-room`, `webhooks`, `payments`

3. **Event Handling**
   - **Stripe Events:**
     - `checkout.session.completed` - Payment link completed
     - `payment_intent.succeeded` - Payment successful
     - `payment_intent.payment_failed` - Payment failed
   - **Meezan Bank Events:**
     - `status: success` - Payment successful
     - `status: failed` - Payment failed
     - `status: pending` - Payment pending

4. **Order Creation Flow**
   - Automatically triggers CRM order creation on successful payment
   - Extracts order details from negotiation state
   - Calculates VAT (5%) and transaction fees (4%)
   - Updates payment record with order_id

---

## Configuration

### Required Environment Variables

Add these to your `.env` file:

```bash
# ============================================================================
# STRIPE PAYMENT GATEWAY
# ============================================================================

# Stripe API Keys (get from https://dashboard.stripe.com/apikeys)
STRIPE_SECRET_KEY=sk_test_...                    # Test: sk_test_... | Live: sk_live_...
STRIPE_PUBLISHABLE_KEY=pk_test_...               # Test: pk_test_... | Live: pk_live_...

# Stripe Webhook Secret (get from https://dashboard.stripe.com/webhooks)
STRIPE_WEBHOOK_SECRET=whsec_...                  # Used to verify webhook signatures

# Enable Stripe
STRIPE_ENABLED=true

# ============================================================================
# MEEZAN BANK PAYMENT GATEWAY
# ============================================================================

# Meezan Bank API Credentials
MEEZAN_API_KEY=your_meezan_api_key
MEEZAN_MERCHANT_ID=your_merchant_id

# Meezan Bank Webhook Secret (for HMAC-SHA256 signature verification)
MEEZAN_WEBHOOK_SECRET=your_webhook_secret

# Meezan Bank API Base URL
MEEZAN_API_URL=https://api.meezanbank.com/v1    # Production URL

# Enable Meezan Bank
MEEZAN_ENABLED=true

# ============================================================================
# PAYMENT PROVIDER PREFERENCE
# ============================================================================

# Comma-separated provider order (first provider is tried first)
PAYMENT_PROVIDER_ORDER=stripe,meezan
```

---

## Webhook Endpoints

### Stripe Webhook

**Endpoint:** `POST /api/v1/engine-room/webhooks/stripe`

**Headers:**
- `Stripe-Signature`: Signature from Stripe for verification

**Events Handled:**
1. `checkout.session.completed` - Payment link completed
2. `payment_intent.succeeded` - Payment successful
3. `payment_intent.payment_failed` - Payment failed

**Example Payload:**
```json
{
  "id": "evt_...",
  "type": "payment_intent.succeeded",
  "data": {
    "object": {
      "id": "pi_...",
      "amount_received": 109000,
      "currency": "aed",
      "metadata": {
        "payment_id": "uuid",
        "tenant_id": "uuid",
        "conversation_id": "conv_123",
        "client_id": "client_456"
      }
    }
  }
}
```

---

### Meezan Bank Webhook

**Endpoint:** `POST /api/v1/engine-room/webhooks/meezan`

**Headers:** None required (signature in payload)

**Expected Payload:**
```json
{
  "transaction_id": "txn_12345",
  "merchant_id": "merchant_123",
  "amount": 1090.00,
  "currency": "AED",
  "status": "success",
  "reference": "payment_link_id",
  "timestamp": "2026-07-08T12:00:00Z",
  "signature": "hmac_sha256_hex_signature"
}
```

**Signature Calculation:**
```python
# Canonical string: sorted keys, excluding 'signature'
canonical = "amount=1090.00&currency=AED&merchant_id=merchant_123&reference=payment_link_id&status=success&timestamp=2026-07-08T12:00:00Z&transaction_id=txn_12345"

# HMAC-SHA256
signature = hmac.new(
    MEEZAN_WEBHOOK_SECRET.encode(),
    canonical.encode(),
    hashlib.sha256
).hexdigest()
```

---

## Setup Instructions

### 1. Configure Environment Variables

Copy the required environment variables to your `.env` file and fill in the values.

### 2. Configure Stripe Webhooks

1. Go to [Stripe Dashboard → Webhooks](https://dashboard.stripe.com/webhooks)
2. Click **"Add endpoint"**
3. Enter your webhook URL:
   ```
   https://your-domain.com/api/v1/engine-room/webhooks/stripe
   ```
4. Select events to listen to:
   - `checkout.session.completed`
   - `payment_intent.succeeded`
   - `payment_intent.payment_failed`
5. Copy the **Signing Secret** (`whsec_...`)
6. Add it to `.env` as `STRIPE_WEBHOOK_SECRET`

### 3. Configure Meezan Bank Webhooks

1. Contact Meezan Bank support to configure your webhook URL:
   ```
   https://your-domain.com/api/v1/engine-room/webhooks/meezan
   ```
2. Request the **Webhook Secret** for signature verification
3. Add it to `.env` as `MEEZAN_WEBHOOK_SECRET`

### 4. Restart the Application

```bash
# If using Docker
docker-compose restart sales-bot-api

# If running locally
# Stop the server (Ctrl+C) and start again
uvicorn app:app --reload
```

---

## Testing

### Testing Stripe Webhooks

#### Using Stripe CLI (Recommended for Development)

1. **Install Stripe CLI:**
   ```bash
   # macOS
   brew install stripe/stripe-cli/stripe
   
   # Windows
   scoop install stripe
   
   # Linux
   # Download from https://github.com/stripe/stripe-cli/releases
   ```

2. **Login to Stripe:**
   ```bash
   stripe login
   ```

3. **Forward Webhooks to Localhost:**
   ```bash
   stripe listen --forward-to localhost:8000/api/v1/engine-room/webhooks/stripe
   ```

4. **Trigger Test Events:**
   ```bash
   # Test successful payment
   stripe trigger payment_intent.succeeded
   
   # Test failed payment
   stripe trigger payment_intent.payment_failed
   
   # Test checkout completed
   stripe trigger checkout.session.completed
   ```

#### Using Stripe Dashboard

1. Go to [Stripe Dashboard → Webhooks](https://dashboard.stripe.com/webhooks)
2. Click on your webhook endpoint
3. Click **"Send test webhook"**
4. Select an event type and send

### Testing Meezan Bank Webhooks

#### Using cURL

```bash
# Generate HMAC signature (use Python or online tool)
python3 << 'EOF'
import hmac
import hashlib

webhook_secret = "your_meezan_webhook_secret"
canonical = "amount=1090.0&currency=AED&merchant_id=your_merchant_id&reference=test_ref&status=success&timestamp=2026-07-08T12:00:00Z&transaction_id=test_txn_123"

signature = hmac.new(
    webhook_secret.encode(),
    canonical.encode(),
    hashlib.sha256
).hexdigest()

print(f"Signature: {signature}")
EOF

# Send webhook request
curl -X POST http://localhost:8000/api/v1/engine-room/webhooks/meezan \
  -H "Content-Type: application/json" \
  -d '{
    "transaction_id": "test_txn_123",
    "merchant_id": "your_merchant_id",
    "amount": 1090.0,
    "currency": "AED",
    "status": "success",
    "reference": "test_ref",
    "timestamp": "2026-07-08T12:00:00Z",
    "signature": "computed_signature_here"
  }'
```

---

## Verification

### Check Webhook is Registered

```bash
# List all routes
curl http://localhost:8000/api/v1/docs

# Look for:
# - POST /api/v1/engine-room/webhooks/stripe
# - POST /api/v1/engine-room/webhooks/meezan
```

### Check Logs

```bash
# Docker
docker logs sales-bot-api -f | grep webhook

# Look for:
# "Stripe webhook received: type=payment_intent.succeeded, id=evt_..."
# "Meezan webhook received: transaction=txn_123, status=success, amount=1090.0"
# "Payment succeeded: payment_id=uuid"
# "Order created successfully: payment=uuid, order=ORD-123, username=..."
```

### Check Database

```sql
-- Check payment status updated
SELECT id, provider, status, webhook_received, order_id
FROM payments
WHERE id = 'payment_uuid';

-- Should show:
-- status: 'payment_succeeded'
-- webhook_received: timestamp
-- order_id: 'ORD-123' (after order creation)
```

---

## Troubleshooting

### Webhook Not Received

**Issue:** Stripe/Meezan sends webhook but endpoint returns error

**Solutions:**
1. **Check Webhook URL is publicly accessible:**
   ```bash
   curl -X POST https://your-domain.com/api/v1/engine-room/webhooks/stripe
   # Should return 400 "Invalid payload" (expected without signature)
   ```

2. **Check Firewall/Load Balancer:**
   - Ensure POST requests are allowed
   - Check rate limiting is not blocking webhooks
   - Verify no IP whitelisting is blocking Stripe/Meezan IPs

3. **Check Application Logs:**
   ```bash
   docker logs sales-bot-api -f
   ```

### Signature Verification Failed

**Issue:** Webhook returns 400 "Invalid signature"

**Solutions:**

**For Stripe:**
1. Verify `STRIPE_WEBHOOK_SECRET` matches the secret from Stripe Dashboard
2. Check you copied the **Signing Secret** not the endpoint ID
3. Use Stripe CLI for testing: `stripe listen --forward-to ...`

**For Meezan:**
1. Verify `MEEZAN_WEBHOOK_SECRET` matches the secret from Meezan
2. Check canonical string generation matches their specification
3. Test signature calculation independently

### Payment Found But Order Not Created

**Issue:** Payment marked as succeeded but no order in CRM

**Solutions:**
1. **Check CRM API is accessible:**
   ```bash
   curl http://your-crm-url/api/orders
   ```

2. **Check CRM credentials:**
   - Verify `CRM_API_URL` is correct
   - Verify `CRM_API_KEY` is valid

3. **Check logs for order creation errors:**
   ```bash
   docker logs sales-bot-api -f | grep "order creation"
   ```

4. **Check negotiation state exists:**
   ```sql
   SELECT * FROM negotiation_states WHERE id = 'negotiation_state_id';
   ```

### Duplicate Order Creation

**Issue:** Same payment creates multiple orders

**Solution:** 
- Webhook handler has idempotency checks
- Verify `webhook_received` timestamp is set after first processing
- Check database unique constraints on `payment_link_id`

---

## Security Considerations

### Webhook Signature Verification

✅ **IMPLEMENTED** - All webhooks verify signatures before processing

- **Stripe:** Uses Stripe SDK's built-in verification
- **Meezan:** Uses HMAC-SHA256 with constant-time comparison

### Idempotency

✅ **IMPLEMENTED** - Prevents duplicate processing

- Checks `webhook_received` timestamp
- Skips processing if already handled
- Atomic database updates

### Error Handling

✅ **IMPLEMENTED** - Always returns 200 OK to acknowledge receipt

- Logs errors without exposing internal details
- Payment gateway will retry if webhook processing fails
- Failed order creation logged but doesn't block webhook acknowledgment

---

## Monitoring

### Key Metrics to Monitor

1. **Webhook Success Rate:**
   ```sql
   SELECT 
     provider,
     COUNT(*) as total,
     SUM(CASE WHEN webhook_received IS NOT NULL THEN 1 ELSE 0 END) as received,
     SUM(CASE WHEN status = 'payment_succeeded' THEN 1 ELSE 0 END) as succeeded
   FROM payments
   WHERE created_at > NOW() - INTERVAL '24 hours'
   GROUP BY provider;
   ```

2. **Order Creation Rate:**
   ```sql
   SELECT 
     COUNT(*) as payments_succeeded,
     SUM(CASE WHEN order_id IS NOT NULL THEN 1 ELSE 0 END) as orders_created
   FROM payments
   WHERE status = 'payment_succeeded'
   AND created_at > NOW() - INTERVAL '24 hours';
   ```

3. **Average Processing Time:**
   ```sql
   SELECT 
     provider,
     AVG(EXTRACT(EPOCH FROM (webhook_received - created_at))) as avg_seconds
   FROM payments
   WHERE webhook_received IS NOT NULL
   GROUP BY provider;
   ```

### Alerts to Configure

1. **Webhook Failure Rate > 5%**
2. **Order Creation Failure Rate > 1%**
3. **Payment Pending > 30 minutes**
4. **Webhook Processing Time > 10 seconds**

---

## Next Steps

### Phase 2 Enhancements (Optional)

1. **Webhook Retry Logic:**
   - Implement exponential backoff for failed webhooks
   - Queue failed webhooks for manual review

2. **Webhook Analytics Dashboard:**
   - Real-time webhook success/failure rates
   - Payment flow visualization
   - Order creation funnel

3. **Multi-Currency Support:**
   - Dynamic currency conversion
   - Region-specific payment methods

4. **Payment Receipt Generation:**
   - PDF receipt generation
   - Email delivery integration
   - WhatsApp receipt delivery

5. **Refund Handling:**
   - Webhook for payment refunds
   - CRM order status updates
   - Client notifications

---

## Support

### Webhook Issues

- Check Stripe Dashboard: https://dashboard.stripe.com/webhooks
- Stripe Webhook Documentation: https://stripe.com/docs/webhooks
- Contact Meezan Bank support for webhook issues

### Internal Issues

- Review logs: `docker logs sales-bot-api -f`
- Check database: `SELECT * FROM payments WHERE status = 'payment_failed'`
- Review TRD: `PAYMENT_WEBHOOKS_SETUP.md`

---

**Implementation Complete** ✅  
**Production Ready:** Yes (after configuration and testing)  
**Last Updated:** July 8, 2026

