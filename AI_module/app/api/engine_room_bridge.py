"""Engine Room → Bot Engine endpoints (ARCHITECTURE.md §3.2).

Engine Room is the caller for every row of that table: ``POST
/bot/mode/force-support`` (escalation release, ARCHITECTURE.md §6 steps
5a/5b), ``POST /bot/message/send`` (automation engine's proactive/follow-up
push — every prior phase's own reports flagged this as "not part of this
phase's build/test prompts, left for whichever phase wires up the
automation-engine integration"), and ``POST /bot/payment/confirmed`` (closes
the sales-flow loop `support_pipeline.py`'s payment-link step left open:
Engine Room's own Stripe/Meezan integration is what actually knows a payment
succeeded, so it calls this once it does, and this module creates the CRM
order in response — see ``services/order_fulfillment_service.py``).

Mounted under this app's existing ``/api`` prefix (``api/__init__.py``) for
consistency with every other route in this repo, so the concrete paths are
``POST /api/bot/mode/force-support``, ``POST /api/bot/message/send``, and
``POST /api/bot/payment/confirmed`` — ARCHITECTURE.md names the logical
endpoints, not a literal URL requirement.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, status
from loguru import logger
from pydantic import BaseModel, Field

from app.core.config import settings
from app.mongo.documents.conversation import Conversation
from app.mongo.documents.customer import CustomerConfig
from app.mongo.documents.message import Message
from app.services import (
    app_credentials_service,
    channel_dispatch,
    escalation_service,
    negotiation_service,
    order_fulfillment_service,
    payment_confirmation,
    payment_polling_service,
    support_pipeline,
)
from app.services.crm_client import CrmClientError, client_for_product

router = APIRouter()


class ForceSupportRequest(BaseModel):
    conversation_id: str


class ProactiveMessageRequest(BaseModel):
    """``POST /bot/message/send`` body (ARCHITECTURE.md §3.2's exact fields)."""

    conversation_id: str | None = None
    phone_number: str | None = None
    template_name: str
    variables: dict[str, Any] = Field(default_factory=dict)


class PaymentConfirmedRequest(BaseModel):
    """``POST /bot/payment/confirmed`` body.

    ``order_id`` is the payment reference this module generated when it
    called ``POST /payment/link`` (``support_pipeline.payment_reference_for``,
    ``"QUOTE-<conversation_id>"``) — Engine Room already has this from that
    call's response and its own ``GET /payment/status/{order_id}`` checks, so
    it's enough on its own to find the conversation; ``conversation_id`` is
    accepted directly too in case Engine Room already tracks it separately.
    """

    conversation_id: str | None = None
    order_id: str | None = None
    status: str = "paid"
    # Informational, all optional -- Engine Room's webhook already carries
    # these and they were previously dropped by pydantic. ``instalment_number``
    # is what lets the confirmation reply name the instalment that was
    # actually paid instead of always saying "instalment 1 of N".
    payment_id: str | None = None
    instalment_number: int | None = None
    amount: float | None = None
    # S6/F7: the receipt Engine Room generated for this payment. Optional --
    # a missing receipt must never hold up the confirmation message, which is
    # what tells the client their money arrived.
    receipt_url: str | None = None


# Engine Room's own wording for a settled payment has drifted twice now
# ("paid" -> "succeeded" -> "payment_succeeded", the last one confirmed live
# 2026-08-06 against a genuinely settled payment this exact-match check used
# to reject outright, leaving the order never created and the client
# insisting "payment is done" while the bot kept saying it hadn't). This
# endpoint used to keep its own copy of the same status set as
# ``payment_polling_service.py``'s polling backstop, which is exactly how
# the two drifted out of sync with each other when Engine Room's wording
# changed -- ``payment_polling_service.is_paid_status`` is now the one
# shared, whole-word-matching source of truth both call.


def verify_engine_room_api_key(authorization: str | None = Header(default=None)) -> None:
    """Shared internal API key (ARCHITECTURE.md §3.3).

    Mirrors `crm_client.CrmClient`'s own outbound behavior: when
    `settings.engine_room_api_key` is unset (dev/mock mode), no auth is
    required; once a real key is configured, the caller must present it as
    `Authorization: Bearer <key>`.
    """
    expected = (settings.engine_room_api_key or "").strip()
    if not expected:
        return
    token = (authorization or "").removeprefix("Bearer ").strip()
    if token != expected:
        # Logged (never the key itself) because the failure is otherwise
        # invisible from this side: a payment webhook rejected here looks to
        # the client like a payment that never confirmed.
        logger.warning(
            "Engine Room API key rejected (authorization header {}). "
            "The caller must send 'Authorization: Bearer <ENGINE_ROOM_API_KEY>'.",
            "missing" if not authorization else "present but not matching",
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid Engine Room API key"
        )


@router.post("/mode/force-support")
async def force_support(
    payload: ForceSupportRequest,
    _auth: None = Depends(verify_engine_room_api_key),
) -> dict:
    """Engine Room hands a conversation back to the bot after an escalation resolves."""
    events = await escalation_service.release_escalation(
        conversation_id=payload.conversation_id
    )
    logger.info(
        f"Conversation {payload.conversation_id} released from escalation "
        f"({len(events)} event(s))."
    )
    # A SYSTEM marker row on THIS conversation, so the hand-back is visible
    # where the human was working -- the Admin Panel reads conversation
    # messages straight out of the shared database (ARCHITECTURE.md §4), and
    # until now a release left no trace there at all: the operator had no way
    # to tell whether the bot had actually taken over. SYSTEM (not ASSISTANT)
    # on purpose -- `sender` derives to "bot", but it is a log entry, never a
    # reply, so no channel adapter sends it to the client.
    if events:
        await Message(
            conversation_id=payload.conversation_id,
            role="SYSTEM",
            content="Conversation handed back to the AI assistant — the bot will answer from the next message.",
            extra_data={
                "event": "escalation_released",
                "released_events": len(events),
                "reasons": [e.reason for e in events],
            },
        ).insert()
    return {"ok": True, "released": len(events)}


TEMPLATE_PROACTIVE_OUTREACH = "proactive_outreach"


def _lead_time_phrase(days: int) -> str:
    """"in four weeks" / "in 10 days" -- the script says four weeks, but the
    lead time is configuration (``CustomerConfig.outreach_lead_time_days``,
    BRD F8), so the sentence has to follow whatever it is set to. Saying
    "four weeks" to a client contacted 10 days out is a factual error in the
    first line of an unsolicited message."""
    if days % 7 == 0:
        weeks = days // 7
        words = {1: "a week", 2: "two weeks", 3: "three weeks", 4: "four weeks"}
        return f"in {words.get(weeks, f'{weeks} weeks')}"
    return f"in {days} days"


def _render_outreach_text(
    variables: dict[str, Any], customer_config: CustomerConfig | None
) -> str | None:
    """DSS Script S6/S7 proactive outreach (`G10`), in the script's words:
    *"Hi [Name], your [Task Name] is coming up in four weeks. Would you like
    us to handle it for you?"*

    Engine Room owns the *when* (it schedules the trigger and calls this
    endpoint); this module owns the *what* -- which is the whole split for
    automation everywhere else in this file. Returns ``None`` when the task
    name is missing, so the caller falls back rather than sending a sentence
    with a hole in it: an outreach message is unsolicited, and a malformed
    one is worse than none.
    """
    task_name = str(variables.get("task_name") or variables.get("task") or "").strip()
    if not task_name:
        return None
    name = str(variables.get("name") or variables.get("client_name") or "").strip()
    greeting = f"Hi {name}," if name else "Hi,"
    days = int(
        variables.get("lead_time_days")
        or (customer_config.outreach_lead_time_days if customer_config else 28)
    )
    return (
        f"{greeting} your {task_name} is coming up {_lead_time_phrase(days)}. "
        "Would you like us to handle it for you?"
    )


# Support Bot Script §6 "Proactive Support Outreach -- Bot Messages Client
# Automatically". Engine Room fires the milestone; this maps it to the
# product's configured message. Keys are the `template_name` on the wire.
MILESTONE_TEMPLATE_FIELDS: dict[str, str] = {
    "file_ready": "outreach_file_ready_message",
    "submission_confirmed": "outreach_submission_confirmed_message",
    "results_available": "outreach_results_available_message",
    "revision_ready": "outreach_revision_ready_message",
}

# Aliases, because a milestone's name in a CRM is not a wire contract and
# getting it slightly wrong must not silently produce nothing.
MILESTONE_ALIASES: dict[str, str] = {
    "work_completed": "file_ready",
    "file_delivered": "file_ready",
    "submission_complete": "submission_confirmed",
    "results_ready": "results_available",
    "marks_available": "results_available",
    "revised_file_ready": "revision_ready",
    "revision_complete": "revision_ready",
}


def _service_label(variables: dict[str, Any]) -> str:
    """What to call the thing that is ready, for `{service}`.

    Falls back to "order" rather than leaving the placeholder or emitting an
    empty string -- "Your is ready." is worse than a slightly generic
    sentence, and this message is unsolicited."""
    for key in ("service", "service_name", "task_name", "task", "order_name"):
        value = str(variables.get(key) or "").strip()
        if value:
            return value
    return "order"


def is_known_milestone(template_name: str) -> bool:
    """Whether ``template_name`` is one of §6's four milestones (or an alias)."""
    canonical = MILESTONE_ALIASES.get(template_name, template_name)
    return canonical in MILESTONE_TEMPLATE_FIELDS


def _render_milestone_text(
    template_name: str, variables: dict[str, Any], customer_config: CustomerConfig | None
) -> str | None:
    """The product's configured message for a milestone.

    ``None`` from a KNOWN milestone means the product has deliberately blanked
    that template, i.e. "don't message clients about this one" -- a
    configuration choice, not an error. Callers must check
    :func:`is_known_milestone` first to tell that apart from an unrecognised
    template name, which IS an error.
    """
    canonical = MILESTONE_ALIASES.get(template_name, template_name)
    field = MILESTONE_TEMPLATE_FIELDS.get(canonical)
    if field is None:
        return None
    text = str(getattr(customer_config, field, "") or "").strip()
    if not text:
        return None
    return text.replace("{service}", _service_label(variables))


@router.post("/message/send")
async def send_proactive_message(
    payload: ProactiveMessageRequest,
    _auth: None = Depends(verify_engine_room_api_key),
) -> dict:
    """Engine Room pushes a proactive/follow-up message (ARCHITECTURE.md §3.2).

    ``template_name == "order_confirmation"`` is special-cased: if
    ``variables`` doesn't already carry ``username``/``password``, Engine
    Room may not have finished generating app credentials yet (Onboarding
    Guide §19.5's "if not yet generated: retry"), so this delegates to
    ``app_credentials_service.deliver_app_credentials`` (fetch-with-retry,
    escalate on final failure) instead of sending an incomplete template.
    Every other template is sent as-is via the resolved channel's adapter.
    """
    conversation: Conversation | None = None
    if payload.conversation_id:
        conversation = await Conversation.get(payload.conversation_id)
    elif payload.phone_number:
        conversation = await channel_dispatch.find_conversation_by_phone_number(
            payload.phone_number
        )

    if conversation is None:
        raise HTTPException(status_code=404, detail="Conversation not found")

    if payload.template_name == "order_confirmation" and not (
        payload.variables.get("username") and payload.variables.get("password")
    ):
        client_id = str(payload.variables.get("client_id") or "")
        order_id = str(payload.variables.get("order_id") or "")
        if not client_id or not order_id:
            raise HTTPException(
                status_code=400,
                detail="client_id and order_id are required for order_confirmation",
            )
        delivered = await app_credentials_service.deliver_app_credentials(
            conversation=conversation,
            client_id=client_id,
            order_id=order_id,
            product_id=conversation.product_id,
        )
        logger.info(
            f"Proactive order_confirmation for conversation {conversation.id}: "
            f"delivered={delivered} (retry loop spawned if not)"
        )
        return {"ok": True, "delivered": delivered}

    customer_config = (
        await CustomerConfig.get(conversation.product_id)
        if conversation.product_id
        else None
    )

    if payload.template_name == TEMPLATE_PROACTIVE_OUTREACH:
        outreach = _render_outreach_text(payload.variables, customer_config)
        if outreach is None:
            raise HTTPException(
                status_code=400,
                detail="task_name is required for proactive_outreach",
            )
        # S6: "Confirm -> quote immediately, no re-asking university/degree/
        # task." Priming the funnel here is what makes that true -- without
        # it the client's "yes please" arrives at a conversation that has
        # never heard of this task, and the bot asks them what they need,
        # which is precisely the re-asking the script forbids in the one
        # exchange we started ourselves.
        _prime_outreach_funnel(conversation, payload.variables)
        await conversation.save()
        text = outreach
    else:
        # Support Bot Script §6's four milestones.
        text = _render_milestone_text(
            payload.template_name, payload.variables, customer_config
        )
        if text is None and not is_known_milestone(payload.template_name):
            # An unknown template used to fall through to a debug renderer
            # that sent the client `"file_ready: order_id=123, service=X"` --
            # a machine-readable string, unsolicited, in their chat. Refusing
            # is strictly better: Engine Room gets a 400 it can act on, and
            # nobody is messaged. This is also what makes adding a fifth
            # milestone a visible failure rather than a silent one.
            logger.warning(
                "proactive_template_unknown conversation_id={} template={} -- refused",
                conversation.id, payload.template_name,
            )
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Unknown template_name '{payload.template_name}'. Known: "
                    "order_confirmation, proactive_outreach, "
                    + ", ".join(sorted(MILESTONE_TEMPLATE_FIELDS))
                ),
            )
        if text is None:
            # Known milestone, blank template -> the product has switched this
            # one off. Not an error and not a silent drop: Engine Room gets a
            # 200 saying nothing was sent, so it can stop firing it.
            logger.info(
                "proactive_milestone_disabled conversation_id={} template={}",
                conversation.id, payload.template_name,
            )
            return {"ok": True, "sent": False, "skipped": "template_not_configured"}

    target = await channel_dispatch.resolve_send_target(conversation=conversation)
    sent = False
    if target is not None:
        await target.adapter.send_template_message(
            target.channel_config, target.sender_id, payload.template_name, payload.variables
        )
        sent = True
    await Message(
        conversation_id=conversation.id, role="ASSISTANT", content=text
    ).insert()
    if not sent:
        # §6: "If milestone event detected but client channel unknown ->
        # notify team to contact client manually." Previously this logged
        # `sent=False` and nobody was told, so a milestone for a client with
        # no resolvable channel simply evaporated.
        await _notify_unreachable_client(conversation, payload.template_name)
    logger.info(f"Proactive message '{payload.template_name}' for {conversation.id}: sent={sent}")
    return {"ok": True, "sent": sent}


