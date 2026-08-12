"""The single client-facing "your payment landed" path (DSS Script S6).

Extracted from ``api/engine_room_bridge.py``'s webhook handler so the
polling backstop (``payment_polling_service``, `F6`) confirms a payment the
**same** way the webhook does. Two code paths composing that message
independently is exactly the "two sources for one number" problem this
codebase keeps running into -- a client paying AED 763 must be told AED 763
whichever path noticed it.

Idempotent by the same rule the duplicate-webhook fix established: once
``payment_confirmed_at`` and ``order_id`` are both set, this composes and
sends nothing. Engine Room's gateway webhook, its reconciliation loop and
this module's poller can all fire for one payment; the first one through
does the work and the rest are no-ops.
"""

from __future__ import annotations

from typing import Any

from loguru import logger

from app.mongo.documents.conversation import Conversation
from app.services import negotiation_service


def compose_confirmation(
    conversation: Conversation,
    *,
    amount: float | None = None,
    instalment_number: int | None = None,
    receipt_url: str | None = None,
) -> str:
    """DSS Script S6's confirmation wording -- *"Payment confirmed. Your Order
    ID is [Order ID]. Our team will begin work and keep you updated."*

    The amount is added to the script's sentence because a client who
    negotiated wants to see what was actually taken; the sentence around it
    is the script's, verbatim. An instalment payment names **which**
    instalment settled (Engine Room says which when it can) rather than
    always claiming "1 of N", which misreported every payment after the
    first.
    """
    order_id = conversation.order_id or ""
    price = negotiation_service.effective_total(conversation)

    if conversation.payment_plan == "instalment":
        count = (
            conversation.payment_plan_instalment_count
            or negotiation_service.DEFAULT_INSTALMENT_COUNT
        )
        # The schedule exactly as quoted, when we have it -- rebuilding it
        # anchors instalment 1 on *today*, which shifts every due date (and
        # so the amounts' remainder) days after the client was given them.
        schedule = conversation.payment_plan_schedule or negotiation_service.build_instalment_schedule(
            price, count=count
        )
        number = min(max(instalment_number or 1, 1), max(count, 1))
        paid_amount = amount
        if paid_amount is None:
            item = schedule[number - 1] if len(schedule) >= number else None
            paid_amount = float(item["amount"]) if item else price / count
        text = (
            f"Payment confirmed. Instalment {number} of {count} "
            f"({negotiation_service.format_conversation_money(conversation, paid_amount)}) received "
            f"toward a total of {negotiation_service.format_conversation_money(conversation, price)}. "
            f"Your Order ID is {order_id}. "
            "Our team will begin work and keep you updated."
        )
    else:
        text = (
            f"Payment confirmed "
            f"({negotiation_service.format_conversation_money(conversation, price)}). "
            f"Your Order ID is {order_id}. "
            "Our team will begin work and keep you updated."
        )

    # `F7`: the receipt goes out WITH the confirmation, not as a second
    # message. Appended rather than required, so a gateway that returns no
    # receipt still produces a complete confirmation.
    if receipt_url:
        text += f"\nYour receipt: {receipt_url}"
    return text


async def confirm_and_notify(
    *,
    conversation: Conversation,
    product_id: str | None,
    amount: float | None = None,
    instalment_number: int | None = None,
    receipt_url: str | None = None,
    source: str = "webhook",
) -> dict[str, Any]:
    """Create the order (if it isn't already), tell the client, hand over the
    app credentials. The whole S6 sequence, in one place.

    ``source`` is only for the log line -- it is what tells an operator that
    a payment was caught by the poller because the webhook never arrived,
    which is otherwise invisible.
    """
    from app.services import app_credentials_service, order_fulfillment_service
    from app.api.engine_room_bridge import _send_and_record
    from app.services.crm_client import client_for_product

    if conversation.payment_confirmed_at is not None and conversation.order_id:
        return {
            "ok": True,
            "order_created": False,
            "already_confirmed": True,
            "order_id": conversation.order_id,
        }

    # Scoped to this product's Engine Room bot: the order created below is a
    # bot-scoped write, and this path never sees the pipeline's own client.
    crm = await client_for_product(product_id or conversation.product_id)
    order = await order_fulfillment_service.confirm_payment_and_create_order(
        conversation=conversation, product_id=product_id, crm_client=crm
    )
    logger.info(
        "payment_confirmed conversation_id={} order_id={} source={}",
        conversation.id, conversation.order_id, source,
    )

    text = compose_confirmation(
        conversation,
        amount=amount,
        instalment_number=instalment_number,
        receipt_url=receipt_url,
    )
    sent = await _send_and_record(conversation, text)

    credentials_delivered: bool | None = None
    if conversation.crm_client_id and conversation.order_id:
        credentials_delivered = await app_credentials_service.deliver_app_credentials(
            conversation=conversation,
            client_id=conversation.crm_client_id,
            order_id=conversation.order_id,
            product_id=product_id or conversation.product_id,
            crm_client=crm,
        )

    return {
        "ok": True,
        "order_created": True,
        "order_id": conversation.order_id,
        "crm_response": order,
        "confirmation_sent": sent,
        "credentials_delivered": credentials_delivered,
        "message": text,
    }
