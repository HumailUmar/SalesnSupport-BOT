"""Escalation trigger detection + hand-over sequence (ARCHITECTURE.md §6).

Sequence, per ARCHITECTURE.md §6 and the Phase 7 build prompt:

1. Bot Engine detects a trigger in an inbound message — refund/cancellation
   keyword, aggression, or an explicit request to talk to a human
   (:func:`detect_trigger`, checked in that priority order, matching the
   build prompt's own listing). A fourth trigger, "unresolved question", is
   not a message-text signal — it is ``question_bank_service.match_scenario``'s
   ``escalate`` flag (Phase 5's unanswered-question flow, §5), reused here as
   :data:`REASON_UNRESOLVED_QUESTION` for whichever pipeline stage calls
   :func:`trigger_escalation`.
2. On a message-level trigger, the caller sends the holding message
   (:func:`holding_message`) and calls Engine Room's ``POST /escalation/trigger``
   (:func:`trigger_escalation`, via ``crm_client.CrmClient``).
3. The bot goes silent for that conversation — :func:`is_conversation_escalated`
   gates every subsequent reply until release. Escalation state is *not* a
   column on ``Conversation``; it lives in ``EscalationEvent`` (mirrors
   ``ConversationSummary``'s Phase 3 precedent of a dedicated table instead of
   a second source of truth that could drift from the trigger/release calls).
4. Engine Room calls ``POST /bot/mode/force-support`` (``app/api/
   engine_room_bridge.py``) once a human clicks "Hand Over To Bot" in the CRM
   or the 15-minute auto-release timer elapses — both are Engine Room's
   responsibility per ARCHITECTURE.md §6 steps 5a/5b, not this module's.
   :func:`release_escalation` only marks the local mirror row released; it
   does not call back into ``CrmClient.release_escalation`` — Engine Room has
   already resolved its own side before calling us, so calling back would be
   circular.

Mongo cutover note: no session/db parameter is threaded through this module
anymore -- Beanie documents talk to the database directly.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from loguru import logger

from app.mongo.documents.conversation import Conversation
from app.mongo.documents.customer import CustomerConfig
from app.mongo.documents.escalation_event import EscalationEvent
from app.services.crm_client import CrmClient, CrmClientError
from app.services.question_bank_service import UNANSWERED_CRM_FLAG_REASON

# ─── Reasons (human-readable, per crm_client's `reason` free-text field —
# matches question_bank_service.UNANSWERED_CRM_FLAG_REASON's own convention
# of a readable phrase rather than a snake_case code) ───────────────────────

REASON_REFUND_CANCELLATION = "Refund or cancellation request"
REASON_PAYMENT_DISPUTE = "Payment dispute raised"
REASON_AGGRESSION = "Client aggression detected"
REASON_HUMAN_REQUEST = "Explicit human agent request"
REASON_UNRESOLVED_QUESTION = UNANSWERED_CRM_FLAG_REASON
REASON_CUSTOM_KEYWORD = "Product-configured escalation keyword matched"
# Support Bot Script §7.6: the client has been told the revised delivery date
# is coming, and only a human can set it. A NOTIFICATION, not a handover --
# the bot keeps answering, exactly like priority marking (§9).
REASON_REVISED_DEADLINE_MISSING = "Revised delivery date not set — team to confirm with client"
# Support Bot Script §6: "If milestone event detected but client channel
# unknown -> notify team to contact client manually."
REASON_OUTREACH_CHANNEL_UNKNOWN = "Milestone update could not be delivered — team to contact client"
# Support Bot Script §8 Phase 1: the bot cannot send files, so it tells the
# client one is coming and hands the actual send to the team.
REASON_FILE_SHARING_REQUESTED = "File sharing requested — pending manual send"
# Support Bot Script §6.5: "If order status is unclear or missing -> bot
# escalates to Team Lead."
REASON_ORDER_STATUS_UNKNOWN = "Order status unclear or missing — team to confirm"
# Support Bot Script §11.7 Follow-Up Timing: the team has not responded to an
# escalated conversation within the configured number of days.
REASON_FOLLOWUP_OVERDUE = "No team response — follow-up overdue"

# ─── Default trigger keyword lists — product-overridable via
# `CustomerConfig.escalation_keywords`, which is *additive* (checked last, on
# top of these) rather than a replacement, since ARCHITECTURE.md §4 models
# escalation config as a single flat `keywords[]` list that doesn't map onto
# these three built-in categories individually. ─────────────────────────────

DEFAULT_REFUND_CANCELLATION_KEYWORDS = [
    "refund",
    "money back",
    "reimburse",
    "reimbursement",
    "chargeback",
    "cancel my order",
    "cancel the order",
    "cancel this order",
    "cancellation",
]

DEFAULT_HUMAN_REQUEST_KEYWORDS = [
    "talk to a human",
    "speak to a human",
    "talk to a person",
    "speak to a person",
    "real person",
    "human agent",
    "live agent",
    "talk to someone",
    "speak to someone",
    "customer service representative",
    "connect me with an agent",
    "need a human",
    "human being",
    "actual person",
]

# DSS Script S8 / BRD Function 10: "Payment dispute raised -> Immediate
# escalation -- never attempts to resolve disputes." Kept SEPARATE from the
# refund list even though the two overlap conversationally: a dispute is a
# client asserting they were wrongly charged, which the BRD routes to the
# sales team with the Order ID, whereas a refund request is a support
# workflow. Same handover mechanism, different reason on the CRM record --
# and the reason is what tells the human which team they are.
DEFAULT_PAYMENT_DISPUTE_KEYWORDS = [
    "dispute",
    "disputed",
    "disputing",
    "unauthorised charge",
    "unauthorized charge",
    "unauthorised payment",
    "unauthorized payment",
    "charged twice",
    "charged me twice",
    "double charged",
    "double charge",
    "duplicate charge",
    "wrong amount",
    "wrongly charged",
    "charged incorrectly",
    "incorrect charge",
    "didn't authorise",
    "didnt authorise",
    "didn't authorize",
    "didnt authorize",
    "i never paid for",
    "money taken",
    "took my money",
    "deducted twice",
]

DEFAULT_AGGRESSION_KEYWORDS = [
    "scam",
    "scammers",
    "ridiculous",
    "unacceptable",
    "terrible service",
    "worst service",
    "furious",
    "disgusted",
    "sue you",
    "lawsuit",
    "fraud",
    "idiot",
    "stupid company",
    "useless",
    "shut up",
]

# Secondary aggression signal: sustained shouting (a long all-caps run) paired
# with repeated "!"/"?" punctuation — a lexical keyword list alone would miss
# "THIS IS TAKING FOREVER!!!" style messages that don't use any single flagged
# word.
_SHOUTING_RE = re.compile(r"[A-Z]{6,}")
_REPEAT_PUNCTUATION_RE = re.compile(r"(!{2,}|\?{2,}|(?:!\?){2,}|(?:\?!){2,})")

# DSS Script S8 "Escalation Flow — Step by Step", step 2, verbatim.
# Deliberately first-person and specific: §1 bans "I'll notify my team" and
# "Let me escalate" because both imply the agent is a bot, and this line is
# the approved alternative the script itself supplies. `outbound_guard` has
# a test asserting this exact sentence survives its banned-phrase pass.
DEFAULT_HOLDING_MESSAGE = (
    "Let me connect you with a senior team member who can assist you further."
)


def mentions_keyword(text: str, keywords: list[str]) -> str | None:
    """Returns the matched keyword, or None."""
    lowered = (text or "").lower()
    for keyword in keywords:
        if keyword and keyword.lower() in lowered:
            return keyword
    return None


def mentions_refund_or_cancellation(text: str, keywords: list[str] | None = None) -> str | None:
    return mentions_keyword(text, keywords or DEFAULT_REFUND_CANCELLATION_KEYWORDS)


def mentions_payment_dispute(text: str, keywords: list[str] | None = None) -> str | None:
    """S8: "Payment dispute raised -> Immediate escalation -- never attempts
    to resolve disputes."."""
    return mentions_keyword(text, keywords or DEFAULT_PAYMENT_DISPUTE_KEYWORDS)