async def _notify_unreachable_client(
    conversation: Conversation, template_name: str
) -> None:
    """§6's "channel unknown -> notify team to contact client manually".

    A notification, not a handover: nothing is wrong with the conversation,
    the bot simply has no channel to push down. Never raises -- the message
    is already persisted, and failing the whole webhook because the *notice*
    failed would make Engine Room retry a milestone that did land.
    """
    try:
        from app.services import escalation_service

        await escalation_service.trigger_escalation(
            conversation=conversation,
            product_id=conversation.product_id,
            reason=escalation_service.REASON_OUTREACH_CHANNEL_UNKNOWN,
            trigger_text=f"template={template_name}",
            # Nothing is wrong with the conversation -- we simply had no
            # channel to push the milestone down.
            notify_only=True,
        )
        logger.info(
            "proactive_channel_unknown_notified conversation_id={} template={}",
            conversation.id, template_name,
        )
    except Exception as exc:  # noqa: BLE001 -- notification only
        logger.warning(
            "proactive_channel_unknown_notify_failed conversation_id={} template={}: {}",
            conversation.id, template_name, exc,
        )


def _prime_outreach_funnel(
    conversation: Conversation, variables: dict[str, Any]
) -> None:
    """Put the outreach task (and its deadline) on the conversation so a
    "yes" is answerable with a price rather than a question.

    Only fills BLANKS. A client mid-funnel on something else must not have
    their task swapped out by an automated nudge about a different one --
    the outreach is a suggestion, and anything the client actually said
    outranks it. A conversation already carrying a quote is left completely
    alone.
    """
    if conversation.last_quoted_price is not None:
        return
    task_name = str(variables.get("task_name") or variables.get("task") or "").strip()
    if task_name and conversation.pending_order_task is None:
        conversation.pending_order_task = task_name[:200]
    conversation.mode = "sales"
    deadline_raw = str(variables.get("deadline") or variables.get("due_date") or "")
    if conversation.confirmed_deadline is None and deadline_raw:
        deadline = negotiation_service.detect_explicit_deadline(deadline_raw)
        if deadline and not negotiation_service.deadline_is_in_past(deadline):
            conversation.confirmed_deadline = deadline
            conversation.confirmed_deadline_iso = negotiation_service.normalize_deadline(
                deadline
            )


