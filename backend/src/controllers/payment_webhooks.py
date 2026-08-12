"""
Payment Webhook Controller

Handles payment confirmation webhooks from Stripe and Meezan Bank.
Verifies signatures, processes payments, triggers order creation.
Part of the Engine Room module.
"""

import hashlib
import hmac
import json
import logging
from datetime import datetime, timedelta
from typing import Optional

import stripe
from beanie.operators import Or
from fastapi import APIRouter, Header, HTTPException, Request, status

from src.config.settings import settings
from src.models_mongo.payment import Payment, PaymentStatus
from src.schemas.crm_bridge import OrderCreateRequest
from src.services.crm_bridge_service import CRMBridgeService
from src.services.ai_module_bridge_service import AIModuleBridgeService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/engine-room/webhooks", tags=["engine-room", "webhooks", "payments"])

# TRD Â§5.2 explicitly lists /webhooks/stripe and /webhooks/meezan as bare paths.
# We register a second router with those exact paths that delegates to the same handlers.
bare_router = APIRouter(prefix="/webhooks", tags=["engine-room", "webhooks", "payments"])


# ============================================================================
# STRIPE WEBHOOK
# ============================================================================

@router.post("/stripe", status_code=status.HTTP_200_OK)
async def handle_stripe_webhook(
    request: Request,
    stripe_signature: str = Header(None, alias="Stripe-Signature"),
):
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
    # stripe.Webhook.construct_event() returns a StripeObject, not a plain dict —
    # it supports [] access but this SDK version has no .get(), which every
    # handler below relies on. Convert once, up front, rather than in each handler.
    event_data = event["data"]["object"].to_dict()

    try:
        if event_type == "checkout.session.completed":
            await _handle_stripe_checkout_completed(event_data)

        elif event_type == "payment_intent.succeeded":
            await _handle_stripe_payment_succeeded(event_data)

        elif event_type == "payment_intent.payment_failed":
            await _handle_stripe_payment_failed(event_data)

        elif event_type == "checkout.session.expired":
            await _handle_stripe_checkout_expired(event_data)

        else:
            logger.info(f"Unhandled Stripe event type: {event_type}")
        
        return {"status": "success", "event_type": event_type}
        
    except Exception as e:
        logger.error(f"Error processing Stripe webhook: {e}", exc_info=True)
        # Return 200 to acknowledge receipt even if processing failed
        # Stripe will retry if we return error
        return {"status": "received", "error": str(e)}


async def _handle_stripe_checkout_completed(event_data: dict):
    """Handle checkout.session.completed event."""
    session_id = event_data.get("id")
    payment_intent_id = event_data.get("payment_intent")
    payment_status = event_data.get("payment_status")
    metadata = event_data.get("metadata", {})
    payment_id = metadata.get("payment_id")

    logger.info(
        f"Checkout completed: session={session_id}, "
        f"payment_intent={payment_intent_id}, status={payment_status}"
    )

    # Find payment by payment_id from metadata or payment_link_id (session_id)
    payment = (
        await Payment.get(payment_id)
        if payment_id
        else await Payment.find_one(Payment.payment_link_id == session_id)
    )

    if not payment:
        logger.warning(f"Payment not found for session: {session_id}")
        return

    # Check idempotency - if webhook already processed, skip
    if payment.webhook_received:
        logger.info(f"Webhook already processed for payment: {payment.id}")
        return

    # Update payment status based on checkout status
    if payment_status == "paid":
        payment.mark_succeeded()
        payment.webhook_received = True
        payment.webhook_payload = event_data

        await payment.save()

        logger.info(f"Payment marked as completed: {payment.id}")

        # Trigger order creation in CRM
        await _trigger_order_creation(payment)

    else:
        payment.status = "payment_pending"
        payment.webhook_payload = event_data
        payment.webhook_received = True
        await payment.save()

        logger.info(f"Payment pending: {payment.id}, status={payment_status}")