def mentions_human_request(text: str, keywords: list[str] | None = None) -> str | None:
    return mentions_keyword(text, keywords or DEFAULT_HUMAN_REQUEST_KEYWORDS)


def mentions_aggression(text: str, keywords: list[str] | None = None) -> str | None:
    matched = mentions_keyword(text, keywords or DEFAULT_AGGRESSION_KEYWORDS)
    if matched:
        return matched
    if _SHOUTING_RE.search(text or "") and _REPEAT_PUNCTUATION_RE.search(text or ""):
        return "shouting"
    return None


def detect_trigger(
    text: str,
    *,
    refund_keywords: list[str] | None = None,
    payment_dispute_keywords: list[str] | None = None,
    human_request_keywords: list[str] | None = None,
    aggression_keywords: list[str] | None = None,
    extra_keywords: list[str] | None = None,
) -> tuple[str, str] | None:
    """Detect a message-level escalation trigger. Returns ``(reason, matched_signal)``.

    Priority order: payment dispute, refund/cancellation, aggression,
    explicit human request, then any product-configured extra keyword.
    (Payment dispute was added ahead of refund per DSS Script S8 -- see the
    comment at that check for why the order matters.)
    """
    # Checked BEFORE refund: "I want my money back, you charged me twice" is
    # a dispute, and the two lists overlap. Routing it as a plain refund
    # would send it to the wrong team (S8 sends disputes to sales with the
    # Order ID), and the reason string is the only thing telling the human
    # which one this is.
    matched = mentions_payment_dispute(text, payment_dispute_keywords)
    if matched:
        return REASON_PAYMENT_DISPUTE, matched

    matched = mentions_refund_or_cancellation(text, refund_keywords)
    if matched:
        return REASON_REFUND_CANCELLATION, matched

    matched = mentions_aggression(text, aggression_keywords)
    if matched:
        return REASON_AGGRESSION, matched

    matched = mentions_human_request(text, human_request_keywords)
    if matched:
        return REASON_HUMAN_REQUEST, matched

    matched = mentions_keyword(text, extra_keywords or [])
    if matched:
        return REASON_CUSTOM_KEYWORD, matched

    return None