async def _send_and_record(conversation: Conversation, text: str) -> bool:
    """Push ``text`` to the client on their live channel and persist it.

    Shared by the normal payment confirmation and the S10 CRM-unavailable
    acknowledgement, so both reach the client the same way and both leave a
    row in the transcript even when the channel send fails.
    """
    target = await channel_dispatch.resolve_send_target(conversation=conversation)
    sent = False
    if target is not None:
        try:
            await target.adapter.send_reply(target.channel_config, target.sender_id, text)
            sent = True
        except Exception as e:
            logger.error(f"Payment confirmation send failed: {e}", exc_info=True)
    await Message(conversation_id=conversation.id, role="ASSISTANT", content=text).insert()
    return sent


async def _unclaim_instalment(conversation_id: str, inst_num: int) -> None:
    """Undo the atomic instalment claim so an Engine Room retry can re-process
    this payment -- used when order creation FAILED after the claim (otherwise
    the claim would permanently block the retry from creating the order)."""
    try:
        await Conversation.get_motor_collection().update_one(
            {"_id": conversation_id},
            {"$pull": {"confirmed_instalment_numbers": inst_num}},
        )
    except Exception:  # noqa: BLE001 -- best-effort rollback
        logger.warning(
            "could not un-claim instalment {} for conversation {}", inst_num, conversation_id
        )