async def _handle_stripe_checkout_expired(event_data: dict):
    """Handle checkout.session.expired event — the client opened the payment
    page (or started one) and left without completing it."""
    session_id = event_data.get("id")
    metadata = event_data.get("metadata", {})
    payment_id = metadata.get("payment_id")

    logger.info(f"Checkout expired: session={session_id}")

    payment = (
        await Payment.get(payment_id)
        if payment_id
        else await Payment.find_one(Payment.payment_link_id == session_id)
    )

    if not payment:
        logger.warning(f"Payment not found for expired session: {session_id}")
        return

    if PaymentStatus.is_terminal(payment.status):
        logger.info(f"Payment {payment.id} already in terminal state ({payment.status}), ignoring expiry")
        return

    payment.mark_abandoned()
    payment.webhook_payload = event_data
    await payment.save()

    logger.info(f"Payment marked as abandoned: {payment.id} (was: opened/started before expiry)")


async def _handle_stripe_payment_succeeded(event_data: dict):
    """Handle payment_intent.succeeded event."""
    payment_intent_id = event_data.get("id")
    amount_received = event_data.get("amount_received", 0) / 100  # Convert cents to dollars
    metadata = event_data.get("metadata", {})
    payment_id = metadata.get("payment_id")

    logger.info(f"Payment succeeded: payment_intent={payment_intent_id}, amount={amount_received}")

    # Find payment via metadata.payment_id (our own internal Payment.id — Stripe's
    # payment_intent_id isn't tracked as a separate field on the Payment model).
    if not payment_id:
        logger.warning(f"No payment_id in metadata for payment_intent: {payment_intent_id}")
        return

    payment = await Payment.get(payment_id)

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

    await payment.save()

    logger.info(f"Payment succeeded: payment_id={payment.id}")

    # Trigger order creation in CRM
    await _trigger_order_creation(payment)


async def _handle_stripe_payment_failed(event_data: dict):
    """Handle payment_intent.payment_failed event."""
    payment_intent_id = event_data.get("id")
    error_message = event_data.get("last_payment_error", {}).get("message", "Payment failed")
    metadata = event_data.get("metadata", {})
    payment_id = metadata.get("payment_id")

    logger.warning(f"Payment failed: payment_intent={payment_intent_id}, error={error_message}")

    # Find payment via metadata.payment_id (see _handle_stripe_payment_succeeded).
    if not payment_id:
        logger.warning(f"No payment_id in metadata for failed payment_intent: {payment_intent_id}")
        return

    payment = await Payment.get(payment_id)

    if not payment:
        logger.warning(f"Payment not found for payment_intent: {payment_intent_id}")
        return

    # Mark payment as failed
    payment.mark_failed(error_message)
    payment.webhook_received = True
    payment.webhook_payload = event_data

    await payment.save()

    logger.info(f"Payment marked as failed: {payment.id}")


# ============================================================================
# MEEZAN BANK WEBHOOK
# ============================================================================

@router.post("/meezan", status_code=status.HTTP_200_OK)
async def handle_meezan_webhook(
    request: Request,
):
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
        "reference": "payment_link_id",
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
    reference = webhook_data.get("reference")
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
            await _handle_meezan_payment_success(transaction_id, reference, webhook_data)

        elif payment_status == "failed":
            await _handle_meezan_payment_failure(transaction_id, reference, webhook_data)

        elif payment_status == "pending":
            await _handle_meezan_payment_pending(transaction_id, reference, webhook_data)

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


def _verify_meezan_signature(webhook_data: dict, provided_signature: str) -> bool:
    """Verify Meezan Bank webhook HMAC-SHA256 signature."""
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


async def _handle_meezan_payment_success(
    transaction_id: str,
    reference: str,
    webhook_data: dict,
):
    """Handle successful Meezan payment confirmation."""
    logger.info(f"Processing successful Meezan payment: {transaction_id}")

    # Find payment by payment_link_id (reference or transaction_id)
    payment = await Payment.find_one(
        Or(
            Payment.payment_link_id == transaction_id,
            Payment.payment_link_id == reference,
        )
    )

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

    await payment.save()

    logger.info(f"Meezan payment succeeded: payment_id={payment.id}")

    # Trigger order creation in CRM
    await _trigger_order_creation(payment)


async def _handle_meezan_payment_failure(
    transaction_id: str,
    reference: str,
    webhook_data: dict,
):
    """Handle failed Meezan payment confirmation."""
    error_message = webhook_data.get("error_message", "Payment failed")

    logger.warning(f"Meezan payment failed: {transaction_id}, error={error_message}")

    # Find payment
    payment = await Payment.find_one(
        Or(
            Payment.payment_link_id == transaction_id,
            Payment.payment_link_id == reference,
        )
    )

    if not payment:
        logger.warning(f"Payment not found for transaction: {transaction_id}")
        return

    # Mark payment as failed
    payment.mark_failed(error_message)
    payment.webhook_received = True
    payment.webhook_payload = webhook_data

    await payment.save()

    logger.info(f"Meezan payment marked as failed: {payment.id}")


