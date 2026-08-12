"""Payment confirmation -> CRM order creation (the gap `support_pipeline.py`'s
sales flow deliberately left open when the payment-link feature was first
built: generating a link was wired, but nothing closed the loop back into a
real order once Engine Room confirms the client actually paid).

Entry point is ``confirm_payment_and_create_order``, called from
``POST /api/bot/payment/confirmed`` (``app/api/engine_room_bridge.py``) --
Engine Room's own Stripe/Meezan integration is what actually knows payment
succeeded; this module never talks to a payment gateway directly, same
division of responsibility as everywhere else in this codebase
(``ARCHITECTURE.md`` §1: "Payments (Stripe + Meezan)" is Engine Room's job).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from loguru import logger

from app.mongo.documents.conversation import Conversation
from app.services import negotiation_service
from app.services.crm_client import CrmClient, CrmClientError

REASON_ORDER_CREATION_FAILED = "Order creation failed after payment confirmation"


class PaymentConfirmationError(Exception):
    """Raised when there isn't enough state on the conversation to safely
    create an order (no quote on record) -- distinct from ``CrmClientError``,
    which means the CRM call itself failed."""


def collect_sales_details(conversation: Conversation) -> dict[str, Any]:
    """Everything the sales conversation learned, for the CRM order record
    (DSS Script S6 / `G3`).

    The order used to be created from the task, price and deadline alone, so
    the name, referral source, university, degree and nationality the client
    was asked for -- and the VAT/fee breakdown, gateway and plan the funnel
    decided -- were captured here and then dropped at the one moment they
    become a permanent record. The team fulfilling the order could not see
    which university it was even for.

    Absent values are omitted, not sent as nulls: a conversation that never
    learned a field must not overwrite what the CRM already knows.
    """
    fields: dict[str, Any] = {
        "client_name": conversation.client_name,
        "referral_source": conversation.referral_source,
        "university": conversation.client_university,
        "degree": conversation.client_degree,
        "nationality": conversation.client_nationality,
        "client_region": conversation.client_region,
        "client_type": conversation.client_type,
        # The agreed size ("30 pages", "2500 words"). Part of what the team is
        # actually delivering, and without it on the order a returning client
        # asking "my task details" in a NEW conversation gets everything except
        # the one number that says how big the job is — it lived only on the
        # sales conversation that placed the order.
        "order_length": conversation.order_length,
        "vat_amount": conversation.vat_amount,
        "transaction_fee_amount": conversation.transaction_fee_amount,
        "gross_amount": conversation.gross_amount,
        "payment_method": conversation.payment_method,
        "payment_plan": conversation.payment_plan,
        "instalment_plan_id": conversation.instalment_plan_id,
    }
    result = {k: v for k, v in fields.items() if v is not None and v != ""}
    # Full-script mode records whatever profile details a business's own
    # Full Script asks for generically (Conversation.client_attributes),
    # rather than the named university/degree/nationality columns above --
    # "university"/"degree" for this tenant, something else entirely for a
    # different business. Merged in without overwriting a named field
    # already populated above (the pre-migration pipeline always writes the
    # named columns, so those take priority on the rare chance both are set).
    for key, value in (getattr(conversation, "client_attributes", None) or {}).items():
        if value and key not in result:
            result[key] = value
    return result


async def confirm_payment_and_create_order(
    *,
    conversation: Conversation,
    product_id: str,
    crm_client: CrmClient | None = None,
) -> dict[str, Any]:
    """Create the CRM order this conversation's quote/payment was for.

    Raises ``PaymentConfirmationError`` if there's no quote to build an order
    from (nothing to confirm), or ``CrmClientError`` if Engine Room rejects
    the create-client/create-order call -- callers should not silently
    swallow either, per this module's own "never claim something happened
    that didn't" policy (crm_client.py's own docstring).
    """
    if conversation.last_quoted_price is None:
        raise PaymentConfirmationError(
            f"No quote on record for conversation {conversation.id}; nothing to confirm"
        )

    # Idempotency: if this conversation's payment was already confirmed and an
    # order created, don't create a second one. Engine Room's gateway webhook
    # and the demo's manual "Simulate payment" button can both hit
    # POST /bot/payment/confirmed for the same payment -- without this, each
    # extra call would create a duplicate CRM order.
    if conversation.payment_confirmed_at is not None and conversation.order_id:
        return conversation.confirmed_order_snapshot or {"order_id": conversation.order_id}

    client = crm_client or CrmClient()

    client_id = conversation.crm_client_id
    if not client_id:
        # Engine Room has never seen this client before (a brand-new sales
        # enquiry that went straight to a quote) -- register them first.
        # Best-effort details: a chat-only flow never collected a real name.
        # `attributes`: whatever full-script mode's `record_client_details`
        # tool captured generically (Engine Room's Generic SaaS brief item 4)
        # -- `None` for a conversation that collected nothing, or that ran
        # the legacy pipeline (which stores its own named
        # `client_university`/`client_degree`/`client_nationality` fields
        # instead; those aren't threaded through here, unchanged from before
        # this addition).
        created = await client.create_client(
            name=(conversation.title or "New Client").strip() or "New Client",
            phone=conversation.client_id or "",
            attributes=(getattr(conversation, "client_attributes", None) or None),
        )
        client_id = created.get("client_id")
        conversation.crm_client_id = client_id

    # negotiation_service.effective_total (not compute_total_price, which
    # only ever returns the plain OPENING quote) -- a client who negotiated
    # a discount used to get charged that discounted amount via the payment
    # link while the CRM order record silently still showed the original,
    # un-negotiated price. See that function's own docstring.
    price = negotiation_service.effective_total(conversation)
    order = await client.create_order(
        client_id=client_id,
        task=conversation.pending_order_task or "Order",
        price=price,
        product_id=product_id,
        conversation_id=conversation.id,
        # ISO first, ALWAYS. `confirmed_deadline` is the client's own wording
        # kept for display ("3 aug 2026"); `confirmed_deadline_iso` is the
        # normalised machine form and exists for exactly this. Sending the
        # display text meant a written month failed `_parse_date_or_default`
        # and silently became `today + 14 days` -- a client who asked for
        # 3 August 2026 had an order created for 12 August 2026, and support
        # then quoted that wrong date back to them.
        deadline=conversation.confirmed_deadline_iso or conversation.confirmed_deadline,
        sales_details=collect_sales_details(conversation),
    )
    order_id = str(order.get("order_id") or order.get("id") or "")
    if order_id:
        conversation.order_id = order_id
        conversation.confirmed_order_snapshot = {
            "id": order_id,
            "task": conversation.pending_order_task or "Order",
            "price": price,
            "status": "in_progress",
            # Carried so a later "when is it due?" can be answered from the
            # snapshot without a CRM round trip. Its absence is why the very
            # conversation that agreed a deadline could not repeat it back.
            # ISO first for the same reason the CRM call uses it: the display
            # form is the client's own wording and is not machine-readable.
            "deadline_date": (
                conversation.confirmed_deadline_iso or conversation.confirmed_deadline
            ),
            "order_length": conversation.order_length,
        }
    # Marks this quote as actually paid, distinct from payment_method/
    # payment_plan being set (which only means a link was generated) --
    # support_pipeline._route_sales's "you have an unpaid order on file"
    # safeguard checks this before offering to cancel it.
    conversation.payment_confirmed_at = datetime.now(timezone.utc)

    # DBA portal-deadline flow: the order was placed and paid WITHOUT a
    # deadline (the client didn't know it; a human confirms it from the
    # portal). Flag it for an operator to check the portal and tell the client
    # their deadline. The client is NOT told a human is involved -- they get
    # the normal payment confirmation; the follow-up about the deadline comes
    # from the human later.
    if getattr(conversation, "dba_deadline_via_portal", False) and not getattr(
        conversation, "human_review_required", False
    ):
        conversation.human_review_required = True
        try:
            from app.mongo.documents.message import Message

            await Message(
                conversation_id=conversation.id,
                role="SYSTEM",
                content=(
                    "DBA order paid without a confirmed deadline — operator to check "
                    "the client's portal and confirm the deadline with them."
                ),
                extra_data={
                    "event": "dba_deadline_review_required",
                    "order_id": conversation.order_id,
                    "portal_link": getattr(conversation, "portal_link", None),
                },
            ).insert()
        except Exception as exc:  # noqa: BLE001 -- the flag is what matters
            logger.warning(
                "dba_deadline_review marker could not be written for conversation {}: {}",
                conversation.id, exc,
            )
        logger.info(
            "dba_deadline_review_required conversation_id={} order_id={}",
            conversation.id, conversation.order_id,
        )

    # A conversation can sell more than one order (a client whose first order
    # is in production coming back with "I have one new task"), and starting
    # that next sale clears `order_id`/`confirmed_order_snapshot`. Archive the
    # order HERE, where it is paid exactly once, rather than only at reset time
    # -- the pinned order can move (a client selecting an earlier one from the
    # "which order?" list), and an archive keyed off whatever happens to be
    # pinned later would lose whichever one it was not.
    try:
        from app.services.support_pipeline import _archive_completed_order

        _archive_completed_order(conversation)
    except Exception as exc:  # noqa: BLE001 -- the payment is what matters
        logger.warning(
            "completed-order archive skipped for conversation {}: {}",
            conversation.id, exc,
        )

    await conversation.save()
    return order