def holding_message(customer_config: Any | None, *, default: str | None = None) -> str:
    """The product's own configured handover message always wins when set.
    ``default`` lets a specific escalation trigger (e.g.
    ``support_pipeline._handle_negotiation_exhaustion``) supply a more
    tailored holding message than the generic ``DEFAULT_HOLDING_MESSAGE``
    for its own reason, without needing a per-reason config field --
    omitted, this is unchanged from before (every existing caller keeps
    getting ``DEFAULT_HOLDING_MESSAGE`` when the product hasn't configured
    its own)."""
    text = (getattr(customer_config, "escalation_handover_message", None) or "").strip()
    return text or (default or DEFAULT_HOLDING_MESSAGE)


async def is_conversation_escalated(conversation_id: str) -> EscalationEvent | None:
    """The latest unreleased HAND-OVER for this conversation, if any.

    Notification-only rows are excluded: they tell the team something while the
    bot carries on (§9 priority marking, §7.6's revised-date promise, §8 file
    sharing, §6's undeliverable milestone). Counting them here is what silenced
    a conversation that had only been annotated -- see
    ``EscalationEvent.notification_only``.
    """
    return (
        await EscalationEvent.find(
            EscalationEvent.conversation_id == conversation_id,
            EscalationEvent.released_at == None,  # noqa: E711 - Beanie query operator
            EscalationEvent.notification_only != True,  # noqa: E712
        )
        .sort(-EscalationEvent.escalated_at)
        .first_or_none()
    )


async def trigger_escalation(
    *,
    conversation: Conversation,
    product_id: str | None,
    reason: str,
    trigger_text: str | None = None,
    crm_client: CrmClient | None = None,
    notify_only: bool = False,
) -> EscalationEvent:
    """Call Engine Room's ``POST /escalation/trigger`` and persist the local mirror row.

    ``notify_only=True`` records the event and tells Engine Room, but does NOT
    hand the conversation over — the bot keeps answering. Use it for the
    scripted flows that inform the team mid-conversation (§9 priority marking,
    §7.6's revised-date promise, §8 file sharing, §6's undeliverable milestone)
    rather than transferring the client. See ``EscalationEvent.notification_only``
    for the live bug that made this distinction necessary.

    Raises ``CrmClientError`` if Engine Room rejects/is unreachable — per
    ``crm_client.py``'s fail-open/raise policy split, escalation is a
    mutation the bot must not pretend succeeded. Callers should catch this
    and decide how to degrade.
    """
    client = crm_client or CrmClient()
    response = await client.trigger_escalation(
        conversation_id=conversation.id,
        reason=reason,
        client_id=conversation.crm_client_id,
        # §10.13: Engine Room folds the order into the composed Team Lead
        # notification when it knows which one. `order_id` is only set once
        # §3 identification (or payment) has confirmed one, so this is the
        # authoritative "the order this escalation is about", not a guess.
        order_id=conversation.order_id,
    )
    event = EscalationEvent(
        product_id=product_id,
        conversation_id=conversation.id,
        escalation_id=response.get("escalation_id"),
        reason=reason,
        trigger_text=trigger_text,
        escalated_at=datetime.now(timezone.utc),
        notification_only=notify_only,
    )
    await event.insert()
    return event