async def _handle_meezan_payment_pending(
    transaction_id: str,
    reference: str,
    webhook_data: dict,
):
    """Handle pending Meezan payment status."""
    logger.info(f"Meezan payment pending: {transaction_id}")

    # Find payment
    payment = await Payment.find_one(
        Or(
            Payment.payment_link_id == transaction_id,
            Payment.payment_link_id == reference,
        )
    )

    if not payment:
        logger.warning(f"Payment not found for transaction: {transaction_id}")
        return

    # Update status to pending
    payment.status = "payment_pending"
    payment.webhook_payload = webhook_data
    payment.webhook_received = True

    await payment.save()

    logger.info(f"Meezan payment updated to pending: {payment.id}")


# ============================================================================
# SHARED HELPER FUNCTIONS
# ============================================================================

async def _trigger_order_creation(payment: Payment):
    """
    Trigger order creation in CRM after successful payment.

    Creates order with all payment details and returns credentials to client.
    """
    # Tell AI_module (Bot Engine) the payment it generated the link for is
    # confirmed — independent of the CRM order-creation below, since that talks
    # to an *external* CI3 CRM (CRM_API_URL) that may not be configured/reachable,
    # while AI_module has its own order/conversation record keyed off
    # `payment.conversation_id` (the same conversation_id AI_module's
    # `POST /payment/link` call carried in "QUOTE-<conversation_id>") and needs
    # to know regardless of whether the external CRM call below succeeds.
    if payment.conversation_id:
        try:
            await AIModuleBridgeService().payment_confirmed(
                conversation_id=payment.conversation_id,
                status="paid",
                instalment_number=payment.instalment_number if payment.is_instalment else None,
                payment_id=str(payment.id),
                amount=payment.amount,
            )
        except Exception as e:
            logger.error(f"Failed to notify AI_module of payment confirmation: {e}")

    # Mark the matching InstalmentSchedule entry paid — independent of the CRM
    # order-creation idempotency check below, since that only guards against
    # re-creating an order that already exists and would otherwise skip every
    # instalment after the first (this must run for instalment 2, 3, ... too,
    # not just whichever payment happens to arrive when order_id is still unset).
    if payment.is_instalment and payment.instalment_plan_id and payment.instalment_number:
        try:
            from src.services.instalment_service import InstalmentService

            await InstalmentService().update_instalment_status(
                plan_id=payment.instalment_plan_id,
                instalment_number=payment.instalment_number,
                status="paid",
                payment_id=str(payment.id),
            )
        except Exception as e:
            logger.error(
                f"Failed to update instalment schedule for payment {payment.id}: {e}",
                exc_info=True,
            )

    try:
        # Check if order already created (idempotency)
        if payment.order_id:
            logger.info(f"Order already created for payment: {payment.id}, order={payment.order_id}")
            return

        # Get negotiation state to retrieve order details
        negotiation_state = None
        if payment.negotiation_state_id:
            from src.models_mongo.negotiation_state import NegotiationState
            negotiation_state = await NegotiationState.get(payment.negotiation_state_id)

        # Extract order details (task_name/university/degree are direct fields
        # on NegotiationState — there is no deadline_date tracked on the model).
        task_name = ""
        university = ""
        degree = ""
        deadline_date = None

        if negotiation_state:
            task_name = negotiation_state.task_name or ""
            university = negotiation_state.university or ""
            degree = negotiation_state.degree or ""

        # Create order via CRM bridge
        crm_service = CRMBridgeService()

        # Calculate VAT and transaction fees (5% VAT, 4% transaction fee) --
        # used below in the client-facing receipt, not sent to CRM (no
        # matching OrderCreateRequest field for these).
        vat_amount = payment.amount * 0.05
        transaction_fee = payment.amount * 0.04
        total_amount = payment.amount + vat_amount + transaction_fee

        # NegotiationState tracks no task-type or deadline field at all (see
        # the "no deadline_date tracked on the model" note above), so there's
        # no real signal for either -- default to a generic task type and a
        # 30-day-out deadline instead of leaving these two *required*
        # OrderCreateRequest fields unfilled, which previously raised a
        # pydantic ValidationError on every single full payment before the
        # HTTP call to CRM was ever even attempted. This also fixes several
        # kwargs (`vat`/`transaction_fee`/`total_amount`/`payment_method`/
        # `instalment_plan`/`deadline_date`) that don't match any real field
        # on OrderCreateRequest -- pydantic silently drops unrecognized
        # kwargs by default, so this call was never actually sending VAT/fee/
        # instalment info to CRM despite computing it.
        order_request = OrderCreateRequest(
            tenant_id=str(payment.tenant_id),
            client_id=payment.client_id,
            conversation_id=payment.conversation_id,
            task_name=task_name or "Order",
            task_type="assignment",
            agreed_price=payment.amount,
            payment_status="paid",
            deadline=deadline_date or (datetime.utcnow().date() + timedelta(days=30)),
            university=university or None,
            degree=degree or None,
            is_instalment=payment.is_instalment or False,
            instalment_plan_id=payment.instalment_plan_id,
        )
        
        order_response = await crm_service.create_order(order_request)

        # Update payment with order_id
        payment.order_id = order_response.order_id
        await payment.save()

        logger.info(
            f"Order created successfully: payment={payment.id}, "
            f"order={order_response.order_id}"
        )

        # TRD Â§4.3.3 / Â§S5 / Â§S6 â€” On payment_succeeded:
        #   1. Send receipt to client
        #   2. Share Order ID immediately
        #   3. Deliver app credentials
        #
        # `OrderResponse` has no username/password fields (those only exist
        # on `CredentialsResponse`, `CRMBridgeService.get_credentials`) --
        # accessing `order_response.username`/`.password` here always raised
        # `AttributeError`, which was silently swallowed by this function's
        # own outer `except Exception`, meaning the client NEVER received
        # this receipt/Order-ID message for ANY payment, real or
        # local-fallback. `get_credentials` also isn't safe to call inline
        # here -- it retries up to 5 times with a 30s sleep between each
        # attempt (~2 minutes worst case) before giving up, which would badly
        # delay this confirmation for every payment while CRM_API_URL stays
        # unconfigured. Sending without portal credentials for now --
        # `_send_receipt_and_confirmation` already omits that section
        # gracefully when username/password are absent -- and portal
        # credentials can be delivered as a later, independent step once a
        # real CRM is configured.
        try:
            await _send_receipt_and_confirmation(
                payment=payment,
                order_id=order_response.order_id,
                username=None,
                password=None,
                vat_amount=vat_amount,
                transaction_fee=transaction_fee,
                total_amount=total_amount,
            )
        except Exception as receipt_err:
            logger.error(
                f"Order created but receipt dispatch failed "
                f"(payment={payment.id}, order={order_response.order_id}): {receipt_err}",
                exc_info=True,
            )
        
    except Exception as e:
        logger.error(f"Failed to create order for payment {payment.id}: {e}", exc_info=True)
        # Don't raise - webhook should still return 200