@router.post("/payment/confirmed")
async def payment_confirmed(
    payload: PaymentConfirmedRequest,
    _auth: None = Depends(verify_engine_room_api_key),
) -> dict:
    """Engine Room confirms a client's payment succeeded -> create the CRM order.

    Closes the loop `support_pipeline.py`'s payment-link step leaves open:
    generating a link never on its own creates an order (Engine Room hasn't
    actually been paid yet at that point) -- this is the call that does,
    once Engine Room's own gateway integration says so.
    """
    conversation_id = payload.conversation_id
    if not conversation_id and payload.order_id:
        conversation_id = support_pipeline.conversation_id_from_payment_reference(payload.order_id)
    if not conversation_id:
        raise HTTPException(
            status_code=400,
            detail="conversation_id or a QUOTE-prefixed order_id is required",
        )

    conversation = await Conversation.get(conversation_id)
    if conversation is None:
        raise HTTPException(status_code=404, detail="Conversation not found")

    if not payment_polling_service.is_paid_status(payload.status):
        logger.info(f"Payment status '{payload.status}' for conversation {conversation.id} -- not creating an order")
        return {"ok": True, "order_created": False}

    # Engine Room's gateway webhook AND its reconciliation loop can both fire
    # for the SAME payment -- observed live firing 3ms apart, both passing the
    # old non-atomic "not confirmed yet" check and each creating an order (two
    # orders + two "Instalment 1 received" messages). Dedupe ATOMICALLY on the
    # instalment number: a single conditional update claims it, so exactly one
    # webhook processes each instalment and a concurrent duplicate loses.
    inst_num = payload.instalment_number if payload.instalment_number is not None else 1
    claim = await Conversation.get_motor_collection().update_one(
        {"_id": conversation.id, "confirmed_instalment_numbers": {"$ne": inst_num}},
        # Pipeline update: $addToSet errors on a null field, so build the union
        # off ($ifNull -> []) which also dedupes. Filter's $ne makes it a
        # claim -- it only matches (and updates) when this instalment isn't
        # already recorded.
        [{"$set": {"confirmed_instalment_numbers": {
            "$setUnion": [{"$ifNull": ["$confirmed_instalment_numbers", []]}, [inst_num]]
        }}}],
    )
    if claim.matched_count == 0:
        logger.info(
            f"Duplicate payment webhook for conversation {conversation.id} "
            f"(instalment {inst_num}) -- already confirmed, not repeating it"
        )
        return {
            "ok": True,
            "order_created": False,
            "already_confirmed": True,
            "order_id": conversation.order_id,
        }
    # Reload so we see our claim and any order a concurrent (earlier-instalment)
    # webhook has already created.
    conversation = await Conversation.get(conversation_id) or conversation

    # An order already exists (this is instalment 2..N, or a concurrent first
    # payment beat us to it) -> just send THIS instalment's confirmation, no
    # second order.
    if conversation.payment_confirmed_at is not None and conversation.order_id:
        confirmation_text = payment_confirmation.compose_confirmation(
            conversation,
            amount=payload.amount,
            instalment_number=inst_num,
            receipt_url=payload.receipt_url,
        )
        await _send_and_record(conversation, confirmation_text)
        logger.info(
            "Instalment {} confirmed for conversation {} (order {}) -- follow-up "
            "payment on an existing order",
            inst_num, conversation.id, conversation.order_id,
        )
        return {
            "ok": True,
            "order_created": False,
            "instalment_confirmed": inst_num,
            "order_id": conversation.order_id,
        }

    # Scoped to this product's Engine Room bot -- the order created below is
    # a bot-scoped write and there is no pipeline client on the webhook path.
    crm = await client_for_product(conversation.product_id)
    try:
        order = await order_fulfillment_service.confirm_payment_and_create_order(
            conversation=conversation, product_id=conversation.product_id, crm_client=crm
        )
    except order_fulfillment_service.PaymentConfirmationError as e:
        logger.error(
            "Payment confirmed for conversation {} but no order could be created: {}",
            conversation.id, e,
        )
        await _unclaim_instalment(conversation.id, inst_num)
        raise HTTPException(status_code=400, detail=str(e)) from e
    except CrmClientError as e:
        # A real client has PAID at this point.
        #
        # DSS Script S10 "CRM Unavailable — Order Cannot Be Created": "Bot
        # completes the conversation and payment confirmation as normal ...
        # Client is not informed — experience remains seamless." Previously
        # this raised a bare 502 and the client got NOTHING: no order, no
        # acknowledgement that their money had been taken, and no idea
        # anything was wrong. That is the single worst moment in the funnel
        # to go silent.
        #
        # So: acknowledge the payment now, WITHOUT an Order ID, because we
        # genuinely don't have one -- this module's standing rule is never to
        # state a fact the code hasn't stored, and inventing an Order ID here
        # would be exactly that. The 502 is still raised so Engine Room
        # retries the webhook; when the retry succeeds the client gets their
        # Order ID in the normal confirmation above.
        logger.error(
            "Payment confirmed for conversation {} but Engine Room rejected order creation "
            "(code={} status={}): {} -- acknowledging the payment to the client without an "
            "Order ID; Engine Room should retry the webhook to complete the order.",
            conversation.id, e.error_code, e.status_code, e.message,
        )
        holding_text = (
            "Payment received"
            f" ({negotiation_service.format_conversation_money(conversation, negotiation_service.effective_total(conversation))})"
            " — thank you! I'm setting your order up now and will send your "
            "Order ID through shortly."
        )
        await _send_and_record(conversation, holding_text)
        # Un-claim so Engine Room's retry actually re-processes and creates the
        # order (otherwise the claim would make the retry a no-op dedupe).
        await _unclaim_instalment(conversation.id, inst_num)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Order creation failed: {e.message}",
        ) from e

    logger.info(f"Order {conversation.order_id} created for conversation {conversation.id} after payment confirmation")

    # §4.5: the confirmation reply to the client must state what was
    # actually paid (full vs. instalment 1 of N, the amount, the Order ID)
    # -- this used to be entirely missing on this path: generating a
    # payment link only ever *promised* "once payment is confirmed we'll
    # get started right away" (support_pipeline._generate_payment_link/
    # _generate_instalment_plan), and nothing on this endpoint ever
    # actually sent that follow-up. `price` mirrors
    # order_fulfillment_service's own (now-fixed) `negotiation_service.
    # effective_total` call, so this always states the same amount the
    # order/payment link were actually created for.
    # S6's confirmation wording lives in `payment_confirmation.py`, so the
    # polling backstop (`F6`) tells the client the same thing in the same
    # words -- two paths composing this independently is the "two sources for
    # one number" trap.
    confirmation_text = payment_confirmation.compose_confirmation(
        conversation,
        amount=payload.amount,
        instalment_number=payload.instalment_number,
        receipt_url=payload.receipt_url,
    )

    sent = await _send_and_record(conversation, confirmation_text)
    # (The instalment number was already recorded by the atomic claim above.)

    credentials_delivered: bool | None = None
    if conversation.crm_client_id and conversation.order_id:
        credentials_delivered = await app_credentials_service.deliver_app_credentials(
            conversation=conversation,
            client_id=conversation.crm_client_id,
            order_id=conversation.order_id,
            product_id=conversation.product_id,
            crm_client=crm,
        )

    return {
        "ok": True,
        "order_created": True,
        "order_id": conversation.order_id,
        "crm_response": order,
        "confirmation_sent": sent,
        "credentials_delivered": credentials_delivered,
        # The composed client-facing confirmation text ("Payment received in
        # full ($X)! Your Order ID is ..."), so a caller that can't receive
        # the proactively-pushed message (e.g. the widget/demo UI, which is
        # request/response and has no live push channel) can still display it.
        "message": confirmation_text,
    }
