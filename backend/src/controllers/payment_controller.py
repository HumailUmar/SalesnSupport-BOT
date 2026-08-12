"""
Payment Processing API Controller

Handles payment link generation, status tracking, and payment operations.
Supports Stripe and Meezan Bank payment gateways.
Part of the Engine Room module.
"""

import logging
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, status

from typing import Optional

from src.middleware.auth import get_current_tenant_id
from src.middleware.bot_context import get_verified_bot_id
from src.models_mongo.payment import Payment
from src.schemas.payment import (
    PaymentLinkRequest,
    PaymentLinkResponse,
    PaymentReceiptResponse,
    PaymentStatusResponse,
)
from src.services.payment.payment_service import PaymentService
from src.utils.config_helper import get_payment_open_url

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/engine-room/payments", tags=["engine-room", "payments"])


def _to_status_response(payment: Payment) -> PaymentStatusResponse:
    """Map a Payment document onto PaymentStatusResponse's actual field names."""
    return PaymentStatusResponse(
        payment_id=str(payment.id),
        provider=payment.provider,
        amount=payment.amount,
        currency=payment.currency,
        status=payment.status,
        # Tracking URL, not payment.payment_link (the raw provider URL) — a client
        # re-fetching status must still get the click-tracked link, or LINK_OPENED
        # never fires for anyone who didn't click the link from the create response.
        payment_link=get_payment_open_url(str(payment.id)) if payment.payment_link else None,
        payment_link_id=payment.payment_link_id,
        order_id=payment.order_id,
        conversation_id=payment.conversation_id,
        client_id=payment.client_id,
        is_instalment=payment.is_instalment,
        instalment_number=payment.instalment_number,
        failure_reason=payment.error_message,
        webhook_received=payment.webhook_received,
        created_at=payment.created_at,
        updated_at=payment.updated_at,
        completed_at=payment.completed_at,
        expires_at=None,  # Stripe/Meezan payment links don't expire
    )


@router.post("/create-link", response_model=PaymentLinkResponse, status_code=status.HTTP_201_CREATED)
async def create_payment_link(
    request: PaymentLinkRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    """
    Generate a payment link via Stripe or Meezan Bank.

    Automatically selects payment provider based on configured preference order.
    Includes retry logic if primary provider fails.

    - **conversation_id**: Conversation identifier
    - **client_id**: Client identifier
    - **client_name**: Client full name
    - **client_email**: Client email address
    - **client_phone**: Client phone number
    - **amount**: Base amount (before VAT and fees)
    - **currency**: Currency code (default: AED)
    - **order_id**: Order ID (optional, assigned after order creation)
    - **description**: Payment description
    - **is_instalment**: Whether this is an instalment payment
    - **instalment_plan_id**: Instalment plan ID (if applicable)
    - **instalment_number**: Instalment number (if applicable)
    - **preferred_provider**: Force specific provider (optional)
    """
    try:
        # Override tenant_id/bot_id from auth/verified query param
        request.tenant_id = str(tenant_id)
        request.bot_id = bot_id

        # Ad-hoc payment links created directly from the Payments page aren't
        # tied to an existing negotiation/conversation — synthesize identifiers.
        if not request.conversation_id:
            request.conversation_id = f"manual-{uuid4()}"
        if not request.client_id:
            request.client_id = request.client_email or request.client_name or f"client-{uuid4().hex[:8]}"

        service = PaymentService()
        link_response = await service.create_payment_link(request)

        return link_response

    except ValueError as e:
        logger.error(f"Payment link creation error: {e}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e)
        )
    except Exception as e:
        logger.error(f"Unexpected error in create_payment_link: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to create payment link"
        )


@router.get("/status/{payment_id}", response_model=PaymentStatusResponse, status_code=status.HTTP_200_OK)
async def get_payment_status(
    payment_id: str,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    Get current payment status.

    Returns:
    - Payment ID and provider
    - Current status (pending, link_generated, payment_succeeded, etc.)
    - Amount and currency
    - Payment link
    - Timestamps (created, completed, failed)
    - Webhook received status
    """
    try:
        service = PaymentService()
        payment = await service.get_payment_status(
            payment_id=payment_id,
            tenant_id=str(tenant_id)
        )

        if not payment:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Payment not found: {payment_id}"
            )

        return _to_status_response(payment)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error in get_payment_status: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve payment status"
        )


@router.post("/refresh/{payment_id}", response_model=PaymentStatusResponse, status_code=status.HTTP_200_OK)
async def refresh_payment_status(
    payment_id: str,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    Refresh payment status from provider.

    Queries the payment provider API to get the latest status
    and updates the local database.

    Useful when webhook was missed or delayed.
    """
    try:
        service = PaymentService()
        payment = await service.refresh_payment_status(
            payment_id=payment_id,
            tenant_id=str(tenant_id)
        )

        if not payment:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Payment not found: {payment_id}"
            )

        return _to_status_response(payment)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error in refresh_payment_status: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to refresh payment status"
        )


@router.get("/{payment_id}/receipt", response_model=PaymentReceiptResponse, status_code=status.HTTP_200_OK)
async def get_payment_receipt(payment_id: str):
    """
    Public (no-auth) payment transcript for the post-checkout redirect pages
    (`/payment-success`, `/payment-failed`, `/payment-redirect`).

    The customer landing here from Stripe/Meezan is anonymous, not a logged-in
    console user — same no-auth trust model as `/{payment_id}/open` above,
    guarded only by `payment_id` being an unguessable UUID.

    Refreshes from the provider first when the status isn't terminal yet, so a
    customer redirected back before the webhook (or the 10s reconciliation
    sweep) has landed still sees their real, current status immediately
    instead of a stale "pending".
    """
    from src.models_mongo.payment import PaymentStatus
    from src.services.payment.payment_service import PaymentService

    payment = await Payment.get(payment_id)
    if not payment:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Payment not found")

    if not PaymentStatus.is_terminal(payment.status):
        service = PaymentService()
        await service._refresh_payment_status(payment)

    return PaymentReceiptResponse(
        payment_id=str(payment.id),
        provider=payment.provider,
        status=payment.status,
        amount=payment.amount,
        vat_amount=payment.vat_amount,
        transaction_fee_amount=payment.transaction_fee_amount,
        total_amount=payment.total_amount,
        currency=payment.currency,
        order_id=payment.order_id,
        is_instalment=bool(payment.is_instalment),
        instalment_number=payment.instalment_number,
        failure_reason=payment.error_message,
        created_at=payment.created_at,
        completed_at=payment.completed_at,
        payment_failed_at=payment.payment_failed_at,
    )


@router.get("/{payment_id}/open", status_code=status.HTTP_307_TEMPORARY_REDIRECT)
async def open_payment_link(payment_id: str):
    """
    Click-through redirect for a generated payment link.

    Neither Stripe nor Meezan tells us when a customer *views* a payment page —
    only when they complete or abandon it. So instead of handing the raw
    provider URL to the client, PaymentLinkResponse.payment_link points here:
    this marks the payment LINK_OPENED (first click only — see
    Payment.mark_link_opened) and then forwards on to the real provider URL.

    No auth: the customer clicking this link is anonymous, not a logged-in
    console user.
    """
    from fastapi.responses import RedirectResponse

    payment = await Payment.get(payment_id)
    if not payment or not payment.payment_link:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Payment link not found")

    payment.mark_link_opened()
    await payment.save()

    return RedirectResponse(url=payment.payment_link, status_code=status.HTTP_307_TEMPORARY_REDIRECT)