# ============================================================================
# Client-facing confirmation dispatch (TRD Â§4.3.3, Â§S5, Â§S6)
# ============================================================================

async def _send_receipt_and_confirmation(
    *,
    payment: Payment,
    order_id: str,
    username: Optional[str],
    password: Optional[str],
    vat_amount: float,
    transaction_fee: float,
    total_amount: float,
) -> None:
    """Send receipt + Order ID + app credentials to the client.

    Uses the channel-selection service (WhatsApp / App) with an escalation
    fallback if no channel resolves. Also stops any active automation
    sequences for the conversation (TRD Â§4.5.3 stop-on-response).

    Note: ChannelSelectionService and AutomationService are still SQLAlchemy —
    out of scope for this billing/payments pass (they belong to messaging/CRM,
    Parts 8-9). Each call below opens a short-lived legacy SQL session scoped
    to just that call.
    """
    # 1) Build receipt + confirmation messages.
    lines = [
        "Payment confirmed. Thank you!",
        f"Order ID: {order_id}",
        "",
        "Payment receipt:",
        f"  Agreed price:    AED {payment.amount:,.2f}",
        f"  VAT (5%):        AED {vat_amount:,.2f}",
        f"  Transaction fee (4%): AED {transaction_fee:,.2f}",
        f"  Total charged:   AED {total_amount:,.2f}",
        f"  Payment method:  {payment.provider.title()}",
        "",
        "Download our app: https://digitalskyservices.app.link/install",
    ]
    if username and password:
        lines.append(f"Username: {username}")
        lines.append(f"Password: {password}")
    lines.append("You can track your order status directly from the app.")
    message = "\n".join(lines)

    # 2) Pick channel intelligently, fall back to team notification.
    try:
        from src.services.channel_selection_service import ChannelSelectionService

        channel_service = ChannelSelectionService()
        selected_channel = await channel_service.select_channel(
            tenant_id=payment.tenant_id,
            client_id=payment.client_id,
            context="payment_confirmation",
        )
    except Exception as e:
        logger.warning(f"Channel selection failed for receipt dispatch: {e}")
        selected_channel = None

    from src.services.crm_bridge_service import CRMBridgeService
    from src.schemas.crm_bridge import TeamNotificationRequest, OrderAddCommentRequest
    crm = CRMBridgeService()

    if selected_channel:
        # 3a) Delegate actual outbound send to the Bot Engine via the notification
        #     pipeline (Engine Room does not own outbound messaging directly).
        try:
            await crm.send_team_notification(TeamNotificationRequest(
                tenant_id=str(payment.tenant_id),
                notification_type="payment_receipt_dispatch",
                conversation_id=payment.conversation_id,
                client_id=payment.client_id,
                title=f"Send payment receipt via {selected_channel}",
                message=message,
                priority="high",
                metadata={
                    "channel": selected_channel,
                    "order_id": order_id,
                    "payment_id": str(payment.id),
                },
            ))
            logger.info(
                f"Queued receipt for send via {selected_channel} "
                f"(payment={payment.id}, order={order_id})"
            )
        except Exception as e:
            logger.error(f"Failed to queue receipt: {e}")
    else:
        # 3b) No channel available â€” notify team to contact client manually.
        try:
            await crm.send_team_notification(TeamNotificationRequest(
                tenant_id=str(payment.tenant_id),
                notification_type="payment_receipt_manual",
                conversation_id=payment.conversation_id,
                client_id=payment.client_id,
                title="Send payment receipt manually â€” no channel resolved",
                message=message,
                priority="urgent",
            ))
        except Exception as e:
            logger.error(f"Failed to notify team about manual receipt: {e}")

    # 4) Log the confirmation against the CRM order for auditability.
    try:
        await crm.add_order_comment(OrderAddCommentRequest(
            tenant_id=str(payment.tenant_id),
            order_id=order_id,
            comment=(
                f"Payment confirmed via {payment.provider}. "
                f"Total charged AED {total_amount:,.2f} "
                f"(agreed {payment.amount:,.2f} + VAT {vat_amount:,.2f} + fee {transaction_fee:,.2f})."
            ),
            author="engine-room-payment-webhook",
        ))
    except Exception as e:
        logger.warning(f"Failed to log order comment for confirmation: {e}")

    # 5) TRD Â§4.5.3 â€” client responded (paid) â†’ stop any active follow-up sequences.
    try:
        from src.services.automation_service import AutomationService

        automation = AutomationService()
        stopped = await automation.stop_execution_by_conversation(
            conversation_id=payment.conversation_id,
            reason="payment_confirmed",
        )
        if stopped:
            logger.info(
                f"Stopped active automation on payment success: conv={payment.conversation_id}"
            )
    except Exception as e:
        logger.warning(f"Could not stop automations on payment success: {e}")


# ============================================================================
# TRD ï¿½5.2 bare-path aliases: /webhooks/stripe and /webhooks/meezan
# ============================================================================

@bare_router.post("/stripe", status_code=status.HTTP_200_OK, include_in_schema=True)
async def bare_stripe_webhook(
    request: Request,
    stripe_signature: str = Header(None, alias="Stripe-Signature"),
):
    """Alias for /api/v1/engine-room/webhooks/stripe ï¿½ matches TRD ï¿½5.2."""
    return await handle_stripe_webhook(request, stripe_signature)


@bare_router.post("/meezan", status_code=status.HTTP_200_OK, include_in_schema=True)
async def bare_meezan_webhook(
    request: Request,
):
    """Alias for /api/v1/engine-room/webhooks/meezan ï¿½ matches TRD ï¿½5.2."""
    return await handle_meezan_webhook(request)

