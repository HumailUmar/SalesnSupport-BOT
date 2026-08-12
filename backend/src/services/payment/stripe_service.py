"""
Stripe Payment Service

Handles Stripe payment link generation, webhook verification, and payment status tracking.
"""

import asyncio
import hashlib
import hmac
import logging
from datetime import datetime, timedelta
from typing import Optional, Tuple

import stripe

from src.core.config import settings
from src.models_mongo.payment import Payment
from src.schemas.payment import PaymentLinkRequest, PaymentLinkResponse, StripeWebhookEvent
from src.utils.config_helper import get_payment_redirect_url

logger = logging.getLogger(__name__)


class StripePaymentService:
    """Service for Stripe payment processing."""

    def __init__(self):
        # Environment defaults. `use_tenant_credentials` swaps these for the
        # tenant's own when they have an IntegrationConfig row — without it,
        # every tenant on this deployment shares one merchant account.
        stripe.api_key = getattr(settings, 'stripe_secret_key', None)
        self.webhook_secret = getattr(settings, 'stripe_webhook_secret', None)

    async def use_tenant_credentials(self, tenant_id) -> None:
        """Point this service at `tenant_id`'s own Stripe account, if they have one.

        Call before any Stripe API call that charges or refunds money. Falls
        back to the platform account when the tenant hasn't configured one, so
        existing single-tenant deployments are unaffected.

        Note this mutates `stripe.api_key`, which is module-global in the Stripe
        SDK — so it must be set immediately before the call it applies to, not
        once at construction.
        """
        from src.services.integrations.tenant_credentials import get_stripe_credentials

        credentials = await get_stripe_credentials(tenant_id)
        stripe.api_key = credentials["secret_key"]
        self.webhook_secret = credentials["webhook_secret"]
        if not credentials["tenant_scoped"]:
            logger.debug(
                "Tenant %s has no Stripe credentials of its own — using the platform account",
                tenant_id,
            )
    
    async def create_payment_link(
        self,
        request: PaymentLinkRequest,
        existing_payment: Optional[Payment] = None
    ) -> Tuple[Payment, PaymentLinkResponse]:
        """
        Create a Stripe payment link.

        Args:
            request: Payment link request
            existing_payment: When retrying a previously failed link creation
                (see retry_payment_link_task), reuse this document instead of
                inserting a new one -- otherwise the orphaned "link_failed" row
                from the first attempt lingers forever while a second row
                carries the retry through to success, showing up in the Admin
                Panel as a phantom failed-then-succeeded duplicate.

        Returns:
            Tuple of (Payment model, PaymentLinkResponse)
        """
        try:
            # TRD §4.1.3: Calculate VAT & Transaction Fees
            # VAT: 5% of agreed price
            # Transaction Fee: 4% of agreed price (both Stripe and Meezan)
            # Total Amount = Agreed Price + VAT + Transaction Fee
            vat_amount = request.amount * 0.05
            transaction_fee = request.amount * 0.04
            total_amount = request.amount + vat_amount + transaction_fee

            if existing_payment is not None:
                payment = existing_payment
                payment.provider = "stripe"
                payment.amount = request.amount
                payment.currency = request.currency
                payment.vat_amount = vat_amount
                payment.transaction_fee_amount = transaction_fee
                payment.total_amount = total_amount
                payment.is_instalment = request.is_instalment
                payment.instalment_plan_id = request.instalment_plan_id
                payment.instalment_number = request.instalment_number
                payment.status = "pending"
                payment.error_message = None
                await payment.save()
            else:
                # Create payment record in pending status
                payment = Payment(
                    tenant_id=request.tenant_id,
                    bot_id=request.bot_id,
                    conversation_id=request.conversation_id,
                    client_id=request.client_id,
                    order_id=request.order_id,
                    negotiation_state_id=request.negotiation_state_id,
                    provider="stripe",
                    amount=request.amount,
                    currency=request.currency,
                    vat_amount=vat_amount,
                    transaction_fee_amount=transaction_fee,
                    total_amount=total_amount,
                    is_instalment=request.is_instalment,
                    instalment_plan_id=request.instalment_plan_id,
                    instalment_number=request.instalment_number,
                    status="pending"
                )

                await payment.insert()

            # Create Stripe payment link - charge total_amount (TRD §4.1.3)
            description = request.description or f"Payment for {request.order_id or 'Order'}"
            
            # Split into two line items (agreed price + combined VAT/fee)
            # instead of one lump total -- Stripe's checkout page lists every
            # line item as its own row and sums them into a "Total" row
            # automatically, so this is what makes the agreed price and tax
            # show as separate lines above the total instead of one number.
            # Derive tax_cents as the remainder (not its own independent
            # `int(...)` rounding) so the two line items always sum to
            # exactly the same total_amount already stored on `payment` --
            # rounding VAT and the fee separately could be off by a cent.
            agreed_price_cents = int(request.amount * 100)
            total_cents = int(total_amount * 100)
            tax_cents = total_cents - agreed_price_cents

            # Create a Stripe Payment Link. stripe-python's default HTTP client is
            # synchronous/blocking — calling it directly here would freeze this
            # process's single event loop (and every other concurrent request)
            # for the entire round-trip to Stripe's API, so it's offloaded to a
            # worker thread instead.
            payment_link = await asyncio.to_thread(
                stripe.PaymentLink.create,
                line_items=[
                    {
                        "price_data": {
                            "currency": request.currency.lower(),
                            "product_data": {
                                "name": description,
                            },
                            "unit_amount": agreed_price_cents,
                        },
                        "quantity": 1,
                    },
                    {
                        "price_data": {
                            "currency": request.currency.lower(),
                            "product_data": {
                                "name": "VAT & Transaction Fee",
                            },
                            "unit_amount": tax_cents,
                        },
                        "quantity": 1,
                    },
                ],
                metadata={
                    "payment_id": str(payment.id),
                    "tenant_id": request.tenant_id,
                    "conversation_id": request.conversation_id,
                    "client_id": request.client_id,
                    "order_id": request.order_id or "",
                    "is_instalment": str(request.is_instalment),
                    "instalment_number": str(request.instalment_number or ""),
                },
                after_completion={
                    "type": "redirect",
                    "redirect": {
                        "url": get_payment_redirect_url(str(payment.id))
                    }
                },
            )
            
            # Update payment with Stripe link details
            payment.mark_link_generated(
                link=payment_link.url,
                link_id=payment_link.id
            )

            await payment.save()

            logger.info(
                f"Created Stripe payment link: payment_id={payment.id}, "
                f"link_id={payment_link.id}, amount={request.amount}"
            )

            # Route the client through our own click-tracking redirect rather than
            # handing out the raw Stripe URL directly — see get_payment_open_url()
            # for why.
            from src.utils.config_helper import get_payment_open_url

            tracked_link = get_payment_open_url(str(payment.id))

            response = PaymentLinkResponse(
                payment_id=str(payment.id),
                provider="stripe",
                payment_link=tracked_link,
                payment_link_id=payment_link.id,
                amount=request.amount,
                currency=request.currency,
                status=payment.status,
                expires_at=None,  # Stripe links don't expire
                created_at=payment.created_at
            )
            
            return payment, response
            
        except stripe.error.StripeError as e:
            logger.error(f"Stripe error creating payment link: {e}", exc_info=True)

            if 'payment' in locals():
                if existing_payment is None:
                    # This row was never shown to the client -- PaymentService's
                    # provider loop will fall back to the next provider, and if
                    # that succeeds this row would otherwise sit in the Admin
                    # Panel forever as a phantom "failed" duplicate of the
                    # payment that actually succeeded a moment later.
                    await payment.delete()
                else:
                    payment.mark_failed(f"Stripe error: {str(e)}")
                    await payment.save()

            raise ValueError(f"Failed to create Stripe payment link: {str(e)}")

        except Exception as e:
            logger.error(f"Unexpected error creating Stripe payment link: {e}", exc_info=True)

            if 'payment' in locals():
                if existing_payment is None:
                    await payment.delete()
                else:
                    payment.mark_failed(f"System error: {str(e)}")
                    await payment.save()

            raise
    
    async def verify_webhook_signature(
        self,
        payload: bytes,
        signature: str
    ) -> bool:
        """
        Verify Stripe webhook signature.
        
        Args:
            payload: Raw webhook payload
            signature: Stripe-Signature header value
            
        Returns:
            True if signature is valid
        """
        if not self.webhook_secret:
            logger.error("Stripe webhook secret not configured")
            return False
        
        try:
            stripe.Webhook.construct_event(
                payload, signature, self.webhook_secret
            )
            return True
        except stripe.error.SignatureVerificationError as e:
            logger.error(f"Stripe webhook signature verification failed: {e}")
            return False
        except Exception as e:
            logger.error(f"Unexpected error verifying Stripe webhook: {e}", exc_info=True)
            return False
    
    async def process_webhook(
        self,
        event: StripeWebhookEvent
    ) -> Optional[Payment]:
        """
        Process Stripe webhook event.
        
        Args:
            event: Stripe webhook event
            
        Returns:
            Updated Payment record if applicable
        """
        event_type = event.type
        
        logger.info(f"Processing Stripe webhook: type={event_type}, id={event.id}")
        
        # Handle different event types
        if event_type == "checkout.session.completed":
            return await self._handle_checkout_completed(event)
        elif event_type == "payment_intent.succeeded":
            return await self._handle_payment_succeeded(event)
        elif event_type == "payment_intent.payment_failed":
            return await self._handle_payment_failed(event)
        else:
            logger.info(f"Unhandled Stripe webhook event type: {event_type}")
            return None
    
    async def _handle_checkout_completed(
        self,
        event: StripeWebhookEvent
    ) -> Optional[Payment]:
        """Handle checkout.session.completed event."""
        session = event.data.get("object", {})
        metadata = session.get("metadata", {})
        payment_id = metadata.get("payment_id")
        
        if not payment_id:
            logger.warning("Stripe checkout completed but no payment_id in metadata")
            return None
        
        # Get payment record
        payment = await Payment.get(payment_id)

        if not payment:
            logger.error(f"Payment not found: {payment_id}")
            return None

        # Update payment status
        payment.status = "payment_pending"
        payment.webhook_received = True
        payment.webhook_payload = event.data

        await payment.save()

        logger.info(f"Updated payment from checkout: payment_id={payment_id}")

        return payment
    
    async def _handle_payment_succeeded(
        self,
        event: StripeWebhookEvent
    ) -> Optional[Payment]:
        """Handle payment_intent.succeeded event."""
        payment_intent = event.data.get("object", {})
        payment_intent_id = payment_intent.get("id")

        # Find payment via metadata.payment_id (our own internal Payment.id,
        # set at link-creation time — Stripe's payment_intent_id isn't tracked
        # on the Payment model).
        metadata = payment_intent.get("metadata", {})
        payment_id = metadata.get("payment_id")

        if not payment_id:
            logger.warning("No payment_id in Stripe payment_intent.succeeded metadata")
            return None

        payment = await Payment.get(payment_id)

        if not payment:
            logger.error(f"Payment not found for payment_intent: {payment_intent_id}")
            return None

        # Mark payment as succeeded
        payment.mark_succeeded()
        payment.webhook_received = True
        payment.webhook_payload = event.data

        await payment.save()

        logger.info(
            f"Payment succeeded: payment_id={payment.id}, "
            f"amount={payment.amount}, order_id={payment.order_id}"
        )

        return payment

    async def _handle_payment_failed(
        self,
        event: StripeWebhookEvent
    ) -> Optional[Payment]:
        """Handle payment_intent.payment_failed event."""
        payment_intent = event.data.get("object", {})
        payment_intent_id = payment_intent.get("id")
        failure_message = payment_intent.get("last_payment_error", {}).get("message", "Payment failed")

        # Find payment via metadata.payment_id (see _handle_payment_succeeded).
        metadata = payment_intent.get("metadata", {})
        payment_id = metadata.get("payment_id")

        if not payment_id:
            logger.warning("No payment_id in Stripe payment_intent.payment_failed metadata")
            return None

        payment = await Payment.get(payment_id)

        if not payment:
            logger.error(f"Payment not found for failed payment_intent: {payment_intent_id}")
            return None

        # Mark payment as failed
        payment.mark_failed(failure_message)
        payment.webhook_received = True
        payment.webhook_payload = event.data

        await payment.save()

        logger.warning(
            f"Payment failed: payment_id={payment.id}, reason={failure_message}"
        )

        return payment
    
    async def get_payment_status(self, payment_link_id: str) -> Optional[str]:
        """
        Get payment status from Stripe by checking the checkout sessions created
        against this payment link — a reconciliation fallback for when the
        `checkout.session.completed`/`payment_intent.succeeded` webhooks never
        arrive (e.g. Stripe's webhook endpoint isn't reachable/configured).

        The payment link itself stays "active" even after a successful purchase
        (Stripe payment links are reusable by design), so checking `.active`
        can never detect a completed payment — we have to look at the sessions.

        Args:
            payment_link_id: Stripe payment link ID

        Returns:
            "paid", "expired", "pending", or None if it can't be determined.
        """
        try:
            # Same event-loop-blocking concern as create_payment_link above —
            # this runs on a periodic reconciliation loop inside the main
            # process, so a slow/unreachable Stripe here would otherwise stall
            # every other concurrent request on the same event loop.
            def _list_sessions():
                # stripe-python's StripeObject (v10+) isn't dict-like — no `.get()` —
                # attributes are accessed directly, falling back to None if absent.
                return list(
                    stripe.checkout.Session.list(payment_link=payment_link_id, limit=10)
                    .auto_paging_iter()
                )

            sessions = await asyncio.to_thread(_list_sessions)

            if any(getattr(s, "payment_status", None) == "paid" for s in sessions):
                return "paid"

            statuses = [getattr(s, "status", None) for s in sessions]
            if statuses and all(s == "expired" for s in statuses):
                return "expired"

            return "pending"

        except stripe.error.StripeError as e:
            logger.error(f"Error retrieving Stripe payment link status: {e}")
            return None
