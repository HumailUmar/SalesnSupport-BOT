"""
Stripe Webhook Handler

Processes payment confirmation webhooks from Stripe.
Verifies webhook signatures, handles payment events, and triggers order creation.
Part of the Engine Room module.
"""

import hashlib
import hmac
import logging
from typing import Dict, Optional

import stripe
from fastapi import APIRouter, Depends, Header, HTTPException, Request, status

from src.core.config import settings
from src.models_mongo import Payment
from src.services.crm_bridge_service import CRMBridgeService
from src.services.payment.stripe_service import StripePaymentService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/engine-room/webhooks", tags=["engine-room", "webhooks"])

@router.post("/stripe", status_code=status.HTTP_200_OK)
async def handle_stripe_webhook(
    request: Request,
    stripe_signature: str = Header(None, alias="Stripe-Signature")):
    """
    Handle Stripe webhook events.
    
    Processes:
    - checkout.session.completed: Payment link completed
    - payment_intent.succeeded: Payment successful
    - payment_intent.payment_failed: Payment failed
    
    Security:
    - Verifies webhook signature using Stripe SDK
    - Implements idempotency to prevent duplicate processing
    - Updates payment status atomically
    
    Returns 200 OK to acknowledge receipt (Stripe requirement).
    """
    if not settings.stripe_webhook_secret:
        logger.error("Stripe webhook secret not configured")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Stripe webhook secret not configured"
        )
    
    # Get raw body for signature verification
    body = await request.body()
    
    try:
        # Verify webhook signature using Stripe SDK
        event = stripe.Webhook.construct_event(
            payload=body,
            sig_header=stripe_signature,
            secret=settings.stripe_webhook_secret
        )
        
        logger.info(f"Stripe webhook received: type={event['type']}, id={event['id']}")
        
    except ValueError as e:
        # Invalid payload
        logger.error(f"Invalid Stripe webhook payload: {e}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid payload"
        )
    except stripe.error.SignatureVerificationError as e:
        # Invalid signature
        logger.error(f"Invalid Stripe webhook signature: {e}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid signature"
        )
    
    # Handle the event
    event_type = event["type"]
    event_data = event["data"]["object"]
    
    try:
        if event_type == "checkout.session.completed":
            await _handle_checkout_completed(event_data)

        elif event_type == "payment_intent.succeeded":
            await _handle_payment_succeeded(event_data)

        elif event_type == "payment_intent.payment_failed":
            await _handle_payment_failed(event_data)
        
        else:
            logger.info(f"Unhandled Stripe event type: {event_type}")
        
        return {"status": "success", "event_type": event_type}
        
    except Exception as e:
        logger.error(f"Error processing Stripe webhook: {e}", exc_info=True)
        # Return 200 to acknowledge receipt even if processing failed
        # Stripe will retry if we return error
        return {"status": "received", "error": str(e)}

async def _handle_checkout_completed(event_data: Dict):
    """
    Handle checkout.session.completed event.
    
    Called when customer completes the Stripe Checkout session.
    """
    session_id = event_data.get("id")
    payment_intent_id = event_data.get("payment_intent")
    payment_status = event_data.get("payment_status")
    
    logger.info(
        f"Checkout completed: session={session_id}, "
        f"payment_intent={payment_intent_id}, status={payment_status}"
    )
    
    # Find payment by payment_link_id (session_id)
        
    payment = await Payment.find_one(Payment.payment_link_id == session_id)
    
    if not payment:
        logger.warning(f"Payment not found for session: {session_id}")
        return
    
    # Check idempotency - if webhook already processed, skip
    if payment.webhook_received:
        logger.info(f"Webhook already processed for payment: {payment.id}")
        return
    
    # Update payment with external payment ID
    if payment_intent_id:
        payment.payment_id = payment_intent_id
    
    # Update payment status based on checkout status
    if payment_status == "paid":
        payment.mark_succeeded()
        payment.webhook_received = True
        payment.webhook_payload = event_data

        logger.info(f"Payment marked as completed: {payment.id}")
        
        # Trigger order creation in CRM
        await _trigger_order_creation(payment)

    else:
        payment.status = "payment_pending"
        payment.webhook_payload = event_data
        logger.info(f"Payment pending: {payment.id}, status={payment_status}")

async def _handle_payment_succeeded(event_data: Dict):
    """
    Handle payment_intent.succeeded event.
    
    Called when payment is successfully processed.
    """
    payment_intent_id = event_data.get("id")
    amount_received = event_data.get("amount_received", 0) / 100  # Convert cents to dollars
    
    logger.info(f"Payment succeeded: payment_intent={payment_intent_id}, amount={amount_received}")
    
    # Find payment by payment_id (payment_intent_id)
        
    payment = await Payment.find_one(Payment.payment_id == payment_intent_id)
    
    if not payment:
        logger.warning(f"Payment not found for payment_intent: {payment_intent_id}")
        return
    
    # Check idempotency
    if payment.webhook_received and payment.status == "payment_succeeded":
        logger.info(f"Payment already marked as succeeded: {payment.id}")
        return
    
    # Mark payment as completed
    payment.mark_succeeded()
    payment.webhook_received = True
    payment.webhook_payload = event_data

    logger.info(f"Payment marked as succeeded: {payment.id}")
    
    # Generate and dispatch payment receipt
    await _dispatch_payment_receipt(payment)
    
    # Trigger order creation in CRM
    await _trigger_order_creation(payment)

async def _dispatch_payment_receipt(payment: Payment):
    """
    Generate and dispatch payment receipt to the client.
    In Phase 1, we notify the CRM or send a direct message via the bot.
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
        
        # Additionally, queue a message to the bot engine to deliver the receipt PDF/Text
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

async def _handle_payment_failed(event_data: Dict):
    """
    Handle payment_intent.payment_failed event.
    
    Called when payment processing fails.
    """
    payment_intent_id = event_data.get("id")
    error_message = event_data.get("last_payment_error", {}).get("message", "Unknown error")
    
    logger.warning(f"Payment failed: payment_intent={payment_intent_id}, error={error_message}")
    
    # Find payment
        
    payment = await Payment.find_one(Payment.payment_id == payment_intent_id)
    
    if not payment:
        logger.warning(f"Payment not found for payment_intent: {payment_intent_id}")
        return
    
    # Mark payment as failed
    payment.mark_failed(error_message)
    payment.webhook_received = True
    payment.webhook_payload = event_data

    logger.info(f"Payment marked as failed: {payment.id}")
    
    # TODO: Notify bot engine to offer alternative payment method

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
        
        # TODO: Send credentials to client via bot
        
    except Exception as e:
        logger.error(f"Failed to create order for payment {payment.id}: {e}", exc_info=True)
        # Don't raise - webhook should still return 200