async def release_escalation(*, conversation_id: str) -> list[EscalationEvent]:
    """Mark every unreleased escalation for this conversation as released.

    Called from ``POST /bot/mode/force-support`` (ARCHITECTURE.md §3.2) —
    Engine Room is the caller here, already having resolved the escalation on
    its own side (human "Hand Over To Bot" click or the 15-minute
    auto-release timer, ARCHITECTURE.md §6 steps 5a/5b) — see the module
    docstring for why this does not call back into
    ``CrmClient.release_escalation``.
    """
    events = await EscalationEvent.find(
        EscalationEvent.conversation_id == conversation_id,
        EscalationEvent.released_at == None,  # noqa: E711
    ).to_list()
    now = datetime.now(timezone.utc)
    for event in events:
        event.released_at = now
        await event.save()
    return events


async def release_inactive_escalations(
    *, now: datetime | None = None, crm_client: "CrmClient | None" = None
) -> list[EscalationEvent]:
    """S8 / BRD Function 10: release a hand-over that has gone quiet on BOTH
    sides (`I10`). Decision **D-5**, resolved: this module runs the clock.

    Engine Room ships a release timer too, but theirs measures *agent*
    inactivity -- it cannot see the client half, and they flagged that
    explicitly. "Mutual silence" is only observable from here, where every
    inbound client message and every operator message that reaches the
    transcript lands in the same ``Message`` collection.

    Why this matters: after an escalation the bot is silent **by design**
    (S8). If the human never clicks "Hand Over To Bot", that silence is
    permanent -- a client who comes back two days later with a simple
    question gets nothing at all, and nothing anywhere reports a fault,
    because deliberate silence looks identical to abandoned silence.

    The clock measures from the LAST activity of any kind on the
    conversation, not from the escalation itself: a client still talking to a
    human must never have the bot barge back in mid-exchange. Per product,
    via ``CustomerConfig.handover_inactivity_minutes``; ``0`` disables it.

    Engine Room IS told (``CrmClient.release_escalation``), unlike
    ``release_escalation`` above -- there the release originated on their
    side, here it originates on ours, so the notification is not circular.
    A failure to notify does not block the local release: leaving the client
    silenced because a CRM call failed is the worse of the two outcomes.
    """
    from app.mongo.documents.message import Message

    now = now or datetime.now(timezone.utc)
    open_events = await EscalationEvent.find(
        EscalationEvent.released_at == None,  # noqa: E711
        EscalationEvent.notification_only != True,  # noqa: E712
    ).to_list()
    if not open_events:
        return []

    by_conversation: dict[str, list[EscalationEvent]] = {}
    for event in open_events:
        by_conversation.setdefault(event.conversation_id, []).append(event)

    released: list[EscalationEvent] = []
    for conversation_id, events in by_conversation.items():
        conversation = await Conversation.get(conversation_id)
        if conversation is None:
            continue
        product = (
            await CustomerConfig.get(conversation.product_id)
            if conversation.product_id
            else None
        )
        minutes = getattr(product, "handover_inactivity_minutes", 15) if product else 15
        if not minutes or minutes <= 0:
            continue

        last_message = (
            await Message.find(Message.conversation_id == conversation_id)
            .sort(-Message.created_at)
            .first_or_none()
        )
        last_activity = (last_message.created_at if last_message else None) or max(
            e.escalated_at for e in events
        )
        if last_activity.tzinfo is None:
            last_activity = last_activity.replace(tzinfo=timezone.utc)
        if now - last_activity < timedelta(minutes=minutes):
            continue

        for event in events:
            event.released_at = now
            await event.save()
            released.append(event)
            if event.escalation_id:
                try:
                    client = crm_client or CrmClient()
                    await client.release_escalation(escalation_id=event.escalation_id)
                except CrmClientError as exc:
                    logger.warning(
                        "escalation_auto_release conversation_id={} escalation_id={} "
                        "CRM notify failed (released locally anyway): {}",
                        conversation_id, event.escalation_id, exc,
                    )

        # The same SYSTEM marker `POST /bot/mode/force-support` writes, so a
        # hand-back looks identical in the Admin Panel however it happened.
        await Message(
            conversation_id=conversation_id,
            role="SYSTEM",
            content=(
                "Conversation handed back to the AI assistant — the bot will "
                "answer from the next message."
            ),
            extra_data={
                "event": "escalation_released",
                "released_events": len(events),
                "reasons": [e.reason for e in events],
                "trigger": "inactivity_timeout",
                "inactive_minutes": minutes,
            },
        ).insert()
        logger.info(
            "escalation_auto_release conversation_id={} events={} after {} minutes of mutual silence",
            conversation_id, len(events), minutes,
        )

    return released


