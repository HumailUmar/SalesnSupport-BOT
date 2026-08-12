"""
Meezan Bank Webhook Handler

Processes payment confirmation webhooks from Meezan Bank.
Verifies HMAC-SHA256 signatures, handles payment events, and triggers order creation.
Part of the Engine Room module.
"""

import hashlib
import hmac
import json
import logging
from typing import Dict

from fastapi import APIRouter, Depends, HTTPException, Request, status

from src.core.config import settings
from src.models_mongo import Payment
from src.services.crm_bridge_service import CRMBridgeService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/engine-room/webhooks", tags=["engine-room", "webhooks"])

@router.post("/meezan", status_code=status.HTTP_200_OK)
async def handle_meezan_webhook(
    request: Request):
    """
    Handle Meezan Bank webhook events.
    
    Processes payment confirmation from Meezan Bank API.
    
    Security:
    - Verifies HMAC-SHA256 webhook signature
    - Implements idempotency to prevent duplicate processing
    - Updates payment status atomically
    
    Expected webhook payload:
    {
        "transaction_id": "...",
        "merchant_id": "...",
        "amount": 1000.00,
        "currency": "AED",
        "status": "success" | "failed" | "pending",
        "timestamp": "2024-01-01T12:00:00Z",
        "signature": "HMAC-SHA256 hex"
    }
    
    Returns 200 OK to acknowledge receipt.
    """
    if not settings.meezan_webhook_secret:
        logger.error("Meezan webhook secret not configured")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Meezan webhook secret not configured"
        )
    
    # Get raw body and parse JSON
    body = await request.body()
    
    try:
        webhook_data = json.loads(body)
    except json.JSONDecodeError as e:
        logger.error(f"Invalid Meezan webhook JSON: {e}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid JSON payload"
        )
    
    # Extract fields
    transaction_id = webhook_data.get("transaction_id")
    merchant_id = webhook_data.get("merchant_id")
    amount = webhook_data.get("amount")
    currency = webhook_data.get("currency")
    payment_status = webhook_data.get("status")
    timestamp = webhook_data.get("timestamp")
    provided_signature = webhook_data.get("signature")
    
    if not all([transaction_id, merchant_id, payment_status, provided_signature]):
        logger.error("Missing required fields in Meezan webhook")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing required fields"
        )
    
    # Verify merchant ID
    if merchant_id != settings.meezan_merchant_id:
        logger.error(f"Invalid merchant ID: expected={settings.meezan_merchant_id}, got={merchant_id}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid merchant ID"
        )
    
    # Verify HMAC signature
    if not _verify_meezan_signature(webhook_data, provided_signature):
        logger.error("Invalid Meezan webhook signature")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid signature"
        )
    
    logger.info(
        f"Meezan webhook received: transaction={transaction_id}, "
        f"status={payment_status}, amount={amount}"
    )
    
    # Handle the payment event
    try:
        if payment_status == "success":
            await _handle_payment_success(transaction_id, webhook_data)

        elif payment_status == "failed":
            await _handle_payment_failure(transaction_id, webhook_data)

        elif payment_status == "pending":
            await _handle_payment_pending(transaction_id, webhook_data)
        
        else:
            logger.warning(f"Unknown Meezan payment status: {payment_status}")
        
        return {
            "status": "success",
            "transaction_id": transaction_id,
            "message": "Webhook processed successfully"
        }
        
    except Exception as e:
        logger.error(f"Error processing Meezan webhook: {e}", exc_info=True)
        # Return 200 to acknowledge receipt even if processing failed
        return {
            "status": "received",
            "transaction_id": transaction_id,
            "error": str(e)
        }

def _verify_meezan_signature(webhook_data: Dict, provided_signature: str) -> bool:
    """
    Verify Meezan Bank webhook HMAC-SHA256 signature.
    
    Signature is computed over canonical string of webhook fields.
    """
    try:
        # Create canonical string (sorted by key, excluding signature field)
        canonical_parts = []
        for key in sorted(webhook_data.keys()):
            if key != "signature":
                value = webhook_data[key]
                canonical_parts.append(f"{key}={value}")
        
        canonical_string = "&".join(canonical_parts)
        
        # Compute HMAC-SHA256
        secret = settings.meezan_webhook_secret.encode('utf-8')
        message = canonical_string.encode('utf-8')
        
        computed_signature = hmac.new(
            secret,
            message,
            hashlib.sha256
        ).hexdigest()
        
        # Compare signatures (constant-time comparison)
        return hmac.compare_digest(computed_signature, provided_signature)
        
    except Exception as e:
        logger.error(f"Error verifying Meezan signature: {e}")
        return False

