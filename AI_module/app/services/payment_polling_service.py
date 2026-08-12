"""Payment-confirmation polling -- the BACKSTOP behind Engine Room's webhook
(DSS Script S5 / `F6`).

``POST /api/bot/payment/confirmed`` is how a payment normally becomes an
order: Engine Room's gateway integration is the only thing that actually
knows money moved, so it calls us. That works right up until the one call
never arrives -- a webhook dropped in transit, this service restarting
mid-request, a gateway that retried into a 500. The failure is completely
silent from the client's side: they paid, and then nothing ever happened.
No error is logged here, because from this module's point of view nothing
happened at all.

So after a link is issued, this polls ``GET /payments/status/{payment_id}``
on a decaying schedule and, the moment Engine Room says the payment settled,
runs **the same** confirmation path the webhook runs. Two properties make
that safe to do twice:

- ``order_fulfillment_service.confirm_payment_and_create_order`` is already
  idempotent (``payment_confirmed_at`` + ``order_id`` short-circuit it), and
- the client-facing confirmation is composed by the shared
  ``payment_confirmation.confirm_and_notify`` helper, which checks the same
  two fields before composing anything.

So whichever of the two arrives first wins, and the loser is a no-op --
which is exactly the property the duplicate-webhook fix already established.

Polling is deliberately *sparse and finite*: an unpaid link is the common
case (most quotes are never paid), and hammering Engine Room for every one
of them would cost far more than the rare dropped webhook it protects
against.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any, Coroutine

from loguru import logger

from app.mongo.documents.conversation import Conversation
from app.services.crm_client import CrmClient, CrmClientError

# Minutes after the link is issued at which to check. Front-loaded, because a
# client who is going to pay usually pays while the conversation is still
# live; the later checks exist for "paid it tonight" and stop well short of
# polling forever.
DEFAULT_POLL_SCHEDULE_MINUTES: tuple[int, ...] = (2, 5, 15, 60, 240)

# Engine Room's exact wording for "this payment settled" has drifted twice
# now, live: first "paid" -> "succeeded" (CLAUDE.md's own documented
# incident), and again 2026-08-06 -- a REAL, confirmed settled payment
# (webhook_received=true, completed_at set) came back with
# status="payment_succeeded", which the old exact-match set rejected
# outright. Both the webhook (`api/engine_room_bridge.py`) and this
# polling backstop shared the identical check, so a genuinely paid client
# got "I haven't received a payment confirmation yet" from the bot with no
# error anywhere -- silent, because from this code's point of view nothing
# had gone wrong, Engine Room just hadn't confirmed it "yet".
#
# `is_paid_status` now matches on a WHOLE WORD within the status (split on
# any non-alphanumeric separator) rather than exact equality, so a future
# "payment_succeeded"/"succeeded_payment"/etc. wrapper around the same core
# word is recognised without another silent-failure incident. Deliberately
# whole-word, not a bare substring check: "unsuccessful" must never match
# "successful". `PAID_STATUS_WORDS` is the single source of truth --
# `api/engine_room_bridge.py` imports `is_paid_status` from here rather
# than keeping its own copy, which is what let the two drift out of sync
# with each other in the first place (both were "paid"/"succeeded"-only
# when this was written; nobody had a reason to update both when Engine
# Room's actual wording moved).
PAID_STATUS_WORDS = {"paid", "succeeded", "success", "successful", "completed", "captured"}


def is_paid_status(status: str | None) -> bool:
    words = re.split(r"[^a-z0-9]+", (status or "").strip().lower())
    return any(word in PAID_STATUS_WORDS for word in words if word)


_background_tasks: set[asyncio.Task] = set()


def _spawn(coro: Coroutine[Any, Any, None]) -> asyncio.Task:
    task = asyncio.create_task(coro)
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
    return task


def _is_paid(status_response: dict[str, Any]) -> bool:
    return is_paid_status(status_response.get("status"))


async def check_once(
    conversation: Conversation, *, crm_client: CrmClient | None = None
) -> dict[str, Any] | None:
    """One status check. Returns Engine Room's payload when the payment has
    settled, ``None`` otherwise (including every failure).

    Never raises: a polling backstop that can throw would take out whatever
    called it, and the webhook -- the primary path -- is unaffected by
    anything going wrong here.
    """
    payment_id = conversation.payment_id
    if not payment_id or conversation.payment_confirmed_at is not None:
        return None
    client = crm_client or CrmClient()
    try:
        response = await client.get_payment_status(payment_id)
    except CrmClientError as exc:
        # "Payment not found" is the ordinary answer for a link nobody has
        # opened yet -- debug, not a warning, or every unpaid quote logs noise.
        logger.debug(
            "payment_poll conversation_id={} payment_id={} failed: {}",
            conversation.id, payment_id, exc,
        )
        return None
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "payment_poll conversation_id={} payment_id={} error: {}",
            conversation.id, payment_id, exc,
        )
        return None
    if not isinstance(response, dict) or not _is_paid(response):
        return None
    logger.info(
        "payment_poll conversation_id={} payment_id={} settled -- confirming "
        "(the webhook never arrived)",
        conversation.id, payment_id,
    )
    return response


async def _poll_loop(
    conversation_id: str, *, schedule_minutes: tuple[int, ...], product_id: str | None
) -> None:
    from app.services import payment_confirmation

    previous = 0
    for minute in schedule_minutes:
        await asyncio.sleep(max(minute - previous, 0) * 60)
        previous = minute
        conversation = await Conversation.get(conversation_id)
        if conversation is None:
            return
        # Someone got there first -- the webhook, or an earlier poll.
        if conversation.payment_confirmed_at is not None:
            return
        response = await check_once(conversation)
        if response is None:
            continue
        try:
            await payment_confirmation.confirm_and_notify(
                conversation=conversation,
                product_id=product_id or conversation.product_id,
                amount=response.get("amount"),
                instalment_number=response.get("instalment_number"),
                receipt_url=response.get("receipt_url"),
                source="poll",
            )
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "payment_poll conversation_id={} confirmation failed: {}",
                conversation_id, exc, exc_info=True,
            )
        return


def start_polling(
    conversation: Conversation,
    *,
    product_id: str | None = None,
    schedule_minutes: tuple[int, ...] = DEFAULT_POLL_SCHEDULE_MINUTES,
) -> asyncio.Task | None:
    """Begin the backstop for the link just issued on ``conversation``.

    A no-op without a ``payment_id`` (Engine Room returned no id, or the mock
    contract the test suite uses, which has nothing to poll) -- the webhook
    then remains the only path, exactly as before this existed.
    """
    if not conversation.payment_id or conversation.payment_confirmed_at is not None:
        return None
    return _spawn(
        _poll_loop(
            conversation.id,
            schedule_minutes=schedule_minutes,
            product_id=product_id or conversation.product_id,
        )
    )
