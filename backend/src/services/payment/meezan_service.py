"""
Meezan Bank Payment Service

Handles Meezan Bank payment link generation, webhook verification, and payment status tracking.
"""

import hashlib
import hmac
import logging
from datetime import datetime, timedelta
from typing import Optional, Tuple
from urllib.parse import urlencode

import httpx

from src.core.config import settings
from src.models_mongo.payment import Payment
from src.schemas.payment import PaymentLinkRequest, PaymentLinkResponse, MeezanWebhookEvent
from src.utils.config_helper import get_payment_redirect_url

logger = logging.getLogger(__name__)


class MeezanPaymentService:
    """Service for Meezan Bank payment processing."""

    def __init__(self):
        # Environment defaults — see `use_tenant_credentials`.
        self.api_key = getattr(settings, 'meezan_api_key', None)
        self.merchant_id = getattr(settings, 'meezan_merchant_id', None)
        self.webhook_secret = getattr(settings, 'meezan_webhook_secret', None)
        self.api_base_url = getattr(settings, 'meezan_api_url', 'https://api.meezanbank.com/v1')

    async def use_tenant_credentials(self, tenant_id) -> None:
        """Point this service at `tenant_id`'s own Meezan merchant account.

        Falls back to the platform account when the tenant hasn't configured
        one. Unlike Stripe these are instance attributes, so this is safe to
        call once per service instance rather than per request.
        """
        from src.services.integrations.tenant_credentials import get_meezan_credentials

        credentials = await get_meezan_credentials(tenant_id)
        self.api_key = credentials["api_key"]
        self.merchant_id = credentials["merchant_id"]
        self.webhook_secret = credentials["webhook_secret"]
        self.api_base_url = credentials["api_base_url"]
        if not credentials["tenant_scoped"]:
            logger.debug(
                "Tenant %s has no Meezan credentials of its own — using the platform account",
                tenant_id,
            )
    
    async def create_payment_link(
        self,
        request: PaymentLinkRequest,
        existing_payment: Optional[Payment] = None
    ) -> Tuple[Payment, PaymentLinkResponse]:
        """
        Create a Meezan Bank payment link.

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
                payment.provider = "meezan"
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
                    provider="meezan",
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

            # Prepare Meezan Bank API request - charge total_amount (TRD §4.1.3)
            description = request.description or f"Payment for {request.order_id or 'Order'}"
            
            payment_data = {
                "merchant_id": self.merchant_id,
                "amount": total_amount,  # Charge total with VAT+fees
                "currency": request.currency,
                "description": description,
                "reference": str(payment.id),
                "customer_name": request.client_name or "Customer",
                "customer_email": request.client_email or f"{request.client_id}@example.com",
                "callback_url": getattr(settings, 'meezan_webhook_url', ''),
                "return_url": get_payment_redirect_url(str(payment.id)),
                "metadata": {
                    "payment_id": str(payment.id),
                    "tenant_id": request.tenant_id,
                    "conversation_id": request.conversation_id,
                    "client_id": request.client_id,
                    "order_id": request.order_id or "",
                    "is_instalment": str(request.is_instalment),
                    "instalment_number": str(request.instalment_number or ""),
                }
            }
            
            # Make API request to Meezan Bank
            async with httpx.AsyncClient(timeout=30.0) as client:
                headers = {
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json"
                }
                
                response = await client.post(
                    f"{self.api_base_url}/payments/create",
                    json=payment_data,
                    headers=headers
                )
                
                response.raise_for_status()
                result = response.json()
            
            # Extract payment link from response
            payment_link = result.get("payment_link") or result.get("payment_url")
            transaction_id = result.get("transaction_id") or result.get("id")
            
            if not payment_link or not transaction_id:
                raise ValueError("Invalid response from Meezan Bank API")
            
            # Update payment with Meezan link details
            payment.mark_link_generated(
                link=payment_link,
                link_id=transaction_id
            )

            await payment.save()

            logger.info(
                f"Created Meezan payment link: payment_id={payment.id}, "
                f"transaction_id={transaction_id}, amount={request.amount}"
            )

            # Route the client through our own click-tracking redirect rather than
            # handing out the raw Meezan URL directly — see get_payment_open_url().
            from src.utils.config_helper import get_payment_open_url

            tracked_link = get_payment_open_url(str(payment.id))

            response = PaymentLinkResponse(
                payment_id=str(payment.id),
                provider="meezan",
                payment_link=tracked_link,
                payment_link_id=transaction_id,
                amount=request.amount,
                currency=request.currency,
                status=payment.status,
                expires_at=None,  # Expiry tracked externally by Meezan
                created_at=payment.created_at
            )
            
            return payment, response
            
        except httpx.HTTPError as e:
            logger.error(f"HTTP error creating Meezan payment link: {e}", exc_info=True)

            if 'payment' in locals():
                if existing_payment is None:
                    # This row was never shown to the client -- PaymentService's
                    # provider loop will fall back to the next provider, and if
                    # that succeeds this row would otherwise sit in the Admin
                    # Panel forever as a phantom "failed" duplicate of the
                    # payment that actually succeeded a moment later.
                    await payment.delete()
                else:
                    payment.mark_failed(f"HTTP error: {str(e)}")
                    await payment.save()

            raise ValueError(f"Failed to create Meezan payment link: {str(e)}")

        except Exception as e:
            logger.error(f"Unexpected error creating Meezan payment link: {e}", exc_info=True)

            if 'payment' in locals():
                if existing_payment is None:
                    await payment.delete()
                else:
                    payment.mark_failed(f"System error: {str(e)}")
                    await payment.save()

            raise
    
    async def verify_webhook_signature(
        self,
        payload: dict,
        signature: str
    ) -> bool:
        """
        Verify Meezan Bank webhook signature.
        
        Args:
            payload: Webhook payload dictionary
            signature: Signature from X-Meezan-Signature header
            
        Returns:
            True if signature is valid
        """
        if not self.webhook_secret:
            logger.error("Meezan webhook secret not configured")
            return False
        
        try:
            # Meezan uses HMAC-SHA256 signature
            # Create canonical string from payload
            canonical_string = self._create_canonical_string(payload)
            
            # Calculate expected signature
            expected_signature = hmac.new(
                self.webhook_secret.encode('utf-8'),
                canonical_string.encode('utf-8'),
                hashlib.sha256
            ).hexdigest()
            
            # Compare signatures (constant-time comparison)
            return hmac.compare_digest(expected_signature, signature)
            
        except Exception as e:
            logger.error(f"Error verifying Meezan webhook signature: {e}", exc_info=True)
            return False
    
    def _create_canonical_string(self, payload: dict) -> str:
        """
        Create canonical string from payload for signature verification.
        
        Meezan Bank requires specific field ordering for signature calculation.
        """
        # Sort keys and create string
        sorted_keys = sorted(payload.keys())
        pairs = [f"{key}={payload[key]}" for key in sorted_keys]
        return "&".join(pairs)
    
    async def process_webhook(
        self,
        event: MeezanWebhookEvent
    ) -> Optional[Payment]:
        """
        Process Meezan Bank webhook event.
        
        Args:
            event: Meezan webhook event
            
        Returns:
            Updated Payment record if applicable
        """
        status = event.status.lower()
        transaction_id = event.transaction_id
        
        logger.info(f"Processing Meezan webhook: status={status}, transaction_id={transaction_id}")
        
        # Find payment by transaction_id (payment_link_id) or reference
        from beanie.operators import Or

        payment = await Payment.find_one(
            Or(
                Payment.payment_link_id == transaction_id,
                Payment.payment_link_id == event.reference
            )
        )

        if not payment:
            logger.error(f"Payment not found for Meezan transaction: {transaction_id}")
            return None

        # Update payment based on status
        payment.webhook_received = True
        payment.webhook_payload = {
            "transaction_id": event.transaction_id,
            "status": event.status,
            "amount": event.amount,
            "currency": event.currency,
            "reference": event.reference,
            "timestamp": event.timestamp
        }
        
        if status in ["success", "completed", "paid"]:
            payment.mark_succeeded()
            logger.info(
                f"Meezan payment succeeded: payment_id={payment.id}, "
                f"amount={event.amount}, order_id={payment.order_id}"
            )
        elif status in ["failed", "declined", "cancelled"]:
            payment.mark_failed(f"Payment {status}")
            logger.warning(
                f"Meezan payment failed: payment_id={payment.id}, status={status}"
            )
        elif status == "pending":
            payment.status = "payment_pending"
            logger.info(f"Meezan payment pending: payment_id={payment.id}")
        else:
            logger.warning(f"Unknown Meezan payment status: {status}")

        await payment.save()

        return payment
    
    async def get_payment_status(self, transaction_id: str) -> Optional[str]:
        """
        Get payment status from Meezan Bank API.
        
        Args:
            transaction_id: Meezan transaction ID
            
        Returns:
            Status string or None
        """
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                headers = {
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json"
                }
                
                response = await client.get(
                    f"{self.api_base_url}/payments/{transaction_id}",
                    headers=headers
                )
                
                response.raise_for_status()
                result = response.json()
                
                return result.get("status")
                
        except httpx.HTTPError as e:
            logger.error(f"Error retrieving Meezan payment status: {e}")
            return None