async def _handle_payment_success(
    transaction_id: str,
    webhook_data: Dict
):
    """
    Handle successful payment confirmation.
    """
    logger.info(f"Processing successful Meezan payment: {transaction_id}")
    
    # Find payment by payment_id (transaction_id)
        
    payment = await Payment.find_one(Payment.payment_id == transaction_id)
    
    if not payment:
        logger.warning(f"Payment not found for transaction: {transaction_id}")
        return
    
    # Check idempotency
    if payment.webhook_received and payment.status == "payment_succeeded":
        logger.info(f"Payment already marked as succeeded: {payment.id}")
        return
    
    # Mark payment as completed
    payment.mark_succeeded()
    payment.webhook_received = True
    payment.webhook_payload = webhook_data

    logger.info(f"Meezan payment marked as succeeded: {payment.id}")
    
    # Generate and dispatch payment receipt
    await _dispatch_payment_receipt(payment)
    
    # Trigger order creation in CRM
    await _trigger_order_creation(payment)

async def _handle_payment_failure(
    transaction_id: str,
    webhook_data: Dict
):
    """
    Handle failed payment confirmation.
    """
    error_message = webhook_data.get("error_message", "Payment failed")
    
    logger.warning(f"Meezan payment failed: {transaction_id}, error={error_message}")
    
    # Find payment
        
    payment = await Payment.find_one(Payment.payment_id == transaction_id)
    
    if not payment:
        logger.warning(f"Payment not found for transaction: {transaction_id}")
        return
    
    # Mark payment as failed
    payment.mark_failed(error_message)
    payment.webhook_received = True
    payment.webhook_payload = webhook_data

    logger.info(f"Meezan payment marked as failed: {payment.id}")
    
    # TODO: Notify bot engine to offer alternative payment method

async def _handle_payment_pending(
    transaction_id: str,
    webhook_data: Dict
):
    """
    Handle pending payment status.
    """
    logger.info(f"Meezan payment pending: {transaction_id}")
    
    # Find payment
        
    payment = await Payment.find_one(Payment.payment_id == transaction_id)
    
    if not payment:
        logger.warning(f"Payment not found for transaction: {transaction_id}")
        return
    
    # Update status to pending
    payment.status = "payment_pending"
    payment.webhook_payload = webhook_data

    logger.info(f"Meezan payment updated to pending: {payment.id}")

async def _trigger_order_creation(payment: Payment):
    """
    Trigger order creation in CRM after successful payment.
    
    Creates order with all payment details and returns credentials to client.
    """
    try:
        # Check if order already created (idempotency)
        if payment.order_id:
            logger.info(f"Order already created for payment: {payment.id}, order={payment.order_id}")
            return
        
        # Create order via CRM bridge
        crm_service = CRMBridgeService()
        
        from src.schemas.crm_bridge import OrderCreateRequest
        
        order_request = OrderCreateRequest(
            tenant_id=str(payment.tenant_id),
            client_id=payment.client_id,
            conversation_id=payment.conversation_id,
            task_name="",  # TODO: Get from negotiation state
            university="",  # TODO: Get from negotiation state
            degree="",  # TODO: Get from negotiation state
            agreed_price=payment.amount,
            vat=payment.vat_amount,
            transaction_fee=payment.transaction_fee_amount,
            total_amount=payment.total_amount,
            payment_method=payment.provider,
            payment_status="paid",
            instalment_plan=payment.is_instalment,
            deadline_date=None  # TODO: Get from conversation
        )
        
        order_response = await crm_service.create_order(order_request)
        
        # Update payment with order_id
        payment.order_id = order_response.order_id
        logger.info(
            f"Order created successfully: payment={payment.id}, "
            f"order={order_response.order_id}, "
            f"username={order_response.username}"
        )
        
    except Exception as e:
        logger.error(f"Error triggering order creation for meezan payment {payment.id}: {e}", exc_info=True)

async def _dispatch_payment_receipt(payment: Payment):
    """
    Generate and dispatch payment receipt to the client.
    """
    try:
        from src.services.crm_bridge_service import CRMBridgeService
        from src.schemas.crm_bridge import LeadAddCommentRequest
        
        crm = CRMBridgeService()
        receipt_text = f"Payment Receipt: {payment.amount} {payment.currency} via {payment.provider}. Status: Paid. ID: {payment.id}"
        
        # Add receipt to client profile
        await crm.add_lead_comment(LeadAddCommentRequest(
            client_id=payment.client_id,
            tenant_id=payment.tenant_id,
            comment=f"[PAYMENT RECEIPT] {receipt_text}",
            comment_type="note"
        ))
        
        # Queue message to bot engine
        from src.services.agent_output_service import AgentOutputService
        from src.schemas.agent_output import AgentOutputCreate
        
        output_service = AgentOutputService()
        await output_service.queue_output(AgentOutputCreate(
            tenant_id=payment.tenant_id,
            conversation_id=payment.conversation_id,
            agent_id="engine_room",
            channel="whatsapp",
            content=receipt_text,
            message_type="payment_receipt",
            metadata={"payment_id": payment.id}
        ))
        logger.info(f"Payment receipt dispatched for payment {payment.id}")
    except Exception as e:
        logger.error(f"Failed to dispatch payment receipt: {e}", exc_info=True)
        # Don't raise - webhook should still return 200