async def notify_overdue_followups(
    *, now: datetime | None = None, crm_client: "CrmClient | None" = None
) -> list[EscalationEvent]:
    """Support Bot Script §11.7 "Follow-Up Timing": *"How many days before the
    bot escalates if no response from team on a query."*

    The gap this closes is the slow twin of ``release_inactive_escalations``.
    That one catches a hand-over both sides went quiet on and gives the
    conversation back to the bot after minutes. This one catches the opposite
    shape: an escalation that is *still open* days later because nobody on the
    team has picked it up. Nothing surfaces that today — the conversation just
    sits silent, and a client waiting on a human looks identical to one being
    helped by a human.

    Two deliberate differences from the release job:

    - **It never releases the conversation.** An unanswered escalation is not
      an abandoned one; some of these are genuinely waiting on a decision, and
      handing a refund dispute back to the bot after three days would be
      worse than the wait. It raises a *second* escalation
      (:data:`REASON_FOLLOWUP_OVERDUE`) so the team is told again, and leaves
      the original open.
    - **It measures from the escalation, not from the last message.** The
      question is "how long has this been unanswered", and a client sending
      "any update?" every day must not keep resetting the clock — that client
      is precisely the one being let down.

    Opt-in per product via ``CustomerConfig.followup_escalation_days``;
    ``None``/``0`` disables it, which is the default, so a product that has
    not configured this behaves exactly as before. ``followup_notified_at``
    stamps each event so the nudge repeats at most once per window rather than
    on every worker tick.
    """
    now = now or datetime.now(timezone.utc)
    open_events = await EscalationEvent.find(
        EscalationEvent.released_at == None,  # noqa: E711
        EscalationEvent.notification_only != True,  # noqa: E712
    ).to_list()
    if not open_events:
        return []

    def _aware(value: datetime) -> datetime:
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value

    notified: list[EscalationEvent] = []
    for event in open_events:
        # Never chase our own chase message -- otherwise every window would
        # add one more overdue escalation on top of the last.
        if event.reason == REASON_FOLLOWUP_OVERDUE:
            continue
        conversation = await Conversation.get(event.conversation_id)
        if conversation is None:
            continue
        product = (
            await CustomerConfig.get(conversation.product_id)
            if conversation.product_id
            else None
        )
        days = getattr(product, "followup_escalation_days", None) if product else None
        if not days or days <= 0:
            continue

        window = timedelta(days=days)
        since = _aware(event.followup_notified_at or event.escalated_at)
        if now - since < window:
            continue

        try:
            await trigger_escalation(
                conversation=conversation,
                product_id=conversation.product_id,
                notify_only=True,  # the ORIGINAL escalation still holds the conversation
                reason=REASON_FOLLOWUP_OVERDUE,
                trigger_text=(
                    f"Open {int((now - _aware(event.escalated_at)).total_seconds() // 86400)} day(s) "
                    f"with no team response. Original reason: {event.reason}"
                ),
                crm_client=crm_client,
            )
        except CrmClientError as exc:
            # Leave `followup_notified_at` untouched so the next tick retries;
            # a dropped nudge is the whole failure mode this job exists to
            # prevent.
            logger.warning(
                "followup_overdue_notify_failed conversation_id={} event={}: {}",
                event.conversation_id, event.id, exc,
            )
            continue

        event.followup_notified_at = now
        await event.save()
        notified.append(event)
        logger.info(
            "followup_overdue conversation_id={} event={} days={} original_reason={!r}",
            event.conversation_id, event.id, days, event.reason,
        )

    return notified
