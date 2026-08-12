"""
Unified Payment Service

Orchestrates payment processing across multiple providers (Stripe and Meezan Bank).
Handles provider selection, retry logic, and payment status management.
"""

import logging
from typing import Optional, Tuple


from src.core.config import settings
from src.models_mongo.payment import Payment, PaymentStatus
from src.schemas.payment import (
    PaymentLinkRequest,
    PaymentLinkResponse,
)
from .meezan_service import MeezanPaymentService
from .stripe_service import StripePaymentService

logger = logging.getLogger(__name__)


class PaymentService:
    """Unified service for payment processing across providers."""

    # TRD §S5 — "Default: Meezan Bank secure payment link sent first.
    # If client refuses or has issues with Meezan Bank → send Stripe payment link as fallback."
    DEFAULT_PROVIDER_ORDER = ["meezan", "stripe"]
    
    def __init__(self):
        self.stripe_service = StripePaymentService()
        self.meezan_service = MeezanPaymentService()
    
    async def create_payment_link(
        self,
        request: PaymentLinkRequest,
        existing_payment: Optional[Payment] = None
    ) -> PaymentLinkResponse:
        """
        Create payment link with automatic provider selection and retry.

        Args:
            request: Payment link request
            existing_payment: When this call is itself a retry of a previously
                failed link creation (see retry_payment_link_task), the
                "link_failed" Payment row to update in place. Left unset for a
                fresh create-link request, which always starts a new row.

        Returns:
            PaymentLinkResponse
        """
        # Determine provider order
        providers = self._get_provider_order(request.provider)

        last_error = None

        for provider_name in providers:
            try:
                logger.info(f"Attempting to create payment link with {provider_name}")

                # Resolve this tenant's own merchant credentials immediately
                # before the call. Without this every tenant's payments land in
                # the platform's single Stripe/Meezan account — and for Stripe
                # in particular the key is SDK-module-global, so it has to be
                # set per call rather than once at construction.
                if provider_name == "stripe":
                    await self.stripe_service.use_tenant_credentials(request.tenant_id)
                    payment, response = await self.stripe_service.create_payment_link(request, existing_payment)
                elif provider_name == "meezan":
                    await self.meezan_service.use_tenant_credentials(request.tenant_id)
                    payment, response = await self.meezan_service.create_payment_link(request, existing_payment)
                else:
                    logger.warning(f"Unknown payment provider: {provider_name}")
                    continue
                
                logger.info(
                    f"Successfully created payment link: provider={provider_name}, "
                    f"payment_id={response.payment_id}, amount={response.amount}"
                )
                
                return response
                
            except Exception as e:
                logger.error(
                    f"Failed to create payment link with {provider_name}: {e}",
                    exc_info=True
                )
                last_error = e
                
                # Try next provider if available
                if provider_name != providers[-1]:
                    logger.info(f"Trying next provider...")
                    continue
        
        # All providers failed
        error_message = f"All payment providers failed. Last error: {str(last_error)}"
        logger.error(error_message)
        
        # TRD §4.1.3: Calculate VAT & Transaction Fees even for failed payments
        vat_amount = request.amount * 0.05
        transaction_fee = request.amount * 0.04
        total_amount = request.amount + vat_amount + transaction_fee

        if existing_payment is not None:
            # This is itself a retry that failed again -- update the same row
            # rather than minting yet another orphan "link_failed" document
            # each time the retry task fires.
            failed_payment = existing_payment
            failed_payment.amount = request.amount
            failed_payment.currency = request.currency
            failed_payment.vat_amount = vat_amount
            failed_payment.transaction_fee_amount = transaction_fee
            failed_payment.total_amount = total_amount
            failed_payment.provider = "unknown"
            failed_payment.status = "link_failed"
            failed_payment.error_message = error_message
            failed_payment.retry_count += 1
            await failed_payment.save()
        else:
            # We need to save a failed payment record to retry it
            failed_payment = Payment(
                tenant_id=request.tenant_id,
                bot_id=request.bot_id,
                client_id=request.client_id,
                order_id=request.order_id,
                conversation_id=request.conversation_id,
                amount=request.amount,
                currency=request.currency,
                vat_amount=vat_amount,
                transaction_fee_amount=transaction_fee,
                total_amount=total_amount,
                provider="unknown",
                status="link_failed",
                error_message=error_message,
                is_instalment=request.is_instalment,
                instalment_number=request.instalment_number
            )
            await failed_payment.insert()

        # Schedule the Celery task to retry in 2 minutes
        from src.tasks.engine_room_tasks import retry_payment_link_task
        retry_payment_link_task.apply_async(
            args=[failed_payment.id],
            countdown=120  # 2 minutes
        )
        
        raise ValueError(f"{error_message}. Payment queued for retry in 2 minutes.")
    
    async def get_payment_status(
        self,
        payment_id: Optional[str] = None,
        tenant_id: Optional[str] = None,
        payment_link_id: Optional[str] = None,
        conversation_id: Optional[str] = None
    ) -> Optional[Payment]:
        """
        Get a payment record, optionally refreshing its status from the provider.

        Args:
            payment_id: Internal payment ID
            tenant_id: Tenant ID (ownership check, when provided)
            payment_link_id: Provider's link ID
            conversation_id: Conversation ID

        Returns:
            Payment document, or None if not found
        """
        # Build query filters
        filters = []
        if payment_id:
            filters.append(Payment.id == payment_id)
        if payment_link_id:
            filters.append(Payment.payment_link_id == payment_link_id)
        if conversation_id:
            filters.append(Payment.conversation_id == conversation_id)

        if not filters:
            raise ValueError("At least one identifier must be provided")

        from beanie.operators import Or

        payment = await Payment.find(Or(*filters)).sort(-Payment.created_at).first_or_none()

        if not payment:
            return None

        if tenant_id and payment.tenant_id != tenant_id:
            return None

        # Optionally refresh status from provider. Covers every non-terminal
        # status a payment can be stuck in while waiting on a webhook that
        # never arrives — "link_opened"/"payment_started" included, not just
        # the pre-checkout ones.
        if not PaymentStatus.is_terminal(payment.status):
            await self._refresh_payment_status(payment)

        return payment

    async def refresh_payment_status(
        self,
        payment_id: str,
        tenant_id: Optional[str] = None
    ) -> Optional[Payment]:
        """Force-refresh a payment's status from its provider (e.g. missed webhook)."""
        payment = await Payment.get(payment_id)

        if not payment:
            return None

        if tenant_id and payment.tenant_id != tenant_id:
            return None

        await self._refresh_payment_status(payment)
        return payment
    
    async def retry_payment(
        self,
        payment_id: str,
        new_provider: Optional[str] = None
    ) -> PaymentLinkResponse:
        """
        Retry a failed payment with same or different provider.
        
        Args:
            payment_id: Payment ID to retry
            new_provider: Optional provider to use instead
            
        Returns:
            PaymentLinkResponse
        """
        # Get original payment
        payment = await Payment.get(payment_id)

        if not payment:
            raise ValueError(f"Payment not found: {payment_id}")

        if not payment.can_retry():
            raise ValueError(
                f"Payment cannot be retried: status={payment.status}, "
                f"retry_count={payment.retry_count}/{payment.max_retries}"
            )

        # Increment retry counter
        payment.increment_retry()
        await payment.save()

        # Create new payment link request
        request = PaymentLinkRequest(
            tenant_id=payment.tenant_id,
            conversation_id=payment.conversation_id,
            client_id=payment.client_id,
            amount=payment.amount,
            currency=payment.currency,
            provider=new_provider,
            order_id=payment.order_id,
            negotiation_state_id=str(payment.negotiation_state_id) if payment.negotiation_state_id else None,
            is_instalment=payment.is_instalment,
            instalment_plan_id=str(payment.instalment_plan_id) if payment.instalment_plan_id else None,
            instalment_number=payment.instalment_number
        )
        
        logger.info(
            f"Retrying payment: payment_id={payment_id}, "
            f"retry_count={payment.retry_count}, new_provider={new_provider}"
        )
        
        return await self.create_payment_link(request)
    
    async def escalate_payment_failure(
        self,
        payment_id: str,
        context: dict
    ) -> None:
        """
        Escalate failed payment to human agent.
        
        Args:
            payment_id: Payment ID
            context: Escalation context (client details, etc.)
        """
        payment = await Payment.get(payment_id)

        if not payment:
            raise ValueError(f"Payment not found: {payment_id}")

        payment.escalate(context)
        await payment.save()

        logger.warning(
            f"Payment escalated: payment_id={payment_id}, "
            f"amount={payment.amount}, retry_count={payment.retry_count}"
        )
        
        # TODO: Trigger notification to team
        # This would integrate with the notification service
    
    async def _refresh_payment_status(self, payment: Payment) -> None:
        """Refresh payment status from provider API.

        Reconciliation fallback for when a provider webhook never arrives
        (e.g. Stripe's webhook endpoint isn't reachable/configured) — polls
        the provider directly instead of waiting on the webhook.
        """
        if PaymentStatus.is_terminal(payment.status):
            return

        try:
            if payment.provider == "stripe" and payment.payment_link_id:
                status = await self.stripe_service.get_payment_status(payment.payment_link_id)
                if status:
                    logger.debug(f"Refreshed Stripe status: {status}")
                    if status == "paid":
                        payment.mark_succeeded()
                        payment.webhook_received = True
                        await payment.save()

                        # Same order-creation/AI_module notification the webhook path
                        # triggers — needed here too since this is the fallback for
                        # when that webhook never arrives.
                        from src.controllers.payment_webhooks import _trigger_order_creation

                        await _trigger_order_creation(payment)
                    elif status == "expired":
                        payment.mark_abandoned()
                        await payment.save()
            elif payment.provider == "meezan" and payment.payment_link_id:
                status = await self.meezan_service.get_payment_status(payment.payment_link_id)
                if status:
                    # Update payment status if changed
                    if status.lower() in ["success", "completed", "paid"]:
                        payment.mark_succeeded()
                        payment.webhook_received = True
                        await payment.save()

                        from src.controllers.payment_webhooks import _trigger_order_creation

                        await _trigger_order_creation(payment)
                    elif status.lower() in ["failed", "declined", "cancelled"]:
                        payment.mark_failed(f"Payment {status}")
                        await payment.save()
        except Exception as e:
            logger.debug(f"Could not refresh payment status: {e}")

    @staticmethod
    async def reconcile_pending_payments(batch_size: int = 200) -> dict:
        """Poll every non-terminal payment against its provider and update status.

        Self-heals payments stuck waiting on a webhook that never arrives (e.g.
        Stripe's webhook endpoint not reachable/configured) — see the periodic
        background loop that calls this in app.py's lifespan. This is the same
        `_refresh_payment_status` logic that already runs lazily on-demand
        (get_payment_status/refresh_payment_status), just swept proactively so a
        payment isn't stuck until someone happens to check on it.
        """
        from beanie.operators import In

        non_terminal_statuses = [
            s.value for s in PaymentStatus if not PaymentStatus.is_terminal(s.value)
        ]
        payments = await Payment.find(In(Payment.status, non_terminal_statuses)).to_list()

        if not payments:
            return {"checked": 0, "updated": 0}

        service = PaymentService()
        updated = 0
        for payment in payments[:batch_size]:
            prior_status = payment.status
            try:
                await service._refresh_payment_status(payment)
            except Exception as e:
                logger.error(f"Payment reconciliation failed for {payment.id}: {e}", exc_info=True)
                continue
            if payment.status != prior_status:
                updated += 1

        return {"checked": len(payments), "updated": updated}

    def _get_provider_order(self, preferred_provider: Optional[str] = None) -> list[str]:
        """
        Get provider order based on preference and configuration.
        
        Args:
            preferred_provider: Preferred provider name
            
        Returns:
            List of provider names in order of preference
        """
        # Get configured provider order from settings
        configured_order = getattr(
            settings,
            'payment_providers',  # Use the list property, not the string
            self.DEFAULT_PROVIDER_ORDER
        )
        
        # If specific provider requested, try it first
        if preferred_provider:
            if preferred_provider not in configured_order:
                logger.warning(f"Unknown provider requested: {preferred_provider}")
                return configured_order
            
            # Put preferred provider first
            order = [preferred_provider]
            order.extend([p for p in configured_order if p != preferred_provider])
            return order
        
        return configured_order
    
    async def list_payments(
        self,
        tenant_id: str,
        conversation_id: Optional[str] = None,
        client_id: Optional[str] = None,
        order_id: Optional[str] = None,
        status: Optional[str] = None
    ) -> list[Payment]:
        """List payments with optional filters."""

        filters = [Payment.tenant_id == tenant_id]

        if conversation_id:
            filters.append(Payment.conversation_id == conversation_id)
        if client_id:
            filters.append(Payment.client_id == client_id)
        if order_id:
            filters.append(Payment.order_id == order_id)
        if status:
            filters.append(Payment.status == status)

        return await Payment.find(*filters).sort(-Payment.created_at).to_list()
