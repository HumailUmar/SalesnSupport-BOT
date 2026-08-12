"""Sales/support reply routing -- the assembly point every phase since 4
deferred ("bot/engine.py intentionally NOT wired up yet... assembling mode
detection + Question Bank + order identification + escalation into one
reply pipeline is a pipeline-assembly decision that belongs to whichever
phase actually builds that loop end-to-end", PHASE_6_REPORT.md §1.3). This
phase is that phase.

``route_message`` is called from ``bot/engine.py::process_message`` right
after auto-reply matching and before the LLM provider call. It composes, in
priority order: escalation gate -> escalation trigger detection -> mode
detection -> (support mode: order identification -> Question Bank match ->
placeholder resolution -> action_type dispatch -> priority marking) OR
(sales mode: price-objection detection -> negotiation advance).

A ``None`` return means "no forced reply, let the LLM answer normally" --
general sales conversation (pitching, greeting, answering open questions
about the service) is deliberately NOT scripted, matching
ARCHITECTURE.md §2's diagram: only Question Bank matches (support) and
negotiation objections (sales) are routed away from the LLM. Every other
branch returns a ``RouteResult`` whose ``verbatim_reply`` is relayed exactly
as-is -- the bot must never let the LLM re-word a Question Bank or
negotiation script response (Support Bot Script §4).

Mongo cutover note: no session/db parameter is threaded through this module
anymore -- Beanie documents talk to the database directly (``Message.find(...)``,
``conversation.save()``), so callers just pass the documents themselves.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from typing import Any

from loguru import logger

from app.mongo.documents.ai_config import AIConfig
from app.mongo.documents.conversation import Conversation
from app.mongo.documents.customer import CustomerConfig
from app.mongo.documents.message import Message
from app.services import (
    escalation_service,
    field_encryption,
    file_sharing_service,
    grade_service,
    maintenance_gate,
    mode_detector,
    negotiation_service,
    order_identifier,
    payment_polling_service,
    priority_marking,
    question_bank_service,
    sales_intake,
    sales_state,
)
from app.services.crm_client import (
    CrmClient,
    CrmClientError,
    detect_region_from_phone,
    normalize_phone,
)
from app.services import order_placeholders
from app.services.order_placeholders import resolve_placeholders

REASON_QUESTION_BANK_ESCALATION_TEMPLATE = "Question Bank scenario #{number} requires escalation"

# ─── Sales conversation flow fix -- new escalation reasons. Reuses the
# existing ARCHITECTURE.md §6 hand-over sequence (escalation_service.
# trigger_escalation + the pre-existing silence gate) exactly like every
# other escalation trigger already added this session -- no new machinery,
# just new reasons for when the sales flow genuinely cannot proceed on its
# own. ───────────────────────────────────────────────────────────────────
REASON_TASK_NOT_PRICEABLE = "Task not priceable -- manual pricing required"
REASON_DEADLINE_NOT_PROVIDED = "Client did not provide a deadline after repeated requests"
REASON_UNCLASSIFIABLE_REPLY = "Client reply unclassifiable after repeated attempts"

# ─── S10 "Error Handling" ────────────────────────────────────────────────
# "If the payment link fails to generate: Bot says [message below]. Bot
# retries automatically after 2 minutes. If retry fails -> bot escalates to
# a human agent automatically. Human agent is notified with the client
# details and agreed price."
#
# The 2-minute retry itself belongs to Engine Room's payment-gateway layer
# (BRD §08). What this module owns is the client-facing half: say something
# honest instead of falling through to the LLM, and escalate rather than
# leaving a client who has AGREED A PRICE with no way to pay. That last part
# is why this escalates on the first failure here rather than waiting: at
# this point the sale is already won and the only thing standing between the
# client and paying is our own outage.
REASON_PAYMENT_LINK_FAILED = "Payment link could not be generated -- client is waiting to pay"

# S12 "Module Not Fully Listed in Pricing Table": "If a client asks for a
# whole module but some assignments are missing from the table: Escalate to
# human agent for manual pricing. Do not guess or estimate missing assignment
# prices." Distinct from the plain unpriceable-task reason so the human knows
# they are being asked to price a BUNDLE, not a single assignment.
REASON_MODULE_NOT_FULLY_PRICED = "Whole-module request -- not all assignments are in the pricing table"

# S2 Scenario B: the client shared portal credentials so their due
# assignment can be looked up. Performing that lookup is a portal-connector
# capability (BRD §04(d), Phase 2 VA Ops) and decision D-6 has not settled
# whether this module may store credentials at all -- so until it does, the
# bot acknowledges with the script's line and hands the lookup to a human.
# It deliberately does NOT store, echo or log the credentials themselves.
REASON_PORTAL_LOOKUP_REQUIRED = "Client shared portal credentials -- manual portal lookup required"

MODULE_NOT_FULLY_PRICED_HOLDING_MESSAGE = (
    "Thanks — for a full module we put the package together by hand so the "
    "combined price is right. I've passed this to our pricing team and "
    "you'll have the total shortly."
)

PAYMENT_LINK_FAILED_MESSAGE = (
    "I am experiencing a brief technical issue with the payment link. "
    "Please give me a moment and I will resend it."
)

TASK_NOT_PRICEABLE_HOLDING_MESSAGE = (
    "Thanks for the details! This one needs a quick manual review from our "
    "pricing team to get you an accurate number -- I've flagged it and "
    "someone will follow up with your price shortly."
)

# Used when the quote failed AND the escalation couldn't even be recorded
# (Engine Room fully unreachable). Deliberately does NOT claim the request
# was flagged -- nothing was actually logged, and this module's "never claim
# something happened that didn't" policy applies -- but it still must be a
# deterministic reply: falling through to the LLM here is what produced the
# live "I'll show you the price... just a moment!" hallucination, a promise
# no code path was going to keep.
PRICING_UNAVAILABLE_HOLDING_MESSAGE = (
    "Sorry -- I can't confirm a price for this right now because our pricing "
    "system is temporarily unavailable. Please try again in a few minutes."
)

# S2 hard gate: the sentinel stored in Conversation.pending_deadline_
# clarification when the bot asks for a deadline specifically because a
# quote was about to be triggered with none on record yet (as opposed to
# the pre-existing ambiguous-relative-date clarification, which stores the
# raw ambiguous phrase itself, e.g. "Friday", "next week"). Distinguishing
# the two lets _handle_deadline_clarification_response know when it's safe
# to auto-continue straight to a quote once the deadline is captured,
# without changing behaviour for the pre-existing ambiguous-mention flow
# (see that handler's own docstring for why they must stay distinct).
DEADLINE_GATE_SENTINEL = "asked-for-quote-gate"
DEADLINE_CHANGE_SENTINEL = "asked-for-deadline-change"

# Max unrecognised re-asks (deadline dodge, payment gateway, payment plan)
# before escalating instead of asking a 3rd time -- Conversation.
# sales_reask_count tracks this across whichever single question is
# currently open.
MAX_SALES_REASKS = 2

# Payment-link "order_id" reference used before a real CRM order exists yet
# (order creation happens *after* payment is confirmed -- see
# services/order_fulfillment_service.py). Carries the full conversation id
# so ``POST /api/bot/payment/confirmed`` (engine_room_bridge.py) can look the
# conversation back up from Engine Room's payment-confirmation callback with
# no separate lookup table.
PAYMENT_REFERENCE_PREFIX = "QUOTE-"


def payment_reference_for(conversation: Conversation) -> str:
    return f"{PAYMENT_REFERENCE_PREFIX}{conversation.id}"


def conversation_id_from_payment_reference(order_id: str) -> str | None:
    if not order_id or not order_id.startswith(PAYMENT_REFERENCE_PREFIX):
        return None
    return order_id[len(PAYMENT_REFERENCE_PREFIX):]


def _set_confirmed_deadline(conversation: Conversation, value: str | None) -> None:
    """Store a confirmed deadline: keep the client's original wording in
    ``confirmed_deadline`` (display / backward-compat -- existing tests assert
    the verbatim value) and its canonical ISO form in
    ``confirmed_deadline_iso`` when parseable (complete-sales-flow spec:
    "Normalize every accepted date... Store normalized value while preserving
    original display format if needed"). ``None`` clears both. The ISO field
    is what urgency checks and same-date comparisons key off, so display
    wording never has to be machine-parsed twice."""
    conversation.confirmed_deadline = value
    conversation.confirmed_deadline_iso = (
        negotiation_service.normalize_deadline(value) if value else None
    )


def _confirmed_deadline_date(conversation: Conversation) -> date | None:
    """The confirmed deadline as a ``date`` (from the canonical ISO field), or
    ``None`` when there is no parseable deadline. Used to keep every instalment
    on/before the deadline (S11: "All instalments must be completed before the
    actual deadline")."""
    iso = getattr(conversation, "confirmed_deadline_iso", None)
    if not iso:
        return None
    try:
        return date.fromisoformat(str(iso)[:10])
    except (ValueError, TypeError):
        return None


def _instalment_schedule_bounds(
    conversation: Conversation, customer_config: CustomerConfig | None
) -> dict[str, Any]:
    """The ``deadline``/``max_months`` bounds to hand
    ``negotiation_service.build_instalment_schedule`` so the proposed dates
    respect S11's "before the deadline" and DBA "maximum 1 year" rules. Shared
    by the proposal and the actual plan generation so the shown and registered
    schedules use identical dates."""
    rules = negotiation_service.instalment_rules(
        conversation.order_type, customer_config
    )
    return {
        "deadline": _confirmed_deadline_date(conversation),
        "max_months": rules.get("max_months"),
    }


# Map this module's order-type constants onto Engine Room's accepted enum
# (backend/src/schemas/instalment.py -- dba_thesis | mba_dissertation |
# single_assignment | module_bundle). semester_package / other_service have no
# instalment plan of their own, so they price as the most restrictive shape.
_BACKEND_ORDER_TYPE: dict[str, str] = {
    negotiation_service.ORDER_TYPE_DBA_THESIS: "dba_thesis",
    negotiation_service.ORDER_TYPE_MBA_DISSERTATION: "mba_dissertation",
    negotiation_service.ORDER_TYPE_SINGLE_ASSIGNMENT: "single_assignment",
    negotiation_service.ORDER_TYPE_MODULE_BUNDLE: "module_bundle",
}


def _instalment_plan_params(
    conversation: Conversation, customer_config: CustomerConfig | None, *, total_amount: float
) -> dict[str, Any]:
    """The SINGLE source of truth for an instalment plan's identity -- the exact
    ``order_type`` / ``plan_type`` / ``total_amount`` / ``order_deadline`` /
    ``sale_date`` sent to BOTH ``/instalments/calculate`` (preview) and
    ``/instalments/create`` (save), so the shown and saved plans can never
    diverge (backend bug report a4e6b5fe: the client picked DBA month-wise but
    the save hardcoded single_assignment/split). ``plan_type`` follows the
    client's actual choice -- DBA month-wise -> ``monthly``, DBA chapter-wise ->
    ``chapter_wise``, MBA -> ``monthly``, module bundle -> ``per_assignment``,
    everything else -> ``split`` (50/50).

    ``total_amount`` is the NET agreed price (VAT + the transaction fee are
    added by the gateway at checkout, not baked into the amount) -- so each
    instalment the client is shown and the link is minted for is the plain
    agreed-price share (AED 900 -> 2 x AED 450), matching what actually
    settles. This is the whole net/gross point: the displayed schedule, the
    saved plan, the link, and the payment confirmation are all the same net
    number."""
    order_type = conversation.order_type
    backend_order_type = _BACKEND_ORDER_TYPE.get(order_type, "single_assignment")
    if order_type == negotiation_service.ORDER_TYPE_DBA_THESIS:
        plan_type = (
            "chapter_wise"
            if conversation.instalment_schedule_kind == negotiation_service.SCHEDULE_CHAPTER_WISE
            else "monthly"
        )
    elif order_type == negotiation_service.ORDER_TYPE_MBA_DISSERTATION:
        plan_type = "monthly"
    elif order_type == negotiation_service.ORDER_TYPE_MODULE_BUNDLE:
        plan_type = "per_assignment"
    else:
        plan_type = "split"
    return {
        "order_type": backend_order_type,
        "plan_type": plan_type,
        "total_amount": round(float(total_amount), 2),
        "order_deadline": getattr(conversation, "confirmed_deadline_iso", None),
        "sale_date": datetime.now(timezone.utc).date().isoformat(),
    }


@dataclass
class RouteResult:
    verbatim_reply: str
    silent: bool = False
    extra_data: dict[str, Any] = field(default_factory=dict)
    # When True, ``verbatim_reply`` is ignored and ``bot/engine.py`` lets the
    # LLM compose the actual reply as normal, after appending
    # ``llm_system_note`` (if any) to the system prompt for just this turn.
    # Used for the narrow set of cases where the deterministic pipeline knows
    # a scripted state is active (awaiting a payment gateway, awaiting
    # agreement on a quote...) but the client's reply is an off-topic
    # question/digression rather than an answer to that state's own
    # question -- the right move is to actually answer what they asked, not
    # recite a fixed "didn't catch that" line, but the answer itself can't be
    # scripted (it's open-ended), so it's handed to the LLM with instructions
    # to answer and then return to the open question.
    defer_to_llm: bool = False
    llm_system_note: str | None = None


def _defer_with_note(note: str, *, extra_data: dict[str, Any] | None = None) -> RouteResult:
    return RouteResult(
        verbatim_reply="",
        defer_to_llm=True,
        llm_system_note=note,
        extra_data=extra_data or {},
    )


# ── Generic "this reply is a question, not an answer" shape check -- reused
# anywhere a scripted state (deadline clarification, payment gateway/plan
# choice, quote agreement) needs to tell a genuine digression/question apart
# from a non-answer. A trailing "?" is the strongest signal but far from the
# only one real people type -- "tell me X" / "remind me X" / a leading WH-word
# are just as clearly a question with no question mark at all (live-issue
# report: "first tell me what topic i tell you for assignment", no "?"
# anywhere, got treated as a literal deadline answer). Shape-based, not a
# fixed phrase list, so it generalises across whatever is actually being
# asked about.
_QUESTION_OPENER_RE = re.compile(
    r"^\s*(?:so\s+|first\s+|actually\s+|wait\s+|also\s+|by\s+the\s+way\s*,?\s+)*"
    r"(?:what|who|when|where|why|how|which|"
    r"can\s+you|could\s+you|would\s+you|will\s+you|"
    r"do\s+you|did\s+you|does\s+it|is\s+it|are\s+you|"
    r"tell\s+me|remind\s+me|let\s+me\s+know)\b",
    re.IGNORECASE,
)


def _looks_like_question(text: str) -> bool:
    """True for anything that reads as the client asking something, rather
    than answering/agreeing/declining -- a trailing "?", or a message that
    opens with a WH-word / "tell me" / "can you" style construction even
    without one."""
    stripped = (text or "").strip()
    if not stripped:
        return False
    if stripped.endswith("?"):
        return True
    return bool(_QUESTION_OPENER_RE.match(stripped))


# A WH-word ANYWHERE in the message, not just as its opener -- "i ask you
# what is today weather" repeats a question with a lead-in `_looks_like_
# question` doesn't anchor on ("i ask you"/"i asked"/"i wanted to know"), and
# was live: the client's own repetition of an off-topic question was read as
# a genuine (non-)answer to the pending S1 question instead of the same
# question repeated. Deliberately narrower in USE than in matching -- callers
# still require the absence of any task/order signal before treating this as
# off-topic, so a task description that happens to contain "how"/"what"
# ("a report on how inflation affects markets") is never caught by this
# alone.
_EMBEDDED_QUESTION_WORD_RE = re.compile(
    r"\b(?:what|who|when|where|why|how|which)\b", re.IGNORECASE
)


def _mentions_a_question_word(text: str) -> bool:
    return bool(_EMBEDDED_QUESTION_WORD_RE.search(text or ""))


async def _last_assistant_message_content(conversation: Conversation) -> str:
    """The bot's own most recent reply text (lowercased), or "" if none yet."""
    last_assistant = (
        await Message.find(
            Message.conversation_id == conversation.id, Message.role == "ASSISTANT"
        )
        .sort(-Message.created_at)
        .first_or_none()
    )
    if last_assistant is None:
        return ""
    return (last_assistant.content or "").lower()


async def _last_bot_reply_offered_price_choice(conversation: Conversation) -> bool:
    """True if the bot's own most recent reply mentioned price/quote --
    used to safely interpret a bare "yes"/"show me" confirmation reply as
    "show me the price" without guessing from a task-type keyword list that
    can never cover every kind of work a client might describe (assignments,
    websites, apps, ...). Keys off what THIS bot actually said, not what the
    client's task happens to be called, so it generalises across any product."""
    content = await _last_assistant_message_content(conversation)
    return "price" in content or "quote" in content


async def _last_bot_reply_asked_to_proceed(conversation: Conversation) -> bool:
    """True if the bot's own most recent reply asked "would you like to go
    ahead with this?" -- the exact scripted phrase the deterministic quote
    reply always uses (``_route_sales``'s Step 1) -- or used ``_handle_
    stated_budget``'s own counter-offer script ("...the best rate I'm
    authorised to give. Would that work for you?"). Deliberately narrower
    than ``_last_bot_reply_offered_price_choice`` (which matches any
    mention of "price"/"quote" and is only safe to use pre-quote, see that
    function's caller for why) -- both phrases checked here are scoped to
    text only this module's own code produces, so it's safe to use even
    once a quote already exists, without risking a false match on an
    unrelated LLM-composed reply that happens to mention "price" for some
    other reason.

    The budget-counter-offer phrase matters because that path is a purely
    local Bot Engine decision (``_handle_stated_budget``'s "below
    break-even" branch) that never calls Engine Room's ``/negotiation/
    advance`` -- so ``negotiation_stage`` never moves and ``_negotiation_
    round_happened`` stays False, even though a real back-and-forth just
    happened. Without this, a client's very first reply to a quote being a
    below-break-even budget, followed by an ambiguous "ok fine" agreeing to
    the countered price, fell through this whole catch-all (neither
    condition below was True) all the way to the plain LLM, which had no
    idea a price had already been negotiated and produced an unrelated,
    hallucinated reply instead of asking which payment gateway to use."""
    content = await _last_assistant_message_content(conversation)
    return "go ahead with this" in content or "authorised to give" in content


async def _last_bot_reply_offered_fifty_fifty(conversation: Conversation) -> bool:
    """True if the bot's own most recent reply OFFERED the 50/50 split plan
    (negotiation stage 3's script, "I can arrange a flexible 50/50 payment
    plan—half now, half on delivery. Would that work for you?"). When it did,
    a bare agreement ("ok do it", "yes") is accepting THAT plan -- so it must
    route to the instalment flow, not a full-payment link. Keys off what the
    bot actually said, via the same detector the ladder uses to recognise the
    offer, so it generalises across any wording Engine Room returns for the
    stage."""
    content = await _last_assistant_message_content(conversation)
    return negotiation_service.mentions_fifty_fifty_offer(content)


def _negotiation_round_happened(conversation: Conversation) -> bool:
    """True once at least one objection -> ``/negotiation/advance`` round
    has actually occurred (``negotiation_stage`` starts at 1 and only moves
    on a real advance -- see ``negotiation_service.advance_negotiation_for_
    conversation``). Needed because the negotiation script's own wording
    (Engine Room content, "Negotiation stage N script." from the mock) never
    contains the exact "go ahead with this" phrase ``_last_bot_reply_asked_
    to_proceed`` looks for -- without this, a client agreeing right after a
    negotiation round ("ok done") fell through every recognizer below and
    reached the LLM instead, which had no way of knowing a price had
    already been quoted and would ask to "show the price" all over again."""
    return conversation.negotiation_stage > 1


def _looks_like_task_description(text: str, *, min_words: int = 2) -> bool:
    """True for a reasonably descriptive, non-question reply -- used to
    opportunistically remember what the client's task actually is (see
    ``_route_sales``'s use of ``Conversation.pending_order_task``) so
    that a *later* bare "yes" confirmation has real task text to quote on
    instead of the literal word "yes". ``min_words=2`` (not 3) so genuine
    short task names ("Marketing Assignment", "DBA Thesis") aren't missed
    -- a 2-word non-task reply passing this check too (e.g. "yes please")
    is low-risk: it only ever *replaces* ``pending_order_task`` here, and
    ``_route_sales``'s own price-query branch above already prefers a
    previously-captured ``pending_order_task`` over the triggering message
    when one exists, so a real task captured earlier still wins over a
    later short non-task reply reaching this line first."""
    stripped = (text or "").strip()
    if not stripped or stripped.endswith("?"):
        return False
    return len(stripped.split()) >= min_words


def _looks_like_real_question(text: str, *, min_words: int = 3) -> bool:
    """True for a message worth remembering as "the client's real support
    question" (see ``Conversation.pending_support_query``) -- as opposed to
    an order-id guess/attempt like "ORD-2001" or "I don't know" that just
    happens to also arrive while the order is still unresolved."""
    stripped = (text or "").strip()
    if not stripped:
        return False
    words = [w for w in re.findall(r"[A-Za-z']+", stripped) if w.lower() not in _BARE_QUESTION_FILLER]
    return len(words) >= min_words


_BARE_QUESTION_FILLER = {"order", "id", "its", "it", "is", "the", "a", "an"}


_GRATITUDE_PHRASES = {
    "thanks", "thank you", "thankyou", "thank u", "ty", "thx",
    "ok thanks", "okay thanks", "ok thank you", "okay thank you",
    "great thanks", "perfect thanks", "thanks a lot", "thank you so much",
    "many thanks", "thanks so much",
}
_CLOSING_PHRASES = {
    "no thanks", "no thank you", "no thats all", "no that's all",
    "nothing else", "nothing else thanks", "that's all", "thats all",
    "that is all", "that's it", "thats it", "no that's it", "no thats it",
    "im good", "i'm good", "im good thanks", "i'm good thanks",
    "all good", "we're good", "were good", "no im good", "no i'm good",
    "bye", "goodbye", "good bye",
}


def _detect_gratitude_or_closing(text: str) -> str | None:
    """"thanks" -> ``"gratitude"``; "no thanks"/"that's all" -> ``"closing"``;
    anything else -> ``None``.

    Exists because both used to fall into the short-reply acknowledgement
    below it, which answered "I've made a note of that on your order" -- a
    fabrication (nothing is recorded anywhere), and the same fabrication
    twice in a row when "Thanks" was followed by "no thanks" (a live
    transcript). Whole-message set membership after stripping punctuation,
    same shape as ``DEFAULT_DECLINE_SIGNALS`` -- a longer message that merely
    contains "thanks" ("thanks, but the deadline is wrong") still gets real
    handling."""
    normalized = re.sub(r"[^\w\s']", " ", (text or "").lower())
    normalized = " ".join(normalized.split())
    if normalized in _GRATITUDE_PHRASES:
        return "gratitude"
    if normalized in _CLOSING_PHRASES:
        return "closing"
    return None


def _is_short_reply(text: str, *, max_words: int = 4) -> bool:
    """True for a short reply ("ok share", "yes please", "sure go ahead") --
    used to stop Question Bank from escalating on a generic acknowledgment
    to whatever the bot's own previous message asked/offered."""
    words = re.findall(r"[A-Za-z0-9']+", text or "")
    return 0 < len(words) <= max_words


_GREETING_ONLY_RE = re.compile(
    r"^\s*(hi+|h(?:ell|ll)o+|hey+|hiya|yo+|salaam|as-?salam(?:u|o)?\s*-?\s*alaikum|"
    r"good\s+(?:morning|afternoon|evening))[\s!.,]*$",
    re.IGNORECASE,
)


def _is_plain_greeting(text: str) -> bool:
    """True only for a message that is *just* a greeting ("hi", "Hello!",
    "hey there"... no, "hey there" doesn't match on purpose) with nothing
    else in it -- "hi, what's my order status" must NOT match this, since
    that's a real question that needs the normal order/Question Bank flow.
    Used so a bare greeting on an existing/confirmed order never gets
    mistaken for a short *acknowledgment* of the bot's last message (see
    ``_is_short_reply``'s use in ``_route_support``) or drags the order into
    a reply the client never asked about."""
    return bool(_GREETING_ONLY_RE.match(text or ""))


# A message that is ONLY punctuation ("?", "??", "...", "!") -- filler with no
# content, the same category as a bare greeting for the purpose of the varied
# welcome ladder below.
_PUNCT_ONLY_RE = re.compile(r"^\s*[?？¿!¡.،,…\-—\s]+$")


def _is_greeting_or_filler(text: str) -> bool:
    """True for a bare greeting ("hi"/"hello"/"hey") OR a content-free filler
    message ("?", "??", "...", ""). Used to give a varied, humanised welcome
    instead of repeating the same line (or handing filler to the LLM)."""
    t = (text or "").strip()
    if not t:
        return True
    return _is_plain_greeting(t) or bool(_PUNCT_ONLY_RE.match(t))


# The escalating greeting ladder: each successive greeting/filler-only turn
# gets a DIFFERENT, warmer nudge rather than the same line again (which reads
# robotic). The last entry repeats once the ladder is exhausted.
# Appended to every post-link LLM note. The model has NO way to see payment
# status (that is deterministic, via the gateway webhook/poll), so it must
# never claim to be checking it, promise to confirm it, or stall ("hold on",
# "I'll get back to you"). Live issue: a client said "i pay the payment" and
# the LLM replied "I'll check on the payment status now. Please hold on" and
# then "I'll confirm the payment and get back to you shortly" -- pure invention.
_NO_PAYMENT_STALL_NOTE = (
    " IMPORTANT: You cannot check, confirm, or verify payments and you have no "
    "payment status. NEVER say you are checking the payment, will confirm it, "
    "are notifying anyone, or ask them to 'hold on'/'wait' about payment. If "
    "they mention paying, simply say that once the payment goes through on the "
    "link it will be confirmed automatically -- do not claim to look it up."
)


_GREETING_LADDER: tuple[str, ...] = (
    "Hi, welcome! What task can I help you with today?",
    "I'm here — is there something you'd like help with?",
    "No rush! Whenever you're ready, just tell me the assignment or task you have in mind.",
    "I'll be right here — let me know the moment you'd like to get started on a task.",
)


# ── "Are you a bot?" / "am I talking to a human?" ───────────────────────
# None of the 40 Question Bank scenarios cover this, so without a dedicated
# check it falls through to Question Bank matching, doesn't clear the
# confidence threshold, and escalates as an "unanswered question" -- a
# fairly common thing for a real client to ask shouldn't trip the same
# escalation path as a genuinely unresolvable question. Checked before mode
# detection (applies the same in sales or support) and after the escalation
# checks above (an already-escalated conversation stays silent for this too,
# same as everything else).
_IDENTITY_QUESTION_RE = re.compile(
    r"\bare\s+you\s+(?:an?\s+)?(?:real\s+)?(?:bot|robot|ai|human|person|agent)\b|"
    r"\bam\s+i\s+(?:talking|chatting|speaking)\s+(?:to|with)\s+(?:an?\s+)?(?:real\s+)?"
    r"(?:bot|robot|ai|human|person|agent)\b|"
    r"\bis\s+this\s+(?:an?\s+)?(?:bot|robot|ai)\b|"
    # "what's your name" / "who are you" / "what should i call you" -- a
    # client asking who/what they're talking to is the SAME identity question
    # as "are you a bot", just phrased as a name request. Live: unmatched, it
    # fell through to mode detection, whose own LLM fallback misread it as a
    # new-service enquiry and reset a paid order's entire state (archiving
    # both existing orders) off a client asking the bot's name.
    r"\bwhat'?s?\s+(?:is\s+)?your\s+name\b|\bwho\s+are\s+you\b|"
    r"\bwhat\s+should\s+i\s+call\s+you\b|"
    # A client doesn't only *ask* -- they also insist/assert it ("i know
    # you are a bot", "you're just a bot", "you are clearly an ai"). The
    # old pattern below only matched the contracted "you're" immediately
    # followed by the bot word, so "you ARE a bot" (uncontracted) or any
    # filler word in between ("just"/"clearly"/etc.) fell through entirely
    # -- straight to the LLM, which caved with a wishy-washy non-denial
    # ("I understand your perspective!") instead of firmly reasserting the
    # same persona answer every time, no matter how many times the client
    # pushes back. The gap-tolerant match below catches the assertion
    # regardless of exact phrasing or what precedes it in the sentence.
    # "agent"/"human"/"person" are deliberately excluded from this half --
    # "you're a great agent" or "you are human" are compliments/non-issues,
    # not something to respond to with an identity denial.
    r"\b(?:you'?re|you\s+are)\b[^.!?]{0,15}\b(?:bot|robot|ai|chatbot|automated)\b",
    re.IGNORECASE,
)

DEFAULT_IDENTITY_REPLY = (
    "I'm part of the support team here to help you — how can I assist you today?"
)


def _mentions_identity_question(text: str) -> bool:
    """True for "are you a bot/human/agent", "am I talking to a real
    person", "is this a bot", "you're an AI right" etc. Deliberately
    excludes genuine human-handoff requests ("talk to a human", "speak to a
    person") -- those are ``escalation_service.detect_trigger``'s job
    (checked earlier in ``route_message``) and mean something different:
    the client wants a human to take over, not just an answer to a
    curiosity question."""
    return bool(_IDENTITY_QUESTION_RE.search(text or ""))


# ── Casual conversational small talk ("all good?", "how are you?", "what's
# up?", "hope you're doing well") ────────────────────────────────────────
# `_GREETING_ONLY_RE`/`_is_plain_greeting` above already handles a bare
# "hi"/"hello"/"good morning" opener -- this is the separate, broader class
# of wellbeing-check/casual-check-in phrasing a real client also sends
# before getting to business, which used to reach the general-sales-chat
# LLM path with nothing telling it this is small talk, not a business
# question -- producing a stiff, confused-sounding reply ("It sounds like
# you might be asking about something specific...") instead of a brief,
# warm acknowledgement. Deliberately checks *grammatical shape* (an
# unfinished-thought-style few-word check-in) via a handful of general
# patterns, not an exhaustive list of exact phrases -- new wordings in the
# same shape ("everything alright?", "hope you had a good weekend")
# shouldn't need their own keyword added by hand. Anchored to the *whole*
# message (mirrors `_GREETING_ONLY_RE`'s own anchoring) so "hi, what's my
# order status" -- a real question that happens to open with small talk --
# is correctly left alone for the normal order/Question Bank flow, not
# swallowed here.
_CASUAL_SMALLTALK_RE = re.compile(
    r"^\s*(?:"
    r"how\s+(?:are\s+you|r\s+u|are\s+u|is\s+it\s+going|'s\s+it\s+going|are\s+things)(?:\s+doing)?|"
    # "god" is a very common one-letter typo for "good" ("all god?") --
    # same typo-tolerance precedent as negotiation_service.py's "to"/"too".
    r"(?:is\s+)?(?:everything|all)\s+(?:good|god|ok(?:ay)?|well|alright|fine)|"
    r"you\s+good|"
    r"what'?s\s+up|whats\s+up|sup|"
    r"hope\s+(?:you'?re|you\s+are)\s+(?:doing\s+)?well|"
    r"hope\s+all\s+is\s+well|"
    r"hope\s+you(?:'re|\s+are)?\s+(?:had|have|having)\s+a\s+good\s+"
    r"(?:day|weekend|morning|evening)"
    r")[\s!.,?]*$",
    re.IGNORECASE,
)

DEFAULT_CASUAL_SMALLTALK_REPLY = (
    # DSS Script §1 "Out-of-Context Query Handling": "respond politely and
    # redirect to service-related assistance. Maintain a friendly,
    # professional tone without engaging in off-topic discussions."
    # The second sentence is the script's own example redirect, verbatim --
    # the previous ending ("How can I help you today?") was a generic
    # pleasantry that redirected nowhere in particular, so an off-topic
    # exchange could keep going.
    "I'm doing well, thank you for asking! I'm here to help with your "
    "academic needs. What can I assist you with today?"
)


def _mentions_casual_smalltalk(text: str) -> bool:
    """True only for a message that is *just* a wellbeing-check/casual
    check-in ("all good?", "how are you?", "what's up?") with nothing else
    in it -- same "whole message only" scoping as `_is_plain_greeting`."""
    return bool(_CASUAL_SMALLTALK_RE.match(text or ""))


# ── Illegal/unethical requests ("can you hack my university portal?") --
# a hard, reliable refusal is safety-critical enough that it should NOT
# depend on LLM discretion (unlike almost everything else in this file,
# which deliberately keeps the LLM out of scripted decisions but still lets
# it compose open-ended conversational text) -- this is the one place a
# fixed, non-LLM-composed reply is the right call even though it's a
# "general conversational" moment, not a Question Bank/negotiation script.
# Checked early, in either mode, same precedence as the identity-question/
# casual-smalltalk checks below it. Deliberately narrow (hacking/cracking
# security, plus a couple of adjacent "do something illegal for me" shapes)
# -- broad enough to catch real phrasing variety, not so broad it refuses a
# legitimate "can you help me understand cybersecurity" question.
# Deliberately scoped to unambiguous computer-crime/fraud shapes only
# (unauthorised access, credential/security bypass, identity fraud, forged
# official documents) -- NOT anything that could plausibly be a legitimate
# order for this business (this codebase's own domain already includes
# "exam"/"viva"/"presentation" as ordinary task types clients pay for, see
# ``negotiation_service.DEFAULT_TASK_TYPE_KEYWORDS`` -- refusing those would
# be refusing the business's own core service, not a safety measure).
_ILLEGAL_REQUEST_RE = re.compile(
    r"\bhack(?:ing)?\s+(?:in\s*to\s+)?(?:my|the|a|an|our|their)?\s*"
    r"(?:university|college|school|student|exam|portal|account|website|system|server|database)\b|"
    r"\b(?:bypass|crack|break\s+into)\b[^.!?]{0,20}\b(?:password|security|login|firewall|system|portal|account)\b|"
    r"\bsteal\s+(?:someone'?s?|the|a|an)?\s*(?:answers|exam|password|data|identity|account)\b|"
    r"\bimpersonat\w+\s+(?:me|someone|another\s+student)\b|"
    r"\bfake\s+(?:transcript|degree|certificate|id\b|identification)\b",
    re.IGNORECASE,
)

ILLEGAL_REQUEST_REPLY = (
    "I'm not able to help with that -- it's not something we can assist "
    "with. If there's something else I can help you with regarding your "
    "order or a new task, I'm happy to help with that instead."
)

# ─── S8 "Any situation that falls outside the defined sales script" ──────
# The script lists this as its own escalation trigger, alongside the manager
# request, aggression and payment disputes. It covers requests that are
# legitimate but simply not something this bot can transact: an in-person
# meeting, employment, a partnership, an invoice for a company, press.
#
# Distinct from `_ILLEGAL_REQUEST_RE` (which REFUSES) and from casual
# small talk (which redirects): these deserve a real human, because there is
# usually a real conversation to be had -- just not one the sales script
# covers. §1 also rules out an in-person meeting explicitly ("All services
# are handled remotely — no office visits or in-person meetings"), so that
# phrasing is included here rather than left to the LLM to improvise.
_OUT_OF_SCOPE_RE = re.compile(
    r"\b(?:visit|come\s+to|meet\s+(?:you|at)|drop\s+by|walk\s+in)\b[^.!?]{0,25}"
    r"\b(?:office|branch|campus|in\s+person|physically)\b"
    r"|\bin[- ]person\s+meeting\b"
    r"|\b(?:job|internship|vacancy|vacancies|hiring|recruit\w*|work\s+for\s+you|"
    r"join\s+your\s+team|apply\s+for\s+a\s+(?:job|position))\b"
    r"|\b(?:partnership|collaborate\s+with\s+you|reseller|affiliate\s+programme?|"
    r"become\s+an?\s+agent|franchise)\b"
    r"|\b(?:press|media|journalist|interview\s+(?:you|your\s+(?:ceo|founder)))\b"
    r"|\b(?:corporate|company)\s+(?:invoice|account|contract|tender)\b"
    r"|\b(?:investor|acquisition|buy\s+your\s+company)\b",
    re.IGNORECASE,
)

REASON_OUTSIDE_SALES_SCRIPT = "Request falls outside the defined sales script"

# S11: the client accepted instalments but wants different dates. The dates
# are a commitment against a real deadline ("All instalments must be
# completed before the actual deadline"), so a human decides -- the bot must
# not invent a revised schedule.
REASON_INSTALMENT_DATES_ADJUSTMENT = "Client asked to adjust the proposed instalment dates"

INSTALMENT_ADJUSTMENT_HOLDING_MESSAGE = (
    "Absolutely -- let me get those dates adjusted for you. I'll have a "
    "senior team member confirm the revised schedule shortly."
)

OUTSIDE_SCRIPT_HOLDING_MESSAGE = (
    "That's a bit outside what I handle day to day, but it's worth a proper "
    "conversation -- let me connect you with a senior team member who can "
    "help. If it's easier, we can also continue this over WhatsApp or set up "
    "a quick call."
)


def _mentions_out_of_scope_request(text: str) -> bool:
    """S8's "outside the defined sales script" trigger."""
    return bool(_OUT_OF_SCOPE_RE.search(text or ""))


def _mentions_illegal_request(text: str) -> bool:
    """True for "can you hack my university portal", "bypass the exam
    security", "write my exam for me", "fake transcript" etc. -- a firm,
    scripted refusal, never something the sales/negotiation flow should
    continue past."""
    return bool(_ILLEGAL_REQUEST_RE.search(text or ""))


_ORDER_STATUS_QUESTION_RE = re.compile(
    r"\b(status|progress|how(?:'s| is| are)? (?:it|my|the)|update|where (?:is|are)|"
    r"when will|how far|any news|ready yet|done yet|finished)\b",
    re.IGNORECASE,
)

# Values a CRM emits when it has no real answer. `_order_status_is_known`
# treats every one of them as "unknown", because relaying "your order is
# currently unknown" is worse than saying we're checking.
_UNKNOWN_STATUS_VALUES = {
    "", "unknown", "none", "null", "n/a", "na", "-", "tbd", "undefined", "pending_crm_sync",
}


def _asks_order_status(text: str) -> bool:
    """Whether the client is asking what state their order is in (§6.5)."""
    return bool(_ORDER_STATUS_QUESTION_RE.search(text or ""))


def _order_status_is_known(order: dict[str, Any]) -> bool:
    """Whether the order record actually carries a usable status."""
    return str(order.get("status") or "").strip().lower() not in _UNKNOWN_STATUS_VALUES


def _order_status_summary(order: dict[str, Any]) -> str:
    """Direct, non-scripted status line built from the order record itself --
    used when an order was just confirmed by a bare selection reply with no
    stashed original question to answer instead (see ``_route_support``)."""
    name = order.get("task") or order.get("service_name") or "your order"
    status = str(order.get("status") or "unknown").replace("_", " ")
    deadline = order.get("revised_deadline_date") or order.get("deadline_date")
    parts = [f"Order {order.get('id')} ({name}) is currently {status}."]
    if deadline:
        parts.append(f"Expected completion: {deadline}.")
    parts.append("Is there anything specific you'd like to know about it?")
    return " ".join(parts)


_ORDER_METADATA_QUESTION_KEYWORDS = [
    "name of this order",
    "name of the order",
    "name of that order",
    "what is the name",
    "what's the name",
    "whats the name",
    "task name",
    "service name",
    "what is this order",
    "what's this order",
    "whats this order",
    "what order is this",
    "what is the order for",
    "what's the order for",
    "what task is this",
    "what is this task",
    "what's this task",
    "what am i ordering",
    "what did i order",
]


def _asks_order_metadata(text: str) -> bool:
    """True for "what is the name of this order id" / "what task is this" /
    etc -- basic order metadata (``order["task"]``) this module already has
    on hand. None of the 40 Question Bank scenarios cover a plain factual
    lookup like this, so it would otherwise always escalate as "unanswered"
    even though it's trivially answerable -- see ``_order_status_summary``,
    which already includes the task name."""
    lowered = (text or "").lower()
    return any(keyword in lowered for keyword in _ORDER_METADATA_QUESTION_KEYWORDS)


# ─── Plain factual questions about the client's own order ──────────────
# A client who has told us their deadline, or placed an order, expects us to
# KNOW it. Live transcript: "what is my deadline" -> "Got it, thank you! I've
# made a note of that on your order." -- the generic short-reply
# acknowledgement, because the message is four words and no Question Bank
# scenario covers a factual lookup. Then "what is my assignment" got the same
# sentence again, varied by the duplicate guard into "Just to make sure I've
# got this right — got it, thank you!...". Both facts were sitting on the
# order record the whole time.
#
# Answered deterministically from that record rather than by the LLM: these
# are facts, and the one thing the bot must never do with a deadline or a
# price is improvise it.

_ORDER_FACT_DEADLINE_RE = re.compile(
    r"\b(deadline|due date|due when|delivery date|when (?:is|will|do|does|can)\b[^?]*\b"
    r"(?:due|ready|delivered|deliver|complete|completed|finish|finished|get|receive)|"
    r"by when|how long (?:until|till|before))\b",
    re.IGNORECASE,
)
# The `(?!\s*(id|number|no)\b)` guard is load-bearing: without it "what is my
# order id" matches "what is my order" and gets answered with the task.
# Every noun a client uses for the thing they ordered.
_OWN_WORK_NOUNS = (
    r"(?:order|task|assignment|project|work|thesis|dissertation|report|essay|"
    r"paper|coursework|file)"
)

_ORDER_FACT_TASK_RE = re.compile(
    r"\b(what(?:'s| is| was)?\s+my\s+(?:assignment|task|order|topic|subject|work)"
    r"(?!\s*(?:id|number|no|ref|reference)\b)|"
    r"which\s+(?:assignment|task|order)\s+(?:is|did)|what\s+(?:did|have)\s+i\s+order(?:ed)?|"
    r"what\s+am\s+i\s+ordering|remind me what|"
    # "tell me my task details" / "my order detail" / "details of my order" /
    # "tell me about my thesis". `details?` — the singular "detail" is at
    # least as common as the plural and used to fall through to the §5
    # unanswered flow, which escalated AND silenced the conversation.
    # Article optional: "tell m task details" has no "my"/"the" at all.
    r"(?:tell|show|give|share)\s+m(?:e)?\s+(?:about\s+)?(?:my\s+|the\s+)?(?:\w+\s+){0,2}details?|"
    r"(?:tell|show|give|share)\s+m(?:e)?\s+(?:about\s+)?(?:my|the)\s+" + _OWN_WORK_NOUNS + r"\b|"
    r"\b(?:my|the)\s+" + _OWN_WORK_NOUNS + r"\s+details?|"
    r"details?\s+(?:of|about|for)\s+(?:my|the|this)\s+" + _OWN_WORK_NOUNS + r")\b",
    re.IGNORECASE,
)

# Last-resort safety net: an unmatched message that is plainly ABOUT the
# client's own order. Anything reaching this point would otherwise escalate as
# an unrecognised query — handing a human a question the record already
# answers, and silencing the bot while they get to it.
_MENTIONS_OWN_WORK_RE = re.compile(
    r"\b(?:my|the|this)\s+" + _OWN_WORK_NOUNS + r"\b", re.IGNORECASE
)


def _mentions_own_work(text: str) -> bool:
    return bool(_MENTIONS_OWN_WORK_RE.search(text or ""))

# "what is my name / university / degree / nationality" -- facts the client
# gave US. Answering them from stored state is strictly better than escalating
# to a human to read the same record back.
_CLIENT_PROFILE_FIELDS: list[tuple[str, str, str]] = [
    # (attribute, question pattern, label)
    ("client_name", r"my\s+name", "name"),
    ("client_university", r"my\s+(?:university|uni|college|institution|school)", "university"),
    ("client_degree", r"my\s+(?:degree|programme|program|course|major)", "degree programme"),
    ("client_nationality", r"my\s+(?:nationality|nationalities|country)", "nationality"),
    ("referral_source", r"(?:who|how)\s+(?:referred|did i (?:hear|find))", "referral source"),
    ("order_length", r"my\s+(?:length|word count|page count|words|pages)", "length"),
]
# The interrogative test is `sales_intake.asks_about_own_field` -- ONE
# definition, deliberately shared with the correction detector that must
# reject the same messages. Two copies drifted immediately: the first version
# here matched "what's" but not the apostrophe-less "whats", which is what
# most clients type.


# Durable facts about the CLIENT, as opposed to about one order. These carry
# across conversations; anything order-shaped deliberately does not.
#
# `pending_order_task`, `order_length`, `confirmed_deadline` and every pricing
# field are excluded on purpose: a returning client's next conversation is
# usually about a DIFFERENT piece of work, and inheriting the old task would
# quote the new one against it.
_INHERITABLE_CLIENT_FIELDS = (
    "client_name",
    "client_university",
    "client_degree",
    "client_nationality",
    "client_nationality_declined",
    "referral_source",
    "referral_source_declined",
    "client_region",
    "client_type",
    "crm_client_id",
)


async def _inherit_client_profile(conversation: Conversation) -> None:
    """Carry a returning client's profile into a brand-new conversation.

    Matched on the phone number, the only identifier that survives a new
    conversation. Live transcript: a client gave their name, university and
    degree during the sale, the widget opened a fresh conversation after
    payment, and *"what is my university"* answered *"I don't have your
    university on file"* — while the answer sat on the previous conversation
    for the same number. Order questions worked throughout, because those read
    the CRM rather than the conversation.

    Only fills fields that are EMPTY here, newest source first, so anything the
    client has said in THIS conversation always wins. Runs at most once per
    conversation (``client_profile_backfilled``): a first-time client has no
    history, and re-querying for them every turn would be pure cost.
    """
    if conversation.client_profile_backfilled:
        return
    conversation.client_profile_backfilled = True

    phone = _phone_number_for(conversation)
    if not phone:
        return
    # Both spellings: rows saved before phone normalisation existed keep the
    # raw form, which is why `same_phone` exists at all.
    candidates = {normalize_phone(phone) or phone, phone}

    previous = (
        await Conversation.find(
            Conversation.product_id == conversation.product_id,
            Conversation.id != conversation.id,
        )
        .sort(-Conversation.updated_at)
        .limit(200)
        .to_list()
    )
    previous = [c for c in previous if c.client_id in candidates][:10]
    if not previous:
        return

    filled: list[str] = []
    for source in previous:
        for field in _INHERITABLE_CLIENT_FIELDS:
            if getattr(conversation, field, None) in (None, "", False) and getattr(
                source, field, None
            ) not in (None, "", False):
                setattr(conversation, field, getattr(source, field))
                filled.append(field)
        # Soft free-form facts merge rather than replace, and never overwrite
        # something this conversation already learned.
        source_facts = getattr(source, "client_facts", None)
        if isinstance(source_facts, dict) and source_facts:
            merged = dict(source_facts)
            merged.update(conversation.client_facts or {})
            conversation.client_facts = merged

    if filled:
        logger.info(
            "client_profile_inherited conversation_id={} sources={} fields={}",
            conversation.id, len(previous), sorted(set(filled)),
        )


def _answer_client_profile_question(
    conversation: Conversation, message_text: str
) -> str | None:
    """Answer "what's my university?" and friends from what the client told us.

    Escalating these to a human is absurd -- the answer is a field on the
    conversation the client themselves supplied. Requires an interrogative so a
    passing mention ("my university sent an email") isn't mistaken for a
    question, and returns ``None`` when the field is empty so the caller's
    normal ladder handles "you never told me that".
    """
    text = message_text or ""
    if not sales_intake.asks_about_own_field(text):
        return None

    # EVERY field the message asks about, not just the first. "tell me my
    # university and also my degree" answered only the university and dropped
    # the rest of the question on the floor.
    known: list[str] = []
    missing: list[str] = []
    for attr, pattern, label in _CLIENT_PROFILE_FIELDS:
        if not re.search(pattern, text, re.IGNORECASE):
            continue
        value = getattr(conversation, attr, None)
        (known if value else missing).append(
            f"{label} is {value}" if value else label
        )

    if not known and not missing:
        return None
    sentences: list[str] = []
    if known:
        sentences.append("Your " + _join_clauses(known) + ".")
    if missing:
        sentences.append(
            "I don't have your "
            + _join_clauses(missing)
            + " on file — happy to note "
            + ("them" if len(missing) > 1 else "it")
            + " down if you'd like to share."
        )
    return " ".join(sentences)


def _join_clauses(items: list[str]) -> str:
    """``a``, ``a and b``, ``a, b and c``."""
    if len(items) == 1:
        return items[0]
    return ", ".join(items[:-1]) + " and " + items[-1]
_ORDER_FACT_PRICE_RE = re.compile(
    # `how much` followed by anything up to a pay/cost word: the old pattern
    # demanded did/do/was/is immediately after, so "tell me how much i paid"
    # missed and escalated to a human.
    r"\b(how much[^?.!]{0,20}\b(?:paid|pay|cost|charged|charge|owe|is it|was it)"
    r"|what (?:did|do|have) i pay"
    r"|what(?:'s| is| was)? the (?:price|amount|total|cost)"
    r"|my (?:price|total|amount)\b"
    r"|amount (?:paid|charged)"
    # "the payment of my existing order" / "price for this assignment".
    r"|(?:payment|price|total|cost|amount) (?:of|for) (?:my|this|the)"
    r"(?: existing| current| last| previous)? \w+)",
    re.IGNORECASE,
)
_ORDER_FACT_ID_RE = re.compile(
    r"\b((?:what(?:'s| is)?|share|send|give me|tell me)\s+my\s+order\s*(?:id|number|no)|"
    r"order\s*(?:id|number)\s*(?:please|again)?\s*\??$)",
    re.IGNORECASE,
)


# "how many orders do I have", "what are my orders", "orders in my name and
# number", "list my orders". None of the 40 Question Bank scenarios covers a
# roster question, so both phrasings escalated as unanswered -- one silencing
# the conversation outright, the other landing on the generic short-reply
# acknowledgement. The client is asking us to count rows we already hold.
# The work-noun, PLURAL-OR-SINGULAR -- "how many order i have" (dropped 's')
# is at least as common typed casually as "how many orders", and there is no
# genuine ambiguity to lose: asking to enumerate/count "my order" (singular)
# is meaningless as a request for exactly one, so accepting the singular here
# costs nothing and closes a real gap (a client with 2 orders got escalated
# because "how many order i have" didn't match the plural-only original).
_ORDER_NOUNS = r"(?:orders?|assignments?|tasks?|projects?)"

_ORDER_LIST_RE = re.compile(
    rf"\b("
    rf"how\s+many\s+{_ORDER_NOUNS}|"
    rf"(?:what|which)\s+(?:are\s+)?(?:all\s+)?my\s+{_ORDER_NOUNS}|"
    rf"(?:list|show|tell me)\s+(?:me\s+)?(?:all\s+)?(?:my|the)\s+{_ORDER_NOUNS}|"
    rf"(?:all|any\s+other|other)\s+(?:of\s+)?my\s+{_ORDER_NOUNS}|"
    rf"{_ORDER_NOUNS}\s+(?:are\s+)?(?:there\s+)?(?:in|under|against)\s+my\s+(?:name|number|account)|"
    rf"do\s+i\s+have\s+(?:any\s+)?(?:other\s+)?{_ORDER_NOUNS}|"
    # "give me detail of my orders", "what is order id of my orders",
    # "deadlines of my orders" -- with more than one order now routine (a
    # client can sell/support several in one conversation), a client asks for
    # a FIELD of the plural roster at least as often as a bare count.
    rf"(?:detail|details|id|ids|status|statuses|deadline|deadlines|total|totals|"
    rf"price|prices)\w*\s+(?:of|for)\s+(?:all\s+)?my\s+{_ORDER_NOUNS}"
    rf")\b",
    re.IGNORECASE,
)


def _asks_order_list(text: str) -> bool:
    """True when the client wants their orders enumerated, not one order's detail."""
    return bool(_ORDER_LIST_RE.search(text or ""))


async def _answer_order_list_question(
    conversation: Conversation, crm_client: CrmClient
) -> str | None:
    """List every order on this client's record, with enough detail on each
    to answer "how many orders" and "give me detail of my orders" the same
    way -- a client asking either gets the full roster; there is no separate
    terser mode to keep in sync.

    Fetched fresh rather than reused from ``identify_order``: once an order is
    confirmed that call short-circuits and reports ``active_orders`` as just
    that one, so a client with three would have been told they have one.

    Capped at §3's five, with the count stated so the client knows there are
    more. ``None`` only when there is no CRM client to look up at all, which
    leaves the caller's normal ladder in charge.
    """
    if not conversation.crm_client_id:
        return None
    try:
        orders = await crm_client.get_orders(str(conversation.crm_client_id))
    except Exception as exc:  # noqa: BLE001 -- read path, never fatal
        logger.warning(
            "order_list_lookup_failed conversation_id={}: {}", conversation.id, exc
        )
        return None

    # Drop gateway-side placeholder orders before counting or listing --
    # see `order_identifier.known_client_orders`'s own docstring. Live: a
    # client with 2 real orders was told they had 4, the other 2 being bare
    # "Order" rows the gateway created independently of this module's own
    # order creation for the same settled payment.
    orders = order_identifier.known_client_orders(orders)

    if not orders:
        return (
            "I don't see any orders under this number at the moment. If you've "
            "just placed one, give it a few minutes and I'll be able to see it."
        )

    plural = "order" if len(orders) == 1 else "orders"
    lines = [f"You have {len(orders)} {plural} with us:"]
    for order in orders[: order_identifier.MAX_ORDERS_TO_LIST]:
        name = order.get("task") or order.get("service_name") or "Order"
        status = str(order.get("status") or "").replace("_", " ")
        due = order.get("revised_deadline_date") or order.get("deadline_date")
        line = f"- {order.get('id')} — {name}"
        if status and _order_status_is_known(order):
            line += f" — {status}"
        if due:
            line += f" — due {due}"
        price = order.get("price") or order.get("agreed_price")
        if price not in (None, ""):
            currency = order.get("currency") or negotiation_service.quote_currency(conversation)
            try:
                line += f" — {negotiation_service.format_money(float(price), currency)}"
            except (TypeError, ValueError):
                pass
        lines.append(line)
    if len(orders) > order_identifier.MAX_ORDERS_TO_LIST:
        lines.append(
            f"…and {len(orders) - order_identifier.MAX_ORDERS_TO_LIST} more. "
            "Tell me an Order ID if you'd like the details of a specific one."
        )
    else:
        lines.append("Which one would you like to know about?")
    return "\n".join(lines)


def _order_deadline(order: dict[str, Any]) -> str | None:
    """The date actually promised to the client: a revised deadline supersedes
    the original, which is the whole point of §7's revision flow."""
    for key in ("revised_deadline_date", "deadline_date", "deadline", "due_date"):
        value = order.get(key)
        if value not in (None, ""):
            return str(value)
    return None


def _order_details_summary(
    order: dict[str, Any],
    conversation: Conversation,
    customer_config: CustomerConfig | None = None,
) -> str:
    """Everything on file about the client's order, as a readable block.

    Shared by the explicit "tell me my task details" answer and by the
    last-resort net that catches any other unmatched question about their own
    work — both should say the same thing, and neither should escalate.
    """
    # The conversation's own `pending_order_task`/`order_length` describe
    # whichever order is CURRENTLY pinned (`conversation.order_id`) -- reading
    # them as a fallback for a DIFFERENT order (one of several shown side by
    # side via `_all_orders_detail_summary`) leaks the pinned order's own
    # values onto an unrelated one. Live: a client with 2 real orders (30
    # pages and 40 pages) was shown "40 pages" for BOTH, because the CRM
    # order dict itself didn't carry a length field and the fallback silently
    # substituted the conversation's CURRENT value regardless of which order
    # was being described.
    is_pinned_order = str(order.get("id") or "") == str(conversation.order_id or "")
    task = (
        order.get("task")
        or order.get("service_name")
        or (conversation.pending_order_task if is_pinned_order else None)
        or "your order"
    )
    parts = ["Here's what I have on your order:", f"- Task: {task}"]
    # Order record first: a returning client's NEW conversation has no
    # `order_length` of its own, so reading only the conversation dropped the
    # size from exactly the case that needs it most -- but only for the
    # PINNED order (see the note above).
    length = (
        order.get("order_length")
        or order.get("length")
        or (getattr(conversation, "order_length", None) if is_pinned_order else None)
    )
    if length:
        parts.append(f"- Length: {length}")
    deadline = _order_deadline(order)
    if deadline:
        parts.append(f"- Delivery date: {deadline}")
    status = order.get("status")
    if status and _order_status_is_known(order):
        parts.append(f"- Status: {str(status).replace('_', ' ')}")
    price = order.get("price") or order.get("agreed_price")
    if price not in (None, ""):
        currency = (
            order.get("currency")
            or negotiation_service.quote_currency(conversation)
            or getattr(customer_config, "default_currency", None)
        )
        try:
            parts.append(
                f"- Total: {negotiation_service.format_money(float(price), currency)}"
            )
        except (TypeError, ValueError):
            pass
    order_id = order.get("id") or conversation.order_id
    if order_id:
        parts.append(f"- Order ID: {order_id}")
    return "\n".join(parts)


def _all_orders_detail_summary(
    orders: list[dict[str, Any]],
    conversation: Conversation,
    customer_config: CustomerConfig | None = None,
) -> str:
    """Every known order's own detail block, back to back.

    The "tell me about my order(s)" answer once a client has more than one --
    the same reasoning `_answer_order_list_question` uses for the roster
    question applies here too: a generic question about "my order" with two
    orders on file must not silently answer about whichever happens to be
    pinned. Callers only reach this when the message did NOT itself name a
    specific order (`identify_order`'s own `matched_by_name_or_position`) --
    a message that does still gets the single-order answer.
    """
    blocks = [
        _order_details_summary(order, conversation, customer_config)
        for order in orders[: order_identifier.MAX_ORDERS_TO_LIST]
    ]
    return "\n\n".join(blocks)


def _answer_order_fact_question(
    order: dict[str, Any],
    message_text: str,
    conversation: Conversation,
    customer_config: CustomerConfig | None = None,
    *,
    all_orders: list[dict[str, Any]] | None = None,
) -> str | None:
    """Answer a factual question about the confirmed order, or ``None``.

    ``None`` means "not a factual lookup, or we don't hold that fact" -- the
    caller then continues down its existing ladder. Never guesses: a field the
    order record does not carry falls through rather than being invented, and
    the deadline question specifically prefers the ORDER's date over the
    conversation's, since the order is what the client is owed.

    ``all_orders``, when given with more than one entry, is what a "tell me
    about my order(s)" question (the TASK branch below) answers with instead
    of the single pinned ``order`` -- specific-field questions (deadline / id
    / price) still resolve to the one order, unaffected.
    """
    text = message_text or ""

    if _ORDER_FACT_DEADLINE_RE.search(text):
        deadline = _order_deadline(order) or conversation.confirmed_deadline
        if deadline:
            revised = bool(order.get("revised_deadline_date"))
            lead = "Your revised delivery date is" if revised else "Your deadline is"
            return (
                f"{lead} {deadline}. Let me know if anything about that needs to change."
            )
        return (
            "I don't have a confirmed delivery date on your order yet — our team "
            "will confirm it with you shortly."
        )

    # Checked BEFORE the task pattern -- "what is my order id" contains
    # "what is my order", so the more specific question has to win.
    if _ORDER_FACT_ID_RE.search(text):
        order_id = order.get("id") or conversation.order_id
        if order_id:
            return f"Your Order ID is {order_id}."
        return None

    if _ORDER_FACT_TASK_RE.search(text):
        task = (
            order.get("task")
            or order.get("service_name")
            or conversation.pending_order_task
        )
        if task:
            if all_orders and len(all_orders) > 1:
                return _all_orders_detail_summary(all_orders, conversation, customer_config)
            return _order_details_summary(order, conversation, customer_config)
        return None

    if _ORDER_FACT_PRICE_RE.search(text):
        price = order.get("price") or order.get("agreed_price")
        if price not in (None, ""):
            # `format_money`'s second argument is a CURRENCY STRING, not a
            # quote dict. Prefer the order's own currency (a returning client's
            # new conversation has no quote at all, so `quote_currency` is
            # None there and the amount would render as "$" for an AED order).
            currency = (
                order.get("currency")
                or negotiation_service.quote_currency(conversation)
                or getattr(customer_config, "default_currency", None)
            )
            try:
                amount = float(price)
            except (TypeError, ValueError):
                return None
            return (
                "The agreed total for this order is "
                f"{negotiation_service.format_money(amount, currency)}."
            )
        return None

    return None


def _phone_number_for(conversation: Conversation) -> str | None:
    """``client_id`` is the channel sender_id (e.g. WhatsApp phone number)
    for every channel-originated conversation (Phase 2/6/7's own convention,
    see ``channel_service.channel_get_or_create_conversation``); direct-chat
    and widget conversations have no phone number to look up in the CRM.
    (Was ``conversation.visitor_id`` pre-unified-schema; ``client_id`` is
    now the single canonical field per UNIFIED_DATABASE_SCHEMA.md.)"""
    return conversation.client_id or None


async def route_message(
    *,
    conversation: Conversation,
    message: Message,
    customer_config: CustomerConfig | None,
    ai_config: AIConfig | None,
    crm_client: CrmClient | None = None,
) -> RouteResult | None:
    if customer_config is None:
        # No product config -> no mode/support-keyword/question-bank/
        # escalation-keyword configuration to route with.
        return None

    # Scoped to this product's Engine Room bot, so every record the funnel
    # creates over there (negotiation state, instalment plan, payment, CRM
    # client/order) is tagged with it instead of landing untagged and showing
    # up under every bot's workspace. Unlinked product -> unscoped client ->
    # unchanged behaviour. This is the client threaded into every downstream
    # service (`negotiation_service`, `order_fulfillment_service`, ...), so
    # the whole conversational path inherits the scope from here.
    client = crm_client or CrmClient.for_config(customer_config)
    text = message.content or ""

    # Pricing region comes from the client's phone number, never from asking:
    # on WhatsApp the number arrives with the message, in the widget/demo it's
    # the visitor token. Backfilled on every turn (not just at creation) so
    # conversations that predate this still get a region, and left as None for
    # a non-phone visitor token so the matcher skips the region filter rather
    # than guessing.
    _ensure_client_region(conversation)

    # A returning client's durable facts (name, university, degree,
    # nationality, referral, region) live on whichever conversation first
    # captured them. A new conversation on the same number starts blank, so
    # both the profile answers and S2's "never ask twice" were scoped to a
    # single conversation rather than to the client. Inherited here, before
    # anything reads those fields.
    await _inherit_client_profile(conversation)

    # ── §1 "After-Hours": auto-reply rather than silence ────────────
    # The agent is 24/7, so this only fires during genuine platform
    # maintenance -- but §1 is explicit that a period of unavailability gets
    # an auto-reply with an expected response time, and the alternative on
    # this path is the client's message vanishing into a 503.
    if maintenance_gate.maintenance_blocks_public():
        reply = (getattr(customer_config, "unavailable_auto_reply", None) or "").strip()
        if reply:
            logger.info(
                "sales_unavailable_auto_reply conversation_id={} product_id={}",
                conversation.id, customer_config.id,
            )
            return RouteResult(verbatim_reply=reply, extra_data={"unavailable_auto_reply": True})

    # ── S2 "Manual Team Entry — Sales Rep Portal Check" ─────────────
    # Checked before the escalation gate on purpose: a rep sending a team
    # entry is very often doing so *because* the conversation was escalated
    # to them, and the whole point is that the bot picks the sale back up
    # from their entry.
    team_entry = await _handle_team_entry(
        conversation, message, customer_config=customer_config, crm_client=client
    )
    if team_entry is not None:
        return team_entry

    # ── S11 post-payment instalment follow-ups ─────────────────────────
    # "When's my next instalment due?", "give me the next/all instalment
    # link(s)". Answered deterministically from the stored schedule, in EITHER
    # mode. Checked BEFORE the escalation-silence gate on purpose: a client on
    # an instalment plan must always be able to get their remaining links even
    # if the conversation was escalated for an unrelated reason (live issue: a
    # failed post-payment app-credentials delivery escalated the conversation,
    # which then went silent and stopped handing out the 4th/5th links). Only
    # instalment-payment requests slip past the silence; everything else still
    # falls through to it below.
    instalment_followup = await _handle_instalment_followup_query(
        conversation, text, customer_config=customer_config, crm_client=client
    )
    if instalment_followup is not None:
        return instalment_followup

    # ── Escalation gate: already escalated -> stay silent ───────────
    if await escalation_service.is_conversation_escalated(conversation.id):
        return RouteResult(verbatim_reply="", silent=True)

    # ── Escalation trigger detection (checked before mode, same
    #    precedence as whatsapp_channel_service.py's existing pipeline) ──
    trigger = escalation_service.detect_trigger(
        text, extra_keywords=customer_config.escalation_keywords
    )
    if trigger is not None:
        reason, matched_signal = trigger
        try:
            await escalation_service.trigger_escalation(
                conversation=conversation,
                product_id=customer_config.id,
                reason=reason,
                trigger_text=matched_signal,
                crm_client=client,
            )
            return RouteResult(
                verbatim_reply=escalation_service.holding_message(customer_config),
                extra_data={"escalation_reason": reason},
            )
        except CrmClientError:
            # Mutation failed -- fall through to a normal reply rather than
            # going silent without Engine Room actually knowing about it
            # (crm_client.py's documented policy for this exact case).
            pass

    # ── Illegal/unethical request -- firm, scripted refusal, checked before
    # everything else conversational (identity/smalltalk) so it can never be
    # drowned out by those, and long before mode detection/sales routing so
    # it never continues into a quote/negotiation. ──────────────────────────
    if _mentions_illegal_request(text):
        return RouteResult(
            verbatim_reply=ILLEGAL_REQUEST_REPLY,
            extra_data={"illegal_request_refused": True},
        )

    # ── S8: "Any situation that falls outside the defined sales script" ──
    # A legitimate request the bot simply cannot transact (an office visit, a
    # job, a partnership, a press enquiry). Checked here, alongside the
    # illegal-request refusal, so it can't be swallowed by mode detection and
    # answered by an LLM improvising a policy nobody set. Unlike that refusal
    # this ESCALATES, because there is usually a real conversation to be had
    # -- just not one the sales script covers.
    if _mentions_out_of_scope_request(text):
        logger.info(
            "sales_stage_transition conversation_id={} product_id={} trigger=outside_sales_script "
            "to=escalated",
            conversation.id, customer_config.id,
        )
        try:
            await escalation_service.trigger_escalation(
                conversation=conversation,
                product_id=customer_config.id,
                reason=REASON_OUTSIDE_SALES_SCRIPT,
                trigger_text=text[:200],
                crm_client=client,
            )
        except CrmClientError:
            logger.warning(
                "out-of-scope escalation could not be recorded for conversation {}",
                conversation.id,
            )
        return RouteResult(
            verbatim_reply=escalation_service.holding_message(
                customer_config, default=OUTSIDE_SCRIPT_HOLDING_MESSAGE
            ),
            extra_data={"escalation_reason": REASON_OUTSIDE_SALES_SCRIPT},
        )

    # ── "Are you a bot?" -- answered directly, in either mode, using the
    # product's own configured persona script rather than risking an
    # off-topic Question Bank escalation or an LLM-hallucinated answer ──
    if _mentions_identity_question(text):
        reply = (customer_config.ai_identity_script or "").strip() or DEFAULT_IDENTITY_REPLY
        return RouteResult(verbatim_reply=reply, extra_data={"identity_question": True})

    # ── Casual small talk ("all good?", "how are you?") -- answered warmly
    # and briefly, then pivoted back to business, same reasoning as the
    # identity-question check just above (checked in either mode). ───────
    if _mentions_casual_smalltalk(text):
        # Per-product override, same pattern as the identity script just
        # above. `CustomerConfig.out_of_context_message` existed and was
        # exposed through the Admin Panel schema, but nothing ever read it --
        # so a product could configure this reply and see no effect.
        reply = (customer_config.out_of_context_message or "").strip() or DEFAULT_CASUAL_SMALLTALK_REPLY
        return RouteResult(
            verbatim_reply=reply,
            extra_data={"casual_smalltalk": True},
        )

    # ── Cancel/continue answer for an unpaid previous order (checked before
    # mode detection -- "cancel" is also a generic support keyword, so mode
    # detection would otherwise misroute it to support and this would never
    # get a chance to run; see _handle_cancel_or_continue_choice's own
    # docstring) ──
    if conversation.pending_cancel_choice == "pending":
        return await _handle_cancel_or_continue_choice(
            conversation=conversation,
            customer_config=customer_config,
            message_text=text,
            crm_client=client,
        )

    # ── TRD §4.5: "which of these uploaded projects?" ─────────────────────
    # Asked by the upload path when one turn's files turned out to describe
    # different pieces of work. Resolved BEFORE mode detection for the same
    # reason as the cancel choice above: the answer is often a bare "1" or "the
    # marketing one", which carries no mode signal of its own and would be read
    # as a support keyword or a short-reply acknowledgement. A recognised pick
    # rewrites `text` to that project's own enquiry sentence and falls through,
    # so the rest of this function -- mode, S1, `_route_sales` -- runs exactly
    # as if the client had typed it.
    if conversation.pending_document_projects:
        if conversation.pending_order_task:
            # A task is on file by some other route, so there is nothing left
            # for the picker to fill and a stray label match could only muddy
            # it. Drop it and carry on.
            conversation.pending_document_projects = None
            conversation.document_project_reasks = 0
        else:
            status, picked_text = _resolve_document_project(conversation, text)
            if status == CHOICE_PICKED:
                text = picked_text
            elif status == CHOICE_OPEN:
                return RouteResult(
                    verbatim_reply=_project_choice_reask(conversation, text),
                    extra_data={"document_project_choice": "unclear"},
                )
            elif status == CHOICE_ABANDONED:
                # Given up on after two unanswered attempts. Said explicitly
                # rather than falling through to the funnel: nothing was
                # merged, so the funnel would ask its next question about a
                # task it does not have (live: it asked for the word count of
                # nothing). The candidates stay resolvable by name.
                return RouteResult(
                    verbatim_reply=PROJECT_CHOICE_GIVE_UP_MESSAGE,
                    extra_data={"document_project_choice": "abandoned"},
                )
            # CHOICE_PASSIVE: say nothing about it, run the ordinary funnel.

    # ── Mode detection ────────────────────────────────────────────────
    previous_mode = conversation.mode  # last turn's resolved mode, before it's overwritten below
    phone_number = _phone_number_for(conversation)
    client_info = await client.find_client(phone_number) if phone_number else None
    mode_result = await mode_detector.detect_mode(
        text,
        phone_number=phone_number,
        support_keywords=customer_config.support_keywords,
        client_info=client_info,
        ai_config=ai_config,
    )
    # The client's reply to the bot's own sales-flow follow-up question
    # (e.g. "what type of task do you need help with?") often has no
    # explicit "new task"/"another order" trigger phrase of its own --
    # mode_detector evaluates fresh with no memory each call, so an existing
    # active order silently flips this back to support mid-sales-conversation.
    # Only an actually-*confirmed* payment means this sales enquiry is
    # genuinely done -- `payment_plan` alone (chosen but not yet paid, e.g.
    # picking "instalment" then changing your mind to "full") is still an
    # open, in-progress part of the same flow; treating it as "resolved"
    # here was a real bug: it let a plan-switch reply ("no, full amount")
    # get silently re-evaluated as support mode (an existing active order
    # wins by default) and fall through to an unrelated Question Bank
    # escalation instead of reaching _route_sales's own plan-switch handling.
    sales_flow_already_resolved = conversation.payment_confirmed_at is not None
    # A brief support-mode digression ("what's my order status?") mid-sales
    # is expected and already handled correctly (mentions_existing_order_
    # reference keeps that one turn in support mode below) -- but relying
    # only on "was the *immediately preceding* turn's mode sales" breaks the
    # moment that digression happens, since it correctly flips `previous_
    # mode` to support for the turn right after it. A client returning to
    # confirm an still-open quote ("i agree with the price for the
    # assignment") right after asking about their existing order would
    # otherwise fall back to support mode again and hit an unrelated
    # Question Bank escalation. An unresolved quote awaiting the client's
    # decision (`last_quoted_price` set, no `payment_method` chosen yet) is
    # just as strong a signal that this message is still part of the same
    # open sales enquiry as the previous turn's mode was.
    open_sales_quote_pending = (
        conversation.last_quoted_price is not None and conversation.payment_method is None
    )
    if (
        mode_result.mode == mode_detector.SUPPORT
        and mode_result.reason == "active_order_exists"
        and (previous_mode == mode_detector.SALES or open_sales_quote_pending)
        and not sales_flow_already_resolved
        and not mode_detector.mentions_existing_order_reference(text)
    ):
        mode_result = replace(mode_result, mode=mode_detector.SALES, reason="continued_sales_enquiry")
    # TRD §4.2.4 schema parity: last-known mode, display/audit only -- mode
    # is still evaluated fresh above on every call, never read back from here.
    conversation.mode = mode_result.mode
    # Needed later at payment-confirmation time to create a CRM order without
    # a redundant find_client round trip -- keep the last known-good value if
    # this lookup found nothing (a transient CRM miss shouldn't erase it).
    if mode_result.client_id:
        conversation.crm_client_id = mode_result.client_id
    # Snapshotted BEFORE `_ensure_client_type`, which resolves `client_type`
    # from this turn's CRM lookup -- read afterwards it is never None for
    # exactly the clients whose "yes" this needs to catch, and the branch
    # below silently never fires.
    _s1_answer_outstanding = (
        conversation.client_type_asked and conversation.client_type is None
    )
    # S1: new vs recurring must be known before any price is quoted. Steps 1-2
    # of the script's identification ladder (phone number / CRM login) are
    # exactly what the lookup above resolved.
    await _resolve_authenticated_identity(conversation, crm_client=client)
    _ensure_client_type(conversation, client_info)

    # ── "What do you have on file for me?" — answerable in EITHER mode ────
    # The client is asking us to read back something they told us: their name,
    # university, degree, nationality, referral source, length. Answered here,
    # before the mode split, because the question is equally natural mid-sale
    # and post-order, and because the sales path's own correction detector used
    # to mistake it for a restatement -- "whats my university" was stored AS
    # the university, re-quoted against, and escalated for manual pricing.
    profile_reply = _answer_client_profile_question(conversation, text)
    if profile_reply is not None:
        logger.info(
            "answered_client_profile conversation_id={} mode={}",
            conversation.id, mode_result.mode,
        )
        return RouteResult(
            verbatim_reply=profile_reply,
            extra_data={"answered_from_client_profile": True},
        )

    # ── "How much did I pay?" on an order that is already PAID ────────────
    # This one collides head-on with the sales funnel: `detect_price_query`
    # sees "how much i pay" and reads it as a request to be quoted, so the bot
    # asked the client how many pages their (already delivered, already paid
    # for) assignment was, then asked for a deadline, then escalated. Three
    # attempts, three wrong answers — while the amount sat on the confirmed
    # order it had recited correctly moments earlier.
    #
    # Deliberately narrow: only when this conversation has a CONFIRMED PAYMENT
    # and an order id. Mid-negotiation "how much?" is a live price question and
    # must keep going to the sales path, which is why this cannot simply move
    # the price detector earlier.
    if (
        conversation.payment_confirmed_at is not None
        and conversation.order_id
        and _ORDER_FACT_PRICE_RE.search(text)
    ):
        paid_reply = _answer_order_fact_question(
            conversation.confirmed_order_snapshot or {},
            text,
            conversation,
            customer_config,
        )
        if paid_reply is not None:
            logger.info(
                "answered_paid_amount conversation_id={} order_id={}",
                conversation.id, conversation.order_id,
            )
            return RouteResult(
                verbatim_reply=paid_reply,
                extra_data={"answered_from_order_record": True},
            )

    # ── S1's own answer, across the mode boundary ─────────────────────────
    # The bot asked "Have you placed an order with us before?" from the SALES
    # funnel, but the answer routes on its own merits: "yes" from a client who
    # HAS orders makes `detect_mode` pick SUPPORT, so `_route_sales` never ran
    # and the reply was swallowed by the generic short-message acknowledgement
    # ("I've made a note of that on your order" -- about nothing). A question
    # the bot asked must be consumed by the code that asked it, whatever mode
    # the answer happens to look like.
    if _s1_answer_outstanding and _detect_prior_order_answer(text) == "yes":
        conversation.client_type = "recurring"
        logger.info(
            "sales_client_type conversation_id={} type=recurring source=client_confirmed",
            conversation.id,
        )
        return await _handle_prior_order_lookup(
            conversation, crm_client=client, active_orders=mode_result.active_orders or None
        )

    # ── S1 "yes" -> §3 order selection, across the mode boundary ──────────
    # The bot asked "which of these orders?" from inside the SALES funnel, but
    # the answer is a support-mode order selection, and mode detection would
    # otherwise route a bare "ORD-2002" or "I don't remember" back to sales and
    # lose the question. Force support so `identify_order` — which already
    # matches an Order ID, lists on "I don't know", and re-asks otherwise —
    # handles the reply, reusing §3's ladder rather than duplicating it.
    #
    # A reply naming a NEW task cancels the selection instead: §2's "new
    # service enquiry takes priority over support mode, even if the client has
    # existing orders" applies just as much to a client mid-selection, and
    # trapping them in an order picker they have moved on from is exactly the
    # kind of dead end this whole branch exists to remove.
    if conversation.pending_prior_order_lookup:
        # Answered once a DIFFERENT order is pinned than when the question was
        # asked. S1 asks with nothing pinned (`pending_order_selection_from`
        # empty), so any confirmed order settles it, exactly as before; the
        # support-side re-list asks with one already pinned, where "an order is
        # confirmed" was true from the start and cleared the picker before the
        # client's answer could reach it.
        _pinned_now = str((conversation.confirmed_order_snapshot or {}).get("id") or "")
        if _pinned_now and _pinned_now != (conversation.pending_order_selection_from or ""):
            conversation.pending_prior_order_lookup = False
            conversation.pending_order_selection_from = None
        elif mode_detector.mentions_new_service(text) or negotiation_service.detect_task_with_topic(text):
            conversation.pending_prior_order_lookup = False
            conversation.pending_order_selection_from = None
            mode_result = replace(
                mode_result, mode=mode_detector.SALES, reason="new_task_during_order_selection"
            )
            logger.info(
                "prior_order_selection_cancelled conversation_id={} reason=new_task",
                conversation.id,
            )
        else:
            mode_result = replace(
                mode_result, mode=mode_detector.SUPPORT, reason="prior_order_selection"
            )
            conversation.mode = mode_result.mode

    if mode_result.mode == mode_detector.SUPPORT:
        support_result = await _route_support(
            conversation=conversation,
            customer_config=customer_config,
            ai_config=ai_config,
            message_text=text,
            mode_result=mode_result,
            crm_client=client,
        )
        # Scenario: "client mixes support and sales in one message" (e.g.
        # "What's the status of ORD-1001? Also I need another assignment.")
        # -- mode detection can only route the whole message to ONE branch
        # (support wins here since an Order ID was mentioned), so the sales
        # half would otherwise be silently dropped. Bridge it instead: keep
        # the real support answer verbatim (never overwritten/reworded) and
        # append a short, generic pivot, plus opportunistically remember the
        # new-task text so the very next sales turn already has it on hand.
        if (
            support_result.verbatim_reply
            and not support_result.silent
            and mode_detector.mentions_new_service(text)
        ):
            support_result = replace(
                support_result,
                verbatim_reply=(
                    support_result.verbatim_reply
                    + "\n\nAlso, I saw you mentioned a new task -- happy to "
                    "help with that too. Could you tell me a bit more about "
                    "what you need?"
                ),
            )
            if conversation.pending_order_task is None:
                _set_task_text(conversation, text)
        # `identify_order` confirms the order in place, so the selection
        # question is answered and must stop forcing support mode -- but only
        # when the order it confirmed is a DIFFERENT one than was pinned when
        # the question was asked. Re-listing for a client with two orders asks
        # while one is already pinned, and clearing on its mere presence would
        # close the question before their answer arrived.
        _pinned_after = str((conversation.confirmed_order_snapshot or {}).get("id") or "")
        if _pinned_after and _pinned_after != (
            conversation.pending_order_selection_from or ""
        ):
            conversation.pending_prior_order_lookup = False
            conversation.pending_order_selection_from = None
        return support_result

    return await _route_sales(
        conversation=conversation,
        customer_config=customer_config,
        message_text=text,
        crm_client=client,
        ai_config=ai_config,
        mode_reason=mode_result.reason,
    )


async def _answer_without_order(
    conversation: Conversation,
    message_text: str,
    *,
    customer_config: CustomerConfig,
    ai_config: AIConfig | None,
    crm_client: CrmClient,
) -> RouteResult | None:
    """Answer a scenario that declares it needs no Order ID (TRD §4.8.2).

    Returns ``None`` for everything else -- an unmatched message, a
    low-confidence match, or a scenario that DOES need an order -- so the
    caller falls through to the ordinary identification prompt. That default
    is the safe one: a scenario answered against the wrong order is worse
    than one extra "which order?" question.

    Escalating scenarios are deliberately excluded: `escalate_to_team_lead`
    and the unanswered-question flow both want the order context if one can
    be established, and the caller's ladder already handles them.
    """
    result = await question_bank_service.match_scenario(
        product_id=customer_config.id,
        message_text=message_text,
        ai_config=ai_config,
        confidence_threshold=customer_config.question_bank_confidence_threshold,
    )
    if not result.matched or result.escalate or result.order_id_required:
        return None

    reply_text, unresolved = order_placeholders.scrub_unresolved(
        resolve_placeholders(result.bot_response)
    )
    if unresolved:
        # A scenario claiming not to need an order, whose response then
        # references order data, is a configuration error worth surfacing --
        # the client still gets a clean sentence (scrub_unresolved guarantees
        # that), but somebody should fix the scenario.
        logger.warning(
            "question_bank_no_order_scenario_needs_order_data conversation_id={} "
            "scenario={} tokens={}",
            conversation.id, result.scenario_number, unresolved,
        )
    logger.info(
        "question_bank_answered_without_order conversation_id={} scenario={}",
        conversation.id, result.scenario_number,
    )
    return RouteResult(
        verbatim_reply=reply_text,
        extra_data={
            "question_bank_scenario_number": result.scenario_number,
            "action_type": result.action_type,
            "answered_without_order": True,
        },
    )


async def _route_support(
    *,
    conversation: Conversation,
    customer_config: CustomerConfig,
    ai_config: AIConfig | None,
    message_text: str,
    mode_result: mode_detector.ModeDetectionResult,
    crm_client: CrmClient,
) -> RouteResult:
    # A bare "hi"/"hello" must get a greeting back, never an "please share
    # your Order ID" prompt -- even when the client resolves to a support-mode
    # record with active orders. The client hasn't asked about an order yet,
    # so running order identification (which would otherwise ask them to pick
    # one, or hand over their Order ID) on a greeting is wrong. This mirrors
    # the same greeting short-circuit that already existed further down for an
    # *already-confirmed* order; it just needs to run before identify_order so
    # a not-yet-identified order never triggers the Order-ID ask on a greeting.
    if _is_plain_greeting(message_text) and conversation.confirmed_order_snapshot is None:
        return RouteResult(
            verbatim_reply="Hi! How can I help you today?",
            extra_data={"greeting_only": True},
        )

    order_result = await order_identifier.identify_order(
        conversation=conversation,
        client_id=mode_result.client_id,
        message_text=message_text,
        crm_client=crm_client,
        active_orders=mode_result.active_orders,
    )
    if order_result.status != order_identifier.STATUS_CONFIRMED:
        # TRD §4.8.2 `order_id_required`: some scenarios genuinely don't need
        # an order ("what are your working hours?", "how do I reset my
        # password?"). Asking such a client to pick an order first is a dead
        # end for a question the bank can already answer, so try the bank
        # BEFORE giving up on identification and answer directly when the
        # matched scenario says no order is needed.
        #
        # The ordering is forced: identification runs first everywhere else
        # because most scenarios resolve `[Order Status]`-style tokens against
        # a specific order, and matching first for everything would answer
        # order-specific questions against whichever order happened to be
        # confirmed. This is the narrow exception, gated on the scenario's own
        # declared flag, and it never touches a scenario that does need one.
        no_order_reply = await _answer_without_order(
            conversation,
            message_text,
            customer_config=customer_config,
            ai_config=ai_config,
            crm_client=crm_client,
        )
        if no_order_reply is not None:
            return no_order_reply
        # Remember the client's real question (if this looks like one, not
        # just another attempted order-id guess) so that once the order gets
        # confirmed from a bare selection reply below, Question Bank can
        # match against what they actually asked instead of the literal
        # order-id text that resolved the disambiguation.
        if conversation.pending_support_query is None and _looks_like_real_question(message_text):
            conversation.pending_support_query = message_text[:500]
        # The ANSWER to "which of these orders?" has to come back to support,
        # and it usually carries no support signal of its own -- an Order ID, or
        # "the marketing one". With an active order on file, mode detection
        # sends such a reply to SALES (its last-resort classifier reads
        # "marketing" as a new enquiry), where it hit the post-link fall-through
        # and the client's selection was never consumed. `route_message`
        # already bridges exactly this for S1's own order picker; the same flag
        # marks this one open, and a reply naming a genuinely new task still
        # cancels it there.
        if order_result.status in (
            order_identifier.STATUS_ASK_WHICH_ORDER,
            order_identifier.STATUS_ASK_ORDER_ID,
        ):
            conversation.pending_prior_order_lookup = True
            conversation.pending_order_selection_from = str(
                (conversation.confirmed_order_snapshot or {}).get("id") or ""
            )
        return RouteResult(verbatim_reply=order_result.message or "")

    order = order_result.order or {}

    # A plain "hi"/"hello" from a client with a resolved order should get a
    # plain greeting back, not an order status dump or a "noted on your
    # order" acknowledgment -- the client didn't ask about their order, so
    # don't bring it up unprompted (Support Bot Script has no scenario for
    # "client just said hi"; without this, `_is_short_reply` below treats any
    # short message as an ack of the bot's last message, and a fresh order
    # auto-confirmation treats it as the thing to summarize about instead).
    if not order_result.newly_confirmed_from_selection and _is_plain_greeting(message_text):
        return RouteResult(
            verbatim_reply="Hi! How can I help you today?",
            extra_data={"greeting_only": True},
        )

    qbs_result: question_bank_service.QuestionBankMatchResult | None = None
    if order_result.newly_confirmed_from_selection:
        if conversation.pending_support_query:
            candidate = await question_bank_service.match_scenario(
                product_id=customer_config.id,
                message_text=conversation.pending_support_query,
                ai_config=ai_config,
                confidence_threshold=customer_config.question_bank_confidence_threshold,
            )
            if candidate.matched and not candidate.escalate:
                qbs_result = candidate
        conversation.pending_support_query = None
        if qbs_result is None:
            return RouteResult(
                verbatim_reply=_order_status_summary(order),
                extra_data={"order_selected": order.get("id")},
            )
    else:
        conversation.pending_support_query = None
        qbs_result = await question_bank_service.match_scenario(
            product_id=customer_config.id,
            message_text=message_text,
            ai_config=ai_config,
            confidence_threshold=customer_config.question_bank_confidence_threshold,
        )

    # §6.5: "If order status is unclear or missing -> bot escalates to Team
    # Lead." Three conditions, and the third is what stops this trampling a
    # good answer: the client must be ASKING about status, the record must not
    # carry one, AND the reply must actually depend on it — either no scenario
    # matched (so §5 would escalate anyway, and this gives the human a far more
    # useful reason than "unrecognised query"), or the matched scenario quotes
    # `[Order Status]` and so cannot be answered honestly.
    #
    # A scenario that addresses the question WITHOUT naming the status — the
    # seeded delay scenario, say, which apologises and promises a revised date
    # — is left to answer. Replacing it with "let me check with the team"
    # would be strictly less informative.
    _status_dependent_reply = (
        not qbs_result.matched
        or "[order status]" in (qbs_result.bot_response or "").lower()
    )
    if (
        _asks_order_status(message_text)
        and not _order_status_is_known(order)
        and _status_dependent_reply
    ):
        logger.info(
            "order_status_unknown conversation_id={} order_id={} status={!r}",
            conversation.id, order.get("id"), order.get("status"),
        )
        try:
            await escalation_service.trigger_escalation(
                conversation=conversation,
                product_id=customer_config.id,
                reason=escalation_service.REASON_ORDER_STATUS_UNKNOWN,
                trigger_text=message_text,
                crm_client=crm_client,
            )
        except CrmClientError:
            pass
        return RouteResult(
            verbatim_reply=(
                "Let me check the latest on this with the team and come back to "
                "you shortly."
            ),
            extra_data={"order_status_unknown": True, "order_id": order.get("id")},
        )

    grade_status = grade_service.classify_grade(
        order.get("grade"),
        failure_threshold=customer_config.grade_failure_threshold,
        low_threshold=customer_config.grade_low_threshold,
    )
    reply_text = resolve_placeholders(
        qbs_result.bot_response,
        order=order,
        grade_status=grade_status,
        instalment=_next_instalment(conversation),
    )
    # A Question Bank response is sent verbatim, so a token whose backing CRM
    # field is empty used to go out as-is -- live: "Your updated file will be
    # ready by [Revised Date]." §7.6 has an exact answer for that case, and
    # nothing should ever ship raw brackets regardless.
    reply_text, _unresolved = order_placeholders.scrub_unresolved(reply_text)
    if _unresolved:
        logger.info(
            "question_bank_unresolved_placeholders conversation_id={} order_id={} tokens={}",
            conversation.id, order.get("id"), _unresolved,
        )
        if order_placeholders.mentions_revised_deadline(_unresolved):
            # §7.6 "...and triggers team notification". A notification, NOT a
            # handover: the bot has just promised the client an answer and
            # keeps talking, the same shape priority marking (§9) uses.
            try:
                await escalation_service.trigger_escalation(
                    conversation=conversation,
                    product_id=customer_config.id,
                    reason=escalation_service.REASON_REVISED_DEADLINE_MISSING,
                    trigger_text=message_text,
                    crm_client=crm_client,
                    # The bot has just promised the client an answer and
                    # keeps talking -- silencing it here is the opposite of
                    # what §7.6 asks for.
                    notify_only=True,
                )
            except CrmClientError:
                # The client-facing half already degraded correctly; failing
                # the whole turn over the notification would be worse.
                logger.warning(
                    "revised_deadline_notification_failed conversation_id={}", conversation.id,
                )

    # Independent priority-marking check -- not gated on the Question Bank
    # match, since a client can ask for priority handling in the same
    # message as (or separately from) whatever scenario matches.
    priority_reason = priority_marking.detect_priority_request(message_text)
    if priority_reason and order.get("id"):
        try:
            await priority_marking.mark_priority(
                conversation=conversation,
                product_id=customer_config.id,
                order_id=str(order["id"]),
                reason=priority_reason,
                crm_client=crm_client,
            )
        except CrmClientError:
            pass  # best-effort side effect; never block the reply on it

    # §8 File Sharing (Phase 1): the bot cannot send files, so a request for
    # one gets the scripted promise plus a CRM note and a team notification.
    # Checked BEFORE the unanswered-question escalation below, because "please
    # send me my file" is a request the script has an exact answer for -- the
    # Question Bank has no scenario for it, so it would otherwise be escalated
    # as an unrecognised query and the client would be told a human will look
    # into it rather than that their file is on its way.
    if (
        getattr(customer_config, "feature_file_sharing_enabled", True)
        and file_sharing_service.detect_file_sharing_request(message_text)
    ):
        reply = await file_sharing_service.request_file_sharing(
            conversation=conversation,
            customer_config=customer_config,
            order_id=str(order["id"]) if order.get("id") else None,
            message_text=message_text,
            crm_client=crm_client,
        )
        return RouteResult(
            verbatim_reply=reply,
            extra_data={"file_sharing_requested": True, "order_id": order.get("id")},
        )

    # A plain factual question about the client's own order -- deadline, task,
    # price, Order ID. Checked before the gratitude/short-reply/escalation
    # ladder below, because all three of those swallow it: "what is my
    # deadline" is four words, so `_is_short_reply` turned it into "Got it,
    # thank you! I've made a note of that on your order." while the answer sat
    # on the order record. Only when the Question Bank has nothing (`escalate`)
    # -- a configured scenario always wins.
    if qbs_result.escalate:
        # Checked FIRST: "what are my orders" is a roster question, and the
        # single-order handlers below would answer it about whichever order
        # happens to be confirmed — which is exactly the wrong answer to
        # "how many do I have".
        fact_reply = None
        if _asks_order_list(message_text):
            fact_reply = await _answer_order_list_question(conversation, crm_client)
        # A generic "tell me about my order(s)" with MORE than one on file
        # answers with all of them -- but only when this turn didn't itself
        # name a specific one (`matched_by_name_or_position`); a client who
        # just said "the marketing one" gets that order, not both.
        _multi_orders = (
            order_result.active_orders
            if not order_result.matched_by_name_or_position
            and len(order_result.active_orders) > 1
            else None
        )
        if fact_reply is None:
            fact_reply = _answer_client_profile_question(
                conversation, message_text
            ) or _answer_order_fact_question(
                order, message_text, conversation, customer_config,
                all_orders=_multi_orders,
            )
        # Last resort before the §5 escalation: the message is plainly about
        # the client's own order and no handler above recognised the exact
        # phrasing. Showing them the record beats handing a human a question it
        # already answers — and beats the silence an escalation imposes. Only
        # reached when the Question Bank matched nothing, so a configured
        # scenario is never overridden.
        #
        # `_mentions_own_work` needs "my"/"the"/"this order" -- a client who
        # names their order INSTEAD of using a possessive ("tell me about
        # Strategic Management assignment order detail") says none of those,
        # and multi-word task names blow past its sibling `_ORDER_FACT_TASK_RE`
        # too (that regex caps the words before "detail(s)" at two). Live: that
        # exact message escalated with a generic holding line, immediately
        # after `identify_order` had ALREADY correctly re-focused onto that
        # order by its name (proof the pinned order changed, not a guess) --
        # `matched_by_name_or_position` is that same code-level determination,
        # reused here so the fallback doesn't need its own second regex to
        # recognise a message the router already understood.
        if fact_reply is None and order.get("id") and (
            _mentions_own_work(message_text) or order_result.matched_by_name_or_position
        ):
            logger.info(
                "order_question_answered_from_record conversation_id={} order_id={} text={!r}",
                conversation.id, order.get("id"), message_text[:80],
            )
            fact_reply = (
                _all_orders_detail_summary(order_result.active_orders, conversation, customer_config)
                if _multi_orders is not None
                else _order_details_summary(order, conversation, customer_config)
            )
        if fact_reply is not None:
            logger.info(
                "answered_order_fact conversation_id={} order_id={}",
                conversation.id, order.get("id"),
            )
            return RouteResult(
                verbatim_reply=fact_reply,
                extra_data={"answered_from_order_record": True},
            )

    if qbs_result.escalate and _asks_order_metadata(message_text):
        return RouteResult(
            verbatim_reply=_order_status_summary(order),
            extra_data={"answered_from_order_record": True},
        )

    # Checked before the generic short-reply acknowledgement below: "Thanks"
    # and "no thanks" both used to fall into it and get the same fabricated
    # "I've made a note of that on your order" -- twice in a row. Two distinct
    # honest replies instead, and the closing one doesn't re-ask "anything
    # else?" right after the client said no.
    _gratitude_kind = _detect_gratitude_or_closing(message_text)
    if qbs_result.escalate and _gratitude_kind == "gratitude":
        return RouteResult(
            verbatim_reply=(
                "You're welcome! We'll keep you posted on your order. "
                "Is there anything else I can help you with?"
            ),
            extra_data={"gratitude_reply": True},
        )
    if qbs_result.escalate and _gratitude_kind == "closing":
        return RouteResult(
            verbatim_reply=(
                "Alright — thanks for reaching out! We'll update you as soon as "
                "there's progress on your order. Have a great day!"
            ),
            extra_data={"closing_reply": True},
        )

    if qbs_result.escalate and _is_short_reply(message_text):
        return RouteResult(
            verbatim_reply=(
                "Got it, thank you! I've made a note of that on your order. "
                "Is there anything else I can help you with?"
            ),
            extra_data={"acknowledged_short_reply": True},
        )

    # A content-free filler turn ("???", "?", "...") is not an unanswerable
    # QUESTION -- it's a confused or impatient client with nothing concrete
    # yet, and escalating a full human hand-over (which silences the WHOLE
    # conversation until released) over bare punctuation is wildly
    # disproportionate. Checked in the same spot as `_is_short_reply` just
    # above, for the same reason -- and separately from it, because
    # `_is_short_reply`'s word count is 0 for pure punctuation (`0 < 0` is
    # False), so "???" fell through that check too and reached the escalation
    # below on every single such turn. Reuses `_is_greeting_or_filler`, the
    # same detector the sales-mode greeting ladder already uses for exactly
    # this class of message.
    if qbs_result.escalate and _is_greeting_or_filler(message_text):
        return RouteResult(
            verbatim_reply="I'm here — what would you like to know about your order?",
            extra_data={"support_filler_reply": True},
        )

    if qbs_result.escalate:
        reason = (
            escalation_service.REASON_UNRESOLVED_QUESTION
            if not qbs_result.matched
            else REASON_QUESTION_BANK_ESCALATION_TEMPLATE.format(number=qbs_result.scenario_number)
        )
        try:
            await escalation_service.trigger_escalation(
                conversation=conversation,
                product_id=customer_config.id,
                reason=reason,
                trigger_text=message_text,
                crm_client=crm_client,
            )
        except CrmClientError:
            pass
        return RouteResult(
            verbatim_reply=reply_text,
            extra_data={"question_bank_scenario_number": qbs_result.scenario_number},
        )

    # §4 action type "Trigger sales bot" -- "Bot switches to sales mode and
    # initiates a new order flow in the same conversation". The fifth action
    # type was defined and validated but nothing executed it, so a scenario
    # configured with it sent its response and stopped, leaving the client on
    # an invitation the bot never followed up.
    #
    # The scenario's own `bot_response` is still what the client is told (§4:
    # it is the "exact message the bot sends"); the ACTION is the mode switch
    # plus clearing the confirmed order, so the next turn runs the sales funnel
    # for a NEW task instead of answering about the old one. Nothing about the
    # sales funnel itself is invoked here -- it is entered on the next message,
    # which is what "initiates a new order flow" means when the client has not
    # yet said what they want.
    if (
        qbs_result.matched
        and qbs_result.action_type == question_bank_service.ACTION_TRIGGER_SALES_BOT
    ):
        conversation.mode = mode_detector.SALES
        # The old order must stop scoping the conversation, or §3's
        # already-confirmed short-circuit answers every later sales turn about
        # it. The order itself is untouched in the CRM -- this only detaches
        # this conversation from it.
        conversation.order_id = None
        conversation.confirmed_order_snapshot = None
        conversation.pending_support_query = None
        logger.info(
            "question_bank_trigger_sales_bot conversation_id={} scenario={}",
            conversation.id, qbs_result.scenario_number,
        )
        return RouteResult(
            verbatim_reply=reply_text,
            extra_data={
                "question_bank_scenario_number": qbs_result.scenario_number,
                "action_type": qbs_result.action_type,
                "switched_to_sales": True,
            },
        )

    # §7.3/§7.4/§7.9: client feedback is not a generic comment. It belongs in
    # the order's Feedback section AND moves the order to the "Feedback"
    # status -- Engine Room's `POST /order/{id}/feedback` does both in one call
    # (contract confirmed 29 Jul 2026), which is why there is no follow-up
    # status write here: issuing one would race their own.
    #
    # Keyed on the scenario's CATEGORY and deliberately NOT on its action type.
    # §7.9 is "all feedback logged in CRM — no exceptions", and a team that
    # configures a feedback scenario as `response_only` (a perfectly reasonable
    # thing to do — the reply needs no CRM read) was previously the exception:
    # the client's feedback was acknowledged and then dropped on the floor.
    # §7.11: every round is logged separately, so this fires per message and is
    # never deduplicated.
    if (
        qbs_result.matched
        and order.get("id")
        and question_bank_service.is_feedback_category(qbs_result.category)
    ):
        try:
            await crm_client.log_feedback(
                str(order["id"]),
                feedback=message_text[:2000],
                client_id=conversation.crm_client_id,
            )
            logger.info(
                "feedback_logged conversation_id={} order_id={} scenario={} action={}",
                conversation.id, order["id"], qbs_result.scenario_number,
                qbs_result.action_type,
            )
        except CrmClientError as exc:
            # A failure here is worth a real log line rather than the silent
            # `pass` the generic-comment path uses: the client has just been
            # told their comments will be addressed.
            logger.error(
                "feedback_log_failed conversation_id={} order_id={}: {}",
                conversation.id, order["id"], exc,
            )
    elif (
        qbs_result.matched
        and qbs_result.action_type == question_bank_service.ACTION_CRM_ACTION_REQUIRED
        and order.get("id")
    ):
        try:
            await crm_client.add_order_comment(
                str(order["id"]),
                text=f"Question Bank scenario #{qbs_result.scenario_number}: {message_text[:200]}",
            )
        except CrmClientError:
            pass

    return RouteResult(
        verbatim_reply=reply_text,
        extra_data={
            "question_bank_scenario_number": qbs_result.scenario_number,
            "action_type": qbs_result.action_type,
        },
    )


def _effective_total(conversation: Conversation) -> float:
    """The amount actually owed right now -- ``Conversation.negotiated_price``
    (populated by ``negotiation_service.advance_negotiation_for_conversation``
    whenever Engine Room's ``/negotiation/advance`` response includes one --
    i.e. whenever a real objection/negotiation round has actually happened)
    if set, else the plain opening quote total. A client who agrees to the
    very first price with no objection never negotiates anything, so
    ``negotiated_price`` stays ``None`` and the opening quote is correctly
    still the final amount. Callers only invoke this once
    ``conversation.last_quoted_price`` is already known to be set.

    Delegates to ``negotiation_service.effective_total`` -- the single
    shared implementation also used by ``order_fulfillment_service.
    confirm_payment_and_create_order`` for the CRM order's own price (see
    that function's docstring for the bug this fixed: the order record used
    to be created with the plain opening quote even after a negotiated
    discount)."""
    return negotiation_service.effective_total(conversation)


def _default_payment_method(customer_config: CustomerConfig | None) -> str:
    """S5: the gateway whose link is sent FIRST, unprompted.

    The bot never asks which gateway the client wants -- it sends this one.
    **Stripe by default, on business instruction** (the PDF says Meezan; see
    ``CustomerConfig.default_payment_method`` for the deviation note). The
    hardcoded fallback here matches that document default so the two can
    never disagree about which value means "unconfigured".
    """
    return getattr(customer_config, "default_payment_method", None) or "stripe"


def _fallback_payment_method(customer_config: CustomerConfig | None) -> str:
    """S5: the SECOND gateway, offered only when the client refuses the
    default or reports a problem with it -- never as a choice up front.
    Meezan by default (see :func:`_default_payment_method`)."""
    return getattr(customer_config, "fallback_payment_method", None) or "meezan"


def _apply_price_breakdown(
    conversation: Conversation, net: float, customer_config: CustomerConfig | None
) -> negotiation_service.PriceBreakdown:
    """Compute and PERSIST the S3 VAT/transaction-fee breakdown for a final
    agreed price.

    Stored on the conversation (not recomputed on demand) because the
    percentages are admin-editable: a client who asks "what am I paying
    again?" a week later must be answered with the numbers they were actually
    charged, not with today's VAT rate applied to yesterday's price.
    """
    breakdown = negotiation_service.breakdown_for(conversation, net, customer_config)
    conversation.vat_amount = breakdown.vat
    conversation.transaction_fee_amount = breakdown.fee
    conversation.gross_amount = breakdown.gross
    return breakdown


# The backend's create-link response holds the checkout URL under a field
# whose exact name can vary. Read the actual gateway checkout URL first (the
# one that "just works"), then Engine Room's hosted page, then generic keys --
# so a proper link is used whenever the backend returns one, instead of only
# ever reading ``payment_link``.
_PAYMENT_LINK_RESPONSE_KEYS = (
    "checkout_url", "payment_url", "provider_url", "hosted_url", "checkout_link",
    "payment_link", "url", "link", "redirect_url",
)


def _extract_payment_link(response: dict[str, Any] | None) -> str | None:
    """The payment URL out of the create-link response, tolerant of the field
    name. Returns the first value that looks like an ``http(s)`` URL, or
    ``None`` (which the caller degrades to the payment-failure handler)."""
    if not isinstance(response, dict):
        return None
    for key in _PAYMENT_LINK_RESPONSE_KEYS:
        value = response.get(key)
        if isinstance(value, str) and value.strip().lower().startswith("http"):
            return value.strip()
    return None


async def _resolve_direct_payment_link(url: str) -> str:
    """Follow Engine Room's ``.../payments/{id}/open`` redirect to the FINAL
    gateway checkout URL (e.g. ``https://buy.stripe.com/...``) and return that,
    so the client gets the direct payment page instead of the redirect endpoint
    (which, in the demo, sits behind an ngrok interstitial warning).

    Only swaps when the redirect actually left the backend's host -- a genuine
    gateway URL. Degrades to the original ``url`` on any failure/timeout (a
    working redirect link is better than none). The ``ngrok-skip-browser-
    warning`` header stops ngrok's free tier from serving its interstitial in
    place of the redirect; it is harmless against a real domain."""
    if not url:
        return url
    try:
        from urllib.parse import urlparse

        import httpx

        async with httpx.AsyncClient(follow_redirects=True, timeout=10.0) as client:
            resp = await client.get(url, headers={"ngrok-skip-browser-warning": "true"})
        final = str(resp.url)
        if final and urlparse(final).netloc and urlparse(final).netloc != urlparse(url).netloc:
            return final
    except Exception:  # noqa: BLE001 -- resolution is best-effort
        logger.warning("could not resolve direct payment link for {}", url)
    return url


async def _resolved_payment_link(response: dict[str, Any] | None) -> str | None:
    """Extract the link from the create-link response and resolve it to the
    direct gateway checkout URL. ``None`` when the response carries no usable
    link (caller degrades to the payment-failure handler)."""
    url = _extract_payment_link(response)
    if not url:
        return None
    return await _resolve_direct_payment_link(url)


async def _handle_payment_claim(
    conversation: Conversation,
    message_text: str,
    *,
    customer_config: CustomerConfig,
    crm_client: CrmClient,
) -> RouteResult | None:
    """The client says they've PAID ("i paid", "payment done"). NEVER confirm
    on the client's word -- the false-confirmation bug was exactly this: the
    LLM, told a client had paid, invented "your payment is confirmed" without
    anyone checking. This verifies the REAL gateway status via the same
    idempotent path the webhook/poller use, and:

    * already confirmed (a webhook/poll beat us here) -> re-state the
      confirmation from stored state;
    * gateway says settled -> create the order and confirm (once);
    * gateway says NOT settled -> tell the client honestly that the payment
      hasn't come through yet. However many times they insist, each insistence
      re-checks and answers truthfully -- it never fabricates a confirmation.

    Returns ``None`` (fall through) when there is no payment to check against
    or the message isn't a payment claim."""
    if not conversation.payment_id:
        return None
    if not (
        negotiation_service.detect_payment_claim(message_text)
        or negotiation_service.detect_payment_status_query(message_text)
    ):
        return None

    from app.services import payment_polling_service, payment_confirmation
    from app.services import order_fulfillment_service

    # Already confirmed elsewhere (webhook / poll): re-affirm, don't re-create.
    if conversation.payment_confirmed_at is not None and conversation.order_id:
        return RouteResult(
            verbatim_reply=payment_confirmation.compose_confirmation(conversation),
            extra_data={"payment_already_confirmed": True},
        )

    settled = await payment_polling_service.check_once(conversation, crm_client=crm_client)
    if settled is None:
        # Not paid (or status unreadable) -> the honest answer, never a
        # fabricated confirmation. Re-checked on every insistence.
        logger.info(
            "payment_claim_unconfirmed conversation_id={} payment_id={}",
            conversation.id, conversation.payment_id,
        )
        return RouteResult(
            verbatim_reply=(
                "I've just checked and your payment hasn't come through on our side "
                "yet. Please complete it using the link, and I'll confirm here the "
                "moment it lands. If you've only just paid, give it a minute to register."
            ),
            extra_data={"payment_not_received": True},
        )

    # Genuinely settled -> create the order and confirm (idempotent).
    try:
        await order_fulfillment_service.confirm_payment_and_create_order(
            conversation=conversation, product_id=customer_config.id, crm_client=crm_client,
        )
    except Exception as exc:  # noqa: BLE001
        logger.error(
            "payment_claim confirm failed conversation_id={}: {}", conversation.id, exc,
        )
        return RouteResult(
            verbatim_reply=(
                "Your payment has come through — I'm just finalising your order and "
                "will share the Order ID with you shortly."
            ),
            extra_data={"payment_confirm_pending": True},
        )
    return RouteResult(
        verbatim_reply=payment_confirmation.compose_confirmation(
            conversation,
            amount=settled.get("amount"),
            instalment_number=settled.get("instalment_number"),
            receipt_url=settled.get("receipt_url"),
        ),
        extra_data={"payment_confirmed_via_claim": True},
    )


async def _generate_payment_link(
    conversation: Conversation,
    *,
    crm_client: CrmClient,
    method: str,
    customer_config: CustomerConfig | None = None,
) -> RouteResult | None:
    """Full-payment path -- one link for the whole total.

    S3/S5: the breakdown (agreed price + 5% VAT + 4% transaction fee) is
    SHOWN so the client can reconcile the total against the price they
    negotiated -- but **the link is minted for the NET agreed price**.

    This is a live double-charge bug, not a preference. The gateway applies
    VAT and the transaction fee itself at checkout, so a link issued for the
    gross amount gets taxed a second time: an agreed AED 1,200 was quoted at
    AED 1,308 gross, the link was minted for 1,308, and Stripe presented
    **AED 1,425.72** -- the client is shown one number and charged another,
    9% higher, at the exact moment they are trying to pay.

    So the two numbers have different jobs and must not be conflated:
    ``breakdown.gross`` is what the client is TOLD (and what
    ``payment_link_amount`` records, since that is what they agreed to pay in
    total), while ``breakdown.net`` is what the link is issued FOR. With
    VAT/fees unconfigured the two are equal and this is byte-identical to
    the previous behaviour.
    """
    net = _effective_total(conversation)
    # The plan decision is being (re)made right now, so every artifact built
    # on the previous one (old link, old instalment schedule/plan id) is
    # already invalid -- discard BEFORE the CRM call, so even a failed
    # regeneration can't leave a stale link where the LLM state block (or a
    # "where's the link?" turn) could re-serve it.
    sales_state.invalidate_downstream(conversation, "payment_plan")
    breakdown = _apply_price_breakdown(conversation, net, customer_config)
    try:
        link_response = await crm_client.create_payment_link(
            order_id=payment_reference_for(conversation),
            # NET, not gross -- the gateway adds VAT + fee itself. See the
            # docstring: issuing for the gross taxed the client twice.
            amount=breakdown.net,
            payment_method=method,
            client_id=conversation.crm_client_id,
            client_name=conversation.client_name,
            client_phone=conversation.client_phone,
        )
    except CrmClientError:
        return None  # degrade to a normal AI reply rather than erroring the turn
    conversation.payment_method = method
    conversation.payment_plan = "full"
    payment_link = await _resolved_payment_link(link_response)
    if not payment_link:
        # The backend returned no usable URL (e.g. all providers failed / the
        # link was queued for retry). Don't send a broken/empty link -- degrade
        # to the payment-failure handler (script line + escalation).
        logger.warning(
            "payment link missing from create-link response for conversation {} "
            "(keys={})", conversation.id,
            list(link_response.keys()) if isinstance(link_response, dict) else type(link_response).__name__,
        )
        return None
    # See _generate_instalment_plan: stored so the link can be re-sent from
    # state rather than regenerated (a second CRM call would mint a new link)
    # or, worse, invented by the LLM.
    conversation.payment_link = payment_link
    # NET is what the link is minted for and what the client is shown -- VAT +
    # the transaction fee are added by the gateway at checkout, not baked into
    # the amount (same net/gross rule as the instalment path). "Where's my
    # link?" re-serves this stored amount, so it must match what was shown.
    conversation.payment_link_amount = breakdown.net
    conversation.payment_link_issued_at = datetime.now(timezone.utc)
    # `F6`: Engine Room keys payment status by ITS OWN payment id, not by our
    # QUOTE- reference, so without keeping this there is nothing to poll and
    # the webhook is the only way a payment can ever be noticed.
    conversation.payment_id = link_response.get("payment_id") or link_response.get("id")
    # `F6`: start the backstop. A dropped webhook is otherwise completely
    # silent -- the client paid and nothing ever happened, with no error
    # anywhere to notice. No-op when Engine Room returned no payment id.
    payment_polling_service.start_polling(conversation, product_id=customer_config.id)
    validity = negotiation_service.offer_validity_sentence(customer_config)
    return RouteResult(
        verbatim_reply=(
            f"Great, that's confirmed! Your total is "
            f"{_money(conversation, breakdown.net)} (VAT and the transaction fee "
            f"are added at checkout), paying via "
            f"{negotiation_service.payment_method_label(method)}. {validity} "
            f"Here's your secure payment link: {payment_link}\n"
            "Once payment is confirmed we'll get started right away."
        ),
        extra_data={
            "payment_link": payment_link,
            "quoted_amount": breakdown.gross,
            "net_amount": breakdown.net,
            "vat_amount": breakdown.vat,
            "transaction_fee_amount": breakdown.fee,
            "payment_method": method,
        },
    )


def _instalment_plan_id_from(plan_response: dict[str, Any] | None) -> str | None:
    """The plan id out of ``POST /instalments/create``'s response.
    ``InstalmentPlanResponse.id`` is the real backend's field;
    ``plan_id``/``instalment_plan_id`` are accepted as aliases so the mock
    contract (``tests/mocks/engine_room.py``, which returns neither) and any
    later field rename degrade to ``None`` rather than raising."""
    if not isinstance(plan_response, dict):
        return None
    for key in ("id", "plan_id", "instalment_plan_id"):
        value = plan_response.get(key)
        if value:
            return str(value)
    return None


def _instalment_link_fields(plan_id: str | None, instalment_number: int) -> dict[str, Any]:
    """The instalment linkage kwargs for ``crm_client.create_payment_link``.

    Every code path that links ANY instalment (not just #1) must go through
    this so the real plan id and the correct 1-based number are always
    threaded through together -- a payment flagged ``is_instalment=True``
    with no plan id can't be matched to a schedule row, so it would be no
    better than the bug this fixes while looking like it works. Without a
    plan id this returns ``{}``: the link is still issued, just as an
    ordinary payment (today's behaviour), instead of a mislabelled one."""
    if not plan_id:
        logger.warning(
            "instalment payment link for instalment #{} has no plan id -- Engine Room "
            "will not be able to mark the instalment paid",
            instalment_number,
        )
        return {}
    return {
        "is_instalment": True,
        "instalment_plan_id": plan_id,
        "instalment_number": instalment_number,
    }


async def _generate_instalment_plan(
    conversation: Conversation,
    *,
    crm_client: CrmClient,
    method: str,
    customer_config: CustomerConfig | None = None,
) -> RouteResult | None:
    """Instalment path (ARCHITECTURE.md §3.1's ``POST /instalments/create``
    row) -- registers a schedule with Engine Room, then links only the first
    instalment.

    S11: the number of instalments is decided by the ORDER TYPE, not by
    asking the client to pick a number -- DBA month-wise up to 5 (chapter-wise
    exactly 4), MBA monthly up to 3, a single assignment exactly 2 (50/50).
    S12 module bundles split across the assignment count instead. S3's VAT and
    transaction fee apply to the total before it is divided, so the
    instalments always add up to what the client actually owes.
    """
    net_total = _effective_total(conversation)
    count = negotiation_service.instalment_count_for(
        conversation.order_type,
        customer_config,
        schedule_kind=conversation.instalment_schedule_kind,
        assignment_count=conversation.module_assignment_count,
    )
    # Prefer the schedule already SHOWN to the client (from
    # /instalments/calculate, or its local fallback), so the confirmation's
    # dates match the proposal exactly -- inventing a second, differently-dated
    # schedule here is what would let the "proposed" and "confirmed" dates
    # diverge. Build fresh only when there was no proposal (e.g. a plan switch
    # that never went through the propose step).
    proposed = conversation.pending_instalment_schedule
    if proposed:
        schedule = [dict(row) for row in proposed]
    else:
        schedule = negotiation_service.build_instalment_schedule(
            net_total, count=count,
            **_instalment_schedule_bounds(conversation, customer_config),
        )
    conversation.pending_instalment_schedule = None
    # Each instalment amount IS the net agreed-price share (VAT + fee are added
    # by the gateway at checkout), so the link is minted for exactly the amount
    # shown -- shown, saved, linked and confirmed are all the same number.
    first_amount = round(float(schedule[0]["amount"]), 2)
    order_ref = payment_reference_for(conversation)
    # Same as _generate_payment_link: the plan decision changed, so the old
    # payment artifacts (a full-amount link included -- the live transcript
    # where a client who switched to instalments was re-served, and paid,
    # the stale full-amount link) are invalid from this moment, regardless
    # of whether the regeneration below succeeds.
    sales_state.invalidate_downstream(conversation, "payment_plan")
    # IDENTICAL params to the /calculate preview -- the single source of truth
    # so Engine Room saves exactly the plan the client was shown and agreed to
    # (backend bug a4e6b5fe: save had hardcoded single_assignment/split).
    plan_params = _instalment_plan_params(conversation, customer_config, total_amount=net_total)
    chapter_dates = None
    if plan_params["plan_type"] == "chapter_wise":
        # Reuse the (server-computed) dates already shown -- never invent them.
        chapter_dates = [str(item["due_date"]) for item in schedule if item.get("due_date")]
    try:
        plan_response = await crm_client.create_instalment_plan(
            order_id=order_ref,
            schedule=schedule,  # flat-mock only; the real backend computes its own
            chapter_delivery_dates=chapter_dates,
            client_id=conversation.crm_client_id,
            **plan_params,
        )
        # The plan id (InstalmentPlanResponse.id) has to reach every payment
        # link for an instalment: Engine Room only marks a schedule row paid
        # when the settled Payment carries is_instalment + instalment_plan_id
        # + instalment_number. This response used to be discarded, so
        # chat-originated instalments stayed "pending" forever even after the
        # payment itself succeeded (admin-panel-generated ones were fine --
        # they always sent the three fields).
        plan_id = _instalment_plan_id_from(plan_response)
        first = schedule[0]
        link_response = await crm_client.create_payment_link(
            order_id=order_ref,
            # The instalment amount already IS net (VAT + fee added at checkout).
            amount=first_amount,
            payment_method=method,
            client_id=conversation.crm_client_id,
            client_name=conversation.client_name,
            client_phone=conversation.client_phone,
            **_instalment_link_fields(plan_id, 1),
        )
    except CrmClientError as exc:
        # Safety net: Engine Room enforces the urgent-order threshold on
        # /instalments/create too. If our own check was stale, honour the
        # server's 400 by falling back to full payment (never surface the raw
        # error to the client).
        if _is_urgent_order_rejection(exc):
            return await _urgent_full_payment_only(
                conversation, customer_config=customer_config, crm_client=crm_client
            )
        return None  # degrade to a normal AI reply rather than erroring the turn
    conversation.payment_method = method
    conversation.payment_plan = "instalment"
    # Persisted so a link for instalment 2..N (whenever one is generated --
    # today only #1 is auto-linked here) can be tied back to the SAME plan
    # instead of re-deriving or, worse, omitting it.
    conversation.instalment_plan_id = plan_id
    # Read back at payment-confirmation time (engine_room_bridge.py) so the
    # "instalment 1 of N" confirmation message doesn't have to guess/re-derive
    # the schedule length.
    conversation.payment_plan_instalment_count = len(schedule)
    # Persist the schedule exactly as quoted, so a later "when's my next
    # instalment due?" answers from these dates instead of a recomputed
    # (and therefore shifted) schedule -- see Conversation.payment_plan_schedule.
    conversation.payment_plan_schedule = list(schedule)
    payment_link = await _resolved_payment_link(link_response)
    # Persist the link + the amount it was issued FOR (the first instalment,
    # not the total) so "where's my link?" can be answered from stored state
    # instead of an LLM inventing one. Set after the try block so a
    # CrmClientError never leaves a stale link behind.
    conversation.payment_link = payment_link
    conversation.payment_link_amount = first["amount"]
    conversation.payment_link_issued_at = datetime.now(timezone.utc)
    conversation.payment_id = link_response.get("payment_id") or link_response.get("id")
    payment_polling_service.start_polling(conversation, product_id=customer_config.id)
    schedule_lines = "\n".join(
        f"- {_money(conversation, item['amount'])} due {item['due_date']}" for item in schedule
    )
    return RouteResult(
        verbatim_reply=(
            f"Great, that's confirmed! Your total is "
            f"{_money(conversation, net_total)} (VAT and the transaction fee are "
            f"added at checkout), split into "
            f"{len(schedule)} instalments, paying via {negotiation_service.payment_method_label(method)}:\n"
            f"{schedule_lines}\n"
            f"Here's your secure payment link for the first instalment "
            f"({_money(conversation, first['amount'])}): {payment_link}\n"
            "Once payment is confirmed we'll get started right away."
        ),
        extra_data={
            "payment_link": payment_link,
            "net_amount": net_total,
            "first_instalment_amount": first_amount,
            "payment_method": method,
            "instalment_schedule": schedule,
            "order_type": conversation.order_type,
        },
    )


async def _handle_cancel_or_continue_choice(
    *,
    conversation: Conversation,
    customer_config: CustomerConfig,
    message_text: str,
    crm_client: CrmClient,
) -> RouteResult | None:
    """Client already answered the "you have an unpaid order on file --
    continue with that one, or cancel it and start the new one?" question
    (``_route_sales``'s Step 0.5) -> parse and act."""
    choice = negotiation_service.detect_cancel_or_continue_choice(message_text)
    if choice is None:
        return RouteResult(
            verbatim_reply=(
                "Sorry, I didn't quite catch that — would you like to "
                "continue with your previous order, or cancel it and "
                "start the new one?"
            ),
        )
    conversation.pending_cancel_choice = None
    if choice == "continue":
        if conversation.payment_plan == "instalment":
            return await _generate_instalment_plan(
                conversation,
                crm_client=crm_client,
                method=conversation.payment_method,
                customer_config=customer_config,
            )
        return await _generate_payment_link(
            conversation,
            crm_client=crm_client,
            method=conversation.payment_method,
            customer_config=customer_config,
        )
    new_task_text = conversation.pending_new_task_text
    conversation.pending_new_task_text = None
    # The old order's task is cancelled outright -- discard the task itself
    # (include_self) and everything priced/built on it: quote, negotiation
    # round (so _negotiation_round_happened can't fire early for the new
    # cycle and _effective_total can't carry the OLD task's negotiated price
    # into the new opening quote), gateway/plan, schedule, link. The
    # confirmed deadline survives, as before -- it is the client's date, not
    # the task's.
    sales_state.invalidate_downstream(conversation, "task", include_self=True)
    if new_task_text:
        # Client explicitly cancelled the old order and named a new task.
        return await _fetch_and_reply_quote(
            conversation, customer_config=customer_config, task_text=new_task_text,
            crm_client=crm_client, new_task=True,
        )
    return RouteResult(
        verbatim_reply="No problem, that order is cancelled. What type of task do you need help with instead?",
    )


def _archive_completed_order(conversation: Conversation) -> dict[str, Any] | None:
    """Move the finished order onto ``completed_orders``. Returns the entry.

    Called immediately before ``sales_state.start_new_order_cycle``, which
    clears the fields this reads — this is the last moment the conversation can
    still see the order it just sold. Idempotent on the order id, so a client
    who says "I have another task" twice does not archive it twice.
    """
    if not conversation.order_id:
        return None
    archived = list(conversation.completed_orders or [])
    if any(str(item.get("order_id")) == str(conversation.order_id) for item in archived):
        return None
    snapshot = conversation.confirmed_order_snapshot or {}
    entry: dict[str, Any] = {
        "order_id": conversation.order_id,
        # The task as SOLD, which is what the client will name it by ("the
        # marketing one"). Falls back to the CRM's own label.
        "task": conversation.pending_order_task or snapshot.get("task") or snapshot.get("task_name"),
        "length": conversation.order_length,
        "deadline": conversation.confirmed_deadline,
        "deadline_iso": conversation.confirmed_deadline_iso,
        # The order's TOTAL, never `payment_link_amount` as the primary
        # source: for an instalment plan that field holds only the FIRST
        # instalment's share (both pipelines overwrite it to `first_amount`/
        # `first["amount"]` when the plan is confirmed), so an order listing
        # was showing e.g. AED 450 for a fully-paid AED 900 instalment
        # order. `negotiated_price` -- what `effective_total` reads -- is
        # always the real total in both plan types: full payment sets it to
        # the same net amount as the link, and instalment confirmation sets
        # it to `total_amount`, never the per-instalment figure. Falls back
        # to `payment_link_amount` only when there is no quote on file at
        # all, which should not happen for a genuinely paid order.
        "amount": (
            negotiation_service.effective_total(conversation)
            if conversation.last_quoted_price is not None
            else conversation.payment_link_amount
        ),
        "currency": (conversation.last_quoted_price or {}).get("currency")
        if isinstance(conversation.last_quoted_price, dict)
        else None,
        "confirmed_at": conversation.payment_confirmed_at.isoformat()
        if conversation.payment_confirmed_at
        else None,
        "snapshot": snapshot or None,
    }
    archived.append(entry)
    conversation.completed_orders = archived
    logger.info(
        "sales_order_archived conversation_id={} order_id={} task={!r} total_archived={}",
        conversation.id, entry["order_id"], entry["task"], len(archived),
    )
    return entry


# `order_identifier._task_name_tokens` is tuned for matching a CLEAN, catalogued
# CRM task_name against a client's utterance ("the marketing one"). The names
# `_mentions_a_known_order` compares against can be much messier free text --
# `pending_order_task` is whatever early capture merged together before a
# quote ever ran, not a validated task_name -- so ordinary English function
# words leak through as if they were part of the task's identity. Live: a
# badly-merged "assignment, its a DBA thesis" left "its" as a "known order
# token", which then collided with the UNRELATED word "its" at the front of
# "its Marketing Assignment" and blocked the new-order flow from ever
# starting. This set is deliberately broader than `order_identifier`'s own --
# it would over-reject a few genuine CRM task names as "too generic to
# identify anything" (acceptable here: the cost of a miss is one extra
# question, the cost of a false hit is the corruption the caller exists to
# prevent).
_KNOWN_ORDER_MATCH_STOPWORDS = frozenset({
    "its", "it's", "have", "has", "had", "want", "wants", "wanted", "well",
    "was", "were", "been", "being", "also", "too", "very", "just", "really",
    "some", "any", "new", "old", "same", "other", "another", "get", "got",
    "need", "needed", "like", "would", "should", "could", "you", "your",
    "yours", "them", "they", "their", "she", "her", "him", "his", "our",
    "ours", "can", "will", "shall", "let", "lets", "let's", "doing", "done",
    "make", "made", "give", "given", "as", "well", "too", "add", "added",
})


def _known_order_tokens(text: str) -> set[str]:
    from app.services.order_identifier import _TASK_NAME_STOPWORDS, _WORD_RE

    stop = _TASK_NAME_STOPWORDS | _KNOWN_ORDER_MATCH_STOPWORDS
    return {
        word.lower()
        for word in _WORD_RE.findall(text or "")
        if len(word) > 2 and word.lower() not in stop
    }


def _mentions_a_known_order(conversation: Conversation, message_text: str) -> bool:
    """Does this message's wording overlap a task name the client ALREADY has
    on file — the currently open order, or one already archived this
    conversation?

    Deterministic and checked before anything that could act on "this looks
    like a new task" (see the call site's own comment for the live incident
    this exists to prevent).
    """
    said = _known_order_tokens(message_text)
    if not said:
        return False
    names: list[str] = []
    snapshot = conversation.confirmed_order_snapshot or {}
    if snapshot.get("task"):
        names.append(str(snapshot["task"]))
    if conversation.pending_order_task:
        names.append(conversation.pending_order_task)
    for entry in conversation.completed_orders or []:
        if entry.get("task"):
            names.append(str(entry["task"]))
    return any(_known_order_tokens(name) & said for name in names)


async def _wants_another_order(
    conversation: Conversation,
    message_text: str,
    *,
    ai_config: AIConfig | None,
    mode_reason: str = "",
) -> bool:
    """Is this message asking for MORE work, rather than about the order already placed?

    Any reference to the existing order is ruled out FIRST: "when will my
    assignment be ready?" and "can you also do a thesis?" both name work, and
    only one of them is a new sale. Starting a new cycle on a support question
    would discard the order the client was asking about, so the asymmetry is
    deliberate — a missed new-order signal costs one turn, a false one loses
    their order's state.

    Then the existing deterministic detectors, and only if they all miss does
    ``mode_detector.classify_new_service_intent`` decide — the same
    "LLM classifies, code decides" fallback the mode split itself uses, and the
    reason no new phrase list is added here. It is reached only when the
    message names a task type at all, so an ordinary "thanks" never costs a
    call.
    """
    if mode_detector.mentions_existing_order_reference(message_text):
        return False
    if negotiation_service.detect_price_recap_question(message_text):
        return False

    # Deterministic, keyword-backed signals win UNCONDITIONALLY, even when the
    # message also happens to overlap a known order's name -- a client
    # ordering a SECOND task of the SAME TYPE as one they already have ("i
    # have another marketing assignment task", their first order also being a
    # marketing assignment) legitimately shares a word with it, and that must
    # never suppress an explicit "another"/"new" statement. Live: exactly this
    # message was blocked by the known-order guard below (checked BEFORE this
    # branch, in an earlier version) and fell into the generic
    # merge-into-the-existing-task path instead of starting a genuinely new
    # order.
    if (
        mode_detector.mentions_new_service(message_text)
        or negotiation_service.detect_task_with_topic(message_text)
        or negotiation_service.detect_task_topic_given(message_text)
        or negotiation_service.detect_other_service(message_text)
        or negotiation_service.detect_module_bundle_request(message_text)
    ):
        return True

    # Below this point the ONLY possible evidence for "new order" is an LLM
    # classification (mode detection's own fallback, or this function's own
    # below) -- and neither may be trusted for something this destructive
    # unless the message at least contains a real task-type word. Live: mode
    # detection's own fallback misread the bare question "whats your name" as
    # a new-service enquiry (`REASON_NEW_SERVICE_LLM`), and the shortcut just
    # below used to trust that verdict UNCONDITIONALLY -- archiving BOTH of
    # the client's existing paid orders and resetting the whole funnel off a
    # client asking the bot's own name. This is the exact same cheap,
    # deterministic anchor `classify_new_service_intent` below is already
    # gated on; the LLM-fallback shortcut must never skip it just because the
    # verdict came from a DIFFERENT call.
    if not _mentions_task_type_word(message_text):
        return False

    # A message that overlaps a task name the client already has is much more
    # likely to be about THAT order than a new one, so it wins here. See
    # `_mentions_a_known_order`'s own docstring for the live incident (a
    # stray leaked word) this also has to tolerate.
    if _mentions_a_known_order(conversation, message_text):
        return False

    # Mode detection may have asked the model this exact question already this
    # turn (that is how the message reached the sales path at all) -- take its
    # answer rather than paying for the same classification twice.
    if mode_reason == mode_detector.REASON_NEW_SERVICE_LLM:
        return True
    return await mode_detector.classify_new_service_intent(
        message_text, ai_config=ai_config
    )


# What the bot asks when a returning client wants another piece of work. Their
# name/university/degree are already on file (S2: never ask twice), so this is
# the only question needed to restart the ladder — the task, then its length,
# then the deadline gate, then the quote, exactly as for the first order.
NEW_ORDER_TASK_QUESTION = (
    "Of course — happy to take on another one. What's the new task? Just the "
    "subject and the type of work is enough (for example: \"Marketing "
    "assignment on consumer behaviour\")."
)


async def _handle_new_order_after_completion(
    conversation: Conversation,
    message_text: str,
    *,
    customer_config: CustomerConfig,
    ai_config: AIConfig | None,
    mode_reason: str = "",
) -> RouteResult | None:
    """A client with a PAID order asking for another piece of work.

    Archives the finished order, resets the funnel to the start of the task
    ladder (``sales_state.start_new_order_cycle``) and then either asks what
    the new task is, or — when the message already named it — falls through so
    the ordinary flow prices it. No parallel ladder: after this the turn is
    indistinguishable from a first-time client who has already answered S1/S2.

    Returns ``None`` when this is not that situation, or when the reset is done
    and the caller should carry on with the normal flow.
    """
    if conversation.payment_confirmed_at is None or not conversation.order_id:
        return None
    # `_wants_another_order` is where the real decision lives, including the
    # "does this message overlap a KNOWN order's name" guard (see its own
    # docstring) that stops a lower-confidence LLM classification alone from
    # destructively resetting a paid order's state -- checked there, not here,
    # specifically so it can be OUTRANKED by a deterministic "another"/"new"
    # signal in the same message rather than shadowing it (a client ordering a
    # second task of the SAME type as one they already have will always share
    # a word with it).
    if not await _wants_another_order(
        conversation, message_text, ai_config=ai_config, mode_reason=mode_reason
    ):
        return None

    # Does the message already say what the new work IS? If so there is
    # nothing to ask -- reset and let the normal quote path handle it.
    names_the_task = _task_text_is_quotable(message_text) and not _task_text_lacks_topic(
        message_text, client_name=conversation.client_name
    )

    _archive_completed_order(conversation)
    sales_state.start_new_order_cycle(conversation)
    logger.info(
        "sales_stage_transition conversation_id={} product_id={} "
        "trigger=new_order_after_completion from=S9 to=S1 names_task={}",
        conversation.id, customer_config.id, names_the_task,
    )

    if names_the_task:
        _set_task_text(conversation, message_text[:200])
        # Fall through: the task ladder (subject/length -> deadline -> quote)
        # picks it up from here like any other stated task.
        return None

    # Nothing to price yet. Open the task-description gate so the answer is
    # handled deterministically by `_handle_task_description_gate`, which then
    # chains into the length question and the deadline gate.
    conversation.pending_task_description = True
    conversation.task_clarification_asked = True
    return RouteResult(
        verbatim_reply=NEW_ORDER_TASK_QUESTION,
        extra_data={"new_order_after_completion": True},
    )


async def _escalate_unpriceable_task(
    conversation: Conversation,
    *,
    customer_config: CustomerConfig,
    task_text: str,
    crm_client: CrmClient,
) -> RouteResult | None:
    """S3's "unpriceable task -> human, not a guess" branch (Backend TRD
    §4.1.2 "if task not in table -> escalate"). Called when ``GET
    /pricing/quote`` either raised ``CrmClientError`` (Engine Room
    unreachable/rejected the call) or returned a generic fallback band
    (``negotiation_service.quote_is_unpriceable`` -- the mock's own stand-in
    for "task not in the real pricing table", see
    ``scripts/mock_pricing_engine.py``'s docstring). The bot must not quote a
    number in either case and must not fall through to the LLM (the
    documented cause of the "here's the pricing info, take a look!"
    hallucination) -- holding message + a real escalation instead. Neither
    ``pending_order_task`` nor ``confirmed_deadline`` are touched, so once a
    human releases the conversation (``POST /bot/mode/force-support``) it
    resumes with the same task/deadline on record rather than restarting or
    re-asking; nothing here invents a price on the human's behalf either."""
    logger.info(
        "sales_stage_transition conversation_id={} product_id={} trigger=unpriceable_task from=S3 to=escalated",
        conversation.id, customer_config.id,
    )
    try:
        await escalation_service.trigger_escalation(
            conversation=conversation,
            product_id=customer_config.id,
            reason=REASON_TASK_NOT_PRICEABLE,
            trigger_text=task_text[:200],
            crm_client=crm_client,
        )
    except CrmClientError:
        # Engine Room is unreachable, so the escalation couldn't be recorded
        # either. Do NOT degrade to the LLM here: this function's whole
        # purpose is that the bot must not fall through to a model that will
        # improvise about pricing (observed live as "I'll show you the
        # price... just a moment!" -- a promise nothing was going to keep).
        # Reply deterministically instead, without claiming a hand-over that
        # never actually got logged.
        logger.warning(
            "unpriceable-task escalation could not be recorded for conversation {} "
            "(Engine Room unreachable) -- returning pricing-unavailable reply",
            conversation.id,
        )
        return RouteResult(
            verbatim_reply=PRICING_UNAVAILABLE_HOLDING_MESSAGE,
            extra_data={"pricing_unavailable": True, "escalation_recorded": False},
        )
    return RouteResult(
        verbatim_reply=escalation_service.holding_message(
            customer_config, default=TASK_NOT_PRICEABLE_HOLDING_MESSAGE
        ),
        extra_data={"escalation_reason": REASON_TASK_NOT_PRICEABLE},
    )


# S2: only a message from the TEAM may carry a team entry. A client typing
# the same pipe-delimited string must be treated as ordinary chat -- it sets
# pricing inputs, so honouring it from the client side would let them choose
# their own university/degree (and therefore their own price band) by
# formatting a sentence a particular way.
#
# `Message.role` is the authority: "USER" is the client (`sender` derives to
# "client"); OPERATOR/SYSTEM are internal. See mongo/documents/message.py.
_TEAM_ENTRY_ROLES = {"OPERATOR", "SYSTEM"}


def _store_portal_credentials(conversation: Conversation, message_text: str) -> None:
    """S2 Scenario B / `C15`: keep the credentials the client shared, encrypted.

    Decision **D-6**, resolved: this module DOES store them, because the
    alternative is worse. The lookup is done by a human (BRD §04(d) puts
    automated portal login in the experimental tier), and that human needs
    the credentials -- without them they have to ask the client for the same
    thing a second time, which is precisely the re-asking the script forbids,
    on the most sensitive value in the whole conversation.

    Three rules, none of them optional:

    - **Encrypted at rest, or not stored at all.** With no
      ``secrets_encryption_key`` configured, ``encrypt_value`` returns the
      plaintext unchanged -- so this checks ``encryption_enabled()`` first
      and stores NOTHING when it is off, rather than silently writing a
      password in clear. Failing closed costs one human round trip; failing
      open puts credentials in a database backup forever.
    - **Never logged.** The log line records that credentials arrived and
      their length, never a character of them.
    - **Never echoed.** Nothing reads this field back into a reply; it is
      read only by an operator, through ``read_portal_credentials``.
    """
    if not field_encryption.encryption_enabled():
        logger.warning(
            "portal_credentials conversation_id={} received but NOT stored: "
            "secrets_encryption_key is unset (refusing to store in plaintext)",
            conversation.id,
        )
        return
    stripped = (message_text or "").strip()
    if not stripped:
        return
    conversation.portal_credentials_encrypted = field_encryption.encrypt_value(stripped)
    logger.info(
        "portal_credentials conversation_id={} stored encrypted (length={})",
        conversation.id, len(stripped),
    )


def read_portal_credentials(conversation: Conversation) -> str:
    """Decrypt the stored portal credentials **at the moment of use** (`C15`).

    The only reader. Returns "" when nothing is stored or the key is missing
    -- an empty string is a safe thing to hand an operator; a stack trace in
    a log line containing a password is not.
    """
    stored = conversation.portal_credentials_encrypted
    if not stored:
        return ""
    return field_encryption.decrypt_value(stored)


async def _handle_portal_retrieval(
    conversation: Conversation,
    message_text: str,
    *,
    customer_config: CustomerConfig,
    crm_client: CrmClient,
) -> RouteResult | None:
    """S2 Scenario B — "Client Does Not Know Their Task".

    Two steps, both using the script's own wording:

    1. The client says they don't know what's due -> offer to retrieve it
       from their portal, with the confidentiality reassurance.
    2. They share credentials -> acknowledge, then hand the actual lookup to
       a human.

    Step 2 escalates rather than logging in because performing the login is a
    portal-connector capability (BRD §04(d) classifies automated portal
    interaction as a high-risk, experimental tier) and decision **D-6** has
    not settled whether this module may store credentials at all. The
    credentials themselves are never stored, echoed or logged here -- only
    the fact that some arrived.
    """
    if conversation.last_quoted_price is not None:
        return None  # already priced; nothing to look up

    if sales_intake.looks_like_portal_credentials(message_text):
        conversation.portal_retrieval_offered = True
        _store_portal_credentials(conversation, message_text)
        logger.info(
            "sales_stage_transition conversation_id={} product_id={} trigger=portal_credentials "
            "from=S2 to=escalated",
            conversation.id, customer_config.id,
        )
        try:
            await escalation_service.trigger_escalation(
                conversation=conversation,
                product_id=customer_config.id,
                reason=REASON_PORTAL_LOOKUP_REQUIRED,
                # Deliberately a fixed description, NOT the message text --
                # the message text is the credentials.
                trigger_text="Client shared portal credentials for task lookup",
                crm_client=crm_client,
            )
        except CrmClientError:
            logger.warning(
                "portal-lookup escalation could not be recorded for conversation {}",
                conversation.id,
            )
        return RouteResult(
            verbatim_reply=sales_intake.PORTAL_CREDENTIALS_ACKNOWLEDGEMENT,
            extra_data={
                "portal_credentials_received": True,
                "escalation_reason": REASON_PORTAL_LOOKUP_REQUIRED,
            },
        )

    if conversation.portal_retrieval_offered:
        return None  # offered once already
    if not sales_intake.looks_like_unknown_task(message_text):
        return None

    conversation.portal_retrieval_offered = True
    logger.info(
        "sales_stage_transition conversation_id={} product_id={} trigger=portal_offer from=S2 to=S2",
        conversation.id, customer_config.id,
    )
    return RouteResult(
        verbatim_reply=sales_intake.PORTAL_OFFER_MESSAGE,
        extra_data={"portal_retrieval_offered": True},
    )


async def _escalate_module_not_fully_priced(
    conversation: Conversation,
    *,
    customer_config: CustomerConfig,
    task_text: str,
    crm_client: CrmClient,
) -> RouteResult:
    """S12 "Module Not Fully Listed in Pricing Table".

    "Escalate to human agent for manual pricing. Do not guess or estimate
    missing assignment prices." Summing the module and laddering the total is
    Engine Room's pricing engine; what this module owns is recognising that
    the client asked for a bundle, relaying the failure honestly, and NOT
    letting the LLM improvise a combined number -- which is exactly what a
    model does when asked "how much for the whole module?" and given a list
    of individual prices.
    """
    logger.info(
        "sales_stage_transition conversation_id={} product_id={} trigger=module_not_fully_priced "
        "from=S3 to=escalated task={!r}",
        conversation.id, customer_config.id, task_text[:120],
    )
    try:
        await escalation_service.trigger_escalation(
            conversation=conversation,
            product_id=customer_config.id,
            reason=REASON_MODULE_NOT_FULLY_PRICED,
            trigger_text=task_text[:200],
            crm_client=crm_client,
        )
    except CrmClientError:
        logger.warning(
            "module-pricing escalation could not be recorded for conversation {} "
            "(Engine Room unreachable) -- replying pricing-unavailable instead",
            conversation.id,
        )
        return RouteResult(
            verbatim_reply=PRICING_UNAVAILABLE_HOLDING_MESSAGE,
            extra_data={"pricing_unavailable": True, "escalation_recorded": False},
        )
    return RouteResult(
        verbatim_reply=escalation_service.holding_message(
            customer_config, default=MODULE_NOT_FULLY_PRICED_HOLDING_MESSAGE
        ),
        extra_data={"escalation_reason": REASON_MODULE_NOT_FULLY_PRICED},
    )


def _apply_manual_price(
    conversation: Conversation,
    priced: tuple[float, str | None],
    *,
    customer_config: CustomerConfig,
) -> RouteResult:
    """Adopt a sales-rep-typed price as this conversation's quote.

    Builds a firm, single-number quote (every Engine Room price point equals
    the human's figure and ``break_even`` sits at it too), so once the bot
    resumes: an "ok" pays exactly this price, and an objection HOLDS at it
    (``_negotiation_out_of_room`` -> ``_hold_at_break_even``) rather than
    inventing a discount off price points the bot doesn't have. Any downstream
    funnel state from the earlier failed attempt is invalidated first. Returns
    a SILENT result -- the rep's own message is what the client sees; the bot
    just records the price and waits for the client's next turn (after the rep
    releases the escalation)."""
    price, currency = priced
    if not currency and isinstance(conversation.last_quoted_price, dict):
        currency = conversation.last_quoted_price.get("currency")
    quote: dict[str, Any] = {
        "extra1": price, "extra2": price, "fixed_cost": price,
        "discount1": price, "discount2": price,
        "break_even": price, "opening_price": price,
        "manual_price": True,
    }
    if currency:
        quote["currency"] = currency
    # Clear anything the earlier (failed) pricing attempt left downstream, then
    # seed the quote node with the human's number.
    sales_state.invalidate_downstream(conversation, "quote")
    conversation.last_quoted_price = quote
    conversation.last_quoted_at = datetime.now(timezone.utc)
    conversation.last_quoted_region = conversation.client_region
    conversation.last_quoted_university = conversation.client_university
    conversation.last_quoted_degree = conversation.client_degree
    conversation.negotiation_stage = 1
    conversation.negotiated_price = price
    conversation.lowest_offered_price = price
    conversation.payment_method = None
    conversation.payment_plan = None
    conversation.task_clarification_asked = False
    logger.info(
        "sales_manual_price conversation_id={} product_id={} price={} currency={}",
        conversation.id, customer_config.id, price, currency,
    )
    return RouteResult(verbatim_reply="", silent=True, extra_data={"manual_price": price})


async def _handle_team_entry(
    conversation: Conversation,
    message: Message,
    *,
    customer_config: CustomerConfig,
    crm_client: CrmClient,
) -> RouteResult | None:
    """S2 "Manual Team Entry — Sales Rep Portal Check".

    A sales rep who looked the task up in the portal themselves types
    ``Task: … | University: … | Degree: … | Nationality: …`` into the chat.
    The bot applies it and **continues the sales conversation with the client
    from that point onwards -- automatically**; the client never sees the
    internal prompt, only the resulting reply.

    Returns ``None`` for every ordinary message, so this is a no-op on the
    normal path.
    """
    if (message.role or "").upper() not in _TEAM_ENTRY_ROLES:
        return None

    # A rep who priced the task manually can simply TYPE THE PRICE ("the price
    # of this is AED 1650") before releasing the conversation. Adopt it as the
    # quote so the bot resumes with the human's number instead of re-running
    # the lookup that already failed and escalating a second time (live issue:
    # human gave the price, released the bot, and it went straight back to
    # "manual review"). Checked before the pipe-form parse -- the two never
    # overlap (a price sentence has no "|", a pipe entry has no price keyword).
    priced = sales_intake.detect_team_price(message.content or "")
    if priced is not None:
        return _apply_manual_price(conversation, priced, customer_config=customer_config)

    entry = sales_intake.parse_team_entry(message.content or "")
    if not entry:
        return None

    changed = sales_intake.apply_team_entry(conversation, entry)
    _sync_region_from_nationality(conversation)
    # The team has supplied the pricing inputs, so S1/S2 are satisfied by
    # definition -- a rep does not want the bot re-asking the client for a
    # university the rep just looked up.
    if conversation.client_type is None:
        conversation.client_type = "new"
    conversation.client_type_asked = True
    logger.info(
        "sales_stage_transition conversation_id={} product_id={} trigger=team_entry fields={}",
        conversation.id, customer_config.id, changed,
    )

    task_text = conversation.pending_order_task
    if not task_text:
        # An entry with no task (university/degree correction only) has
        # nothing to quote from yet -- state is updated, conversation
        # continues normally on the client's next message.
        return RouteResult(verbatim_reply="", silent=True, extra_data={"team_entry": changed})

    # A team entry is authoritative and replaces whatever was priced before,
    # so this is a NEW task version -- `new_task=True` resets the funnel.
    quote = await _fetch_and_reply_quote(
        conversation,
        customer_config=customer_config,
        task_text=task_text,
        crm_client=crm_client,
        new_task=True,
    )
    if quote is None:
        return RouteResult(verbatim_reply="", silent=True, extra_data={"team_entry": changed})
    quote.extra_data["team_entry"] = changed
    return quote


async def _handle_payment_link_failure(
    conversation: Conversation,
    *,
    customer_config: CustomerConfig,
    crm_client: CrmClient,
    method: str,
) -> RouteResult:
    """S10 "Payment Gateway Failure (Stripe or Meezan)".

    The link couldn't be generated. Previously every caller returned ``None``
    here, which degrades to a normal LLM reply — the worst possible outcome
    at this exact point: the client has just AGREED A PRICE, and the model,
    with no idea a gateway call failed, improvises something reassuring and
    the sale silently dies.

    Instead: say the script's line, and escalate with the agreed price so a
    human can finish the sale ("Human agent is notified with the client
    details and agreed price"). The escalation is best-effort — if Engine
    Room is down hard enough that the link failed, recording the escalation
    may fail too, and the client still gets the honest holding message
    rather than a claim that someone was notified when nobody was.
    """
    amount = _effective_total(conversation) if conversation.last_quoted_price else None
    price_note = f" agreed price {_money(conversation, amount)}" if amount is not None else ""
    logger.warning(
        "payment_link_failed conversation_id={} product_id={} method={}{}",
        conversation.id, customer_config.id, method, price_note,
    )
    recorded = True
    try:
        await escalation_service.trigger_escalation(
            conversation=conversation,
            product_id=customer_config.id,
            reason=REASON_PAYMENT_LINK_FAILED,
            trigger_text=(
                f"Payment link generation failed via {method}."
                + (f" Agreed price: {amount}." if amount is not None else "")
            )[:200],
            crm_client=crm_client,
        )
    except CrmClientError:
        recorded = False
        logger.warning(
            "payment-link-failure escalation could not be recorded for conversation {} "
            "(Engine Room unreachable)",
            conversation.id,
        )
    return RouteResult(
        verbatim_reply=PAYMENT_LINK_FAILED_MESSAGE,
        extra_data={
            "payment_link_failed": True,
            "payment_method": method,
            "escalation_reason": REASON_PAYMENT_LINK_FAILED,
            "escalation_recorded": recorded,
        },
    )


async def _escalate_unclassifiable_reply(
    conversation: Conversation,
    message_text: str,
    *,
    customer_config: CustomerConfig,
    crm_client: CrmClient,
    reason: str = REASON_UNCLASSIFIABLE_REPLY,
) -> RouteResult | None:
    """A client's reply has gone unrecognised for the same open question
    (deadline / payment gateway / payment plan) ``MAX_SALES_REASKS`` times in
    a row -- per §4.4's "never re-ask the same question more than twice;
    escalate instead" rule. Reuses the standard hand-over sequence like
    every other escalation trigger this session. ``reason`` defaults to the
    generic ``REASON_UNCLASSIFIABLE_REPLY`` but callers with a more precise
    reason (e.g. the deadline gate's own ``REASON_DEADLINE_NOT_PROVIDED``)
    can override it for cleaner triage from logs/CRM alone (§5)."""
    try:
        await escalation_service.trigger_escalation(
            conversation=conversation,
            product_id=customer_config.id,
            reason=reason,
            trigger_text=message_text[:200],
            crm_client=crm_client,
        )
    except CrmClientError:
        return None
    conversation.sales_reask_count = 0
    return RouteResult(
        verbatim_reply=escalation_service.holding_message(customer_config),
        extra_data={"escalation_reason": reason},
    )


# How many unusable replies to "what's the assignment?" are tolerated before
# a human is asked to price it. Two, because the question is already the
# second attempt at getting a task description -- the first was whatever the
# client typed originally.
_MAX_TASK_CLARIFY_REASKS = 2


# ── TRD §4.5: the client picks which uploaded project to go ahead with ────

# How many unrecognised replies to "which of these projects?" are tolerated.
# Then the question is dropped and the ordinary funnel takes over asking for
# the task -- deliberately NOT an escalation: uploading two briefs is a normal
# thing to do, and a human is not needed to find out which one comes first.
MAX_PROJECT_CHOICE_REASKS = 2


CHOICE_PICKED = "picked"
CHOICE_OPEN = "open"
CHOICE_ABANDONED = "abandoned"
# The question has been given up on, but the candidates are kept: a client who
# names one of them later ("let's do the operations one") is still picking, and
# throwing the extractions away would mean re-reading files we have already
# read. Nothing is asked in this state -- the ordinary funnel runs.
CHOICE_PASSIVE = "passive"

# What the bot says when the picker is given up on. Deliberately an ordinary
# open question rather than a third numbered list: the client has now failed to
# answer it twice, and the funnel behind this needs a TASK, which their next
# sentence can give it directly.
PROJECT_CHOICE_GIVE_UP_MESSAGE = (
    "No problem — just tell me which piece of work you'd like to start with "
    "and I'll take it from there."
)


def _held_project_groups(conversation: Conversation) -> list:
    from app.services import document_intake_service as dis

    return [
        dis.project_group_from_dict(raw)
        for raw in (conversation.pending_document_projects or [])
        if isinstance(raw, dict)
    ]


def _resolve_document_project(
    conversation: Conversation, text: str
) -> tuple[str, str]:
    """Consume a reply to the project-choice question.

    Returns ``(status, routing_text)``: ``CHOICE_PICKED`` with the chosen
    project's own enquiry sentence for the caller to route this turn on,
    ``CHOICE_OPEN`` while the question still stands, or ``CHOICE_ABANDONED``
    once the client has failed to answer it ``MAX_PROJECT_CHOICE_REASKS``
    times. The pending state is cleared on both terminal outcomes, so a
    conversation can never be wedged in the picker.
    """
    from app.services import document_intake_service as dis

    groups = _held_project_groups(conversation)
    if not groups:
        conversation.pending_document_projects = None
        conversation.document_project_reasks = 0
        return CHOICE_PASSIVE, ""

    # Once the question has been given up on, only a project's NAME counts --
    # see `resolve_project_choice`'s `by_label_only`.
    given_up = conversation.document_project_reasks > MAX_PROJECT_CHOICE_REASKS
    index = dis.resolve_project_choice(text, groups, by_label_only=given_up)
    if index is None:
        conversation.document_project_reasks += 1
        if conversation.document_project_reasks == MAX_PROJECT_CHOICE_REASKS + 1:
            logger.info(
                "document_project_choice_abandoned conversation_id={} reasks={}",
                conversation.id, conversation.document_project_reasks,
            )
            return CHOICE_ABANDONED, ""
        return CHOICE_PASSIVE if given_up else CHOICE_OPEN, ""

    chosen = groups[index]
    conversation.pending_document_projects = None
    conversation.document_project_reasks = 0
    merge = dis.apply_project_group(conversation, chosen)
    logger.info(
        "document_project_chosen conversation_id={} label={!r} accepted={}",
        conversation.id, chosen.label, sorted(merge.accepted),
    )
    # Route this turn on the project's own restatement, exactly as the upload
    # turn itself does -- the client's "1" carries no task, deadline or intent
    # for the funnel to read.
    return CHOICE_PICKED, dis.build_routing_text(chosen.extraction, chosen.label)


def _project_choice_reask(conversation: Conversation, text: str) -> str:
    """Re-ask which uploaded project to go ahead with.

    "Both" gets its own answer rather than the same list again: it is a clear,
    reasonable reply, and repeating the question at someone who just told you
    what they want reads as not listening. The funnel prices one task at a
    time, so the honest response is to start with one.
    """
    from app.services import document_intake_service as dis

    groups = _held_project_groups(conversation)
    if not groups:
        return PROJECT_CHOICE_GIVE_UP_MESSAGE
    listed = ", ".join(
        f"{index}. {group.label}" for index, group in enumerate(groups, start=1)
    )
    if dis.mentions_both_projects(text):
        return (
            f"We can absolutely do both — I'll just take them one at a time so "
            f"each gets its own price and deadline. Which should we start with: "
            f"{listed}?"
        )
    return (
        f"Sorry, just so I price the right one: {listed}. Which of those would "
        "you like to go ahead with? You can reply with the number."
    )


async def _fetch_and_reply_quote(
    conversation: Conversation,
    *,
    customer_config: CustomerConfig,
    task_text: str,
    crm_client: CrmClient,
    new_task: bool,
    lead_in: str | None = None,
) -> RouteResult | None:
    """Fetch/refresh a quote for ``task_text`` and state it (Onboarding Guide
    §19.12 quote-validity caching). S2's hard gate (deadline captured before
    any price is shown) is enforced by the caller (``_route_sales``) before
    this is ever invoked -- this function only fetches/relays the number.

    ``new_task`` says whether this call is genuinely starting a NEW task
    (cancel-and-restart, first quote, deadline changed) or is only restating
    the price for the task already in flight. It has no default on purpose:
    only the caller knows, and the one time this was implicit the whole
    negotiated-price funnel got wiped by a stray re-quote (a client who had
    negotiated AED 1200 down to AED 700 was re-quoted 1200, and the instalment
    plan was then split off 1200). ``new_task=False`` preserves
    ``negotiated_price``/``payment_method``/``payment_plan`` and restates the
    *effective* price instead of the opening one.

    The full ``task_text`` is sent to the pricing layer as-is -- Engine
    Room's ``pricing_rules`` table keys on ``task_name`` holding the FULL
    task (subject + type, e.g. "Business Management Assignment"), and
    ``CrmClient.get_pricing_quote`` matches ``task_text`` against those
    ``task_name`` values itself (token containment) rather than requiring an
    exact string or a university, so a conversational description still
    resolves to the right row when one exists and only genuinely-absent
    tasks fall through to the unpriceable-task escalation below."""
    # S11/S12: classify WHAT was ordered before pricing it, so the instalment
    # rules that apply later are decided by the order itself rather than by
    # asking the client to choose a plan shape. Only ever set for a genuinely
    # new task -- a price recap must not silently reclassify an order whose
    # schedule may already be agreed.
    if new_task or conversation.order_type is None:
        conversation.order_type = negotiation_service.classify_order_type(
            task_text,
            degree=getattr(conversation, "client_degree", None),
            is_semester_package=bool(getattr(conversation, "uoe_programme_level", None)),
        )
    try:
        quote = await negotiation_service.get_or_refresh_quote(
            conversation,
            product_id=customer_config.id,
            # S2 Scenario A: "Check pricing table using: University + Degree +
            # Task Name", with nationality selecting the UAE vs International
            # sheet. Each is optional and each is skipped by the matcher when
            # None -- an unknown value degrades the match, it never guesses.
            # client_region carries the nationality decision (stated
            # nationality first, phone country code as the fallback), which is
            # why `nationality` itself stays None here: two competing region
            # inputs is how the old `_to_client_region` default silently
            # priced every client at UAE rates.
            university=getattr(conversation, "client_university", None),
            degree=getattr(conversation, "client_degree", None),
            task=task_text,
            nationality=None,
            price_validity_hours=customer_config.price_validity_hours,
            crm_client=crm_client,
            client_region=getattr(conversation, "client_region", None),
        )
    except CrmClientError as exc:
        # "No pricing rule for this task" (a real 404 from the lookup) is a
        # genuinely unpriceable task -> a human prices it. Engine Room being
        # down/timing out is NOT: telling a client "our pricing team will
        # follow up shortly" for a bog-standard assignment is a promise nobody
        # made, and it burned a human escalation on every backend hiccup.
        if exc.error_code == "pricing_not_found":
            # S12: a WHOLE-MODULE request that doesn't price is a different
            # situation from a single unpriceable task, and gets its own
            # escalation reason so the human knows they are pricing a bundle.
            # Checked before the clarify-once branch below: asking "what's the
            # assignment?" is the wrong question when the client just told us
            # they want all of them, and re-asking would only loop.
            if conversation.order_type == negotiation_service.ORDER_TYPE_MODULE_BUNDLE:
                return await _escalate_module_not_fully_priced(
                    conversation, customer_config=customer_config, task_text=task_text,
                    crm_client=crm_client,
                )
            # The catalogue itself is the evidence, and it is far more reliable
            # than any keyword heuristic for deciding whether we actually know
            # the task: no rule matched, and the stored text never named a task
            # type, so the likeliest explanation is that the description never
            # reached us (a fragmented message, a reply captured as the task)
            # rather than a genuinely exotic assignment. Ask ONCE, then
            # escalate if the answer still doesn't price. Cheaper and far less
            # embarrassing than telling a client with a bog-standard 20-page
            # business management report that a human must price it by hand.
            # `_task_text_lacks_topic`, NOT `not _mentions_task_type_word`:
            # the placeholder that caused the live escalation ("can you help
            # me with one of assignment") NAMES a task type without naming
            # any subject, so a type-word check waved it past this guard and
            # straight into the pricing-team escalation, three turns in a
            # row. What makes a task worth clarifying is a missing SUBJECT;
            # a genuinely exotic-but-specific task ("astrophysics poster")
            # has one and still escalates for manual pricing.
            if not conversation.task_clarification_asked and _task_text_lacks_topic(
                task_text, client_name=conversation.client_name
            ):
                conversation.task_clarification_asked = True
                conversation.pending_order_task = None
                logger.info(
                    "sales_stage_transition conversation_id={} product_id={} trigger=task_unclear "
                    "from=S3 to=S1 unmatched_task={!r}",
                    conversation.id, customer_config.id, task_text[:120],
                )
                return RouteResult(
                    verbatim_reply=(
                        "Just to make sure I quote the right thing — what's the assignment? "
                        "(for example: \"Business Management report, 20 pages\")"
                    ),
                    extra_data={"awaiting_task_description": True},
                )
            return await _escalate_unpriceable_task(
                conversation, customer_config=customer_config, task_text=task_text,
                crm_client=crm_client,
            )
        logger.warning(
            "pricing lookup failed for conversation {} (code={} status={}): {} -- replying "
            "temporarily-unavailable instead of escalating as unpriceable",
            conversation.id, exc.error_code, exc.status_code, exc.message,
        )
        return RouteResult(
            verbatim_reply=(
                "Sorry — I can't pull up the price for this right now, our pricing "
                "system isn't responding. Please try again in a few minutes and I'll "
                "have it for you."
            ),
            extra_data={"pricing_unavailable": True, "error_code": exc.error_code},
        )
    if customer_config.escalate_on_unpriceable_quote and negotiation_service.quote_is_unpriceable(quote):
        return await _escalate_unpriceable_task(
            conversation, customer_config=customer_config, task_text=task_text, crm_client=crm_client
        )
    # A quote came back, so whatever is on file priced fine -- a later genuine
    # new task gets its own one-shot clarification rather than inheriting this
    # one's spent budget.
    conversation.task_clarification_asked = False
    if new_task or conversation.pending_order_task is None:
        # A bare price-query phrase ("what's the price again?") must not
        # clobber the real task captured earlier. Cleaned on the way in --
        # this assignment used to re-instate the raw string moments after a
        # capture path had tidied it.
        _set_task_text(conversation, task_text)
    if new_task:
        # A genuinely new task starts the payment funnel over -- otherwise a
        # stale negotiated_price/payment_method/payment_plan from an earlier
        # task or an earlier (now-invalidated, e.g. deadline-changed) quote
        # cycle would silently leak into this new one. sales_reask_count also
        # resets since a fresh quote is a brand new "question" for reask-loop
        # purposes.
        if conversation.negotiated_price is not None or conversation.payment_method is not None:
            # Previously silent -- which is exactly why the live wipe of an
            # agreed price went unnoticed. Always leave a trail when an
            # agreed number or a chosen gateway is discarded.
            logger.info(
                "sales_state_reset conversation_id={} product_id={} discarded_negotiated_price={} "
                "discarded_method={} discarded_plan={}",
                conversation.id, customer_config.id, conversation.negotiated_price,
                conversation.payment_method, conversation.payment_plan,
            )
        # Everything built on the OLD quote is invalid (negotiation, gateway,
        # plan, schedule + its plan id, link). Invalidation starts from
        # "quote" exclusive -- get_or_refresh_quote above already stored the
        # FRESH quote in the quote node's own fields, so those must survive.
        sales_state.invalidate_downstream(conversation, "quote")
        conversation.sales_reask_count = 0
    # effective_total prefers a live negotiated_price; on the new_task path
    # that was just cleared, so this is identical to compute_total_price(quote)
    # there and only diverges when restating an already-negotiated number.
    total = negotiation_service.effective_total(conversation)
    # The opening quote is the first (highest) offer of this quote version --
    # seed the offer floor so no later negotiation stage can be relayed above
    # it. On new_task the funnel reset above cleared any prior floor; note_
    # offered_price takes the running minimum, so on a recap this is a no-op.
    negotiation_service.note_offered_price(conversation, total)
    if new_task:
        logger.info(
            "sales_stage_transition conversation_id={} product_id={} trigger=quote_given from=S2 to=S3 amount={}",
            conversation.id, customer_config.id, total,
        )
        # `lead_in` lets a caller that already knows WHY it is quoting say so
        # in the script's own words -- S1's recurring-client opener ("Based on
        # your programme, your next due assignment is X") reads as a non
        # sequitur if the price arrives under the generic "For this,".
        reply = (
            f"{lead_in} The price is {_money(conversation, total)}. "
            "Shall I proceed?"
            if lead_in
            else
            f"For this, the price would be {_money(conversation, total)}. "
            "Would you like to go ahead with this?"
        )
    else:
        # A recap is not a stage transition -- don't log it as one.
        logger.info(
            "sales_stage_transition conversation_id={} product_id={} trigger=price_recap amount={}",
            conversation.id, customer_config.id, total,
        )
        reply = (
            f"As discussed, the price for this is {_money(conversation, total)}. "
            "Would you like to go ahead with this?"
        )
    quote_result = RouteResult(
        verbatim_reply=reply,
        extra_data={"quoted_amount": total, "price_recap": not new_task},
    )

    # ── TRD §4.5: a budget the client's uploaded FILE stated ────────────
    # Held on the conversation until a quote exists, because a budget can
    # only be evaluated against this task's own `break_even` -- there is
    # nothing to compare it to at upload time. Consumed here, at the first
    # quote, and answered in the SAME message: a client who told us their
    # budget in writing and then got a bare higher price with no
    # acknowledgement is the exact "stated budget silently ignored" failure
    # `_handle_stated_budget` exists to prevent.
    #
    # It goes through that same handler and nothing else -- so a document
    # budget below `break_even` counters at the floor and holds, and can
    # never buy a price the client would not have got by asking. A document
    # is not a negotiating position.
    pending_budget = conversation.document_stated_budget
    if pending_budget is not None:
        conversation.document_stated_budget = None
        budget_reply = _handle_stated_budget(conversation, "", budget=pending_budget)
        if budget_reply is not None and budget_reply.verbatim_reply:
            logger.info(
                "document_budget_evaluated conversation_id={} budget={} quote={}",
                conversation.id, pending_budget, total,
            )
            return replace(
                budget_reply,
                verbatim_reply=f"{reply}\n\n{budget_reply.verbatim_reply}",
                extra_data={
                    **(budget_reply.extra_data or {}),
                    "quoted_amount": total,
                    "document_budget": pending_budget,
                },
            )
    return quote_result


async def _issue_payment(
    conversation: Conversation,
    *,
    customer_config: CustomerConfig,
    crm_client: CrmClient,
    method: str | None = None,
    plan: str | None = None,
) -> RouteResult | None:
    """Price is agreed -> send the payment link. **Asks the client nothing.**

    This is the single payment entry point, and it encodes the two script
    rules that removed two whole questions from the funnel:

    - **S5 gateway.** The configured DEFAULT gateway's link is sent first,
      and the FALLBACK is offered only "if client refuses or has issues"
      with it. The bot does not present a gateway choice; it sends the
      default and switches only when the client tells it to (an explicitly
      named gateway) or reports a problem (``detect_gateway_problem`` ->
      ``_offer_fallback_gateway``). Which gateway is which comes from
      ``CustomerConfig`` -- **Stripe default, Meezan second, on business
      instruction**, deviating from the PDF's Meezan-first wording.

    - **S11 plan.** "The bot always quotes the full price first. Instalment
      plans are only offered when the client asks." So the default is
      ``"full"`` and there is no full-vs-instalment question at all. An
      instalment plan is produced only when ``plan == "instalment"``, which
      happens only when the client actually asked for one
      (``detect_instalment_request``) or volunteered the preference earlier.

    The previous implementation asked for both ("Which would you like to pay
    with -- Direct Payment or Bank Transfer?", then "full amount or an
    instalment plan?"). Both questions are gone: they contradicted the script
    and cost two round trips at the exact point a client is most likely to
    drop out.
    """
    method = (
        method
        or (conversation.payment_method if conversation.payment_method in ("stripe", "meezan") else None)
        or conversation.preferred_payment_method
        or _default_payment_method(customer_config)
    )
    conversation.payment_method = method

    effective_plan = plan or conversation.preferred_payment_plan or "full"
    if effective_plan == "instalment":
        # The client ASKED for instalments. Engine Room URGENT ORDER GATE: an
        # order whose deadline is inside `urgent_deadline_days` is full payment
        # only -- refuse instalments here, WITH the polite explanation (that
        # line only makes sense because the client wanted a plan). Otherwise
        # propose the dates (which re-checks urgency for its other callers).
        if await _order_is_urgent(conversation, customer_config, crm_client):
            return await _urgent_full_payment_only(
                conversation, customer_config=customer_config, crm_client=crm_client
            )
        return await _propose_instalment_schedule(
            conversation, customer_config=customer_config, crm_client=crm_client
        )

    # Full payment -- the default, and what a plain "continue"/"yes" means. The
    # client did NOT ask for instalments, so never mention them (the urgent
    # "no instalment plan available" line used to be prepended to every
    # urgent-deadline full-payment agreement, confusing a client who never
    # brought up instalments).
    result = await _generate_payment_link(
        conversation, crm_client=crm_client, method=method, customer_config=customer_config
    )
    if result is None:
        # S10: the gateway call failed. Both generators return None on a
        # CrmClientError, which used to fall through to a plain LLM reply --
        # the worst possible outcome at this exact point, because the client
        # has just agreed a price and the model has no idea anything failed.
        # Every failure path now funnels through one handler that says the
        # script's line and escalates with the agreed price.
        return await _handle_payment_link_failure(
            conversation, customer_config=customer_config, crm_client=crm_client, method=method
        )
    return result


async def _urgent_full_payment_only(
    conversation: Conversation,
    *,
    customer_config: CustomerConfig | None,
    crm_client: CrmClient,
) -> RouteResult:
    """Engine Room URGENT ORDER GATE fallback: refuse instalments and issue a
    full-payment link with a polite explanation. Used both proactively (our
    own ``urgent_deadline_days`` check) and as the safety net when Engine Room
    rejects a calculate/create with the urgent 400. Clears any half-open
    instalment state so nothing stale is left behind."""
    conversation.pending_instalment_schedule = None
    conversation.pending_instalment_kind = False
    method = conversation.payment_method or _default_payment_method(customer_config)
    result = await _generate_payment_link(
        conversation, crm_client=crm_client, method=method, customer_config=customer_config
    )
    if result is None:
        return await _handle_payment_link_failure(
            conversation, customer_config=customer_config, crm_client=crm_client, method=method
        )
    # Lead with the urgent explanation and DROP the link message's own "Great,
    # that's confirmed!" opener -- this path is reached when the client ASKED
    # for instalments (nothing was just confirmed), so that opener read wrong.
    body = result.verbatim_reply.replace("Great, that's confirmed! ", "", 1)
    result.verbatim_reply = (
        "Because this deadline is so soon, orders due this quickly are full "
        "payment upfront — an instalment plan isn't available for this "
        "deadline. " + body
    )
    result.extra_data["urgent_full_payment"] = True
    return result


async def _propose_instalment_schedule(
    conversation: Conversation,
    *,
    customer_config: CustomerConfig | None,
    crm_client: CrmClient,
) -> RouteResult:
    """S11: "Bot proposes the instalment plan with exact dates. Client
    confirms or adjusts. Bot enters the agreed plan into CRM automatically."

    The proposal is computed and shown but **nothing is written to Engine
    Room yet** -- it is held on ``pending_instalment_schedule`` until the
    client actually agrees. Previously the plan and the first payment link
    were created the instant a client asked about instalments, so a client
    who asked "could I pay in instalments?" and then said "actually no" had
    already had a plan registered against their order.

    The instalment COUNT still comes from the order type (S11), never from
    asking -- the client confirms the DATES, not the shape.

    Two Engine Room rules are enforced here:

    * **Urgent-order gate.** An order due inside ``urgent_deadline_days`` is
      full-payment only -- this refuses instalments (even when the client
      asked) and issues a full-payment link with a polite explanation.
    * **Real dates, not invented ones.** The due dates come from
      ``POST /instalments/calculate`` (Engine Room computes them); the local
      ``build_instalment_schedule`` is only a fallback for when that call can't
      be made (the flat test mock / a transport hiccup). The urgent 400 from
      that same endpoint is the safety net if this module's own check was stale.

    The one shape the client DOES pick is DBA month-wise vs chapter-wise, which
    the script offers as alternatives. Asked once here when a DBA client hasn't
    already said which (``instalment_schedule_kind`` is captured opportunistically
    upstream when they name it, so this question is skipped if they did).
    """
    # Urgent-order gate: full payment only, no instalments, even if asked.
    if customer_config is not None and await _order_is_urgent(
        conversation, customer_config, crm_client
    ):
        return await _urgent_full_payment_only(
            conversation, customer_config=customer_config, crm_client=crm_client
        )

    if (
        conversation.order_type == negotiation_service.ORDER_TYPE_DBA_THESIS
        and not conversation.instalment_schedule_kind
    ):
        conversation.pending_instalment_kind = True
        logger.info(
            "sales_stage_transition conversation_id={} product_id={} trigger=instalment_kind_choice",
            conversation.id, getattr(customer_config, "id", None),
        )
        return RouteResult(
            verbatim_reply=(
                "For a DBA, I can set this up two ways: month-wise (up to 5 "
                "monthly payments, the first one today) or chapter-wise (4 "
                "payments, one before each chapter begins). Which would you "
                "prefer?"
            ),
            extra_data={"awaiting_instalment_kind": True},
        )

    net_total = _effective_total(conversation)
    count = negotiation_service.instalment_count_for(
        conversation.order_type,
        customer_config,
        schedule_kind=conversation.instalment_schedule_kind,
        assignment_count=conversation.module_assignment_count,
    )
    # Real, server-computed dates first ("do not invent or estimate dates
    # yourself"); fall back to the local schedule only if calculate can't run.
    # The SAME params object (NET total) is reused by `_generate_instalment_
    # plan` on confirm, so preview and save can never disagree, and each
    # instalment is the plain agreed-price share (the gateway adds VAT + fee).
    plan_params = _instalment_plan_params(conversation, customer_config, total_amount=net_total)
    schedule: list[dict[str, Any]] | None = None
    try:
        calc = await crm_client.calculate_instalment_plan(
            order_id=payment_reference_for(conversation),
            client_id=conversation.crm_client_id,
            **plan_params,
        )
    except CrmClientError as exc:
        if _is_urgent_order_rejection(exc):
            # Safety net: our own check was stale, Engine Room rejected it.
            return await _urgent_full_payment_only(
                conversation, customer_config=customer_config, crm_client=crm_client
            )
        logger.info(
            "instalment calculate unavailable for conversation {} (code={}) -- "
            "using locally-computed schedule", conversation.id, exc.error_code,
        )
    else:
        schedule = _schedule_from_calculate_response(calc)
        if schedule and len(schedule) != count:
            # S11's instalment COUNT is this module's own business rule (DBA
            # <=5, MBA <=3, single 2, module bundle = assignment count) --
            # Engine Room's `/instalments/calculate` is only supposed to
            # compute DATES for that count, but a backend that ignores
            # `order_type` (or hasn't implemented it yet) can silently return
            # a different count -- observed live: an MBA order (count=3) got
            # back a flat 2-instalment split. Never trust an upstream count
            # that violates the order-type rule; discard it and rebuild
            # locally instead, same "enforce the floor even when the
            # upstream disagrees" pattern as the break-even/offer-invariant
            # guards elsewhere in this module.
            logger.warning(
                "instalment_calculate_count_mismatch conversation_id={} "
                "order_type={} expected_count={} engine_room_returned={} -- "
                "rebuilding locally",
                conversation.id, conversation.order_type, count, len(schedule),
            )
            schedule = None
    if not schedule:
        schedule = negotiation_service.build_instalment_schedule(
            net_total, count=count,
            **_instalment_schedule_bounds(conversation, customer_config),
        )
    count = len(schedule)
    conversation.pending_instalment_schedule = list(schedule)
    lines = "\n".join(
        f"- {_money(conversation, item['amount'])} due {item['due_date']}" for item in schedule
    )
    logger.info(
        "sales_stage_transition conversation_id={} product_id={} trigger=instalment_proposed count={}",
        conversation.id, getattr(customer_config, "id", None), count,
    )
    return RouteResult(
        verbatim_reply=(
            f"Of course. Here's how the {count} instalments would work for "
            f"{_money(conversation, net_total)} (VAT and the transaction fee are "
            f"added at checkout):\n"
            f"{lines}\n"
            "Shall I set that up, or would you like to adjust the dates?"
        ),
        extra_data={"instalment_proposed": schedule, "instalment_count": count},
    )


async def _handle_instalment_kind_choice(
    conversation: Conversation,
    message_text: str,
    *,
    customer_config: CustomerConfig,
    crm_client: CrmClient,
) -> RouteResult | None:
    """The DBA client's answer to "month-wise or chapter-wise?" (S11).

    A recognised choice is stored and the dated schedule proposed. An off-topic
    reply is answered and the question re-asked; anything unclear defaults to
    the script's primary month-wise shape rather than looping."""
    if not getattr(conversation, "pending_instalment_kind", False):
        return None
    kind = negotiation_service.detect_instalment_schedule_kind(message_text)
    if kind:
        conversation.instalment_schedule_kind = kind
        conversation.pending_instalment_kind = False
        return await _propose_instalment_schedule(
            conversation, customer_config=customer_config, crm_client=crm_client
        )
    if _looks_like_question(message_text):
        return _defer_with_note(
            "The client's reply is off-topic or a question of their own -- it "
            "doesn't pick a payment shape. In ONE short, natural reply: briefly "
            "and honestly deal with what they said (never make one up), then ask "
            "again: would they prefer month-wise (up to 5 monthly payments) or "
            "chapter-wise (4 payments, one before each chapter)?",
            extra_data={"instalment_kind_offtopic": True},
        )
    # No clear choice -> default to month-wise (the script's primary shape) and
    # propose, rather than asking again.
    conversation.instalment_schedule_kind = negotiation_service.SCHEDULE_MONTHLY
    conversation.pending_instalment_kind = False
    return await _propose_instalment_schedule(
        conversation, customer_config=customer_config, crm_client=crm_client
    )


# A plain affirmative to "Shall I set that up, or adjust the dates?". The
# proposal handler used to confirm only on `detect_price_agreement`, which
# misses the commonest confirmations here -- "yes go with installment", "yes
# set it up", "go ahead" -- so the client got the schedule re-proposed at them
# instead of a first-instalment link. Deliberately scoped to this state (the
# bot just asked a yes/adjust question), and paired with the "not a switch to
# full / not a date change" guards in the handler.
_INSTALMENT_PROPOSAL_CONFIRM_RE = re.compile(
    r"\b(?:go\s+ahead|go\s+with|set\s+(?:it|that|this)?\s*up|sounds?\s+good|"
    r"that\s+works|works\s+for\s+me|do\s+it|proceed|confirm(?:ed|s)?|"
    r"agreed?|accept(?:ed)?|yes|yeah|yep|yup|sure|okay|ok|alright)\b",
    re.IGNORECASE,
)


async def _handle_instalment_proposal_reply(
    conversation: Conversation,
    message_text: str,
    *,
    customer_config: CustomerConfig,
    crm_client: CrmClient,
) -> RouteResult | None:
    """The client's answer to a proposed instalment schedule (S11).

    Agreement registers the plan and issues the first link. A request to
    adjust the dates goes to a human: the dates are a real commitment
    against a real deadline, and this module has no authority to move them
    -- inventing a revised schedule is exactly the kind of number the bot
    must never make up.
    """
    if not conversation.pending_instalment_schedule:
        return None

    plan_choice = negotiation_service.detect_payment_plan_choice(message_text)
    is_date_change = negotiation_service.detect_deadline_change_request(message_text)
    looks_question = _looks_like_question(message_text)

    # Explicit switch to FULL payment -- checked before confirmation so
    # "actually, full payment" isn't misread as a yes-to-instalments.
    if plan_choice == "full":
        conversation.pending_instalment_schedule = None
        return await _issue_payment(
            conversation, customer_config=customer_config, crm_client=crm_client, plan="full"
        )

    # Confirmation of the proposed schedule. Broadened beyond
    # `detect_price_agreement` -- the commonest confirmations here were being
    # missed: "yes go with installment" / "yes set it up" / "go ahead". A
    # request for the link counts too ("ok give me the link" = "set it up and
    # give me the link", not "re-send the old full-amount one" -- the live bug
    # where the stale FULL link was re-served). The plan-choice/affirmative
    # arms are gated on NOT being a question, so "what if I miss an
    # instalment?" (which contains the word "instalment") is answered, not
    # treated as a yes; a genuine "can I get the link?" still confirms via the
    # link-query arm. A date-change is handled below, never as confirmation.
    is_confirmation = (
        negotiation_service.detect_price_agreement(message_text)
        or negotiation_service.detect_payment_link_query(message_text)
        or (
            not looks_question
            and (
                plan_choice == "instalment"
                or bool(_INSTALMENT_PROPOSAL_CONFIRM_RE.search(message_text))
            )
        )
    )
    if is_confirmation and not is_date_change:
        # Leave `pending_instalment_schedule` in place -- `_generate_instalment_
        # plan` consumes it so the confirmed dates match the proposed ones, and
        # clears it itself.
        method = conversation.payment_method or _default_payment_method(customer_config)
        result = await _generate_instalment_plan(
            conversation, crm_client=crm_client, method=method, customer_config=customer_config
        )
        if result is None:
            # S10 again: the generator returns None on a CrmClientError, and
            # returning that from here would fall through the rest of the
            # router into a plain LLM turn -- the client has just confirmed a
            # schedule and would get a model improvising at them. Same
            # handler every other payment failure uses.
            return await _handle_payment_link_failure(
                conversation, customer_config=customer_config, crm_client=crm_client, method=method
            )
        return result

    # "can we change the dates" / "can I start next month" -- a real request
    # the bot cannot decide on its own.
    if is_date_change or looks_question:
        conversation.pending_instalment_schedule = None
        logger.info(
            "sales_stage_transition conversation_id={} product_id={} trigger=instalment_adjust_requested "
            "to=escalated",
            conversation.id, customer_config.id,
        )
        try:
            await escalation_service.trigger_escalation(
                conversation=conversation,
                product_id=customer_config.id,
                reason=REASON_INSTALMENT_DATES_ADJUSTMENT,
                trigger_text=message_text[:200],
                crm_client=crm_client,
            )
        except CrmClientError:
            logger.warning(
                "instalment-adjustment escalation could not be recorded for conversation {}",
                conversation.id,
            )
        return RouteResult(
            verbatim_reply=escalation_service.holding_message(
                customer_config, default=INSTALMENT_ADJUSTMENT_HOLDING_MESSAGE
            ),
            extra_data={"escalation_reason": REASON_INSTALMENT_DATES_ADJUSTMENT},
        )

    # Changed their mind -- fall back to S11's default, full payment. An
    # explicit "full payment" is the commonest way clients back out here
    # ("no, full payment is fine"), and it reads as a plan CHOICE rather than
    # a decline, so both are accepted.
    if (
        negotiation_service.detect_payment_plan_choice(message_text) == "full"
        or negotiation_service.detect_decline_reply(message_text)
    ):
        conversation.pending_instalment_schedule = None
        return await _issue_payment(
            conversation, customer_config=customer_config, crm_client=crm_client, plan="full"
        )
    return None


async def _offer_fallback_gateway(
    conversation: Conversation,
    *,
    customer_config: CustomerConfig,
    crm_client: CrmClient,
) -> RouteResult | None:
    """S5 step 2: "If client declines or has issues -> agent offers Stripe
    link as alternative."

    Regenerates the link on the fallback gateway for the same amount and the
    same plan -- nothing is renegotiated, so the client is never re-quoted
    just because their bank's page failed to load. Latched by
    ``payment_fallback_offered`` so a client who keeps complaining after the
    fallback has already been sent is not handed a third link; that case
    falls through to the normal handling (and, eventually, escalation).
    """
    fallback = _fallback_payment_method(customer_config)
    if conversation.payment_fallback_offered or conversation.payment_method == fallback:
        return None
    conversation.payment_fallback_offered = True
    plan = conversation.payment_plan if conversation.payment_plan == "instalment" else "full"
    logger.info(
        "sales_stage_transition conversation_id={} product_id={} trigger=gateway_fallback from={} to={}",
        conversation.id, customer_config.id, conversation.payment_method, fallback,
    )
    result = await _issue_payment(
        conversation, customer_config=customer_config, crm_client=crm_client, method=fallback, plan=plan
    )
    if result is not None:
        result.verbatim_reply = (
            "No problem at all — let me send you an alternative secure link instead. "
            + result.verbatim_reply
        )
        result.extra_data["gateway_fallback"] = fallback
    return result


def _capture_early_payment_preferences(conversation: Conversation, message_text: str) -> None:
    """"Answer future questions early" (complete-sales-flow spec): stash a
    payment gateway/plan the client volunteers *before* the payment stage
    exists (e.g. the very first message: "Hi, need a DBA assignment, deadline
    26 July, Stripe, instalments okay") so the payment stage later consumes it
    instead of re-asking. Only ever called pre-quote (see caller's
    ``last_quoted_price is None`` guard), so it never interferes with the
    post-quote payment branches' own tuned in-flow handling.

    Gateway keywords (stripe/meezan) are unambiguous -> a named one is always
    captured. A plan preference is captured only for an instalment signal, or
    a full-payment signal that co-occurs with a named gateway -- a bare "full"
    elsewhere in a sentence ("give me the full details") is common filler and
    must never silently pre-select full payment.
    """
    method = negotiation_service.detect_payment_method(message_text)
    if method is not None:
        conversation.preferred_payment_method = method
    plan = negotiation_service.detect_payment_plan_choice(message_text)
    if plan == "instalment" or (plan == "full" and method is not None):
        conversation.preferred_payment_plan = plan


def _is_urgent_order(conversation: Conversation, customer_config: CustomerConfig) -> bool:
    """True when the confirmed deadline is within
    ``CustomerConfig.urgent_deadline_hours`` from now (complete-sales-flow
    spec: "INSTALLMENT FLOW -> Urgent Task? YES -> Force Full Payment").
    Opt-in: returns ``False`` whenever the product hasn't configured a
    threshold (``None``/``0``), so it is a no-op for every product/test that
    doesn't set one. Keys off the normalised ``confirmed_deadline_iso`` only --
    a deadline that couldn't be normalised to ISO is never treated as urgent
    (don't guess)."""
    hours = getattr(customer_config, "urgent_deadline_hours", None)
    if not hours or hours <= 0:
        return False
    iso = getattr(conversation, "confirmed_deadline_iso", None)
    if not iso:
        return False
    try:
        deadline_date = date.fromisoformat(iso)
    except (ValueError, TypeError):
        return False
    # A date has no time-of-day; treat the deadline as end-of-day UTC so a
    # same-day deadline still counts as within the urgent window.
    deadline_dt = datetime(
        deadline_date.year, deadline_date.month, deadline_date.day, 23, 59, 59, tzinfo=timezone.utc
    )
    return deadline_dt - datetime.now(timezone.utc) <= timedelta(hours=hours)


async def _urgent_deadline_days(
    customer_config: CustomerConfig, crm_client: CrmClient
) -> int | None:
    """Engine Room's admin-editable ``urgent_deadline_days`` (per tenant), or
    ``None`` when it isn't configured/available. Never hardcoded here -- read
    live from ``GET /settings`` every time, since it can change per tenant."""
    try:
        settings = await crm_client.get_engine_room_settings()
    except CrmClientError:
        return None
    value = settings.get("urgent_deadline_days") if isinstance(settings, dict) else None
    try:
        days = int(value)
    except (TypeError, ValueError):
        return None
    return days if days > 0 else None


async def _order_is_urgent(
    conversation: Conversation,
    customer_config: CustomerConfig,
    crm_client: CrmClient,
) -> bool:
    """Urgent-order gate (Engine Room "URGENT ORDER GATE"): an order whose
    deadline is inside ``urgent_deadline_days`` requires FULL payment upfront --
    no instalment plan of any shape, even if the client asks.

    ``days_until_deadline = (confirmed_deadline_date - today).days``; urgent
    when that is ``< urgent_deadline_days``. The threshold comes from Engine
    Room's settings (authoritative); if that value can't be read, this falls
    back to the product-level ``urgent_deadline_hours`` check -- and Engine
    Room still enforces the same rule server-side on calculate/create, so the
    gate holds even when this check can't run."""
    days = await _urgent_deadline_days(customer_config, crm_client)
    iso = getattr(conversation, "confirmed_deadline_iso", None)
    if days is not None and iso:
        try:
            deadline_date = date.fromisoformat(iso)
        except (ValueError, TypeError):
            deadline_date = None
        if deadline_date is not None:
            days_until = (deadline_date - datetime.now(timezone.utc).date()).days
            return days_until < days
    # No usable Engine Room threshold/deadline -> the product-level fallback.
    return _is_urgent_order(conversation, customer_config)


# The urgent-order 400 Engine Room returns from /instalments/calculate and
# /instalments/create when the deadline is inside the threshold. Matched by
# STATUS plus a keyword so a different 400 (bad request) isn't swallowed as
# "urgent" -- the message is "... instalment plans are not available for urgent
# orders, full payment only."
def _is_urgent_order_rejection(exc: "CrmClientError") -> bool:
    if getattr(exc, "status_code", None) != 400:
        return False
    message = (getattr(exc, "message", "") or "").lower()
    return "urgent" in message or "full payment" in message


def _schedule_from_calculate_response(response: Any) -> list[dict[str, Any]] | None:
    """Pull a ``[{amount, due_date}, ...]`` schedule out of whatever shape
    ``/instalments/calculate`` returns, or ``None`` if it can't be read (the
    caller then falls back to the locally-computed schedule). Accepts the
    response being the list itself, or carrying it under ``schedule`` /
    ``instalments`` / ``instalment_schedule``."""
    if isinstance(response, list):
        rows = response
    elif isinstance(response, dict):
        rows = (
            response.get("calculated_instalments")  # the real InstalmentCalculationResponse field
            or response.get("schedule")
            or response.get("instalments")
            or response.get("instalment_schedule")
        )
    else:
        rows = None
    if not isinstance(rows, list) or not rows:
        return None
    out: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            return None
        amount = row.get("amount")
        due = row.get("due_date") or row.get("due") or row.get("date")
        if amount is None or not due:
            return None
        out.append({"amount": round(float(amount), 2), "due_date": str(due)[:10]})
    return out or None


async def _proceed_after_gateway(
    conversation: Conversation,
    *,
    customer_config: CustomerConfig,
    crm_client: CrmClient,
    method: str,
    effective_plan: str | None,
) -> RouteResult | None:
    """Thin wrapper kept for the call sites that already know a gateway
    (a client who named one inline with their agreement).

    Delegates to :func:`_issue_payment`, which is where the script's rules
    live. Note what is no longer here: the old "otherwise ask
    full-vs-instalment" tail. Per S11 the plan is never asked -- an unknown
    plan means **full payment**, not a question."""
    return await _issue_payment(
        conversation,
        customer_config=customer_config,
        crm_client=crm_client,
        method=method,
        plan=effective_plan,
    )


async def _reopen_negotiation_if_objection(
    conversation: Conversation, message_text: str, *, crm_client: CrmClient
) -> RouteResult | None:
    """A client who renews a price objection/discount request ("but is
    there any discount on it?") while being asked which gateway or payment
    plan to use is clearly not answering that question -- the two "awaiting
    gateway"/"awaiting payment plan" branches in ``_route_sales`` used to
    treat this as simply an unrecognised answer and re-ask the exact same
    question verbatim, ignoring what the client actually said (a real bug --
    the LLM never gets a turn here since these are scripted branches, so the
    reply wasn't a hallucination, just the wrong scripted reply for what was
    actually said). Same root cause as the "please reduce price" and
    stage-11-budget fixes: a state that only recognises one specific kind of
    reply and silently mishandles anything else.

    Reopens negotiation the same way the main objection branch further down
    does, and resets the payment funnel back to the start (``payment_method``/
    ``payment_plan`` -> ``None``) so the client re-picks a gateway and plan
    once they actually agree again. Returns ``None`` (not an objection) so
    the caller falls through to its own default re-ask reply.
    """
    objection = negotiation_service.detect_price_objection(message_text)
    if objection is None:
        return None
    # The negotiated outcome is back in play, so everything downstream of it
    # -- gateway, plan, AND any already-issued schedule/link (previously
    # missed here, leaving a stale link stored while the price was being
    # renegotiated) -- is invalid. The negotiation node itself is untouched:
    # the ladder continues from its current stage/price, it isn't restarted.
    sales_state.invalidate_downstream(conversation, "negotiation")
    try:
        response = await negotiation_service.advance_negotiation_for_conversation(
            conversation,
            crm_client=crm_client,
            client_budget=negotiation_service.detect_stated_budget(message_text),
        )
    except CrmClientError:
        return None
    script_text = response.get("script_text")
    if not script_text:
        return None
    return RouteResult(
        verbatim_reply=str(script_text),
        extra_data={"negotiation_stage": conversation.negotiation_stage, "objection_signal": objection},
    )


REASON_RENEGOTIATION_AFTER_AGREEMENT = "Client attempted to renegotiate below the already-agreed price"


async def _handle_renegotiation_attempt(
    conversation: Conversation,
    message_text: str,
    *,
    customer_config: CustomerConfig,
    crm_client: CrmClient,
) -> RouteResult | None:
    """A client who states a NEW, *lower* budget after a price has already
    been agreed (``Conversation.negotiated_price`` set, gateway/plan already
    being asked about -- exactly the "awaiting gateway"/"awaiting payment
    plan"/"link already sent" states ``_route_sales`` calls this from) isn't
    objecting or answering the gateway/plan question -- they're trying to
    reopen a deal that's already closed, for a number the bot has no further
    authority to offer (every discount stage and budget-acceptance branch
    has already run its course by the time an agreement exists at all).
    Silently re-asking "Stripe or Meezan?" (the previous behaviour) ignored
    what was actually said; silently reopening negotiation again
    (``_reopen_negotiation_if_objection``'s job for a plain objection) would
    let a client walk an already-agreed price down indefinitely with no
    floor. Escalates to a human instead -- ARCHITECTURE.md §6's existing
    hand-over sequence, the same "send your request to the team, they'll
    get back to you, then go silent until released" treatment a real
    negotiator would give a buyer trying to renegotiate a done deal. The
    conversation stays silent for every subsequent reply
    (``route_message``'s own escalation gate, checked before mode
    detection every turn) until a human releases it via ``POST
    /api/bot/mode/force-support`` or the auto-release timer, then resumes
    normally -- no separate wiring needed here, this is the same mechanism
    every other escalation trigger already uses.

    Only fires when the newly-stated number is strictly *lower* than what
    was already agreed -- a client offering to pay the same or more isn't a
    problem needing a human, so that falls through to the caller's own
    existing behaviour unchanged. No magic "how much lower is too much"
    threshold -- any lower restated budget counts, since guessing at a
    tolerance band wasn't asked for and would be inventing business logic,
    not implementing it. Compares against ``_effective_total`` (not
    ``negotiated_price`` directly) so this also covers a client who agreed
    to the plain opening quote with zero objections -- ``negotiated_price``
    only gets set once an actual negotiation round has happened, but
    "agreed, then lowballed" is the same problem either way.

    Returns ``None`` (no lower renegotiation attempt found) so the caller
    falls through to its own existing logic unchanged; also returns
    ``None`` on ``CrmClientError`` (mutation failed) rather than going
    silent without Engine Room actually knowing about it, matching
    ``route_message``'s own top-level escalation-trigger error handling.
    """
    budget = negotiation_service.detect_stated_budget(message_text)
    if budget is None or budget >= _effective_total(conversation):
        return None
    try:
        await escalation_service.trigger_escalation(
            conversation=conversation,
            product_id=customer_config.id,
            reason=REASON_RENEGOTIATION_AFTER_AGREEMENT,
            trigger_text=message_text[:200],
            crm_client=crm_client,
        )
    except CrmClientError:
        return None
    return RouteResult(
        verbatim_reply=escalation_service.holding_message(customer_config),
        extra_data={"escalation_reason": REASON_RENEGOTIATION_AFTER_AGREEMENT},
    )


# Negotiation NEVER transfers a budget disagreement to a human (business
# policy: "The AI owns the negotiation until it naturally concludes; budget
# objections alone are never a reason for escalation"). When the client's
# budget is below break_even, or they keep pushing after the floor was
# offered, the bot holds firmly at break_even -- reinforcing value and asking
# whether they can proceed at that price -- and NEVER prices below it.
#
# ``break_even`` is always read from the live quote (Conversation.
# last_quoted_price), never hardcoded; this message carries no number itself
# -- _hold_at_break_even fills the price in from state.


async def _build_negotiation_llm_context(conversation: Conversation) -> str:
    """The negotiation state the intent classifier reasons WITH -- current
    stage, quoted vs. negotiated price, task, deadline, and the last few
    turns -- all read-only from already-stored fields, so the classifier
    never sees (and can never echo back) anything the pipeline hasn't
    actually recorded. This is what makes classification contextual: "yes"
    after a counter-offer and "yes" after "shall I send the link?" mean
    different things, and only the transcript disambiguates them."""
    lines = [f"- Negotiation stage: {conversation.negotiation_stage or 1} of 13"]
    quote = conversation.last_quoted_price or {}
    if quote:
        total = negotiation_service.effective_total(conversation)
        lines.append(f"- Price currently on the table: {_money(conversation, total)}")
        if conversation.negotiated_price is not None:
            lines.append("- That price is already a negotiated/discounted figure")
    if conversation.pending_order_task:
        lines.append(f"- Task: {conversation.pending_order_task[:120]}")
    if conversation.confirmed_deadline:
        lines.append(f"- Deadline: {conversation.confirmed_deadline}")
    try:
        recent = (
            await Message.find(Message.conversation_id == conversation.id)
            .sort(-Message.created_at)
            .limit(6)
            .to_list()
        )
        if recent:
            lines.append("- Recent turns (newest last):")
            for m in reversed(recent):
                who = "Client" if m.role == "USER" else "Bot"
                lines.append(f"    {who}: {(m.content or '')[:110]}")
    except Exception:  # context is best-effort -- classification still works without it
        pass
    return "\n".join(lines)


async def _advance_negotiation_reply(
    conversation: Conversation,
    *,
    customer_config: CustomerConfig,
    crm_client: CrmClient,
    message_text: str,
    objection_signal: str,
) -> RouteResult | None:
    """Advance the 13-stage negotiation ladder one stage and relay Engine
    Room's script for it (§4.2: one stage per objection, never skip, never
    combine). The script text always comes from Engine Room's
    ``/negotiation/advance`` response -- nothing here composes an offer, so
    there is no number for an LLM to hallucinate. Shared by the deterministic
    keyword-objection branch and the LLM-classified ``INTENT_OBJECTION``
    fallback: the classifier only ever chooses the *label*, this function is
    the single place the label turns into a stage transition. Returns ``None``
    (degrade to a plain LLM turn) if Engine Room is unreachable or returned no
    script."""
    try:
        response = await negotiation_service.advance_negotiation_for_conversation(
            conversation,
            crm_client=crm_client,
            client_budget=negotiation_service.detect_stated_budget(message_text),
        )
    except CrmClientError:
        return None
    script_text = response.get("script_text")
    if not script_text:
        return None
    # Stage 3 (the 50/50 payment-plan offer) is NOT applicable to urgent
    # orders: an urgent deadline forces full payment, so a split plan the bot
    # would then refuse to honour must never be offered. SKIP the stage
    # entirely -- advance one more stage and relay THAT script, so the ladder
    # runs 2 -> 4 for an urgent order. Every other negotiation stage is
    # unchanged. A single skip (not a loop): only stage 3 is the 50/50 offer,
    # and one extra advance can never land back on it. `_issue_payment` still
    # refuses to build an instalment plan for an urgent deadline, so this is
    # the client-facing half of the same rule, not the only enforcement.
    if negotiation_service.mentions_fifty_fifty_offer(str(script_text)) and await _order_is_urgent(
        conversation, customer_config, crm_client
    ):
        logger.info(
            "sales_urgent_skip_fifty_fifty conversation_id={} stage={}",
            conversation.id, conversation.negotiation_stage,
        )
        try:
            response = await negotiation_service.advance_negotiation_for_conversation(
                conversation,
                crm_client=crm_client,
                client_budget=negotiation_service.detect_stated_budget(message_text),
            )
        except CrmClientError:
            return None
        script_text = response.get("script_text")
        if not script_text:
            return None
    logger.info(
        "sales_stage_transition conversation_id={} product_id={} trigger=objection from=S4 to=S4 stage={}",
        conversation.id, customer_config.id, conversation.negotiation_stage,
    )
    reply = str(script_text)
    extra: dict[str, Any] = {
        "negotiation_stage": conversation.negotiation_stage,
        "objection_signal": objection_signal,
    }
    return RouteResult(verbatim_reply=reply, extra_data=extra)


async def _handle_negotiation_exhaustion(
    conversation: Conversation,
    message_text: str,
    *,
    customer_config: CustomerConfig,
    crm_client: CrmClient,
) -> RouteResult | None:
    """The client is out of negotiation room -- ``negotiated_price`` already
    at/below the quote's ``break_even`` (via ``_handle_stated_budget``'s
    counter-offer, or Engine Room's own stage 12/13) or the ladder at its
    terminal stage -- and is still pushing back.

    **This no longer transfers to a human.** Business policy: the AI owns the
    negotiation end to end, and a budget disagreement is never a reason for
    escalation. Instead the bot HOLDS firmly at ``break_even`` (the lowest
    authorised price), reinforces the value, and asks whether the client can
    proceed at that price -- it never prices below ``break_even`` and never
    hands off. The next reply is handled by the conversation's normal logic:
    an "ok" goes to payment at ``break_even``, a fresh number is re-evaluated,
    another objection holds again.

    Returns ``None`` (caller falls through unchanged) when the ladder still
    has room, when the reply isn't actually pushback (an unrelated question
    at the floor shouldn't hijack), or when the message carries a number
    at/above the floor -- that's a candidate budget EVENT for the budget path/
    classifier to evaluate, not pushback (the keyword detectors can't tell
    "no, i said i pay 1000" from "no, i can't pay this").
    """
    if conversation.last_quoted_price is None:
        return None
    if not _negotiation_out_of_room(conversation):
        # The ladder still has stages/price room left: an objection here
        # advances the ladder one stage (§4.2), it doesn't hold.
        return None
    still_pushing_back = (
        negotiation_service.detect_price_objection(message_text) is not None
        or negotiation_service.detect_decline_reply(message_text)
        or negotiation_service.detect_negotiation_exhaustion_signal(message_text) is not None
    )
    if not still_pushing_back:
        # An unrelated question or an unclassifiable reply at the floor is
        # NOT pushback -- let the normal routing (digression answer, intent
        # classifier, clarify ladder) handle it.
        return None
    candidate = negotiation_service.detect_client_budget(message_text)
    floor = (conversation.last_quoted_price or {}).get("break_even")
    if candidate is not None and candidate >= float(floor or 0):
        # A number at/above the floor is a candidate budget offer (a business
        # EVENT), not more pushback -- let the budget path/classifier evaluate
        # the amount rather than holding on the keyword detectors' say-so.
        return None
    return _hold_at_break_even(conversation)


def _negotiation_out_of_room(conversation: Conversation) -> bool:
    """True only when the negotiation genuinely has nothing left to offer:
    the agreed/countered price already sits at Engine Room's absolute floor
    (``break_even``), or the 13-stage ladder has reached its terminal stages
    (12/13 -- ``scripts/mock_negotiation_engine.py``: "nothing documented
    past stage 13"). Past this boundary the bot holds firmly at ``break_even``
    (``_hold_at_break_even``); it never negotiates lower and never transfers
    to a human -- never on a phrase, never on an unrecognised wording."""
    quote = conversation.last_quoted_price or {}
    break_even = quote.get("break_even")
    at_floor = (
        conversation.negotiated_price is not None
        and break_even is not None
        and conversation.negotiated_price <= float(break_even)
    )
    ladder_exhausted = (conversation.negotiation_stage or 1) >= 13
    return at_floor or ladder_exhausted


def _hold_at_break_even(conversation: Conversation) -> RouteResult | None:
    """Hold the negotiation firmly at ``break_even`` -- the terminal
    negotiation behaviour that replaced human transfer. The client's budget
    is below ``break_even`` (or they keep pushing after the floor was
    offered); the bot reinforces the value, states that ``break_even`` is the
    lowest authorised price, and asks whether they can proceed at it. It
    NEVER prices below ``break_even`` and NEVER escalates.

    ``break_even`` comes from the live quote (``Conversation.
    last_quoted_price``), never hardcoded. Sets ``negotiated_price =
    break_even`` (the standing offer), keeps the conversation in the
    awaiting-agreement state (``payment_method`` stays ``None``) so a
    following "ok" proceeds to payment at ``break_even``, and resets the
    re-ask counter (this is a substantive, on-topic reply, not a re-ask).
    Returns ``None`` only when there is no cached ``break_even`` to hold at,
    so the caller falls through unchanged."""
    quote = conversation.last_quoted_price or {}
    break_even = quote.get("break_even")
    if break_even is None:
        return None
    break_even = float(break_even)
    # break_even is both the lowest authorised price AND the standing offer;
    # anything downstream of the negotiated number is stale from here.
    sales_state.invalidate_downstream(conversation, "negotiation")
    conversation.negotiated_price = break_even
    negotiation_service.note_offered_price(conversation, break_even)
    conversation.sales_reask_count = 0
    original = quote.get("extra1")
    original_note = (
        f", already reduced from our original {_money(conversation, float(original))}"
        if original is not None
        else ""
    )
    logger.info(
        "sales_stage_transition conversation_id={} product_id={} trigger=hold_at_break_even price={}",
        conversation.id, conversation.product_id, break_even,
    )
    return RouteResult(
        verbatim_reply=(
            f"I hear you, but {_money(conversation, break_even)} is the lowest I can do"
            f"{original_note} — it's a fair rate for the work involved. "
            f"Shall we go ahead at {_money(conversation, break_even)}?"
        ),
        extra_data={"held_at_break_even": break_even},
    )


async def _finalise_budget_result(
    result: RouteResult | None,
    conversation: Conversation,
    *,
    customer_config: CustomerConfig,
    crm_client: CrmClient,
) -> RouteResult | None:
    """Turn an accepted budget into an actual payment link.

    ``_handle_stated_budget`` is deliberately synchronous -- it is the pure
    "is this number acceptable?" decision and is unit-tested as such -- so it
    only *flags* ``proceed_to_payment``. This is the async half that honours
    the flag, keeping S4 stage 12's promise ("proceed with the payment link")
    without pushing a CRM call into a pure decision function.

    If the link can't be generated (Engine Room down), the confirmation on
    its own is still returned: the price really was accepted, and the error
    path in ``_generate_payment_link`` already degrades to a normal reply.
    """
    if result is None or not result.extra_data.get("proceed_to_payment"):
        return result
    payment = await _issue_payment(
        conversation, customer_config=customer_config, crm_client=crm_client
    )
    if payment is None:
        return result
    payment.verbatim_reply = f"{result.verbatim_reply}\n\n{payment.verbatim_reply}"
    payment.extra_data.update(
        {k: v for k, v in result.extra_data.items() if k != "proceed_to_payment"}
    )
    return payment


def _handle_stated_budget(
    conversation: Conversation, message_text: str, *, budget: float | None = None
) -> RouteResult | None:
    """A client who states a concrete budget number *before* the discount
    ladder has run its course (Backend TRD §4.2.1's stages 11-13 only ask
    for one after stage 10 is exhausted) still deserves an immediate,
    price-aware answer, not a blanket "sounds like agreement" -- the
    generic catch-all in ``_route_sales`` ("any reply after a proceed offer
    that isn't a recognised objection/decline counts as agreement") used to
    swallow a bare budget statement exactly the same way it once swallowed
    "please reduce price" and a stage-11 budget reply: silently ignoring
    the stated number and jumping straight to "which payment gateway?"
    with the ORIGINAL, un-negotiated price still on the table -- a client
    who said "my budget is $1000" against a real $1580 quote would have
    been charged the full $1580, not $1000, with no acknowledgement of
    what they'd actually said.

    Uses this conversation's own already-cached ``break_even`` (from the
    quote already fetched -- ``Conversation.last_quoted_price``, no extra
    Engine Room round trip needed) to decide on the spot, Backend TRD
    §4.2.2's own rule:
    - stated budget >= break_even -> accept it outright (mirrors stage 12's
      "I can work with that" script) and move straight to asking which
      payment gateway.
    - stated budget < break_even -> do NOT cave immediately the way stage
      13 does once a client has been explicitly, formally asked ("what
      budget are you working with?", only reached after exhausting every
      other discount stage 1-10) -- a client volunteering a low number
      unprompted, early, hasn't earned that same last-resort treatment
      yet. Counter with break_even itself (Engine Room's own absolute
      floor) instead, framed as a discount off the original quoted price,
      and stay in the not-yet-agreed state -- the next reply (whether
      it's "ok deal", a fresh objection, or another stated budget) is
      still handled by the conversation's own normal agreement/objection
      logic exactly as before, so a client who won't come up can still be
      walked through the rest of the ladder normally.

    ``budget`` lets a caller pass an amount already extracted elsewhere --
    the intent classifier's ``INTENT_BUDGET`` path pairs the LLM's semantic
    "this is a budget statement" label with ``detect_client_budget``'s
    deterministic number, so ANY wording reaches this same evaluation while
    the strict ``detect_stated_budget`` regex stays a zero-cost fast path.

    Returns ``None`` (caller falls through unchanged) only when there is no
    stated budget in this message or no cached break-even to compare against.
    A budget below an already-offered floor no longer returns ``None`` -- it
    holds at ``break_even`` (``_hold_at_break_even``), since the negotiation
    never transfers to a human and never prices below the floor.
    """
    budget = budget if budget is not None else negotiation_service.detect_stated_budget(message_text)
    if budget is None:
        return None
    quote = conversation.last_quoted_price or {}
    break_even = quote.get("break_even")
    if break_even is None:
        return None
    break_even = float(break_even)
    if budget < break_even and (
        conversation.negotiated_price is not None
        and conversation.negotiated_price <= break_even
    ):
        # The floor was already offered (an earlier counter here, or Engine
        # Room's own stage 12/13) and the client's number is STILL below it.
        # Business policy: never price below break_even and never transfer --
        # hold firmly at break_even, reinforce value, and ask them to proceed
        # at that price. (Previously this returned None so an out-of-room path
        # could hand off to a human; that hand-off has been removed.)
        return _hold_at_break_even(conversation)
    # The final price is changing either way below -- anything built on the
    # previous number (gateway, plan, schedule, link) is stale from here on.
    sales_state.invalidate_downstream(conversation, "negotiation")
    if budget >= break_even:
        # Never confirm MORE than the bot's own standing offer: a client
        # saying "I'll pay 1000" after the ladder already came down to 900
        # is agreeing money-wise -- confirming their higher number would be
        # charging above what was just offered.
        accepted = min(budget, _effective_total(conversation))
        conversation.negotiated_price = accepted
        negotiation_service.note_offered_price(conversation, accepted)
        # S4 stage 12, verbatim: "I can work with that. Let me confirm
        # [client budget] and proceed with the payment link." -- the payment
        # link, not a question about how they'd like to pay. This function
        # stays synchronous (it is unit-tested as a pure decision), so it
        # flags the intent and `_finalise_budget_result` performs the async
        # link issue on the caller's behalf.
        return RouteResult(
            verbatim_reply=(
                f"I can work with that. Let me confirm {_money(conversation, accepted)} and "
                "proceed with the payment link."
            ),
            extra_data={"budget_accepted": accepted, "proceed_to_payment": True},
        )
    conversation.negotiated_price = break_even
    negotiation_service.note_offered_price(conversation, break_even)
    original = quote.get("extra1")
    original_note = f" from our original {_money(conversation, float(original))}" if original is not None else ""
    return RouteResult(
        verbatim_reply=(
            f"I'm not able to go as low as {_money(conversation, budget)}, but I can offer you a "
            f"discount{original_note} down to {_money(conversation, break_even)} — the best rate I'm "
            "authorised to give. Would that work for you?"
        ),
        extra_data={"budget_countered": budget, "counter_price": break_even},
    )


def _is_new_task_request(
    conversation: Conversation, message_text: str, *, explicit_task_signal: str | None = None
) -> bool:
    """True when this message may be treated as starting a genuinely NEW task,
    i.e. when it is safe to discard an agreed price / chosen payment method.

    When nothing is at stake (no negotiated price, no gateway chosen) this is
    unconditionally True, so every conversation that hasn't reached the
    negotiation/payment funnel behaves exactly as before.

    Once a price has actually been agreed, a *deterministic* new-task signal is
    required. The LLM reply classifier may PROPOSE a task change
    (``negotiation_service.INTENT_TASK_CHANGE``), but a label on its own must
    never authorise destroying stored state -- that is the "LLM classifies,
    code decides" invariant, and the one place it wasn't enforced is how a
    client who had negotiated AED 1200 down to AED 700 got re-quoted 1200 off
    a single misclassification of "Ok thats fine. i can arrange. but i will
    for flexiable payment option on this 700". Reuses the existing task
    detectors rather than adding new phrasing lists."""
    if conversation.negotiated_price is None and conversation.payment_method is None:
        return True
    if mode_detector.mentions_existing_order_reference(message_text):
        return False
    return bool(
        explicit_task_signal is not None
        or negotiation_service.detect_task_with_topic(message_text)
        or negotiation_service.detect_task_topic_given(message_text)
        or mode_detector.mentions_new_service(message_text)
    )


def _ensure_client_region(conversation: Conversation) -> None:
    """Fill ``Conversation.client_region`` from the client's phone number when
    it isn't set yet. Never asks, never guesses -- an unparseable/absent number
    leaves it ``None`` and the pricing matcher then skips the region filter.

    ``client_phone`` is the real number when a channel supplies one;
    ``client_id`` is the widget/demo visitor token, which the Streamlit sidebar
    sets to the phone number the tester types."""
    if getattr(conversation, "client_region", None):
        return
    for candidate in (
        getattr(conversation, "client_phone", None),
        getattr(conversation, "client_id", None),
    ):
        region = detect_region_from_phone(candidate)
        if region:
            conversation.client_region = region
            return


def _has_sales_intent(conversation: Conversation, message_text: str) -> bool:
    """Has this client actually started a sale?

    The S1/S2 gates open on the first message that shows sales intent, not on
    every inbound message: a bare "hi" or a stray question deserves a normal
    reply, and opening with five profile questions to someone who has not
    asked for anything reads as a form, which is precisely what S2 says the
    collection must not be ("Collection is conversational — not a form").

    Once intake has started (a field asked, or a task on file) it stays open,
    so a client who answers one question and then digresses is still walked
    through the rest.
    """
    if conversation.pending_intake_field or conversation.intake_fields_asked:
        return True
    if conversation.client_type_asked:
        return True
    if conversation.pending_order_task or conversation.confirmed_deadline:
        return True
    return bool(
        negotiation_service.detect_price_query(message_text)
        or negotiation_service.detect_task_topic_given(message_text)
        or negotiation_service.detect_task_with_topic(message_text)
        or negotiation_service.detect_requirements_complete(message_text)
        or negotiation_service.detect_other_service(message_text)
        or negotiation_service.detect_module_bundle_request(message_text)
        or mode_detector.mentions_new_service(message_text)
    )


CLIENT_TYPE_QUESTION = "Have you placed an order with us before?"

# S1: the "no" half of "Have you placed an order with us before?". Whole-
# message membership, same shape as `_detect_gratitude_or_closing` -- a
# substring check would read "no problem, I ordered last month" as a "no".
_FIRST_TIME_REPLIES = {
    "no", "nope", "nah", "never", "not yet", "no not yet", "first time",
    "this is my first time", "im new", "i'm new", "new client", "new here",
    "no this is first time", "no first time", "no im new", "no i'm new",
}
_RETURNING_REPLIES = {
    "yes", "yeah", "yep", "yup", "yes i have", "i have", "before",
    "yes before", "yes i did", "i did", "yes many times", "several times",
    "im a regular", "i'm a regular", "returning", "yes returning",
}


def _detect_prior_order_answer(text: str) -> str | None:
    """"yes" / "no" to the S1 question, or ``None`` if the reply answers
    something else entirely."""
    lowered = " ".join((text or "").strip().lower().split()).rstrip(".!?")
    if lowered in _FIRST_TIME_REPLIES:
        return "no"
    if lowered in _RETURNING_REPLIES:
        return "yes"
    return None


NO_PRIOR_ORDERS_MESSAGE = (
    "I've checked and I can't find any previous orders under this number. "
    "No problem at all — let's get your new one set up. "
    "What do you need help with?"
)


def _one_prior_order_message(order: dict[str, Any]) -> str:
    """§3 step 2 — one active order, so proceed with it automatically, but say
    WHICH one so the client can correct us, and leave the sales door open."""
    name = order.get("task") or order.get("service_name") or "your order"
    status = str(order.get("status") or "unknown").replace("_", " ")
    deadline = order.get("revised_deadline_date") or order.get("deadline_date")
    line = f"I can see one order under this number: Order {order.get('id')} — {name} — {status}"
    if deadline:
        line += f", due {deadline}"
    return (
        f"{line}. What would you like to know about it? "
        "Or if you need help with something new, just tell me."
    )


async def _handle_prior_order_lookup(
    conversation: Conversation,
    *,
    crm_client: CrmClient,
    active_orders: list[dict[str, Any]] | None = None,
) -> RouteResult:
    """The client answered YES to "have you placed an order with us before?".

    S1 used to reply with a bare *"Could you share your Order ID?"* and stop
    there — the number they are messaging from is already linked to their CRM
    record, so demanding an ID they may not have is asking for something we
    can look up ourselves. This runs the lookup instead and hands straight
    over to Support Bot Script §3's ladder:

    - **no orders** — say so plainly and continue as a new client. The script's
      own "If No Record Found" branch says treat them as new; claiming to find
      orders that aren't there, or silently ignoring their "yes", are both
      worse.
    - **one order** — §3 step 2, proceed with it automatically (confirmed on
      the conversation, so every later CRM action is scoped to it).
    - **two to five** — §3 steps 3/4. The script asks for an Order ID first
      and lists only if the client doesn't know it, but we have the list in
      hand, so showing it immediately is strictly more useful and still ends
      on "which one are you referring to?".
    - **more than five** — §3's explicit cap: ask for the Order ID directly.

    **The lookup is by PHONE, not by a client id we already hold.** That
    distinction is the whole feature: `_ensure_client_type` sets `client_type`
    from the CRM lookup whenever a record was found *at all*, and this question
    is only asked when `client_type` is still `None` — i.e. precisely when that
    lookup came back empty and `crm_client_id` was therefore never set. Reading
    `conversation.crm_client_id` here would be reading the field that is
    guaranteed blank on the path that reaches this code, so every "yes" would
    answer "no orders found" no matter what the client actually has. Re-running
    `find_client` against the number they are messaging from is what makes the
    one-order and multiple-order branches reachable, and it doubles as the
    recovery path for a `find_client` that failed open earlier in the turn.

    Never raises: both CRM calls are fail-open, and an empty result is handled
    as "no orders" — a lookup failure degrading into a normal new-client sale
    is far better than a dead end mid-funnel.
    """
    orders = active_orders
    if orders is None:
        client_id = conversation.crm_client_id
        if not client_id:
            phone = _phone_number_for(conversation)
            record = await crm_client.find_client(phone) if phone else {}
            client_id = record.get("client_id")
            if client_id:
                # Worth persisting: the earlier lookup missed it, and every
                # later CRM action in this conversation needs it. `client_type`
                # is deliberately NOT touched here -- the caller already set it
                # from the client's own "yes", and the no-orders branch below
                # owns the "they said yes but the CRM disagrees" downgrade.
                conversation.crm_client_id = client_id
            orders = record.get("active_orders") or []
            if not orders and client_id:
                orders = await crm_client.get_orders(str(client_id))
        else:
            orders = await crm_client.get_orders(str(client_id))

    if not orders:
        # They said they are recurring and the CRM disagrees. The pricing path
        # needs a decision, and "new" is the script's own fallback.
        conversation.client_type = "new"
        logger.info(
            "sales_prior_order_lookup conversation_id={} result=no_orders", conversation.id
        )
        return RouteResult(
            verbatim_reply=NO_PRIOR_ORDERS_MESSAGE,
            extra_data={"prior_order_lookup": "no_orders"},
        )

    if len(orders) == 1:
        order = orders[0]
        conversation.order_id = str(order.get("id"))
        conversation.confirmed_order_snapshot = order
        logger.info(
            "sales_prior_order_lookup conversation_id={} result=single order_id={}",
            conversation.id, conversation.order_id,
        )
        return RouteResult(
            verbatim_reply=_one_prior_order_message(order),
            extra_data={"prior_order_lookup": "single", "order_id": conversation.order_id},
        )

    conversation.pending_prior_order_lookup = True
    # S1 asks with nothing pinned, so any confirmed order answers it. Set
    # explicitly rather than left over from an earlier support re-list, which
    # would otherwise make this picker wait for a change that never comes.
    conversation.pending_order_selection_from = ""
    if len(orders) > order_identifier.MAX_ORDERS_TO_LIST:
        logger.info(
            "sales_prior_order_lookup conversation_id={} result=too_many count={}",
            conversation.id, len(orders),
        )
        return RouteResult(
            verbatim_reply=order_identifier.ASK_ORDER_ID_MESSAGE,
            extra_data={"prior_order_lookup": "ask_order_id", "order_count": len(orders)},
        )
    logger.info(
        "sales_prior_order_lookup conversation_id={} result=list count={}",
        conversation.id, len(orders),
    )
    return RouteResult(
        verbatim_reply=order_identifier.build_order_list_message(orders),
        extra_data={"prior_order_lookup": "list", "order_count": len(orders)},
    )


async def _handle_client_type_question(
    conversation: Conversation,
    message_text: str,
    *,
    customer_config: CustomerConfig,
    crm_client: CrmClient,
) -> RouteResult | None:
    """S1 step 3 + the "If No Record Found" branch.

    "Agent asks: 'Have you placed an order with us before?' If yes -> ask for
    Order ID to locate their record. If no -> treat as new client, quote from
    pricing table."

    Asked at most once (``client_type_asked``), because a client who ignores
    it has told us enough: proceed as new rather than blocking the sale on a
    question the script itself treats as a convenience.
    """
    if conversation.client_type is not None:
        return None

    if conversation.client_type_asked:
        answer = _detect_prior_order_answer(message_text)
        if answer == "yes":
            conversation.client_type = "recurring"
            conversation.sales_reask_count = 0
            logger.info(
                "sales_client_type conversation_id={} type=recurring source=client_confirmed",
                conversation.id,
            )
            # Look their orders up against the number they are messaging from
            # rather than asking for an Order ID we can resolve ourselves.
            return await _handle_prior_order_lookup(
                conversation, crm_client=crm_client
            )
        # A reply that isn't yes/no used to be silently read as an implicit
        # "no" no matter WHAT it said, and the funnel just kept marching --
        # live: "what is today weather" got "Have you placed an order..."
        # answered with "May I know your name..." next, never once
        # acknowledging the client had asked something else entirely. That
        # reading is right for "no, I need a marketing assignment" (the
        # client IS getting on with their enquiry, and the task capture
        # elsewhere in this function is what stores it) -- it is wrong for a
        # reply that reads as a genuine, unrelated QUESTION with no task/order
        # content of its own. Only that narrower case gets the honest
        # "I don't know, let me ask again" treatment; anything with a task
        # signal, or that merely fails to look like a question, still falls
        # through as before.
        if (
            answer is None
            and (_looks_like_question(message_text) or _mentions_a_question_word(message_text))
            and not _mentions_task_type_word(message_text)
            and not negotiation_service.detect_task_with_topic(message_text)
            and not negotiation_service.detect_task_topic_given(message_text)
            and not mode_detector.mentions_new_service(message_text)
        ):
            conversation.sales_reask_count = (conversation.sales_reask_count or 0) + 1
            if conversation.sales_reask_count <= MAX_SALES_REASKS:
                logger.info(
                    "sales_client_type_offtopic_reask conversation_id={} attempt={} text={!r}",
                    conversation.id, conversation.sales_reask_count, message_text[:80],
                )
                return _defer_with_note(
                    "The client's last message is unrelated to placing an order "
                    "and you have no information to answer it with. In ONE short, "
                    "natural reply: say honestly that you don't have that "
                    "information (never invent an answer), then ask again, "
                    f"naturally: \"{CLIENT_TYPE_QUESTION}\". Do not drop that "
                    "question.",
                    extra_data={"client_type_offtopic": True},
                )
            # Asked/re-asked enough times without a real answer -- give up
            # rather than loop forever, same "ask twice then move on" cap
            # every other re-ask ladder in this module uses.
            conversation.sales_reask_count = 0
        # Anything else -- an explicit "no", the client simply getting on
        # with their enquiry, or an off-topic reply that has already been
        # re-asked enough times -- is treated as a new client. The script's
        # own fallback ("If no -> treat as new client") and the "never
        # insist" principle both point the same way here.
        conversation.sales_reask_count = 0
        conversation.client_type = "new"
        logger.info(
            "sales_client_type conversation_id={} type=new source={}",
            conversation.id, "client_confirmed" if answer == "no" else "no_answer",
        )
        return None

    # A message that already names an existing order answers the question
    # before it is asked.
    if mode_detector.mentions_existing_order_reference(message_text):
        conversation.client_type = "recurring"
        return None

    conversation.client_type_asked = True
    logger.info(
        "sales_stage_transition conversation_id={} product_id={} trigger=client_type_question from=S0 to=S1",
        conversation.id, customer_config.id,
    )
    return RouteResult(
        verbatim_reply=CLIENT_TYPE_QUESTION,
        extra_data={"awaiting_client_type": True},
    )


async def _handle_recurring_next_due(
    conversation: Conversation,
    message_text: str,
    *,
    customer_config: CustomerConfig,
    crm_client: CrmClient,
) -> RouteResult | None:
    """S1's recurring-client branch: *"System automatically identifies next
    due assignment ... Quote from pricing table immediately -- no need to
    ask"* (`B8`), in the script's own words (`G11`).

    A returning client should not be interviewed. Their module schedule
    already says what is coming up, so the whole S2 questionnaire AND the
    "what do you need?" round trip collapse into one message that names the
    assignment and its price.

    Four rules keep this from firing when it shouldn't:

    - **Recurring clients only, and only before a quote exists.** A new
      client has no schedule, and a conversation with a price on it is past
      this point.
    - **Only when the client hasn't already said what they want.** A
      recurring client who opens with "I need a marketing assignment" gets
      THAT quoted -- overriding them with the schedule's guess would be the
      worst kind of clever.
    - **Looked up at most once per conversation** (`next_due_lookup_done`),
      whether or not it found anything. An empty schedule must not re-query
      Engine Room on every turn for the rest of the conversation.
    - **Silent on failure.** The lookup fails open to ``{}``, and a miss
      returns ``None`` so the ordinary "what do you need?" flow continues.
      This is a shortcut; nothing depends on it working.

    Engine Room has the data (`module_schedule_service`) but has not exposed
    a route yet, so today this always misses in production and the funnel
    behaves exactly as before. See ``crm_client.get_next_due_assignment``.
    """
    if (
        conversation.client_type != "recurring"
        or conversation.last_quoted_price is not None
        or conversation.next_due_lookup_done
        or conversation.pending_order_task is not None
        or not _has_sales_intent(conversation, message_text)
    ):
        return None

    conversation.next_due_lookup_done = True
    client_id = conversation.crm_client_id
    if not client_id:
        return None

    next_due = await crm_client.get_next_due_assignment(client_id)
    task_name = (next_due.get("task_name") or "").strip()
    if not task_name:
        logger.info(
            "sales_next_due conversation_id={} client_id={} result=none",
            conversation.id, client_id,
        )
        return None

    conversation.next_due_task = task_name
    conversation.pending_order_task = task_name[:200]
    # The schedule's own due date satisfies the S2 deadline gate -- it is a
    # real committed date from the university's calendar, not a guess, so
    # asking the client for it would be re-asking for something we know.
    # Anything unparseable is ignored rather than stored: the gate's own
    # ask-again ladder is a better outcome than a junk pricing input.
    deadline = negotiation_service.detect_explicit_deadline(str(next_due.get("deadline") or ""))
    if deadline and not negotiation_service.deadline_is_in_past(deadline):
        _set_confirmed_deadline(conversation, deadline)
    if conversation.client_university is None and next_due.get("university"):
        conversation.client_university = next_due["university"]
    if conversation.client_degree is None and next_due.get("degree"):
        conversation.client_degree = next_due["degree"]

    logger.info(
        "sales_next_due conversation_id={} client_id={} task={!r} deadline={!r}",
        conversation.id, client_id, task_name, conversation.confirmed_deadline,
    )

    if conversation.confirmed_deadline is None:
        # Priced work still needs a deadline (S4 urgency, S11 instalments).
        # Name the assignment anyway, so the client sees we already know it.
        conversation.pending_deadline_clarification = DEADLINE_GATE_SENTINEL
        conversation.sales_reask_count = 0
        return RouteResult(
            verbatim_reply=(
                f"Based on your programme, your next due assignment is {task_name}. "
                "When is it due? Please include the year — for example 20/08/2026."
            ),
            extra_data={"next_due_task": task_name, "awaiting_deadline_clarification": True},
        )

    return await _fetch_and_reply_quote(
        conversation,
        customer_config=customer_config,
        task_text=task_name,
        crm_client=crm_client,
        # Nothing is on file to discard -- the guard above requires no quote.
        new_task=True,
        lead_in=f"Based on your programme, your next due assignment is {task_name}.",
    )


async def _handle_intake_gate(
    conversation: Conversation,
    message_text: str,
    *,
    customer_config: CustomerConfig,
    ai_config: AIConfig | None = None,
) -> RouteResult | None:
    """S2 "Sales Flow — Information Gathering": collect the pricing inputs
    before any price is quoted.

    "Before quoting any price, the agent must collect the following
    information": name + referral source, university, degree programme,
    nationality, task name. This is the gate that enforces it.

    Returns the next question, or ``None`` when intake is complete (or has
    nothing left it is allowed to ask) and the caller may proceed to price.

    Three script rules are enforced here rather than in ``sales_intake``,
    because they are routing decisions:

    - **Capture always runs, for every message.** Even when this gate returns
      ``None``, anything the client volunteered in passing is on file. That is
      why capture happens before the completeness check.
    - **A recurring client skips intake entirely** (S1: "System automatically
      identifies next due assignment ... Quote from pricing table immediately
      -- no need to ask"). Re-asking a returning client for their university
      would be the exact "never asks for the same information twice"
      violation the BRD calls out.
    - **UOE is asked one extra question** ("Are you on a Bachelors or Masters
      programme?"), because that university is priced per semester rather
      than per assignment.
    """
    # Capture already ran in `_route_sales` before the S1 question, so
    # everything in this message is on file by now. Repeated here only for
    # callers that reach this gate by another path; it is idempotent (a field
    # with a value is never overwritten), so the double call is free.
    sales_intake.capture_from_message(conversation, message_text)
    _sync_region_from_nationality(conversation)

    if conversation.client_type == "recurring":
        return None

    # The client just told us they're not a student (capture set the flag).
    # The university/degree question that was open no longer applies -- drop it
    # so the funnel doesn't ask it (or re-ask it), and fall through to the next
    # field, which for a non-student is nothing left in intake -> task/deadline.
    if (
        getattr(conversation, "client_not_student", False)
        and conversation.pending_intake_field
        in (sales_intake.FIELD_UNIVERSITY, sales_intake.FIELD_DEGREE)
    ):
        conversation.pending_intake_field = None

    # S2 special case: University of Europe -- semester-based pricing needs
    # the programme level, and nothing else can substitute for it.
    if (
        sales_intake.is_university_of_europe(conversation.client_university)
        and conversation.uoe_programme_level is None
    ):
        level = sales_intake.detect_uoe_programme_level(message_text)
        if level:
            conversation.uoe_programme_level = level
            conversation.order_type = negotiation_service.ORDER_TYPE_SEMESTER_PACKAGE
            # For UOE the "Bachelors or Masters?" question IS the degree
            # question -- same field (`client_degree`), just phrased for a
            # semester-priced university. Store it so `next_missing_field`
            # sees the degree satisfied and does NOT then also ask the
            # generic "which degree programme are you on?".
            if not conversation.client_degree:
                conversation.client_degree = level.title()
            logger.info(
                "sales_uoe_level conversation_id={} level={}", conversation.id, level,
            )
        else:
            return RouteResult(
                verbatim_reply="Are you on a Bachelors or Masters programme?",
                extra_data={"awaiting_uoe_level": True},
            )

    field = sales_intake.next_missing_field(conversation)
    if field is None:
        return None

    # ── Second look: ask the model what the reply actually answered ──────
    # The detectors are regexes, so they only recognise the shapes they were
    # written for -- and tightening them (which is what stopped "Emirati"
    # being filed as a degree programme) necessarily rejects some genuine
    # answers too. "I'm in my final year of the business programme" answers
    # the degree question and no reasonable regex catches it; without this
    # the client is simply asked again until the ladder gives up.
    #
    # The model only picks a field name from a fixed enum and copies a value
    # out of the client's own words; the value then faces the SAME
    # plausibility test a regex hit would. Runs only when a question is
    # actually open and the deterministic pass captured nothing from this
    # message, so it costs at most one call per unparsed reply.
    pending_now = conversation.pending_intake_field
    if (
        pending_now
        and not sales_intake.field_value(conversation, pending_now)
        and not sales_intake.looks_like_non_answer(message_text)
    ):
        llm_field, llm_value = await sales_intake.classify_intake_answer(
            message_text,
            pending=pending_now,
            ai_config=ai_config,
            context=sales_intake.known_facts_summary(conversation) or None,
        )
        if llm_field and not sales_intake.field_value(conversation, llm_field):
            setattr(conversation, sales_intake.FIELD_ATTRS[llm_field], llm_value)
            logger.info(
                "sales_intake_captured_by_llm conversation_id={} field={} pending={}",
                conversation.id, llm_field, pending_now,
            )
            if llm_field == pending_now:
                conversation.pending_intake_field = None
                conversation.sales_reask_count = 0
            field = sales_intake.next_missing_field(conversation)
            if field is None:
                return None

    # ── Off-topic remark / a question of their own, mid-intake ───────────
    # The client said something that answers nothing (the detectors and the
    # LLM classifier both declined it) but is NOT a refusal/filler -- it reads
    # as a question or small talk of their own ("tell me today's weather"). A
    # bare re-ask makes the bot look like it ignored them, and worse it burns
    # the re-ask cap on a detour that was never a bad answer -- which is
    # exactly how a hard field got abandoned after two off-topic turns and the
    # funnel jumped ahead to the next question. Answer them via the LLM, then
    # re-ask the SAME question, keeping `pending` (so their real answer next
    # turn is still attributed) and WITHOUT marking the field asked again.
    #
    # `_looks_like_question` alone misses a repeated question with a lead-in
    # it doesn't anchor past ("i ask you what is today weather" -- the client
    # repeating themselves): the same S1 gap (`CLAUDE.md` §12.17), fixed the
    # same way -- `_mentions_a_question_word` (a bare WH-word anywhere in the
    # text) catches it, and every guard above/below this condition (field
    # already has a value, not a refusal, LLM classifier already declined it)
    # still has to hold first, so a genuine answer that happens to contain
    # "how"/"what" is never misread as off-topic.
    pending = conversation.pending_intake_field
    if (
        pending is not None
        and pending == field
        and not sales_intake.field_value(conversation, pending)
        and not sales_intake.looks_like_non_answer(message_text)
        and (_looks_like_question(message_text) or _mentions_a_question_word(message_text))
    ):
        question = sales_intake.QUESTIONS.get(field, "")
        logger.info(
            "sales_intake_offtopic conversation_id={} pending={}",
            conversation.id, pending,
        )
        return _defer_with_note(
            "The client's last message is off-topic or a question of their "
            "own -- it does not answer what you asked. In ONE short, natural "
            "reply: first briefly and honestly deal with what they said (if it "
            "is outside what you can help with here, such as the weather, say "
            "so plainly and, where useful, point them to the right place to "
            "check -- never make up an answer), then in the same message ask "
            f"them again, naturally: \"{question}\". Do not drop that question.",
            extra_data={"intake_offtopic": field},
        )

    # S2: "If client is not willing to confirm nationality or referral source
    # -- do not insist, proceed without it."
    #
    # The SOFT fields get exactly one ask and one chance to answer. If the
    # reply to an open soft question produced no value -- an outright refusal
    # ("rather not say"), a deflection ("why do you need that?"), or the
    # client simply talking about something else -- it is marked declined and
    # the funnel moves on. Only the soft fields have a declined state; a hard
    # field falls out through the re-ask cap instead.
    pending = conversation.pending_intake_field
    if (
        pending in sales_intake.SOFT_FIELDS
        and not sales_intake.field_value(conversation, pending)
    ):
        sales_intake.mark_declined(conversation, pending)
        field = sales_intake.next_missing_field(conversation)
        if field is None:
            return None
    elif pending and sales_intake.looks_like_non_answer(message_text):
        # A hard field the client refused: don't record a decline (there is
        # no such state for these), just let the capped re-ask ladder run.
        conversation.pending_intake_field = None

    logger.info(
        "sales_stage_transition conversation_id={} product_id={} trigger=intake_question from=S1 to=S2 field={}",
        conversation.id, customer_config.id, field,
    )
    return RouteResult(
        verbatim_reply=sales_intake.question_for(conversation, field),
        extra_data={"awaiting_intake_field": field},
    )


def _sync_region_from_nationality(conversation: Conversation) -> None:
    """S2: "Quote price based on client nationality (UAE or International)",
    with "If nationality not confirmed -- check client phone number country
    code" as the fallback.

    An explicitly stated nationality therefore OUTRANKS the phone-number
    inference: a UAE number used by an international student must not be
    priced on the UAE sheet once they have said so. ``None`` from the mapper
    means "no opinion" and leaves whatever the phone number derived intact --
    never a guess.
    """
    region = sales_intake.nationality_to_region(conversation.client_nationality)
    if region and conversation.client_region != region:
        logger.info(
            "sales_region_from_nationality conversation_id={} region={} nationality={}",
            conversation.id, region, conversation.client_nationality,
        )
        conversation.client_region = region


def _ensure_client_type(conversation: Conversation, client_info: dict[str, Any] | None) -> None:
    """S1 "Client Types — New vs Recurring", identification ladder steps 1-2.

    "The agent must identify whether a client is new or recurring **before
    quoting any price**. The pricing approach is different for each." The
    script's ladder is: (1) phone number, checked automatically when the
    client messages; (2) CRM login, if the client is logged into the mobile
    app; (3) Order ID, if the first two miss.

    Steps 1 and 2 are both satisfied by the CRM lookup already performed in
    ``route_message`` -- ``find_client`` resolves whichever identifier the
    channel supplied and returns ``is_recurring``. Step 3 and the "no record
    found" question live in ``_route_sales`` (``_handle_client_type_question``),
    because they need a conversational turn.

    Never downgrades a known type: once a client is known to be recurring, a
    later CRM blip returning nothing must not silently re-classify them as
    new and re-open the whole intake flow.
    """
    if conversation.client_type == "recurring":
        return
    if not client_info:
        return
    if client_info.get("is_recurring"):
        conversation.client_type = "recurring"
        logger.info(
            "sales_client_type conversation_id={} type=recurring source=crm_lookup",
            conversation.id,
        )
    elif client_info.get("client_id") or client_info.get("id"):
        # A CRM record exists but carries no orders -> a known, non-recurring
        # client. Still "new" for pricing purposes (S1: quote from the pricing
        # table), but identified, so the S1 fallback question is unnecessary.
        conversation.client_type = "new"


async def _resolve_authenticated_identity(
    conversation: Conversation, *, crm_client: CrmClient
) -> None:
    """S1 step 2 (`B2`): the client is signed in to the mobile app.

    The channel adapter authenticated them and handed us a CRM client id, so
    identity is already settled -- there is nothing to infer from a phone
    number, and nothing to ask. This runs BEFORE ``_ensure_client_type`` so a
    proven login outranks whatever the phone lookup happened to resolve
    (a shared family handset, a number saved under someone else's record).

    Recurring-ness still comes from the CRM rather than from being logged in:
    an authenticated client with no orders is *identified* but new, which is
    exactly the distinction S1 draws. ``get_orders`` fails open to ``[]``, so
    an Engine Room hiccup leaves the client identified and treated as new
    rather than blocking the conversation -- and because
    ``_ensure_client_type`` never downgrades a known ``recurring``, a later
    successful lookup can still promote them.
    """
    client_id = conversation.authenticated_client_id
    if not client_id or conversation.client_type is not None:
        return
    conversation.crm_client_id = client_id
    orders = await crm_client.get_orders(client_id)
    conversation.client_type = "recurring" if orders else "new"
    # Asking "have you ordered with us before?" of someone who is logged in
    # is exactly the "never asks for the same information twice" violation
    # the BRD calls out -- suppress the S1 fallback question outright.
    conversation.client_type_asked = True
    logger.info(
        "sales_client_type conversation_id={} type={} source=app_login client_id={}",
        conversation.id, conversation.client_type, client_id,
    )


def _money(conversation: Conversation, amount: float) -> str:
    """Every client-facing price string in this module goes through here so
    it renders in the currency Engine Room actually quoted (``pricing_rules.
    currency``, normally AED) rather than a hardcoded "$" -- see
    ``negotiation_service.format_money``. Falls back to "$" when the quote
    carries no currency (the legacy/mock contract the test suite uses)."""
    return negotiation_service.format_conversation_money(conversation, amount)


def _next_instalment(conversation: Conversation) -> dict[str, str] | None:
    """The client's next UNPAID instalment from the schedule they were actually
    quoted (``Conversation.payment_plan_schedule``), as
    ``{"amount": "<currency-formatted>", "due_date": "YYYY-MM-DD"}`` -- or
    ``None`` when there's no instalment plan on file.

    "Next" is by PAYMENT (``confirmed_instalment_numbers``), not by date -- the
    same fix as :func:`_indexed_next_instalment`, so a client who has paid #1
    and #2 is pointed at #3 rather than the first future-dated row."""
    indexed = _indexed_next_instalment(conversation)
    if indexed is None:
        return None
    _number, item = indexed
    amount = item.get("amount")
    return {
        "amount": _money(conversation, float(amount)) if amount is not None else "",
        "due_date": str(item.get("due_date") or ""),
    }


# ── S11 post-payment: "when's my next instalment / give me its link" ─────
# A client on an instalment plan comes back to ask when the next payment is
# due, or for its link (or for all of them). Answered deterministically from
# the stored schedule (`payment_plan_schedule`) + `instalment_plan_id` -- never
# from an LLM turn, which is what previously came back empty ("Sorry, I'm
# unable to reply right now").
_INSTALMENT_CTX_RE = re.compile(
    r"\b(?:instal+ments?|payment|due|schedule|dates?)\b", re.IGNORECASE
)
_INSTALMENT_LINK_WORD_RE = re.compile(r"\b(?:link|url|pay)\b", re.IGNORECASE)
_INSTALMENT_ALL_RE = re.compile(
    r"\ball\b|\bevery\b|\beach\b|\bremaining\b|\bwhole\b|\bfull\s+schedule\b|\bthe\s+rest\b|\bboth\b",
    re.IGNORECASE,
)
_INSTALMENT_NEXT_RE = re.compile(
    r"\bnext\b|\bupcoming\b|\bfollowing\b|\bother\b|\b2nd\b|\bsecond\b|\bthird\b|\b3rd\b",
    re.IGNORECASE,
)
# "How much/many have I paid" -- a summary of PAST payments, never a request
# for a link or an upcoming amount. Requires the past-tense "paid" (or the
# explicit "did i pay") so it never swallows a forward-looking "how much is
# my next instalment" question, which has no "paid" in it at all.
_INSTALMENT_PAID_QUERY_RE = re.compile(
    r"\bhow\s+(?:much|many)\b[\s\S]{0,25}\bpaid\b|"
    r"\bpaid\s+so\s+far\b|\btotal\s+(?:i\s+)?(?:have\s+)?paid\b|"
    r"\bhave\s+i\s+paid\b|\bdid\s+i\s+pay\b",
    re.IGNORECASE,
)


def _indexed_next_instalment(conversation: Conversation) -> tuple[int, dict[str, Any]] | None:
    """``(1-based number, item)`` of the next UNPAID instalment, or the last one
    when every instalment has been paid. ``None`` with no schedule.

    "Next" is by PAYMENT, not by date -- keyed on ``confirmed_instalment_
    numbers`` (which the payment webhook fills as each instalment settles). The
    old date-based version always returned the first future-dated instalment,
    so once instalment 2's date was the earliest future one it kept handing out
    the #2 link forever -- "give me the third link" re-issued #2, and paying it
    was a duplicate that produced no confirmation.

    Callers that would otherwise treat the "everything paid" fallback as if it
    were a genuine next instalment (minting a duplicate link, or answering "your
    next payment is...") must check :func:`_all_instalments_paid` first."""
    schedule = conversation.payment_plan_schedule
    if not schedule:
        return None
    paid = set(conversation.confirmed_instalment_numbers or [])
    for idx, item in enumerate(schedule, start=1):
        if idx not in paid:
            return idx, item
    return len(schedule), schedule[-1]


def _all_instalments_paid(conversation: Conversation, schedule: list[dict[str, Any]]) -> bool:
    """True once every instalment in ``schedule`` has a confirmed payment."""
    paid = set(conversation.confirmed_instalment_numbers or [])
    return bool(schedule) and len(paid) >= len(schedule)


def _instalments_paid_summary(conversation: Conversation, schedule: list[dict[str, Any]]) -> str:
    """Deterministic answer to "how much/many have I paid" -- read from
    ``confirmed_instalment_numbers`` + the stored schedule, never guessed and
    never re-issuing a link for something already settled."""
    paid_numbers = sorted(set(conversation.confirmed_instalment_numbers or []))
    paid_amount = sum(
        float(schedule[n - 1].get("amount") or 0)
        for n in paid_numbers
        if 1 <= n <= len(schedule)
    )
    total_amount = sum(float(item.get("amount") or 0) for item in schedule)
    if not paid_numbers:
        return (
            f"You haven't paid any instalments yet. Your plan has {len(schedule)} "
            f"instalments totalling {_money(conversation, total_amount)}."
        )
    if len(paid_numbers) >= len(schedule):
        return (
            f"You've paid all {len(schedule)} instalments, totalling "
            f"{_money(conversation, paid_amount)}. There's nothing further due."
        )
    return (
        f"You've paid {len(paid_numbers)} of {len(schedule)} instalments so far "
        f"({_money(conversation, paid_amount)} of {_money(conversation, total_amount)})."
    )


async def _issue_instalment_link_for(
    conversation: Conversation,
    *,
    crm_client: CrmClient,
    customer_config: CustomerConfig,
    number: int,
    amount: float,
) -> str | None:
    """Mint a payment link for instalment ``number``, carrying the plan id +
    instalment number so Engine Room can match the settled payment back to the
    schedule row. ``amount`` is the net agreed-price share (VAT + fee added at
    checkout) -- the same number shown to the client. Returns the URL, or
    ``None`` on failure."""
    method = conversation.payment_method or _default_payment_method(customer_config)
    try:
        link_response = await crm_client.create_payment_link(
            order_id=payment_reference_for(conversation),
            amount=round(float(amount), 2),
            payment_method=method,
            client_id=conversation.crm_client_id,
            client_name=conversation.client_name,
            client_phone=conversation.client_phone,
            **_instalment_link_fields(conversation.instalment_plan_id, number),
        )
    except CrmClientError:
        return None
    return await _resolved_payment_link(link_response)


async def _handle_instalment_followup_query(
    conversation: Conversation,
    message_text: str,
    *,
    customer_config: CustomerConfig,
    crm_client: CrmClient,
) -> RouteResult | None:
    """S11 post-payment follow-ups: "when's my next instalment due?", "give me
    the link for the next instalment", "give me all the instalment links".

    Deterministic, so it always answers (the LLM-composed path was returning an
    empty reply here). Only active once an instalment plan with a stored
    schedule exists."""
    if conversation.payment_plan != "instalment" or not conversation.payment_plan_schedule:
        return None
    text = message_text or ""
    # Must actually be about the instalments/payments, or a link/date question.
    if not (_INSTALMENT_CTX_RE.search(text) or _INSTALMENT_LINK_WORD_RE.search(text)):
        return None

    lowered = text.lower()
    schedule = conversation.payment_plan_schedule
    all_paid = _all_instalments_paid(conversation, schedule)

    # "How much/many have I paid" is a summary of PAST payments -- must be
    # checked before the link/next-instalment logic below, which otherwise
    # misreads the bare word "pay" in that question as a link request and,
    # once everything is already settled, re-issues a link for (or restates
    # the due date of) an instalment that was paid long ago. Once everything
    # is paid there is no "next" instalment left to ask about, so any
    # "how much/many" question at that point is necessarily about the
    # history, not a forward-looking amount.
    if _INSTALMENT_PAID_QUERY_RE.search(text) or (
        all_paid and re.search(r"\bhow\s+(?:much|many)\b", lowered)
    ):
        return RouteResult(
            verbatim_reply=_instalments_paid_summary(conversation, schedule),
            extra_data={"instalment_paid_summary": True},
        )

    wants_link = "link" in lowered or "url" in lowered or re.search(r"\bpay\b", lowered) is not None
    wants_all = bool(_INSTALMENT_ALL_RE.search(text))

    if wants_link:
        # A plain "resend my link" (no next/all/instalment qualifier) belongs to
        # the existing "resend the last link" handler, not here.
        if not (wants_all or _INSTALMENT_NEXT_RE.search(text) or _INSTALMENT_CTX_RE.search(text)):
            return None
        if not conversation.instalment_plan_id:
            return None
        if all_paid:
            return RouteResult(
                verbatim_reply=_instalments_paid_summary(conversation, schedule),
                extra_data={"instalment_paid_summary": True},
            )
        if wants_all:
            lines: list[str] = []
            for idx, item in enumerate(schedule, start=1):
                amount = float(item.get("amount") or 0)
                link = await _issue_instalment_link_for(
                    conversation, crm_client=crm_client, customer_config=customer_config,
                    number=idx, amount=amount,
                )
                if link is None:
                    return await _handle_payment_link_failure(
                        conversation, customer_config=customer_config, crm_client=crm_client,
                        method=conversation.payment_method,
                    )
                lines.append(
                    f"- Instalment {idx} of {len(schedule)} ({_money(conversation, amount)}) "
                    f"due {item.get('due_date')}: {link}"
                )
            logger.info(
                "sales_instalment_links_all conversation_id={} count={}",
                conversation.id, len(schedule),
            )
            return RouteResult(
                verbatim_reply="Here are the payment links for all your instalments:\n"
                + "\n".join(lines),
                extra_data={"instalment_links_all": True},
            )
        indexed = _indexed_next_instalment(conversation)
        if indexed is None:
            return None
        number, item = indexed
        amount = float(item.get("amount") or 0)
        link = await _issue_instalment_link_for(
            conversation, crm_client=crm_client, customer_config=customer_config,
            number=number, amount=amount,
        )
        if link is None:
            return await _handle_payment_link_failure(
                conversation, customer_config=customer_config, crm_client=crm_client,
                method=conversation.payment_method,
            )
        logger.info(
            "sales_instalment_link_next conversation_id={} number={}", conversation.id, number,
        )
        return RouteResult(
            verbatim_reply=(
                f"Here's the payment link for instalment {number} of {len(schedule)} "
                f"({_money(conversation, amount)}) due {item.get('due_date')}: {link}"
            ),
            extra_data={"instalment_link_next": number},
        )

    # No link wanted -> a DATE / schedule question.
    if wants_all or "schedule" in lowered:
        lines = [
            f"- Instalment {idx} of {len(schedule)}: {_money(conversation, float(item.get('amount') or 0))} "
            f"due {item.get('due_date')}"
            for idx, item in enumerate(schedule, start=1)
        ]
        return RouteResult(
            verbatim_reply="Here's your full instalment schedule:\n" + "\n".join(lines),
            extra_data={"instalment_schedule": True},
        )
    if all_paid:
        return RouteResult(
            verbatim_reply=_instalments_paid_summary(conversation, schedule),
            extra_data={"instalment_paid_summary": True},
        )
    indexed = _indexed_next_instalment(conversation)
    if indexed is None:
        return None
    number, item = indexed
    return RouteResult(
        verbatim_reply=(
            f"Your next payment is instalment {number} of {len(schedule)}: "
            f"{_money(conversation, float(item.get('amount') or 0))} due {item.get('due_date')}."
        ),
        extra_data={"instalment_due": number},
    )


def _mentions_task_type_word(text: str) -> bool:
    """True if ``text`` mentions any of the known task-type nouns
    (``negotiation_service.DEFAULT_TASK_TYPE_KEYWORDS`` -- essay, report,
    dissertation, presentation...). Used to recognise a task-type
    correction volunteered while a deadline is being asked for (see
    ``_looks_like_deadline_dodge`` below)."""
    lowered = (text or "").lower()
    return any(keyword in lowered for keyword in negotiation_service.DEFAULT_TASK_TYPE_KEYWORDS)


# Words that carry no pricing signal on their own: conversational filler, the
# generic "I have a <thing>" nouns, and deadline vocabulary. Whatever survives
# their removal (plus the task-type nouns) is the client's actual SUBJECT
# ("business management", "marketing") -- which is what Engine Room's
# pricing_rules.task_name values are keyed on ("Business Management
# Assignment"), and therefore the only part crm_client.match_pricing_rule can
# score against.
_TASK_TOPIC_STOPWORDS = {
    "i", "we", "me", "us", "my", "our", "a", "an", "the", "this", "that", "it", "is", "are",
    "am", "be", "was", "were", "have", "has", "had", "having", "got", "need", "needs",
    "needed", "want", "wants", "would", "will", "like", "help", "with", "for", "of", "in",
    "on", "at", "by", "to", "and", "or", "please", "can", "could", "you", "your", "hi",
    "hello", "hey", "there", "some", "any", "one", "do", "does", "doing", "done", "get",
    "give", "make", "submit", "complete", "work", "working", "task", "tasks", "job", "jobs",
    "stuff", "thing", "things", "order", "orders", "subject", "topic", "about", "regarding",
    "words", "word", "pages", "page",
    "all", "just", "only", "also", "still", "so", "then", "than", "but", "if", "as", "from",
    "up", "not", "no", "yes", "ok", "okay", "sure", "thanks", "thank", "its", "s", "t", "m",
    "re", "ll", "ve", "d",
    # Conversational acknowledgements/answers that are not a task description
    # ("no that enough" became a stored task and was quoted off, live).
    "enough", "else", "more", "less", "detail", "details", "info", "information",
    "requirement", "requirements", "fine", "good", "great", "right", "correct", "done",
    "nothing", "everything", "something", "anything", "much", "many", "very", "really",
    "actually", "maybe", "think", "know", "tell", "say", "said", "mean", "means",
    "yeah", "yep", "nope", "now", "later", "soon", "first", "second", "next",
    # "I have ANOTHER task" is the new-service trigger phrase, stored verbatim
    # as a placeholder by the mode-switch branch -- "another" was the only
    # word in it not already here, so the whole phrase counted as naming a
    # subject and the S3 resumption was willing to put a price on it.
    "another", "other", "again", "new", "proceed", "continue", "go", "hmm",
    "let", "lets",
    # Deadline vocabulary -- a deadline-only sentence must stay "topicless".
    "due", "deadline", "deadlines", "date", "dates", "time", "today", "tomorrow", "tonight",
    "yesterday", "next", "last", "coming", "week", "weeks", "month", "months", "day", "days",
    "end", "asap", "urgent", "urgently", "before", "after", "around", "soon", "morning",
    "afternoon", "evening", "night", "am", "pm",
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
    "january", "february", "march", "april", "may", "june", "july", "august", "september",
    "october", "november", "december",
}

_TASK_TYPE_TOKENS = {
    token
    for keyword in negotiation_service.DEFAULT_TASK_TYPE_KEYWORDS
    for token in keyword.lower().split()
}


# "my name is moiz" / "name: Sara" / "this is Ahmed". Deliberately does NOT
# cover "i am"/"i'm": those introduce a subject at least as often as a name
# ("I'm doing a Business Management report"), and stripping the word after
# them would delete the topic this function exists to find.
_SELF_INTRO_RE = re.compile(
    r"\b(?:my\s+name(?:'?s|\s+is)?|name\s*[:\-]|this\s+is)\s+[A-Za-z][A-Za-z'\-]*",
    re.IGNORECASE,
)


# Lead-in noise the client wraps a task in. Stripped from the FRONT only, one
# segment at a time, so nothing inside the description itself is touched.
_TASK_LEADIN_PATTERNS = [
    # Greetings.
    r"(?:hi+|hey+|hello+|yo|salaam|as-?salam(?:u|o)?\s*-?\s*alaikum|"
    r"good\s+(?:morning|afternoon|evening))",
    # Self-introduction. NOT "i am"/"i'm" -- those precede a subject at least
    # as often as a name ("I'm doing a Business Management report"), and
    # eating the next word would delete the topic.
    r"(?:my\s+name(?:'?s|\s+is)?|name\s*[:\-]|this\s+is)\s+[A-Za-z][A-Za-z'\-]*",
    # Request lead-ins.
    r"(?:i\s+(?:have|need|want|require)|i'?d\s+like|i'?m\s+looking\s+for|"
    r"looking\s+for|(?:can|could)\s+you\s+(?:please\s+)?help\s+me\s+(?:with|on)|"
    r"help\s+me\s+(?:with|on)|need\s+help\s+(?:with|on)|please)",
    # Articles left dangling once the above are gone.
    r"(?:a|an|the|some)",
]
_TASK_LEADIN_RE = re.compile(
    r"^[\s,;:.!\-]*(?:" + "|".join(_TASK_LEADIN_PATTERNS) + r")\b",
    re.IGNORECASE,
)


# A clause that states a field captured ELSEWHERE — deadline, length,
# university, degree, nationality. Anchored at the start of its own clause, so
# "assignment on university funding policy" is never mistaken for one.
#
# Live: "hi, my name is Moiz, i have a business ethics assignment, deadline is
# 7 oct 2026, 20 pages, my university is university of europe, degree:
# bachelors" stored ALL of that as the task name, and that string is what
# reaches the CRM order and what `match_pricing_rule` scores.
_TASK_NOISE_CLAUSE_RE = re.compile(
    r"^\s*(?:"
    r"(?:my\s+|the\s+)?(?:deadline|due\s*date|due)\b.*"
    r"|\d[\d,\.]*\s*(?:k|thousand)?\s*(?:words?|pages?|pgs?|pg|slides?)\b.*"
    r"|(?:my\s+|the\s+)?(?:university|uni|college|institution)\b.*"
    r"|(?:my\s+|the\s+)?(?:degree|programme|program|course)\b.*"
    r"|(?:my\s+|the\s+)?nationality\b.*"
    r"|(?:i\s+am|i'?m)\s+(?:from|a|an)\b.*"
    # A bare degree value. The degree question's answer gets merged into the
    # task by whichever capture path is open at the time, and "bs"/"mba" are
    # in no stopword list — so the task read as having a subject and the
    # "what's the assignment about?" step was skipped, straight into a
    # manual-pricing escalation.
    r"|(?:my\s+)?(?:degree\s*(?:is|:)?\s*)?"
    r"(?:bs|ba|bsc|bcom|bba|btech|be|llb|ma|msc|mba|mcom|mtech|llm|phd|mphil"
    r"|bachelor'?s?|master'?s?|doctorate)\s*"
    r")\s*$",
    re.IGNORECASE,
)


# "task is X" / "assignment: X" / "my project is X" -- the client naming the
# field and its value together. The value stops at the first clause boundary,
# so "task is strategic management , university ARU , degree MBA" yields just
# "strategic management".
_LABELLED_TASK_RE = re.compile(
    r"\b(?:my\s+|the\s+)?"
    r"(?:task|assignment|project|paper|report|essay|dissertation|thesis|coursework|work)"
    r"\s*(?:is|:|=|-)\s*"
    r"(?P<value>[^,;.!?\n]{3,80})",
    re.IGNORECASE,
)


def _labelled_task_statement(text: str | None) -> str | None:
    """The value of an explicit "task is X" statement, or ``None``.

    Rejects a value that names no subject of its own ("task is due friday"),
    so the label alone can never promote filler into the task field.
    """
    match = _LABELLED_TASK_RE.search(text or "")
    if not match:
        return None
    value = (match.group("value") or "").strip(" ,;:.!-")
    if not value or _task_text_lacks_topic(value):
        return None
    return value


def _strip_other_field_clauses(text: str) -> str:
    """Reduce a captured task to its distinct, work-describing clauses.

    Three passes, and all three are needed because several capture paths can
    each merge the same turn's text:

    1. drop clauses that merely restate another captured field (deadline,
       length, university, degree, nationality);
    2. drop exact repeats;
    3. drop any clause wholly contained in another — "assignment" adds nothing
       next to "business ethics assignment".

    Live: a single answer produced
    ``"assignment, business ethics assignment, business ethics assignment -
    business ethics assignment, 20 pages, deadline is 9 oct 2026,"`` as the
    task name. Deduplicating here rather than at each merge site makes the
    result the same however many paths fire, which is the only version of this
    that stays correct as paths are added.
    """
    parts = [p.strip() for p in re.split(r"\s*[,;]\s*|\s+-\s+", text)]
    kept: list[str] = []
    seen: set[str] = set()
    for part in parts:
        if not part or _TASK_NOISE_CLAUSE_RE.match(part):
            continue
        key = " ".join(part.lower().split())
        if key in seen:
            continue
        seen.add(key)
        kept.append(part)

    # Longest first so a subsumed clause is always the one dropped.
    distinct: list[str] = []
    for part in sorted(kept, key=len, reverse=True):
        lowered = " ".join(part.lower().split())
        if any(lowered in " ".join(other.lower().split()) for other in distinct):
            continue
        distinct.append(part)
    # Restore the client's original ordering.
    ordered = [p for p in kept if p in distinct]
    return ", ".join(ordered).strip(" ,;:.!-") if ordered else text


def _clean_task_text(text: str | None, *, client_name: str | None = None) -> str:
    """Strip greeting/introduction/lead-in noise from a captured task.

    Capture deliberately takes the WHOLE message, so a client who volunteers
    several facts at once loses none of them — but that also means
    *"hi my name is Moiz, i have a business ethics assignment of 50 pages"*
    was stored verbatim as the task, and that string is what reaches the CRM
    order as its task name and what ``match_pricing_rule`` scores.

    Only leading segments are removed, repeatedly, until the text stops
    shrinking. **Never returns something less identifiable than it was given**:
    if cleaning empties the text, or costs it the subject it had, the original
    is returned unchanged. Losing a topic here would turn a priceable task into
    a manual-pricing escalation, which is far worse than an untidy string.
    """
    original = (text or "").strip()
    if not original:
        return original

    cleaned = original
    if client_name:
        # "i am abbas" / "i'm abbas" — removed ONLY when the word after the
        # verb is the client's known name. The generic `i am`/`i'm` form is
        # deliberately left alone by `_TASK_LEADIN_PATTERNS` because it
        # usually precedes a subject ("I'm doing a Business Management
        # report"); tying it to the captured name makes it safe, and without
        # it "abbas" counted as the assignment's topic.
        cleaned = re.sub(
            rf"\b(?:i\s*am|i'?m|this\s+is|my\s+name(?:'?s|\s+is)?)\s+"
            rf"{re.escape(client_name)}\b[\s,;:.!\-]*",
            " ",
            cleaned,
            flags=re.IGNORECASE,
        ).strip()
    for _ in range(8):  # bounded; each pass removes at most one segment
        stripped = _TASK_LEADIN_RE.sub("", cleaned, count=1).strip(" ,;:.!-\t\n")
        if stripped == cleaned:
            break
        cleaned = stripped
    if client_name:
        # A bare leftover first name ("moiz, business ethics assignment").
        cleaned = re.sub(
            rf"^\s*{re.escape(client_name)}\b[\s,;:.!\-]*", "", cleaned, flags=re.IGNORECASE
        ).strip(" ,;:.!-\t\n")
    # ...then the clauses that just repeat deadline / length / university /
    # degree / nationality, all of which are captured in their own fields.
    cleaned = _strip_other_field_clauses(cleaned)

    if not cleaned:
        return original
    if _task_text_lacks_topic(cleaned, client_name=client_name):
        # Cleaning left no subject. Restore the original ONLY if the original
        # had a real one — compared against the original with its noise
        # clauses removed, not the raw string. Raw, a stray "bs" (the degree
        # answer, merged in by whichever capture path was open) counted as the
        # subject, so this net kept restoring a task that had none and the
        # "what's the assignment about?" step was skipped.
        denoised = _strip_other_field_clauses(original)
        if not _task_text_lacks_topic(denoised, client_name=client_name):
            return original
    return cleaned


def _set_task_text(conversation: Conversation, text: str | None) -> str:
    """The one place ``pending_order_task`` is written from client text.

    Cleaning here rather than at each call site keeps the stored value
    consistent no matter which capture path found it, and makes the merge path
    idempotent (the concatenated result is re-cleaned).

    **Returns the cleaned text** so a caller holding the raw string can adopt
    it. That return value is not cosmetic: `_fetch_and_reply_quote` re-assigns
    its own `task_text` argument onto the conversation, so a caller that kept
    the raw version silently undid the cleaning a moment after it happened —
    which is exactly how "business ethics assignment - business ethics
    assignment, 20 pages, deadline is 9 oct 2026," ended up as a task name.
    The pricing lookup gets the clean string too, which is strictly better
    input for `match_pricing_rule`.
    """
    cleaned = _clean_task_text(text, client_name=conversation.client_name)[:200]
    conversation.pending_order_task = cleaned
    return cleaned


def _task_text_lacks_topic(text: str, *, client_name: str | None = None) -> bool:
    """True when ``text`` names no actual subject -- only filler, a bare
    task-type noun and/or a deadline ("i have a task", "i need help with an
    assignment", "deadline is friday").

    Such a string is unpriceable by construction: ``match_pricing_rule``
    scores the fraction of a rule's tokens ("business", "management",
    "assignment") present in it, and filler contributes none. This is the
    check that distinguishes a placeholder worth *replacing/merging into*
    from a real task description worth protecting.

    **The client's own NAME is not a subject.** Live transcript: *"hi, my name
    is moiz, i have an assignment"* was captured whole as the task, and "moiz"
    -- in no stopword list, because it is a name -- made this return False. So
    the "what's the assignment about?" step was skipped, the funnel went
    straight to length and deadline, and the quote escalated for manual pricing
    against a task string that never named a subject. Both the introduction
    phrasing and the already-captured ``client_name`` are removed before the
    check, since either may be present without the other.
    """
    cleaned = _SELF_INTRO_RE.sub(" ", text or "")
    words = set(re.findall(r"[a-z]+", cleaned.lower()))
    if client_name:
        words -= set(re.findall(r"[a-z]+", client_name.lower()))
    return not (words - _TASK_TOPIC_STOPWORDS - _TASK_TYPE_TOKENS)


def _task_text_is_quotable(text: str | None) -> bool:
    """True when a stored ``pending_order_task`` is worth sending to the
    pricing lookup at all -- it names a task type, a subject, or both."""
    if not text:
        return False
    return _mentions_task_type_word(text) or not _task_text_lacks_topic(text)


def _looks_like_deadline_dodge(message_text: str) -> bool:
    """True when a reply to "what's your deadline?" clearly isn't answering
    it -- a pause/decline signal, an outright objection, a question of its
    own (even without a "?", see ``_looks_like_question``), or a task-type
    correction volunteered instead ("actually not essay, dissertation
    chapter" -- a live-issue report: this used to get stored VERBATIM as the
    deadline). Deliberately narrow beyond these specific non-answer shapes:
    this module has no real date-parsing library (see
    ``negotiation_service.py``'s own module comment), so anything else is
    still accepted at face value as a (possibly informally worded) deadline
    statement, preserving the existing zero-validation convention -- this
    only distinguishes a genuine dodge from "some kind of answer" for the
    S2 gate's "twice dodge -> why -> third dodge escalate" loop (§4.1)."""
    stripped = (message_text or "").strip()
    if not stripped:
        return True
    if negotiation_service.detect_decline_reply(stripped):
        return True
    if negotiation_service.detect_price_objection(stripped) is not None:
        return True
    has_date_signal = bool(
        negotiation_service.detect_explicit_deadline(stripped)
        or negotiation_service.detect_ambiguous_deadline(stripped)
    )
    if not has_date_signal and _looks_like_question(stripped):
        return True
    if not has_date_signal and _mentions_task_type_word(stripped):
        return True
    return False


# Deadline shapes the date-specific detectors above don't cover on their own:
# durations ("in 2 weeks", "3 days"), month names, numeric dates, a bare year,
# and the urgency words clients use instead of a date.
_DEADLINE_SIGNAL_RE = re.compile(
    r"\b(?:asap|urgent(?:ly)?|immediately|today|tonight|tomorrow|deadline|due|"
    r"(?:in\s+)?\d+\s*(?:day|week|month|hour)s?|"
    r"(?:next|this|coming|end\s+of|by|before|within)\s+(?:the\s+)?\w+|"
    r"\d{1,2}\s*[/-]\s*\d{1,2}|"
    r"jan\w*|feb\w*|mar\w*|apr\w*|may|jun\w*|jul\w*|aug\w*|sep\w*|oct\w*|nov\w*|dec\w*|"
    r"20\d{2})\b",
    re.IGNORECASE,
)


def _looks_like_deadline_answer(message_text: str) -> bool:
    """True when a reply to "what's your deadline?" actually refers to a TIME.

    ``_looks_like_deadline_dodge`` only recognises specific non-answer shapes
    (a decline, an objection, a question, a task-type correction); everything
    else was accepted at face value and stored verbatim as the deadline. So
    "no that enough" and "show price" became the confirmed deadline and a
    price was quoted against them -- turnaround time is a real pricing input,
    so that is a wrong number, not just a cosmetic wart.

    Positive evidence is required instead: an explicit date, a relative one, a
    duration, a month, or an urgency word. A bare number counts here so the
    existing ``bare_number`` branch downstream can ask what it refers to,
    rather than this function rejecting it with different wording."""
    stripped = (message_text or "").strip()
    if not stripped:
        return False
    if (
        negotiation_service.detect_explicit_deadline(stripped)
        or negotiation_service.detect_ambiguous_deadline(stripped)
        or negotiation_service.resolve_relative_deadline(stripped)
    ):
        return True
    if stripped.replace(",", "").replace("$", "").strip().isdigit():
        return True
    return bool(_DEADLINE_SIGNAL_RE.search(stripped))


# ── S2 task length (word / page count) ──────────────────────────────────
# Captures a length the client states in whatever shape they use -- "400
# words", "2500 words", "20 pages", "30 pgs", "1500-2000 words", "10k words",
# "10,000 words", "15 slides". Nothing is hardcoded to a specific number; the
# unit is what makes it a length. Used only as a record/task-gathering step --
# it is NOT a pricing key, so a slightly odd normalisation never mis-prices.
# Two rules that look like detail and are not. The range separator is
# REQUIRED when a second number is present, and neither number may end on
# punctuation -- with the separator optional and `[\d,\.]` able to swallow a
# trailing comma, "deadline is 7 oct 2026, 20 pages" parsed as the range
# 2026-20 and the client was shown "Length: 2026-20 pages".
_ORDER_LENGTH_RE = re.compile(
    r"\b(\d(?:[\d,\.]{0,5}\d)?)\s*(k|thousand)?"
    r"(?:\s*(?:-|–|to|and)\s*(\d(?:[\d,\.]{0,5}\d)?))?\s*"
    r"(words?|word\s*count|pages?|pgs?|pg|slides?)\b",
    re.IGNORECASE,
)


def _detect_order_length(text: str) -> str | None:
    """Normalise a stated word/page/slide count to "<n> <unit>", or ``None``
    when the message names no length. Generalises across phrasings and numbers;
    a bare number with no unit is deliberately NOT a length here (that is
    handled only while the length question is the open one)."""
    match = _ORDER_LENGTH_RE.search(text or "")
    if not match:
        return None
    n1, thousands, n2, unit = match.groups()
    unit_l = unit.lower()
    if unit_l.startswith("page") or unit_l in ("pg", "pgs"):
        norm_unit = "pages"
    elif unit_l.startswith("slide"):
        norm_unit = "slides"
    else:
        norm_unit = "words"

    def _clean_num(n: str) -> str:
        return (n or "").replace(",", "").replace(".", "").strip()

    value = _clean_num(n1)
    if thousands and value.isdigit():
        value = str(int(value) * 1000)
    if n2:
        value = f"{value}-{_clean_num(n2)}"
    return f"{value} {norm_unit}"[:40]


# The client saying there is no fixed length -- do not store anything, and do
# not ask again. Whole-message-ish patterns (not a fixed list of numbers), so
# it covers "doesn't matter", "any is fine", "not fixed", "no limit", "up to
# you", "whatever", "flexible", "no preference", etc.
_NO_FIXED_LENGTH_RE = re.compile(
    r"\b(?:doesn'?t\s+matter|does\s+not\s+matter|not?\s+(?:fixed|set|sure|specified|decided|important|really)"
    r"|no\s+(?:fixed\s+)?(?:limit|length|word\s*count|preference|specific|idea|set\s+length)"
    r"|any(?:thing)?(?:\s+(?:is\s+)?(?:fine|works|ok|okay))?"
    r"|whatever|up\s+to\s+you|you\s+decide|as\s+(?:you\s+)?(?:like|prefer|needed|required)"
    r"|flexible|open|depends|don'?t\s+know|dont\s+know|no\s+idea)\b",
    re.IGNORECASE,
)


def _looks_like_no_fixed_length(text: str) -> bool:
    return bool(_NO_FIXED_LENGTH_RE.search(text or ""))


def _advance_after_length(
    conversation: Conversation, customer_config: CustomerConfig
) -> RouteResult | None:
    """Once the length is resolved (given or declined), keep the task ->
    length -> deadline -> quote order: ask the deadline if it isn't known yet,
    otherwise return ``None`` so the caller falls through to the quote (the S3
    resumption block re-quotes with everything on file)."""
    if (
        conversation.confirmed_deadline is None
        and conversation.pending_deadline_clarification is None
    ):
        conversation.pending_deadline_clarification = DEADLINE_GATE_SENTINEL
        conversation.sales_reask_count = 0
        logger.info(
            "sales_stage_transition conversation_id={} product_id={} trigger=deadline_gate_after_length",
            conversation.id, customer_config.id,
        )
        return RouteResult(
            verbatim_reply=(
                "Got it. And what's your deadline for this? Please include the "
                "year — for example 20/08/2026."
            ),
            extra_data={"awaiting_deadline_clarification": True, "deadline_gate": True},
        )
    return None


def _ask_task_gathering_step(
    conversation: Conversation, customer_config: CustomerConfig, *, prefix: str = ""
) -> RouteResult | None:
    """The task-gathering sequence run before the deadline/quote: first make
    sure we know WHAT the task is about (subject), then HOW LONG it is. Returns
    the next question, or ``None`` when both are already resolved.

    Order matters and was a live issue: the length ("how many words/pages?")
    must never be asked before the subject is known -- a client who said only
    "I have an assignment" was asked its length before being asked what the
    assignment was even about."""
    task = conversation.pending_order_task
    if not task:
        return None
    # 1) Subject/topic. We have a task TYPE word ("assignment") but no subject.
    #    Asked once (shares ``task_clarification_asked`` with the pricing-time
    #    clarify, so the two never both fire).
    if (
        _task_text_lacks_topic(task, client_name=conversation.client_name)
        and not conversation.pending_task_description
        and not conversation.task_clarification_asked
    ):
        conversation.pending_task_description = True
        conversation.task_clarification_asked = True
        conversation.sales_reask_count = 0
        logger.info(
            "sales_stage_transition conversation_id={} product_id={} trigger=task_description_gate",
            conversation.id, customer_config.id,
        )
        return RouteResult(
            verbatim_reply=(
                f"{prefix}Sure — what's the assignment about? Just the subject "
                "or topic is fine (for example: \"Marketing assignment on "
                "consumer behaviour\")."
            ),
            extra_data={"awaiting_task_description": True},
        )
    # 2) Length (words/pages), once the subject is known.
    if (
        not conversation.order_length
        and not conversation.order_length_declined
        and not conversation.pending_length_question
    ):
        conversation.pending_length_question = True
        conversation.sales_reask_count = 0
        logger.info(
            "sales_stage_transition conversation_id={} product_id={} trigger=length_gate from=S2 to=S2",
            conversation.id, customer_config.id,
        )
        return RouteResult(
            verbatim_reply=(
                f"{prefix}Roughly how many words or pages is it? If there's no "
                "set length, just let me know."
            ),
            extra_data={"awaiting_length": True},
        )
    return None


def _advance_after_task_description(
    conversation: Conversation, customer_config: CustomerConfig
) -> RouteResult | None:
    """After the subject is captured, ask the length (then the deadline)."""
    if (
        not conversation.order_length
        and not conversation.order_length_declined
        and not conversation.pending_length_question
    ):
        conversation.pending_length_question = True
        conversation.sales_reask_count = 0
        return RouteResult(
            verbatim_reply=(
                "Got it. Roughly how many words or pages is it? If there's no "
                "set length, just let me know."
            ),
            extra_data={"awaiting_length": True},
        )
    return _advance_after_length(conversation, customer_config)


async def _handle_task_description_gate(
    conversation: Conversation,
    message_text: str,
    *,
    customer_config: CustomerConfig,
) -> RouteResult | None:
    """Process the reply to "what's the assignment about?".

    Merges the subject the client gives into ``pending_order_task`` (the token
    matcher only gains from more words), then moves on to the length. An
    off-topic reply / a question of their own is answered by the LLM and the
    question re-asked."""
    if conversation.last_quoted_price is not None:
        return None
    if not getattr(conversation, "pending_task_description", False):
        return None

    text = (message_text or "").strip()
    # Off-topic / a question of their own that doesn't describe the task.
    if (
        _looks_like_question(text)
        and not _mentions_task_type_word(text)
        and not negotiation_service.detect_task_topic_given(text)
    ):
        return _defer_with_note(
            "The client's last message is off-topic or a question of their own "
            "-- it doesn't say what the assignment is about. In ONE short, "
            "natural reply: first briefly and honestly deal with what they said "
            "(never make up an answer), then ask them again, naturally: "
            "\"What's the assignment about — the subject or topic?\". Do not "
            "drop that question.",
            extra_data={"task_desc_offtopic": True},
        )

    if text and not sales_intake.looks_like_non_answer(text):
        existing = conversation.pending_order_task or ""
        if text.lower() not in existing.lower():
            _set_task_text(conversation, f"{existing} - {text}" if existing else text)
    conversation.pending_task_description = False
    logger.info(
        "sales_task_description_captured conversation_id={} task={!r}",
        conversation.id, (conversation.pending_order_task or "")[:80],
    )
    return _advance_after_task_description(conversation, customer_config)


async def _handle_length_gate(
    conversation: Conversation,
    message_text: str,
    *,
    customer_config: CustomerConfig,
) -> RouteResult | None:
    """Process the reply to "how many words or pages is it?".

    The ASK itself happens on the quote path (task known, before the deadline);
    this handles the client's answer, wherever in the flow it lands, so a bare
    "2500 words" that carries no other signal is still understood:

    * a stated length is captured and we move on to the deadline;
    * "doesn't matter" / "any" / "not fixed" marks it declined -- never stored,
      never asked again;
    * an off-topic reply / a question of their own is answered by the LLM and
      the question re-asked (the gate stays open);
    * anything else that isn't a length is taken as "no set length" and the
      funnel moves on rather than looping.
    """
    if conversation.last_quoted_price is not None:
        return None
    if not getattr(conversation, "pending_length_question", False):
        return None

    length = _detect_order_length(message_text)
    if not length:
        # A bare number ("2500", "20") while the length question is open is the
        # count -- default the unit to words, the usual case for written work.
        bare = re.fullmatch(r"\s*(\d[\d,\.]{0,6})\s*", message_text or "")
        if bare:
            length = f"{bare.group(1).replace(',', '').replace('.', '')} words"
    if length:
        conversation.order_length = length[:40]
        conversation.pending_length_question = False
        logger.info(
            "sales_length_captured conversation_id={} length={!r}",
            conversation.id, conversation.order_length,
        )
        return _advance_after_length(conversation, customer_config)

    if _looks_like_no_fixed_length(message_text):
        conversation.order_length_declined = True
        conversation.pending_length_question = False
        logger.info("sales_length_declined conversation_id={}", conversation.id)
        return _advance_after_length(conversation, customer_config)

    if _looks_like_question(message_text):
        return _defer_with_note(
            "The client's last message is off-topic or a question of their own "
            "-- it does not say how long the work is. In ONE short, natural "
            "reply: first briefly and honestly deal with what they said (if it "
            "is outside what you can help with here, such as the weather, say "
            "so plainly and never make one up), then ask them again, naturally: "
            "\"Roughly how many words or pages is it?\". Do not drop that "
            "question.",
            extra_data={"length_offtopic": True},
        )

    # Not a length, not a decline, not a question -- take it as "no set length"
    # and move on. Never stored, never re-asked (the client didn't give one).
    conversation.order_length_declined = True
    conversation.pending_length_question = False
    return _advance_after_length(conversation, customer_config)


def _looks_like_incomplete_deadline_answer(message_text: str) -> str | None:
    """Returns a short reason label when a deadline-clarification reply is a
    bare, under-specified date reference the bot shouldn't confidently act
    on -- a weekday/relative mention with no exact date ("Friday"), a bare
    day number with no month/year ("24", "25"), or any other bare number
    ("500" -- scenario-matrix "client sends only numbers": ask what it
    refers to, don't guess). Returns ``None`` once the reply already
    contains an explicit, complete date (``negotiation_service.
    detect_explicit_deadline``) -- nothing ambiguous left to confirm."""
    stripped = (message_text or "").strip()
    if negotiation_service.detect_explicit_deadline(stripped):
        return None
    if negotiation_service.detect_ambiguous_deadline(stripped):
        return "ambiguous_relative"
    bare_number = stripped.replace(",", "").replace("$", "").strip()
    if bare_number.isdigit():
        return "bare_number"
    return None


def _is_dba_task(conversation: Conversation) -> bool:
    """True when this conversation is about a DBA (assignment, task, or thesis).

    Broader than the ``dba_thesis`` order type on purpose -- the portal-deadline
    flow applies to a "DBA assignment" too (which is priced as a single
    assignment, so its order type is NOT ``dba_thesis``). Reads any DBA/doctoral
    mention in the task text or the client's degree; the order type isn't set
    until quote time, but this flow has to know at the deadline gate."""
    if conversation.order_type == negotiation_service.ORDER_TYPE_DBA_THESIS:
        return True
    task = conversation.pending_order_task or ""
    degree = getattr(conversation, "client_degree", None) or ""
    return negotiation_service.mentions_dba(f"{task} {degree}")


async def _handle_portal_for_deadline(
    conversation: Conversation,
    message_text: str,
    *,
    customer_config: CustomerConfig,
    crm_client: CrmClient,
) -> RouteResult | None:
    """DBA-only: the reply to "share your portal login + link" (asked when a
    DBA client couldn't state their deadline).

    On receiving credentials and/or a link: store them (login encrypted, link
    in the clear), mark ``dba_deadline_via_portal`` so the deadline gate is
    bypassed, and PROCEED straight into the quote -- the whole point is that the
    sale continues without a deadline; a human confirms it from the portal after
    payment. If neither creds nor a link arrive, re-ask once or twice, then
    proceed anyway (never stall the funnel on the missing login). Returns
    ``None`` when we aren't waiting on this."""
    if not conversation.pending_portal_for_deadline:
        return None

    has_creds = sales_intake.looks_like_portal_credentials(message_text)
    link = sales_intake.extract_url(message_text)

    async def _proceed_to_quote(prefix: str) -> RouteResult:
        conversation.pending_portal_for_deadline = False
        conversation.dba_deadline_via_portal = True
        conversation.sales_reask_count = 0
        quote = await _fetch_and_reply_quote(
            conversation,
            customer_config=customer_config,
            task_text=conversation.pending_order_task or "DBA thesis",
            crm_client=crm_client,
            new_task=True,
        )
        if quote is not None and quote.verbatim_reply:
            quote = replace(quote, verbatim_reply=f"{prefix}\n\n{quote.verbatim_reply}")
            return quote
        if quote is not None:
            return quote
        return RouteResult(
            verbatim_reply=f"{prefix} I'll have your pricing ready in a moment.",
            extra_data={"dba_portal_deadline_captured": True},
        )

    if has_creds or link:
        if has_creds:
            _store_portal_credentials(conversation, message_text)
        if link:
            conversation.portal_link = link
        logger.info(
            "sales_stage_transition conversation_id={} product_id={} "
            "trigger=dba_portal_deadline_captured creds={} link={}",
            conversation.id, customer_config.id, bool(has_creds), bool(link),
        )
        return await _proceed_to_quote(
            "Thanks — our team will confirm your exact deadline from your portal and "
            "let you know shortly. In the meantime, here's your pricing:"
        )

    # No usable login yet -- ask again, but never stall forever.
    conversation.sales_reask_count += 1
    if conversation.sales_reask_count > MAX_SALES_REASKS:
        logger.info(
            "sales_stage_transition conversation_id={} product_id={} "
            "trigger=dba_portal_deadline_giveup from=S2",
            conversation.id, customer_config.id,
        )
        return await _proceed_to_quote(
            "No problem — we'll sort your exact deadline out with you separately. "
            "Here's your pricing in the meantime:"
        )
    return RouteResult(
        verbatim_reply=(
            "To confirm your deadline from the portal, could you share your login "
            "(username/email and password) and the portal link?"
        ),
        extra_data={"dba_portal_deadline_reask": conversation.sales_reask_count},
    )


async def _handle_deadline_clarification_response(
    conversation: Conversation,
    message_text: str,
    *,
    customer_config: CustomerConfig,
    crm_client: CrmClient,
) -> RouteResult | None:
    """If we're awaiting the client's answer to "what's your deadline?"
    (``Conversation.pending_deadline_clarification`` set), this is that
    answer -- or a dodge of it. Highest priority in ``_route_sales`` -- this
    is a "we asked a specific question, awaiting THIS exact answer" state,
    the same precedence ``route_message``'s own ``pending_cancel_choice``
    check already gets. Returns ``None`` if no clarification is currently
    pending.

    A genuine answer (``_looks_like_deadline_dodge`` says no) is stored
    VERBATIM as the confirmed deadline -- this module has no real
    date-parsing library, a real Backend Delivery module would normalize it
    properly (``negotiation_service.py``'s own module comment). When the
    clarification was specifically the S2 hard gate or a deadline-change
    request (``DEADLINE_GATE_SENTINEL``/``DEADLINE_CHANGE_SENTINEL`` --
    distinct from the pre-existing ambiguous-relative-date clarification,
    which stores the raw ambiguous phrase itself and keeps its original
    acknowledge-only behaviour so it doesn't regress the pre-existing
    "task + ambiguous deadline -> confirm -> separate quote request" flow),
    the deadline being known was the ONLY thing blocking a quote, so this
    proceeds straight into ``_fetch_and_reply_quote`` instead of just
    acknowledging -- no extra round trip.

    A dodge (§4.1: "refuses or dodges the deadline twice") increments
    ``Conversation.sales_reask_count``: the 1st dodge re-asks plainly, the
    2nd re-asks with a reason ("so I can price it accurately"), and a 3rd
    escalates to a human rather than looping forever.
    """
    if conversation.pending_deadline_clarification is None:
        return None

    gate_reason = conversation.pending_deadline_clarification

    # ── DBA-only: client can't state the deadline -> portal lookup ───────
    # For a DBA thesis, "i don't know" / "no deadline yet" isn't a dodge to
    # re-ask: we collect the client's portal login + link so a human confirms
    # the deadline from the portal later, and the funnel proceeds WITHOUT a
    # deadline (quote/negotiate/pay). Any OTHER task type still hits the normal
    # ask-twice-then-escalate ladder below -- this is DBA-specific by design.
    if (
        not conversation.dba_deadline_via_portal
        and _is_dba_task(conversation)
        and sales_intake.looks_like_unknown_deadline(message_text)
        and not negotiation_service.detect_explicit_deadline(message_text)
    ):
        conversation.pending_deadline_clarification = None
        conversation.pending_portal_for_deadline = True
        conversation.sales_reask_count = 0
        logger.info(
            "sales_stage_transition conversation_id={} product_id={} "
            "trigger=dba_unknown_deadline_portal from=S2",
            conversation.id, customer_config.id,
        )
        return RouteResult(
            verbatim_reply=(
                "No problem — for a DBA thesis we can confirm the exact deadline from "
                "your university portal. Could you share your portal login "
                "(username/email and password) along with the portal link? Your "
                "details are kept secure and used only to check your deadline."
            ),
            extra_data={"dba_portal_deadline_requested": True},
        )

    if _looks_like_deadline_dodge(message_text):
        stripped = message_text.strip()
        # A task-type correction volunteered instead of a deadline
        # ("actually not essay, dissertation chapter") is real, useful
        # information -- capture it (rather than silently discard it) so the
        # eventual quote reflects the corrected task, same as any other
        # opportunistic task capture in this module.
        is_task_correction = bool(
            not (
                negotiation_service.detect_explicit_deadline(stripped)
                or negotiation_service.detect_ambiguous_deadline(stripped)
            )
            and _mentions_task_type_word(stripped)
        )
        if is_task_correction:
            _set_task_text(conversation, stripped)
        conversation.sales_reask_count += 1
        if conversation.sales_reask_count > MAX_SALES_REASKS:
            conversation.pending_deadline_clarification = None
            return await _escalate_unclassifiable_reply(
                conversation,
                message_text,
                customer_config=customer_config,
                crm_client=crm_client,
                reason=REASON_DEADLINE_NOT_PROVIDED,
            )
        # A genuine question ("first tell me what topic i tell you for
        # assignment") deserves an actual reminder of what's on file, not
        # just the same question repeated back with no acknowledgement.
        reminder = ""
        if not is_task_correction and _looks_like_question(stripped) and conversation.pending_order_task:
            reminder = f'You mentioned: "{conversation.pending_order_task}". '
        elif is_task_correction:
            reminder = f'Got it — noted your task as "{conversation.pending_order_task}". '
        if conversation.sales_reask_count >= 2:
            return RouteResult(
                verbatim_reply=(
                    f"{reminder}So I can price this accurately, could you let me know your deadline for this?"
                ),
                extra_data={"deadline_reask": conversation.sales_reask_count},
            )
        return RouteResult(
            verbatim_reply=f"{reminder}Could you let me know your deadline for this? Please include the year — for example 20/08/2026.",
            extra_data={"deadline_reask": conversation.sales_reask_count},
        )

    # "today"/"tomorrow" are unambiguous relative to the current date, so
    # resolve them straight to a real DD/MM/YYYY date instead of asking for an
    # exact one (a named weekday like "Friday" stays None here and still gets
    # the exact-date question below, since "which Friday?" is genuinely
    # ambiguous). When resolved, this is a complete answer -- skip the
    # incomplete-answer check entirely.
    # Not a dodge, but not about time either ("no that enough", "show price").
    # Same re-ask ladder as a dodge -- ask twice, escalate on the third -- but
    # never store it: a wrong deadline silently prices the whole job wrong.
    if not _looks_like_deadline_answer(message_text):
        conversation.sales_reask_count += 1
        if conversation.sales_reask_count > MAX_SALES_REASKS:
            conversation.pending_deadline_clarification = None
            return await _escalate_unclassifiable_reply(
                conversation,
                message_text,
                customer_config=customer_config,
                crm_client=crm_client,
                reason=REASON_DEADLINE_NOT_PROVIDED,
            )
        return RouteResult(
            verbatim_reply=(
                "Sorry — I still need the deadline before I can price this. "
                "When do you need it by? A date like 24/07/2026 works, or "
                "something like \"next Friday\" or \"in 2 weeks\"."
            ),
            extra_data={
                "deadline_reask": conversation.sales_reask_count,
                "deadline_not_a_date": True,
            },
        )

    resolved_relative = negotiation_service.resolve_relative_deadline(message_text)

    incomplete_reason = None if resolved_relative else _looks_like_incomplete_deadline_answer(message_text)
    if incomplete_reason is not None:
        conversation.sales_reask_count += 1
        if conversation.sales_reask_count > MAX_SALES_REASKS:
            conversation.pending_deadline_clarification = None
            return await _escalate_unclassifiable_reply(
                conversation,
                message_text,
                customer_config=customer_config,
                crm_client=crm_client,
                reason=REASON_DEADLINE_NOT_PROVIDED,
            )
        stripped_reply = message_text.strip()[:60]
        if incomplete_reason == "bare_number":
            # Scenario-matrix "client sends only numbers": a bare number here
            # could mean a day-of-month, a budget, or something else entirely
            # -- ask what it refers to rather than assuming it's a date.
            prompt = (
                f'Could you clarify what "{stripped_reply}" refers to? If '
                "that's your deadline, please share the full date in "
                "DD/MM/YYYY format, for example 24/07/2026."
            )
        else:
            prompt = (
                f'Could you confirm the exact date you mean by "{stripped_reply}"? '
                "Please share it in DD/MM/YYYY format, for example 24/07/2026."
            )
        return RouteResult(
            verbatim_reply=prompt,
            extra_data={"deadline_reask": conversation.sales_reask_count, "deadline_ambiguous": incomplete_reason},
        )

    candidate_deadline = resolved_relative or message_text.strip()[:100]
    if negotiation_service.deadline_is_in_past(candidate_deadline):
        conversation.sales_reask_count += 1
        if conversation.sales_reask_count > MAX_SALES_REASKS:
            conversation.pending_deadline_clarification = None
            return await _escalate_unclassifiable_reply(
                conversation,
                message_text,
                customer_config=customer_config,
                crm_client=crm_client,
                reason=REASON_DEADLINE_NOT_PROVIDED,
            )
        return RouteResult(
            verbatim_reply=(
                f'The date "{candidate_deadline}" appears to already be in the past. '
                "Could you share a future deadline date, for example in "
                "DD/MM/YYYY format like 24/07/2026?"
            ),
            extra_data={"deadline_reask": conversation.sales_reask_count, "deadline_in_past": True},
        )

    _set_confirmed_deadline(conversation, candidate_deadline)
    conversation.pending_deadline_clarification = None
    conversation.sales_reask_count = 0

    _gate_path = gate_reason in (DEADLINE_GATE_SENTINEL, DEADLINE_CHANGE_SENTINEL)
    # Deadline known + task known = everything S2 was gating on, so move the
    # flow forward instead of stopping at a bare acknowledgement. Previously
    # only the GATE/CHANGE sentinels proceeded and the ambiguous-phrase path
    # ("deadline is friday" -> confirm -> date) dead-ended on "Let's continue
    # with your request.", making the client re-ask for what they'd just asked.
    #
    # On the ambiguous path the task also has to look like a real one: the
    # opportunistic capture uses a generic word-count heuristic, so a
    # deadline-only opener ("my deadline is friday") gets stored as the task
    # and quoting off it escalates as unpriceable. The GATE path is exempt --
    # there a task/price was explicitly requested, so one is genuinely known.
    # `_task_text_is_quotable` (task-type noun OR a real subject) rather than
    # the task-type noun alone: a subject-only task ("business management")
    # prices perfectly well against pricing_rules and used to be rejected here.
    # The GATE path is no longer exempt from the quotable check. "Show me the
    # price" proves the client WANTS a quote, not that a task worth quoting is
    # on file -- if the description never landed in a turn the capture saw,
    # the gate quoted off filler and escalated as unpriceable. Asking once is
    # both cheaper and more honest than telling a client with a perfectly
    # normal assignment that a human has to price it by hand.
    if conversation.pending_order_task and not _task_text_is_quotable(
        conversation.pending_order_task
    ):
        logger.info(
            "sales_stage_transition conversation_id={} product_id={} trigger=task_unclear from=S2 to=S1 "
            "stored_task={!r}",
            conversation.id, customer_config.id, conversation.pending_order_task,
        )
        conversation.pending_order_task = None
        return RouteResult(
            verbatim_reply=(
                f'Got it — I\'ve noted your deadline as "{conversation.confirmed_deadline}". '
                "Just to make sure I quote the right thing — what's the assignment? "
                "(for example: \"Business Management report, 20 pages\")"
            ),
            extra_data={"awaiting_task_description": True},
        )

    if conversation.pending_order_task and (
        _gate_path or _task_text_is_quotable(conversation.pending_order_task)
    ):
        logger.info(
            "sales_stage_transition conversation_id={} product_id={} trigger=deadline_captured from=S2 to=S3",
            conversation.id, customer_config.id,
        )
        result = await _fetch_and_reply_quote(
            conversation,
            customer_config=customer_config,
            task_text=conversation.pending_order_task,
            crm_client=crm_client,
            # S2 gate satisfied -> first quote for this task; nothing to preserve.
            new_task=True,
        )
        if result is not None and not _gate_path:
            # The client volunteered an ambiguous deadline and we asked them to
            # spell it out -- confirm what we stored before quoting off it.
            result.verbatim_reply = (
                f'Got it — I\'ve noted your deadline as "{conversation.confirmed_deadline}". '
                + result.verbatim_reply
            )
        return result

    return RouteResult(
        verbatim_reply=(
            f'Got it — I\'ve noted your deadline as "{conversation.confirmed_deadline}". '
            "Would you like to continue?"
        ),
        extra_data={"deadline_confirmed": conversation.confirmed_deadline},
    )


def _handle_delivery_question(conversation: Conversation, message_text: str) -> RouteResult | None:
    """"When will you deliver this?" must never fall through to the
    agreement catch-all further down and get misread as agreeing to pay --
    answered using the confirmed deadline if one exists, or by asking for
    it (which starts the same clarification flow ``_handle_deadline_
    clarification_response`` completes) if not. Mock/demo-scoped, per
    ``negotiation_service.py``'s own module comment -- a real Backend
    Delivery module doesn't exist yet, so "delivery before the deadline" is
    the extent of what this can answer."""
    if not negotiation_service.detect_delivery_question(message_text):
        return None
    if conversation.confirmed_deadline:
        return RouteResult(
            verbatim_reply=(
                f"Your deadline is {conversation.confirmed_deadline}, so we will "
                "ensure delivery before that deadline."
            ),
            extra_data={"delivery_question": True},
        )
    conversation.pending_deadline_clarification = "asked-via-delivery-question"
    return RouteResult(
        verbatim_reply="When do you need the assignment completed by?",
        extra_data={"delivery_question": True, "awaiting_deadline": True},
    )


def _capture_task_from_deadline_message(conversation: Conversation, message_text: str) -> None:
    """Capture task detail out of the message that carried the deadline.

    A client very often states the real task and the deadline in one breath
    ("Assignment is on Business Management of 2500 words, and i need it on
    coming Friday") -- that message holds the only topic the pricing lookup
    can match on, so it must not be discarded just because a vaguer earlier
    message ("i have an assignment can you help me with that") already
    occupied ``pending_order_task``.

    But it must not blindly overwrite either: a deadline-ONLY reply
    ("deadline is friday and that all") also passes
    ``_looks_like_task_description``'s generic word-count heuristic, and
    letting that replace a real task made the eventual pricing lookup run on
    the deadline sentence and wrongly escalate as unpriceable (a live bug).

    So: capture freely when nothing is on file; otherwise only merge when
    this message actually names a task type
    (``_mentions_task_type_word``) -- and merge rather than replace, so
    neither description is lost (more tokens can only raise a pricing rule's
    match score, never lower it).

    The task-type gate alone was too strict in one live case: an opening
    "i have a task" occupies ``pending_order_task`` as a topicless
    placeholder, and the very next message carrying the real subject
    ("business management, deadline tomorrow") names no task-type NOUN, so
    it was discarded -- the quote then ran on "i have a task", matched no
    pricing rule, and escalated as unpriceable. So a message carrying a real
    subject also merges when what's on file is only a placeholder
    (``_task_text_lacks_topic``). A deadline-only reply stays excluded: its
    words are all in ``_TASK_TOPIC_STOPWORDS``, so it is topicless too."""
    if not _looks_like_task_description(message_text):
        return
    stripped = message_text.strip()[:200]
    if conversation.pending_order_task is None:
        _set_task_text(conversation, stripped)
        return
    if not _mentions_task_type_word(message_text) and not (
        _task_text_lacks_topic(
            conversation.pending_order_task, client_name=conversation.client_name
        )
        and not _task_text_lacks_topic(
            message_text, client_name=conversation.client_name
        )
    ):
        return
    if stripped.lower() in conversation.pending_order_task.lower():
        return
    _set_task_text(conversation, f"{conversation.pending_order_task} - {stripped}")


def _handle_ambiguous_deadline_mention(
    conversation: Conversation, message_text: str
) -> RouteResult | None:
    """A client stating a *relative* deadline ("Friday", "next week",
    "tomorrow evening") without an explicit date is genuinely ambiguous --
    confirmed once before storing, then never asked again
    (``Conversation.confirmed_deadline``). Also remembers whatever task
    description came with it in the same message (e.g. "I have an
    assignment of 2000 words, deadline is Friday") since this
    short-circuits before ``_route_sales``'s own ``_looks_like_task_
    description`` fallback ever runs for it."""
    if conversation.confirmed_deadline is not None or conversation.pending_deadline_clarification is not None:
        return None
    ambiguous = negotiation_service.detect_ambiguous_deadline(message_text)
    if ambiguous is None:
        return None
    # "tomorrow" (and "tomorrow evening" etc.) is unambiguous relative to the
    # current date -- capture it as a real date directly and let the normal
    # flow continue, rather than asking the client to spell out a date they've
    # effectively already given. A named weekday / "next week" / "end of
    # month" stays None here and keeps the exact-date clarification below.
    resolved_relative = negotiation_service.resolve_relative_deadline(message_text)
    if resolved_relative is not None:
        _set_confirmed_deadline(conversation, resolved_relative)
        _capture_task_from_deadline_message(conversation, message_text)
        return None
    conversation.pending_deadline_clarification = ambiguous
    _capture_task_from_deadline_message(conversation, message_text)
    return RouteResult(
        verbatim_reply=(
            f'Could you confirm the exact deadline? You mentioned "{ambiguous}" '
            "— I need the full date including the year, for example 20/08/2026."
        ),
        extra_data={"awaiting_deadline_clarification": True, "deadline_raw": ambiguous},
    )


def _handle_price_recap_question(conversation: Conversation, message_text: str) -> RouteResult | None:
    """"What was the price again?" -- answered from stored state
    (``negotiation_service.effective_total``, which already prefers a
    negotiated price over the plain opening quote) without disturbing any
    in-progress state -- gateway/plan choices already made stay exactly as
    they were. §4.6 "backward moves are legal": a client can ask this at any
    point once a quote exists, not just before agreeing."""
    if conversation.last_quoted_price is None:
        return None
    if not negotiation_service.detect_price_recap_question(message_text):
        return None
    total = negotiation_service.effective_total(conversation)
    return RouteResult(
        verbatim_reply=f"The price we discussed is {_money(conversation, total)}.",
        extra_data={"price_recap": True},
    )


async def _handle_deadline_change(
    conversation: Conversation,
    message_text: str,
    *,
    customer_config: CustomerConfig,
    crm_client: CrmClient,
) -> RouteResult | None:
    """A client asking to move an *already-confirmed* deadline ("actually
    can you change the deadline") invalidates the existing quote and
    returns to S3 for a fresh one (§4.6) -- turnaround time is a real
    pricing input, so silently keeping the old quote against a new deadline
    would be wrong. Distinct from ``_handle_ambiguous_deadline_mention``
    (first-time statement, only fires while ``confirmed_deadline is None``)
    by construction: this only fires once a deadline AND a quote already
    exist. An explicit new date is applied and re-quoted immediately, no
    extra round trip; an ambiguous one ("push it to next week") is
    confirmed first via the same ``pending_deadline_clarification``
    mechanism, tagged with ``DEADLINE_CHANGE_SENTINEL`` so
    ``_handle_deadline_clarification_response`` knows to auto-continue to
    the fresh quote once confirmed instead of just acknowledging."""
    if conversation.confirmed_deadline is None or conversation.last_quoted_price is None:
        return None
    # Scenario-matrix "client changes deadline": a restated deadline
    # ("actually deadline is tomorrow") reads just as clearly as a change as
    # an explicit change-verb phrase ("push the deadline back") does, but
    # doesn't contain any of ``detect_deadline_change_request``'s change
    # verbs at all -- treat any NEW deadline-shaped mention that differs
    # from what's already on file as an implicit change request too, not
    # just an explicit one. Guards against a no-op loop on an exact restate
    # of the same date.
    explicit_signal = negotiation_service.detect_explicit_deadline(message_text)
    ambiguous_signal = negotiation_service.detect_ambiguous_deadline(message_text)
    change_request = negotiation_service.detect_deadline_change_request(message_text)
    if not (explicit_signal or ambiguous_signal or change_request):
        return None
    if explicit_signal:
        # No-op guard: the client restated the SAME deadline (a re-quote would
        # be pointless churn). Compare on the normalised ISO form when both
        # sides parse, so "24/07/2026" and "24 July 2026" are recognised as
        # the same date; fall back to the raw string compare otherwise.
        new_iso = negotiation_service.normalize_deadline(explicit_signal)
        if explicit_signal == conversation.confirmed_deadline:
            return None
        if new_iso is not None and new_iso == conversation.confirmed_deadline_iso:
            return None

    # A changed deadline invalidates the whole in-progress funnel, not just
    # the raw quote number: the quote (and its region/university cache keys),
    # the negotiation round, gateway/plan, and any already-issued schedule/
    # link (the hand-maintained list here used to miss the schedule's plan id
    # and the payment link entirely). The deadline node's own fields survive
    # -- the new date is applied right below.
    sales_state.invalidate_downstream(conversation, "deadline")
    conversation.sales_reask_count = 0

    explicit = explicit_signal
    if explicit:
        if negotiation_service.deadline_is_in_past(explicit):
            return RouteResult(
                verbatim_reply=(
                    f'The date "{explicit}" appears to already be in the past. '
                    "Could you share a future deadline date, for example in "
                    "DD/MM/YYYY format like 24/07/2026?"
                ),
                extra_data={"deadline_in_past": True},
            )
        _set_confirmed_deadline(conversation, explicit)
        logger.info(
            "sales_stage_transition conversation_id={} product_id={} trigger=deadline_changed from=S6+ to=S3",
            conversation.id, customer_config.id,
        )
        task_text = conversation.pending_order_task or message_text[:200]
        # A changed deadline invalidates the old quote and any negotiated
        # price built on it -- this handler already nulls the funnel itself.
        result = await _fetch_and_reply_quote(
            conversation, customer_config=customer_config, task_text=task_text,
            crm_client=crm_client, new_task=True,
        )
        if result is not None:
            result.verbatim_reply = f'Got it — updated your deadline to "{explicit}". ' + result.verbatim_reply
        return result

    _set_confirmed_deadline(conversation, None)
    ambiguous = ambiguous_signal
    conversation.pending_deadline_clarification = DEADLINE_CHANGE_SENTINEL
    if ambiguous:
        return RouteResult(
            verbatim_reply=(
                f'Sure — could you confirm the exact new date? You mentioned "{ambiguous}" '
                "— do you mean a specific date (DD/MM/YYYY)?"
            ),
            extra_data={"awaiting_deadline_clarification": True, "deadline_change": True},
        )
    return RouteResult(
        verbatim_reply="No problem — what would you like the new deadline to be?",
        extra_data={"awaiting_deadline_clarification": True, "deadline_change": True},
    )


async def _route_sales(
    *,
    conversation: Conversation,
    customer_config: CustomerConfig,
    message_text: str,
    crm_client: CrmClient,
    ai_config: AIConfig | None = None,
    # Why mode detection routed this turn to sales. Only read to avoid asking
    # the new-service classifier a question it has already answered.
    mode_reason: str = "",
) -> RouteResult | None:
    # ── Varied greeting ladder ──────────────────────────────────────────
    # A greeting/filler-only turn ("hi", "?", "??") before the funnel has
    # started gets a WARM, VARYING welcome instead of the same line repeated
    # (which reads like a bot) or a generic LLM reply. Each successive filler
    # turn steps down the ladder; the counter resets the instant the client
    # says something substantive, so a later "hi" starts the ladder fresh.
    # Gated on nothing having started yet -- a "hi" mid-intake/mid-negotiation
    # is handled by those flows, not here.
    _pre_flow = (
        conversation.last_quoted_price is None
        and getattr(conversation, "pending_intake_field", None) is None
        and conversation.pending_order_task is None
        and conversation.confirmed_deadline is None
        and conversation.pending_deadline_clarification is None
    )
    if _pre_flow and _is_greeting_or_filler(message_text):
        idx = min(conversation.greeting_reply_count or 0, len(_GREETING_LADDER) - 1)
        conversation.greeting_reply_count = (conversation.greeting_reply_count or 0) + 1
        return RouteResult(
            verbatim_reply=_GREETING_LADDER[idx],
            extra_data={"greeting_ladder": idx},
        )
    if conversation.greeting_reply_count:
        # A substantive message -- reset so a future greeting starts over.
        conversation.greeting_reply_count = 0

    # "Answer future questions early": capture a gateway/plan volunteered
    # before any quote exists, so the payment stage consumes it instead of
    # re-asking. Pre-quote only, so it never touches the post-quote branches.
    if conversation.last_quoted_price is None:
        _capture_early_payment_preferences(conversation, message_text)

    # S11: a DBA client who names the shape inline ("pay chapter-wise") has it
    # captured here, so the month-wise/chapter-wise question is skipped. Runs
    # every turn (the discussion happens after a quote exists); cheap, and
    # only ever fills an empty field for a DBA order.
    if (
        conversation.order_type == negotiation_service.ORDER_TYPE_DBA_THESIS
        and not conversation.instalment_schedule_kind
    ):
        _kind = negotiation_service.detect_instalment_schedule_kind(message_text)
        if _kind:
            conversation.instalment_schedule_kind = _kind

    # ── S1 -> S2: identify the client, then gather the pricing inputs ────
    # "The agent must identify whether a client is new or recurring before
    # quoting any price" (S1), then "Before quoting any price, the agent must
    # collect the following information" (S2). Both run only while there is
    # no quote yet, and only once the client has actually shown sales intent
    # -- a bare "hi" still gets a greeting, not an interrogation.
    #
    # Deliberately placed BEFORE the deadline gate below: intake is the
    # script's opening sequence, and asking for a deadline first was the
    # single biggest divergence from it.
    # ── CAPTURE ALWAYS. ASK ONLY WHEN THERE IS SALES INTENT. ────────────
    #
    # Capture is a pure side effect with no reply of its own, so it is safe on
    # every pre-quote turn and never costs a round trip. Gating it was the
    # cause of a live bug in two different ways:
    #
    # 1. A client opening with "Hi, I'm Ahmed from the University of
    #    Leicester, doing a BSc, I'm Emirati. My friend referred me." got the
    #    S1 question -- and because that question RETURNS immediately, the
    #    intake gate never ran and every fact in that sentence was discarded.
    #    The bot then asked for name, university and degree one at a time,
    #    and the client (correctly) replied "i already told you".
    # 2. Anything volunteered BEFORE sales intent appeared ("hi, I'm Ahmed"
    #    then, later, "I need an assignment") was never captured at all.
    #
    # The ASKING still waits for sales intent -- a bare "hi" gets a greeting,
    # not an interrogation. Only the listening is unconditional.
    #
    # ── AN INTAKE ANSWER IS NOT TASK TEXT ────────────────────────────────
    # Snapshotted HERE, before capture runs, because capture is what clears
    # `pending_intake_field` -- every later check in this function sees it as
    # `None` and cannot tell an answer from a spontaneous remark. Live
    # transcript: a client whose task was "i have an assignment" answered the
    # degree question with "bs se"; that reply reached the quote block,
    # matched `topic_followup_signal` (2 words, not a question, task on file,
    # no deadline yet) and was merged into the task as
    # "i have an assignment - bs se". Two guards downstream key on
    # `_task_text_lacks_topic`, and "bs"/"se" are not stopwords, so the merged
    # string counted as naming a subject: the "what's the assignment about?"
    # question was skipped, and when the pricing lookup missed, the
    # clarify-once branch was skipped too and the client went straight to a
    # manual-pricing escalation -- having never been asked what the assignment
    # was. Same rule as `sales_intake._plausible_answer_for`: a reply that
    # answers the question that was asked is not evidence about anything else.
    _answering_profile_question = conversation.last_quoted_price is None and (
        getattr(conversation, "pending_intake_field", None) is not None
        or (conversation.client_type is None and conversation.client_type_asked)
    )
    if conversation.last_quoted_price is None:
        sales_intake.capture_from_message(conversation, message_text)
        _sync_region_from_nationality(conversation)
        # The DEADLINE and the TASK are captured here for the same reason.
        # The opportunistic capture further down never ran on a first message
        # that triggered the S1 question, so "…I need a Business Management
        # Assignment by 20 August 2026" lost its date too, and the bot asked
        # for a deadline the client had already given -- the exact re-asking
        # complaint this whole fix is about. Both are side-effect-only.
        #
        # Skipped for a message that reads as an off-topic question with no
        # task signal -- `detect_explicit_deadline` calls `resolve_relative_
        # deadline` unconditionally, whose bare "today"/"tonight" match has no
        # context requirement at all. This is the block that actually produced
        # the live bug (a LATER, similarly-named opportunistic-capture site
        # further down was fixed first and turned out not to be the one firing
        # here -- this one runs on every pre-quote turn unconditionally,
        # earlier): "what is today weather", asked with NOTHING else on file
        # yet, resolved "today" to today's calendar date and, riding the same
        # conditional, got the whole message captured as the task too. See
        # `CLAUDE.md` for the full incident.
        _early_capture_off_topic = (
            (_looks_like_question(message_text) or _mentions_a_question_word(message_text))
            and not _mentions_task_type_word(message_text)
            and not negotiation_service.detect_task_with_topic(message_text)
            and not negotiation_service.detect_task_topic_given(message_text)
            and not mode_detector.mentions_new_service(message_text)
        )
        if (
            conversation.confirmed_deadline is None
            and conversation.pending_deadline_clarification is None
            and not _early_capture_off_topic
        ):
            _early_deadline = negotiation_service.detect_explicit_deadline(message_text)
            if _early_deadline:
                if negotiation_service.deadline_is_in_past(_early_deadline):
                    # A date already gone is not a deadline. This used to be
                    # silently dropped, so the client heard nothing about it
                    # and was later asked for a deadline as if they'd never
                    # given one -- say what's wrong and ask for a real date.
                    _capture_task_from_deadline_message(conversation, message_text)
                    conversation.pending_deadline_clarification = DEADLINE_GATE_SENTINEL
                    conversation.sales_reask_count = 0
                    logger.info(
                        "sales_stage_transition conversation_id={} product_id={} "
                        "trigger=deadline_in_past date={!r}",
                        conversation.id, customer_config.id, _early_deadline,
                    )
                    return RouteResult(
                        verbatim_reply=(
                            f'That date ({_early_deadline}) has already passed — could you '
                            "give me the deadline as a full date with the year? For example "
                            "20/08/2026."
                        ),
                        extra_data={"deadline_in_past": _early_deadline},
                    )
                _set_confirmed_deadline(conversation, _early_deadline)
                _capture_task_from_deadline_message(conversation, message_text)

        # THE TASK IS CAPTURED HERE TOO, not only when a deadline rides along
        # with it. "I need help with a Marketing Assignment" is the message
        # that triggers the S1 client-type question -- and because that
        # question RETURNS immediately, the task it names was never stored.
        # Five turns later, having answered every intake question, the client
        # asked for the price and was asked *"what's the assignment?"* about
        # the assignment they had opened the conversation with.
        #
        # Requires a task-type NOUN (`_mentions_task_type_word`), not merely
        # `_task_text_is_quotable`: this runs on every pre-quote turn,
        # including the ones answering intake questions, and "University of
        # Bolton" or "BSc" would otherwise pass the quotable test and be
        # stored as the task. A task-type word is what makes it a task.
        # Deliberately NOT gated on `_answering_profile_question`, unlike the
        # three weaker capture paths below: this one demands a task-type NOUN,
        # which is real evidence in its own right. "No, I need a marketing
        # assignment" answers the S1 question AND names the task, and must
        # still be captured. The live `pending_intake_field` read below is a
        # narrower thing: capture above already cleared it for a field this
        # message actually answered, so what is left is a message that answered
        # NOTHING while a question is open -- which is not a task either.
        # An EXPLICITLY LABELLED task ("task is strategic management",
        # "assignment: consumer behaviour") outranks both guards below. The
        # client has named the field and given its value in one breath, which
        # is the strongest evidence there is -- stronger than the task-type
        # noun the block below settles for.
        #
        # Live transcript this closes: "Ahmad, and task is strategic
        # management, university ARU, degree MBA" arrived while the name +
        # referral question was open, so `pending_intake_field` was set and
        # every capture path stood down. `pending_order_task` stayed on the
        # placeholder "task" from the opening message, and the client was
        # asked what the assignment was about THREE more times.
        #
        # Allowed to overwrite a topicless placeholder for the same reason --
        # "task" is not a task, and refusing to replace it is what made the
        # client repeat themselves.
        _labelled_task = _labelled_task_statement(message_text)
        if _labelled_task and (
            conversation.pending_order_task is None
            or _task_text_lacks_topic(
                conversation.pending_order_task, client_name=conversation.client_name
            )
        ):
            _set_task_text(conversation, _labelled_task)
            logger.info(
                "sales_task_captured_labelled conversation_id={} task={!r}",
                conversation.id, conversation.pending_order_task,
            )
        elif (
            conversation.pending_order_task is None
            and getattr(conversation, "pending_intake_field", None) is None
            and _mentions_task_type_word(message_text)
            and _task_text_is_quotable(message_text)
        ):
            _set_task_text(conversation, message_text)
            logger.info(
                "sales_task_captured_early conversation_id={} task={!r}",
                conversation.id, conversation.pending_order_task[:80],
            )

        # The client can state the length anywhere ("business management, 2500
        # words, due friday" up front, or in an intake answer) -- capture it
        # whenever it appears so the length question is never asked for
        # something already on file. Side-effect only.
        if not conversation.order_length and not conversation.order_length_declined:
            _opp_length = _detect_order_length(message_text)
            if _opp_length:
                conversation.order_length = _opp_length
                conversation.pending_length_question = False
                logger.info(
                    "sales_length_captured_early conversation_id={} length={!r}",
                    conversation.id, conversation.order_length,
                )

    # ── Mid-conversation CORRECTION of a pricing input ───────────────────
    # "sorry, my degree is MBA" / "actually I'm at Sussex University": the
    # client is fixing a value they already gave. It must UPDATE the stored
    # field (never be captured as a task, never be ignored) and, when the
    # field feeds pricing and a quote already exists, RE-PRICE off the new
    # value. Runs every turn (pre- and post-quote) and before the opportunistic
    # task capture / the S1-S2 gate, so a correction can never be filed as the
    # task or answered as a fresh intake question.
    correction = sales_intake.detect_field_correction(message_text)
    if correction is not None:
        _cfield, _cvalue = correction
        _cold = sales_intake.field_value(conversation, _cfield)
        if _cvalue and _cvalue.strip().lower() != (_cold or "").strip().lower():
            setattr(conversation, sales_intake.FIELD_ATTRS[_cfield], _cvalue)
            _clabel = "degree" if _cfield == sales_intake.FIELD_DEGREE else "university"
            logger.info(
                "sales_field_correction conversation_id={} product_id={} field={} old={!r} new={!r}",
                conversation.id, customer_config.id, _cfield, _cold, _cvalue,
            )
            # The acknowledging short-circuits below only apply to a GENUINE
            # correction of a value already on file (`_cold`). A first-time
            # statement ("my degree is MBA" answering the degree question) just
            # updates the field and falls through to the normal intake/quote
            # flow -- no "I've updated..." wording, no funnel reset.
            _is_real_correction = bool((_cold or "").strip())
            # Already quoted? Degree/university are pricing keys -- re-price now
            # off the corrected value (a fresh quote version: reset the funnel).
            if _is_real_correction and conversation.last_quoted_price is not None and conversation.pending_order_task:
                requote = await _fetch_and_reply_quote(
                    conversation,
                    customer_config=customer_config,
                    task_text=conversation.pending_order_task,
                    crm_client=crm_client,
                    new_task=True,
                )
                if requote is not None and requote.verbatim_reply:
                    requote = replace(
                        requote,
                        verbatim_reply=(
                            f"Thanks — I've updated your {_clabel} to {_cvalue}. "
                            f"Here's the revised price:\n\n{requote.verbatim_reply}"
                        ),
                    )
                if requote is not None:
                    return requote
            # Not yet quoted but intake is otherwise done and no task is on
            # file: acknowledge the fix and ask for the task in the same breath
            # (this is the turn a correction most often lands on, and the funnel
            # would otherwise stall on a generic LLM reply).
            elif (
                _is_real_correction
                and conversation.last_quoted_price is None
                and conversation.pending_order_task is None
                and sales_intake.next_missing_field(conversation) is None
                and _has_sales_intent(conversation, message_text)
            ):
                return RouteResult(
                    verbatim_reply=(
                        f"Got it — I've updated your {_clabel} to {_cvalue}. "
                        "What's the assignment you need help with?"
                    ),
                    extra_data={"field_correction": _cfield},
                )
            # Otherwise (mid-intake, still gathering): the value is updated
            # silently and the normal intake/quote flow continues below.

    if (
        conversation.last_quoted_price is None
        and conversation.pending_deadline_clarification is None
        and _has_sales_intent(conversation, message_text)
    ):
        client_type_reply = await _handle_client_type_question(
            conversation, message_text, customer_config=customer_config,
            crm_client=crm_client,
        )
        if client_type_reply is not None:
            return client_type_reply
        intake_reply = await _handle_intake_gate(
            conversation, message_text, customer_config=customer_config,
            ai_config=ai_config,
        )
        if intake_reply is not None:
            return intake_reply
        # S1/`B8`+`G11`: a RECURRING client is quoted their next due
        # assignment immediately, before anything is asked of them. Placed
        # right after the intake gate (which a recurring client skips
        # entirely) so it is the first thing that happens once we know who
        # they are.
        next_due_reply = await _handle_recurring_next_due(
            conversation, message_text, customer_config=customer_config, crm_client=crm_client
        )
        if next_due_reply is not None:
            return next_due_reply
        # S2 Scenario B: the client can't name their own task -> offer the
        # portal lookup. Runs after intake so the profile questions are
        # already answered when a human picks the lookup up.
        portal_reply = await _handle_portal_retrieval(
            conversation, message_text, customer_config=customer_config, crm_client=crm_client
        )
        if portal_reply is not None:
            return portal_reply

    # S11: a DBA client is choosing month-wise vs chapter-wise. Checked before
    # the proposal reply (no schedule exists yet, so that handler is a no-op),
    # and before the generic agreement handling that would otherwise read the
    # choice as bare agreement.
    kind_choice_reply = await _handle_instalment_kind_choice(
        conversation, message_text, customer_config=customer_config, crm_client=crm_client
    )
    if kind_choice_reply is not None:
        return kind_choice_reply

    # S11: an instalment schedule is on the table awaiting confirmation.
    # Checked early so a plain "yes" confirms the DATES rather than being
    # re-read as agreement to the price (which was already agreed to get
    # here) and issuing a full-payment link instead.
    instalment_reply = await _handle_instalment_proposal_reply(
        conversation, message_text, customer_config=customer_config, crm_client=crm_client
    )
    if instalment_reply is not None:
        return instalment_reply

    # The reply to "what's the assignment about?" -- handled early (a subject
    # like "consumer behaviour" carries none of the quote-block signals),
    # before the length so the task -> length order holds.
    task_desc_reply = await _handle_task_description_gate(
        conversation, message_text, customer_config=customer_config
    )
    if task_desc_reply is not None:
        return task_desc_reply

    # The reply to "how many words or pages?" (asked on the quote path below).
    # Handled here, early and unconditionally, because a bare "2500 words"
    # carries none of the signals the quote block keys on -- checked before the
    # deadline handler so the task -> length -> deadline order holds (a captured
    # length chains straight into the deadline question).
    length_reply = await _handle_length_gate(
        conversation, message_text, customer_config=customer_config
    )
    if length_reply is not None:
        return length_reply

    # DBA-only: we asked for the portal login/link to resolve an unknown
    # deadline -- this is the client's reply with it. Checked before the
    # deadline handler (which is a no-op here, since the deadline gate was
    # cleared when we asked for the portal).
    portal_deadline_reply = await _handle_portal_for_deadline(
        conversation, message_text, customer_config=customer_config, crm_client=crm_client
    )
    if portal_deadline_reply is not None:
        return portal_deadline_reply

    deadline_response = await _handle_deadline_clarification_response(
        conversation, message_text, customer_config=customer_config, crm_client=crm_client
    )
    if deadline_response is not None:
        return deadline_response

    delivery_reply = _handle_delivery_question(conversation, message_text)
    if delivery_reply is not None:
        return delivery_reply

    price_recap_reply = _handle_price_recap_question(conversation, message_text)
    if price_recap_reply is not None:
        return price_recap_reply

    deadline_change_reply = await _handle_deadline_change(
        conversation, message_text, customer_config=customer_config, crm_client=crm_client
    )
    if deadline_change_reply is not None:
        return deadline_change_reply

    deadline_clarify = _handle_ambiguous_deadline_mention(conversation, message_text)
    if deadline_clarify is not None:
        return deadline_clarify

    # Opportunistic capture: a client can state an explicit deadline in a
    # message that doesn't otherwise trigger a quote this same turn (e.g.
    # "Hi, I need help with an essay due 24/07/2026." has no "on <topic>"
    # for the S2 gate below to fire on yet) -- capture it silently now so
    # it's already on file by the time a LATER message actually triggers a
    # quote, instead of the S2 gate re-asking for a deadline the client
    # already gave (a live-issue report: exactly this sequence made the bot
    # ask for the deadline a second time). Side-effect only, never returns a
    # forced reply -- the rest of this turn is still processed normally.
    #
    # Skipped for a message that reads as an off-topic question with no task
    # signal of its own -- `detect_explicit_deadline` calls `resolve_relative_
    # deadline` unconditionally, and THAT function's own docstring says it
    # must only be called "from deadline-handling paths (where the message is
    # already about a deadline)" -- a contract this opportunistic, whole-
    # message scan does not honour, because it runs on every pre-quote turn
    # regardless of topic. Its bare "today"/"tonight" match has no context
    # requirement at all, so it is the one branch cheap enough to fire on
    # ordinary prose: live, "what is today weather" resolved to TODAY'S
    # calendar date and, riding the same conditional, got the whole message
    # captured as the task too (`_capture_task_from_deadline_message`) -- one
    # off-topic question corrupted both the deadline and the task fields.
    # "tomorrow"/"next Friday" are left alone here (not excluded) -- they are
    # specific enough that a client volunteering one alongside their task
    # ("due tomorrow") is the overwhelmingly likely reading, unlike "today".
    _looks_off_topic_here = (
        (_looks_like_question(message_text) or _mentions_a_question_word(message_text))
        and not _mentions_task_type_word(message_text)
        and not negotiation_service.detect_task_with_topic(message_text)
        and not negotiation_service.detect_task_topic_given(message_text)
        and not mode_detector.mentions_new_service(message_text)
    )
    if (
        conversation.confirmed_deadline is None
        and conversation.pending_deadline_clarification is None
        and not _looks_off_topic_here
    ):
        opportunistic_deadline = negotiation_service.detect_explicit_deadline(message_text)
        if opportunistic_deadline and not negotiation_service.deadline_is_in_past(opportunistic_deadline):
            _set_confirmed_deadline(conversation, opportunistic_deadline)
            # The SAME message very often carries the real task too
            # ("business management, words 2500, deadline is 28 july 2026").
            # Capturing only the deadline here silently discarded that task
            # text -- and, because setting confirmed_deadline disables the
            # topic-followup merge further down, nothing later recovered it:
            # the eventual quote ran on an earlier topicless placeholder
            # ("can you help me with one of assignment"), matched no pricing
            # rule, and escalated as unpriceable (a live transcript).
            _capture_task_from_deadline_message(conversation, message_text)

    # ── A SECOND order, after the first one is paid ─────────────────────
    # The sibling of the unpaid-quote branch just below: a new task while the
    # previous order is still unpaid asks continue-or-cancel, while a new task
    # after it is PAID is simply the next sale and must start a clean cycle.
    #
    # This was a live dead end. "i have one new task" fires only
    # `mentions_new_service`, which no branch of this function acted on, so the
    # whole turn fell through to `return None` and the LLM improvised a
    # deadline question -- while `payment_confirmed_at`, the old task, the old
    # deadline and the old price were all still on file. The client answered
    # with a date, which was then priced against the PREVIOUS assignment and
    # escalated for manual pricing.
    new_order = await _handle_new_order_after_completion(
        conversation, message_text, customer_config=customer_config,
        ai_config=ai_config, mode_reason=mode_reason,
    )
    if new_order is not None:
        return new_order

    has_unpaid_pending_quote = (
        conversation.payment_method in ("stripe", "meezan")
        and conversation.payment_plan in ("full", "instalment")
        and conversation.payment_confirmed_at is None
    )
    if has_unpaid_pending_quote:
        has_real_task_content = (
            negotiation_service.detect_task_topic_given(message_text)
            or negotiation_service.detect_requirements_complete(message_text)
            or negotiation_service.detect_task_with_topic(message_text)
        )
        new_task_signal = has_real_task_content or mode_detector.mentions_new_service(message_text)
        if new_task_signal:
            conversation.pending_cancel_choice = "pending"
            conversation.pending_new_task_text = message_text[:200] if has_real_task_content else None
            prev_task = conversation.pending_order_task or "your previous order"
            prev_total = _effective_total(conversation) if conversation.last_quoted_price else None
            price_note = f" ({_money(conversation, prev_total)})" if prev_total is not None else ""
            gateway = negotiation_service.payment_method_label(conversation.payment_method)
            return RouteResult(
                verbatim_reply=(
                    f"You still have an unpaid order on file — \"{prev_task}\""
                    f"{price_note}, awaiting payment via {gateway}. Would you "
                    "like to continue with that one, or cancel it and start "
                    "this new request instead?"
                ),
                extra_data={"awaiting_cancel_choice": True},
            )

    # ── Backend TRD §4.2.1 stages 11-13: the bot's own last reply (Engine
    # Room's script text, relayed verbatim by the objection branch below)
    # just asked "what budget are you working with?" -- checked before the
    # generic agreement catch-all further down, which would otherwise treat
    # a bare budget number ("500", "my budget is 500") as nothing being a
    # recognised objection/decline and wrongly fast-forward straight to
    # asking for a payment gateway, skipping the budget-accept/soft-accept
    # branch entirely (the same class of bug the "please reduce price"
    # regex fix addressed for stages 1-10's own objection phrasing). ──────
    if conversation.negotiation_stage == 11:
        budget = negotiation_service.detect_client_budget(message_text)
        try:
            response = await negotiation_service.advance_negotiation_for_conversation(
                conversation, crm_client=crm_client, client_budget=budget
            )
        except CrmClientError:
            return None
        script_text = response.get("script_text")
        if not script_text:
            return None
        logger.info(
            "sales_stage_transition conversation_id={} product_id={} trigger=budget_stage11 from=S4 to=S4 stage={}",
            conversation.id, customer_config.id, conversation.negotiation_stage,
        )
        return RouteResult(
            verbatim_reply=str(script_text),
            extra_data={"negotiation_stage": conversation.negotiation_stage, "client_budget": budget},
        )

    # ── Legacy "awaiting payment plan" state (pre-S11 conversations) ────
    # This state can no longer be ENTERED: per S11 the bot never asks
    # full-vs-instalment, so `payment_plan` is only ever set to a real value
    # by `_issue_payment`. Conversations parked here by the previous build
    # are resolved rather than stranded -- honour an instalment request if
    # that is what the client is answering, otherwise send the full-payment
    # link the script defaults to.
    if (
        conversation.last_quoted_price is not None
        and conversation.payment_method in ("stripe", "meezan")
        and conversation.payment_plan == "pending"
    ):
        renegotiation = await _handle_renegotiation_attempt(
            conversation, message_text, customer_config=customer_config, crm_client=crm_client
        )
        if renegotiation is not None:
            return renegotiation
        plan = (
            "instalment"
            if negotiation_service.detect_instalment_request(message_text)
            or negotiation_service.detect_payment_plan_choice(message_text) == "instalment"
            else "full"
        )
        conversation.sales_reask_count = 0
        return await _issue_payment(
            conversation,
            customer_config=customer_config,
            crm_client=crm_client,
            method=negotiation_service.detect_payment_method(message_text),
            plan=plan,
        )
    # ── S8 terminal state: link/schedule already issued ─────────────────
    if (
        conversation.last_quoted_price is not None
        and conversation.payment_method in ("stripe", "meezan")
        and conversation.payment_plan in ("full", "instalment")
    ):
        # "i paid" / "payment done": verify against the REAL gateway status
        # before saying anything -- checked FIRST so a payment claim is never
        # handled by the LLM (which fabricated "your payment is confirmed").
        payment_claim = await _handle_payment_claim(
            conversation, message_text, customer_config=customer_config, crm_client=crm_client
        )
        if payment_claim is not None:
            return payment_claim
        renegotiation = await _handle_renegotiation_attempt(
            conversation, message_text, customer_config=customer_config, crm_client=crm_client
        )
        if renegotiation is not None:
            return renegotiation
        # S5 step 2: the client has the default gateway's link and is telling
        # us it doesn't work for them ("this link isn't opening", "my card
        # was declined", "any other way?"). Send the fallback
        # gateway's link for the same amount -- checked BEFORE the plan and
        # gateway detectors below, because a complaint names no gateway and
        # would otherwise fall through to the generic post-link handling that
        # simply re-serves the link they just said was broken.
        if negotiation_service.detect_gateway_problem(message_text):
            fallback = await _offer_fallback_gateway(
                conversation, customer_config=customer_config, crm_client=crm_client
            )
            if fallback is not None:
                return fallback
        plan_switch = (
            "instalment"
            if negotiation_service.detect_instalment_request(message_text)
            else negotiation_service.detect_payment_plan_choice(message_text)
        )
        if plan_switch is not None:
            if plan_switch != conversation.payment_plan:
                logger.info(
                    "sales_stage_transition conversation_id={} product_id={} trigger=plan_switch from=S8 to=S8 plan={}",
                    conversation.id, customer_config.id, plan_switch,
                )
                # A gateway named in the SAME message as the plan change
                # ("can I pay by stripe in instalments?") must be honoured
                # too -- regenerating on the old gateway would answer half
                # the client's sentence and silently drop the other half.
                switch_method = (
                    negotiation_service.detect_payment_method(message_text)
                    or conversation.payment_method
                )
                if plan_switch == "full":
                    return await _generate_payment_link(
                        conversation,
                        crm_client=crm_client,
                        method=switch_method,
                        customer_config=customer_config,
                    )
                # S11 propose-then-confirm applies however late the client
                # asks: switching to instalments after a full-payment link
                # was already sent still shows the dates first and writes
                # nothing to the CRM until they agree.
                conversation.payment_method = switch_method
                return await _propose_instalment_schedule(
                    conversation, customer_config=customer_config, crm_client=crm_client
                )
            # §4.6 "repeated/duplicate answers are idempotent, not a re-ask
            # trigger" -- the same plan restated, acknowledge without
            # regenerating a new link/schedule.
            return RouteResult(
                verbatim_reply=(
                    f"You're all set — proceeding with {conversation.payment_plan} payment via "
                    f"{negotiation_service.payment_method_label(conversation.payment_method)}."
                ),
                extra_data={"duplicate_plan_choice": True},
            )
        # Scenario-matrix "client changes payment gateway": naming a
        # DIFFERENT gateway after a link/schedule was already issued for the
        # old one -- regenerate for the new gateway (same amount/plan,
        # nothing renegotiated) rather than silently ignoring the switch.
        new_method = negotiation_service.detect_payment_method(message_text)
        if new_method is not None and new_method != conversation.payment_method:
            logger.info(
                "sales_stage_transition conversation_id={} product_id={} trigger=gateway_switch from=S8 to=S8 method={}",
                conversation.id, customer_config.id, new_method,
            )
            if conversation.payment_plan == "instalment":
                return await _generate_instalment_plan(
                    conversation, crm_client=crm_client, method=new_method, customer_config=customer_config
                )
            return await _generate_payment_link(
                conversation, crm_client=crm_client, method=new_method, customer_config=customer_config
            )

        # A link for the OLD terms is already out (this block's own
        # precondition) -- a renewed objection here ("actually, is there
        # any discount now?") used to silently fall through this whole
        # function with `payment_method`/`payment_plan` left untouched,
        # eventually reaching the objection branch further down and
        # advancing the negotiation stage without ever clearing them --
        # producing an inconsistent state (a fresh lower-stage script
        # relayed while the conversation still looked "resolved, awaiting
        # payment" on the old higher price) and, once the client agreed to
        # the new price, no clean way back into the normal post-negotiation
        # gateway/plan flow. Same fix as the two "pending" branches above,
        # reusing the same helper: reopen negotiation and reset the payment
        # funnel to the start.
        reopened = await _reopen_negotiation_if_objection(conversation, message_text, crm_client=crm_client)
        if reopened is not None:
            return reopened
        # "Where's the link?" is answered from stored state, never by the LLM
        # and never by minting a second link via Engine Room.
        if conversation.payment_link and negotiation_service.detect_payment_link_query(message_text):
            amount = conversation.payment_link_amount
            if amount is None:
                amount = _effective_total(conversation)
            return RouteResult(
                verbatim_reply=(
                    f"Here's your payment link again — it's still valid: {conversation.payment_link}\n"
                    f"Amount due: {_money(conversation, amount)}."
                ),
                extra_data={"resent_payment_link": True, "payment_link": conversation.payment_link},
            )
        if _looks_like_question(message_text):
            # Only promise a link the model can actually see. When one is
            # stored it's in the conversation-state block engine.py injects;
            # when it isn't (legacy rows), drop the clause entirely rather
            # than instructing the model to produce something it can't know
            # -- that instruction is exactly what produced a fabricated URL.
            link_clause = (
                " Then remind them the payment link already sent is still valid "
                "and ready whenever they'd like to proceed -- use the exact link "
                "and amount from the conversation-state block; never generate a "
                "different link or amount."
                if conversation.payment_link
                else ""
            )
            return _defer_with_note(
                "The client has already agreed on a price and payment "
                "method/plan (a payment link or instalment schedule was "
                "already sent) and just asked an unrelated question instead "
                "of paying. Answer their question briefly and honestly "
                "using the conversation context." + link_clause + _NO_PAYMENT_STALL_NOTE,
                extra_data={"digression_after_link_sent": True},
            )
        # S8 must never fall out into a bare LLM turn with no state note --
        # that is how an unrecognised post-link reply ended up with the model
        # inventing a payment link. A genuine new task still falls through to
        # the signal block below.
        if not _is_new_task_request(conversation, message_text):
            link_clause = (
                " Then remind them the payment link already sent is still valid -- "
                "use the exact link and amount from the conversation-state block "
                "and never invent either."
                if conversation.payment_link
                else ""
            )
            return _defer_with_note(
                "The client has already agreed a price and a payment link/schedule "
                "has been sent. Their reply isn't a payment, a question, a plan or "
                "gateway change, or a price objection. Acknowledge it briefly and "
                "warmly." + link_clause + _NO_PAYMENT_STALL_NOTE,
                extra_data={"post_link_unrecognised_reply": True},
            )

    # ── Legacy "awaiting payment gateway" state (pre-S5 conversations) ──
    # Also no longer enterable: S5 sends the default gateway's link first and
    # never asks which one the client wants. Resolve any conversation parked
    # here the same way a fresh agreement would be resolved.
    if conversation.last_quoted_price is not None and conversation.payment_method == "pending":
        renegotiation = await _handle_renegotiation_attempt(
            conversation, message_text, customer_config=customer_config, crm_client=crm_client
        )
        if renegotiation is not None:
            return renegotiation
        reopened = await _reopen_negotiation_if_objection(conversation, message_text, crm_client=crm_client)
        if reopened is not None:
            return reopened
        conversation.payment_method = None
        conversation.sales_reask_count = 0
        return await _issue_payment(
            conversation,
            customer_config=customer_config,
            crm_client=crm_client,
            method=negotiation_service.detect_payment_method(message_text),
            plan=(
                "instalment"
                if negotiation_service.detect_instalment_request(message_text)
                else None
            ),
        )
    # ── S4-S5: quote given, awaiting agreement/objection ─────────────────
    if conversation.last_quoted_price is not None and conversation.payment_method is None:
        # An INSTALMENT REQUEST at the quote stage is acceptance-plus-a-plan,
        # NOT an objection. "ok but i go with installment" isn't a recognised
        # agreement phrase (no "plan"/"in installments"/request verb), so it
        # used to fall through to the objection/negotiation handling below and
        # the bot started discounting instead of setting up instalments. Route
        # straight to the instalment flow (urgent gate, then propose dates /
        # DBA shape). Gated on NOT being a question ("what if I miss an
        # installment?") and NOT carrying a number (that's a budget event,
        # handled just below).
        _carries_number = negotiation_service.detect_client_budget(message_text) is not None
        if (
            not _carries_number
            and not _looks_like_question(message_text)
            and (
                negotiation_service.detect_instalment_request(message_text)
                or negotiation_service.detect_payment_plan_choice(message_text) == "instalment"
            )
        ):
            conversation.sales_reask_count = 0
            logger.info(
                "sales_stage_transition conversation_id={} product_id={} trigger=instalment_request from=S4/S5 to=S6",
                conversation.id, customer_config.id,
            )
            return await _issue_payment(
                conversation,
                customer_config=customer_config,
                crm_client=crm_client,
                method=negotiation_service.detect_payment_method(message_text),
                plan="instalment",
            )
        # Budget BEFORE exhaustion: a stated budget is a business event, not
        # another objection -- it must be evaluated against break_even before
        # any "still pushing back at the floor" transfer can fire (a client
        # naming an amount the bot can actually accept was being handed to a
        # human because their wording also pattern-matched an objection).
        budget_result = _handle_stated_budget(conversation, message_text)
        if budget_result is not None:
            return await _finalise_budget_result(
                budget_result, conversation, customer_config=customer_config, crm_client=crm_client
            )
        exhaustion = await _handle_negotiation_exhaustion(
            conversation, message_text, customer_config=customer_config, crm_client=crm_client
        )
        if exhaustion is not None:
            return exhaustion
        agreement = negotiation_service.detect_price_agreement(message_text)
        # A message that names a DIFFERENT task ("how much for an essay on
        # climate change?") is a new-task price request, not a digression from
        # the open "would you like to go ahead?" question. Without this it is
        # question-shaped, so the digression branch below swallows it into an
        # LLM defer and the client never gets a price for the thing they just
        # asked about. Let it fall through to the quote path instead -- which
        # is itself guarded by _is_new_task_request, so it still can't discard
        # an already-agreed price without deterministic corroboration.
        _names_other_task = bool(
            negotiation_service.detect_task_with_topic(message_text)
            or negotiation_service.detect_task_topic_given(message_text)
        )
        # A message carrying a concrete number while a quote is on the table
        # is a candidate BUDGET EVENT. The keyword objection/decline
        # detectors are word-matchers -- they cannot tell "i pay 1000" from
        # "i can't pay this" -- so they must not short-circuit such a
        # message away from the intent classifier, which has a "budget"
        # label precisely for this (the live transcript: "i pay 1000" was
        # word-matched as an objection twice, the ladder kept discounting
        # BELOW the client's own offer, then transferred to a human).
        carries_number = negotiation_service.detect_client_budget(message_text) is not None
        needs_classification = (
            agreement is None
            and not _names_other_task
            and (carries_number or negotiation_service.detect_price_objection(message_text) is None)
            and (carries_number or not negotiation_service.detect_decline_reply(message_text))
            and not mode_detector.mentions_existing_order_reference(message_text)
            and (
                await _last_bot_reply_asked_to_proceed(conversation)
                or _negotiation_round_happened(conversation)
            )
        )
        if needs_classification:
            # Scenario-matrix "client interrupts negotiation" ("wait, what
            # services are included?"): a genuine question isn't an
            # unclassifiable reply that needs an LLM enum lookup -- it needs
            # an actual answer, then a return to the still-open "would you
            # like to go ahead?" question. Checked first (cheaper than the
            # classifier call below, and unambiguous on its own). A
            # number-carrying question ("can you do 800?") is NOT taken here
            # -- it may be a budget offer, so it goes to the classifier; if
            # that says "unclear", the question still gets the digression
            # answer below.
            if _looks_like_question(message_text) and not carries_number:
                return _defer_with_note(
                    "The client was just asked whether they'd like to go "
                    "ahead with the quoted price, but instead asked an "
                    "unrelated question. Answer their question briefly and "
                    "honestly using the conversation context (say you don't "
                    "have that information if you don't), then politely ask "
                    "again whether they'd like to go ahead with the quoted "
                    "price.",
                    extra_data={"digression_during_agreement_prompt": True},
                )
            # Every deterministic pre-check above missed -- classify the
            # reply by MEANING, with the negotiation context (stage, prices,
            # task, deadline, recent turns), never in isolation. The
            # classifier only ever picks a label from a fixed enum; every
            # state transition and every reply below is still deterministic,
            # and every stage script still comes verbatim from Engine Room --
            # so unlimited client wording is handled with nothing to
            # hallucinate. (See CLAUDE.md: "LLM classifies, code decides".)
            intent = await negotiation_service.classify_sales_reply_intent(
                message_text,
                ai_config=ai_config,
                context=await _build_negotiation_llm_context(conversation),
            )
            if intent == negotiation_service.INTENT_BUDGET:
                # Highest-priority business event: the LLM only says "this is
                # a budget statement" -- the amount itself is read out of the
                # message deterministically, and the same break_even
                # evaluation as the fast path decides what happens (accept if
                # >= break_even; hold firmly at break_even if below). The
                # model never picks the number, price, or outcome, and no
                # branch here transfers to a human.
                amount = negotiation_service.detect_client_budget(message_text)
                if amount is not None:
                    budget_result = _handle_stated_budget(
                        conversation, message_text, budget=amount
                    )
                    if budget_result is not None:
                        conversation.sales_reask_count = 0
                        return await _finalise_budget_result(
                            budget_result,
                            conversation,
                            customer_config=customer_config,
                            crm_client=crm_client,
                        )
                # No extractable amount (or no cached break_even to evaluate
                # against): affordability talk without an actionable number
                # is, in effect, an objection -- continue the ladder.
                intent = negotiation_service.INTENT_OBJECTION
            if intent == negotiation_service.INTENT_AGREEMENT:
                agreement = "llm-classified-agreement"
            elif intent == negotiation_service.INTENT_OBJECTION:
                # §4.2: an objection in ANY wording advances the ladder one
                # stage. Once the ladder is out of room (floor reached /
                # terminal stage) the bot HOLDS at break_even instead --
                # reinforce value, ask to proceed at the floor, never price
                # lower, never transfer to a human.
                if _negotiation_out_of_room(conversation):
                    held = _hold_at_break_even(conversation)
                    if held is not None:
                        conversation.sales_reask_count = 0
                        return held
                advanced = await _advance_negotiation_reply(
                    conversation,
                    customer_config=customer_config,
                    crm_client=crm_client,
                    message_text=message_text,
                    objection_signal="llm-classified-objection",
                )
                if advanced is not None:
                    conversation.sales_reask_count = 0
                    return advanced
                # Engine Room unreachable/no script -> ask again rather than
                # inventing an offer or going silent.
                conversation.sales_reask_count += 1
                if conversation.sales_reask_count > MAX_SALES_REASKS:
                    return await _escalate_unclassifiable_reply(
                        conversation, message_text, customer_config=customer_config, crm_client=crm_client
                    )
                return RouteResult(
                    verbatim_reply=(
                        "Sorry, could you clarify — would you like to go ahead with this, "
                        "or is there something else I can help with?"
                    ),
                    extra_data={"clarification_requested": True},
                )
            elif intent == negotiation_service.INTENT_PAUSE:
                # Asking for time is not an objection (don't burn a ladder
                # stage on it) and not unclear (don't nag with a clarify) --
                # acknowledge, leave the offer open, stay at this stage.
                conversation.sales_reask_count = 0
                return _defer_with_note(
                    "The client asked for time to think / consult someone "
                    "before deciding on the quoted price. Acknowledge that "
                    "briefly and warmly, tell them the offer stays open, and "
                    "don't push -- do NOT repeat the full price pitch.",
                    extra_data={"negotiation_paused": True},
                )
            elif intent == negotiation_service.INTENT_TASK_CHANGE and _is_new_task_request(
                conversation, message_text
            ):
                conversation.sales_reask_count = 0
                return await _fetch_and_reply_quote(
                    conversation,
                    customer_config=customer_config,
                    task_text=message_text[:200],
                    crm_client=crm_client,
                    new_task=True,
                )
            else:
                # A number-carrying question skipped the pre-classifier
                # digression branch (it might have been a budget offer);
                # classified as unclear, it's back to being a question --
                # answer it, then return to the open agreement question,
                # exactly as the pre-classifier branch would have.
                if _looks_like_question(message_text):
                    return _defer_with_note(
                        "The client was just asked whether they'd like to go "
                        "ahead with the quoted price, but instead asked an "
                        "unrelated question. Answer their question briefly and "
                        "honestly using the conversation context (say you don't "
                        "have that information if you don't), then politely ask "
                        "again whether they'd like to go ahead with the quoted "
                        "price.",
                        extra_data={"digression_during_agreement_prompt": True},
                    )
                # Includes an UNCORROBORATED task_change: the LLM may propose
                # one, but with an agreed price on file only deterministic
                # evidence may authorise discarding it, so it falls into the
                # existing clarify-twice-then-escalate ladder rather than
                # re-quoting. No new path, no new wording, no new counter.
                conversation.sales_reask_count += 1
                if conversation.sales_reask_count > MAX_SALES_REASKS:
                    return await _escalate_unclassifiable_reply(
                        conversation, message_text, customer_config=customer_config, crm_client=crm_client
                    )
                return RouteResult(
                    verbatim_reply=(
                        "Sorry, could you clarify — would you like to go ahead with this, "
                        "or is there something else I can help with?"
                    ),
                    extra_data={"clarification_requested": True},
                )
        if agreement is not None:
            conversation.sales_reask_count = 0
            logger.info(
                "sales_stage_transition conversation_id={} product_id={} trigger=agreement from=S4/S5 to=S6",
                conversation.id, customer_config.id,
            )
            # S5/S11: agreement goes STRAIGHT to a payment link. No gateway
            # question (the configured default's link is simply sent) and no
            # plan question ("The bot always quotes the full price first.
            # Instalment plans are only offered when the client asks"). A
            # gateway or an instalment request named inline with the
            # agreement is still honoured -- it just isn't solicited.
            inline_method = (
                negotiation_service.detect_payment_method(message_text)
                or conversation.preferred_payment_method
            )
            # If the bot's own last message OFFERED the 50/50 split (negotiation
            # stage 3), then "ok do it" / "yes" is accepting THAT plan -- route
            # to the instalment flow, not a full-payment link. Live issue: the
            # client agreed right after the 50/50 offer and got a full link,
            # then had to say "i said yes to 50 50" to get the schedule.
            inline_plan = (
                "instalment"
                if (
                    negotiation_service.detect_instalment_request(message_text)
                    or negotiation_service.detect_payment_plan_choice(message_text) == "instalment"
                    or await _last_bot_reply_offered_fifty_fifty(conversation)
                )
                else conversation.preferred_payment_plan
            )
            return await _issue_payment(
                conversation,
                customer_config=customer_config,
                crm_client=crm_client,
                method=inline_method,
                plan=inline_plan,
            )

    # Scenario-matrix "client asks for a discount before any price shown":
    # ``detect_price_objection`` matches the bare "discount" keyword (among
    # others) unconditionally -- without gating this on a quote already
    # existing, a client asking for a discount up front (before any task
    # detail has even been collected) used to call Engine Room's
    # ``/negotiation/advance`` with no real quote/stage context at all. Once
    # a quote exists this falls through to the normal S4-S5 block above,
    # which already handles it; this bottom check is only reachable when it
    # doesn't, i.e. no quote yet -- there is nothing to negotiate down.
    objection = (
        negotiation_service.detect_price_objection(message_text)
        if conversation.last_quoted_price is not None
        else None
    )
    if objection is not None:
        return await _advance_negotiation_reply(
            conversation,
            customer_config=customer_config,
            crm_client=crm_client,
            message_text=message_text,
            objection_signal=objection,
        )

    price_query = negotiation_service.detect_price_query(message_text)
    explicit_task_signal = (
        negotiation_service.detect_task_topic_given(message_text)
        or negotiation_service.detect_requirements_complete(message_text)
        or negotiation_service.detect_task_with_topic(message_text)
        # S12: "I want the whole module / all assignments for this course" is
        # a complete, quotable request -- it names the scope of the work even
        # though it names no single task type or subject, so none of the
        # detectors above fire on it and it used to fall straight through to
        # a generic LLM turn.
        or ("module-bundle-request" if negotiation_service.detect_module_bundle_request(message_text) else None)
        # An "Other Services" line item (VIVA Bot, CV creation, a supervisor
        # meeting) is likewise a complete request with no assignment-shaped
        # words in it.
        or negotiation_service.detect_other_service(message_text)
        # The bot asked "what's the assignment?" (the pricing lookup matched
        # nothing) -- the next substantive reply IS the task, whatever shape it
        # takes. Without this the answer was merely captured and the client had
        # to ask for the price a second time, right after being interrupted for
        # exactly this information.
        or (
            "task-clarification-answer"
            if conversation.task_clarification_asked and _task_text_is_quotable(message_text)
            else None
        )
    )
    confirmation_signal = None
    if (
        conversation.last_quoted_price is None
        and price_query is None
        and explicit_task_signal is None
        and not negotiation_service.detect_decline_reply(message_text)
        and await _last_bot_reply_offered_price_choice(conversation)
    ):
        confirmation_signal = "reply-after-price-offer"

    # A client very often states the task type ("an assignment") and its
    # topic/subject ("related to business management") as two SEPARATE
    # messages -- typically because the bot's own prior reply asked "what's
    # the subject?". explicit_task_signal's detectors only look within a
    # single message, so that combination never matched either turn on its
    # own, and this whole S1->S2 gate below was skipped entirely -- the
    # reply fell through to the plain LLM, which improvised its own
    # unscripted "show price now or share more details?" instead of the
    # deterministic deadline ask. Recognise it here: once a task type is
    # already on file and we're still short of a deadline/quote, any
    # substantive, non-question, non-decline follow-up reply is almost
    # certainly answering that same "what's the topic?" question, so treat
    # it as completing the task description rather than defer to the LLM.
    #
    # NOT on a turn that answered the S1 client-type question or an S2 intake
    # question (`_answering_profile_question`): those replies are short,
    # substantive and non-question, so they match every condition below while
    # describing nothing about the task. "bs se" (a degree) became part of the
    # task text this way, live.
    topic_followup_signal = None
    if (
        price_query is None
        and explicit_task_signal is None
        and confirmation_signal is None
        and not _answering_profile_question
        and conversation.pending_order_task is not None
        and conversation.confirmed_deadline is None
        and conversation.last_quoted_price is None
        and not _looks_like_question(message_text)
        and not negotiation_service.detect_decline_reply(message_text)
        and _looks_like_task_description(message_text)
    ):
        topic_followup_signal = "topic-followup-after-task"

    if (
        price_query is not None
        or explicit_task_signal is not None
        or confirmation_signal is not None
        or topic_followup_signal is not None
    ):
        # A bare price-query trigger ("yes show price", "what's the cost?")
        # is not itself a task description -- if the client already stated
        # one earlier in the conversation (Conversation.pending_order_task,
        # opportunistically remembered by _looks_like_task_description's own
        # documented purpose below, or by an earlier explicit_task_signal
        # turn), keep it instead of overwriting it with the trigger phrase
        # itself. Deliberately does NOT re-check _looks_like_task_description
        # here -- its generic >=3-word heuristic false-positives on exactly
        # these trigger phrases ("yes show price" is 3 words); a message that
        # genuinely (re)states the task instead is already caught by
        # explicit_task_signal's own dedicated detectors above, which take
        # the other branch below correctly.
        if conversation.pending_order_task and (
            topic_followup_signal is not None or explicit_task_signal is not None
        ):
            # The client is elaborating across turns on a task already
            # captured earlier -- the primary topic in an earlier message
            # ("business management"), added detail now ("assignment on
            # finance 20 pages"). Combine both so the pricing lookup sees the
            # FULL description instead of matching on one fragment alone,
            # which can miss a DB task_name that only the combination fully
            # covers (here, "Business Management Assignment"). Safe for the
            # token-containment matcher: more client tokens can only raise a
            # rule's coverage score, never lower it. Skips the merge when the
            # new message is already contained in the stored task (a
            # re-statement, not new detail), so it never produces "X - X".
            detail = message_text.strip()
            if detail and detail.lower() not in conversation.pending_order_task.lower():
                task_text = f"{conversation.pending_order_task} - {detail}"[:200]
            else:
                task_text = conversation.pending_order_task
        elif price_query is not None and explicit_task_signal is None and conversation.pending_order_task:
            task_text = conversation.pending_order_task
        else:
            task_text = (
                message_text[:200]
                if price_query is not None or explicit_task_signal is not None
                else (conversation.pending_order_task or message_text[:200])
            )
        # ── The answer to "what's the assignment?" must BE an assignment ──
        # Same rule as the intake gate (`sales_intake._plausible_answer_for`):
        # a reply that does not answer the question asked is not an answer.
        # The bot had just asked *"what's the assignment?"* because the
        # pricing lookup matched nothing, the client replied **"yes"**, and
        # that single word was sent to pricing as the task description --
        # which of course matched nothing either, and because the
        # clarification had already been asked once it went straight to a
        # human escalation. The client was told a specialist would price
        # their marketing assignment by hand, having never been asked a
        # question they could answer.
        #
        # Re-ask instead, using the existing capped ladder so this can't
        # loop: after `_MAX_TASK_CLARIFY_REASKS` unusable replies the
        # escalation below is the right outcome, but it must be reached by
        # exhausting real attempts, not by pricing the word "yes".
        if (
            conversation.task_clarification_asked
            and not _task_text_is_quotable(task_text)
        ):
            conversation.sales_reask_count = (conversation.sales_reask_count or 0) + 1
            if conversation.sales_reask_count <= _MAX_TASK_CLARIFY_REASKS:
                logger.info(
                    "sales_task_clarify_reask conversation_id={} product_id={} "
                    "attempt={} unusable_reply={!r}",
                    conversation.id, customer_config.id,
                    conversation.sales_reask_count, message_text[:80],
                )
                return RouteResult(
                    verbatim_reply=(
                        "Sorry — I still need the assignment itself to price it. "
                        "What's the subject and the type of work? For example: "
                        "\"Marketing assignment, 2500 words\"."
                    ),
                    extra_data={"awaiting_task_description": True},
                )
            return await _escalate_unpriceable_task(
                conversation, customer_config=customer_config, task_text=task_text,
                crm_client=crm_client,
            )

        # ── S2 task-gathering: subject then length, BEFORE the deadline ──
        # Once we know the task, gather what it is ABOUT (if only a type word
        # like "assignment" was given) and how long it is, before the deadline.
        # Each reply is handled early (`_handle_task_description_gate` /
        # `_handle_length_gate`) and chains forward. Both steps are skipped
        # once already resolved.
        task_text = _set_task_text(conversation, task_text)
        gathering = _ask_task_gathering_step(
            conversation, customer_config,
            prefix="Sure — I can help with pricing for that. " if price_query is not None else "",
        )
        if gathering is not None:
            return gathering

        # ── S2 hard gate (§4.1): no price before a deadline is known. A
        # client who stated task + an explicit date in the SAME message
        # ("essay on pollution, due 24/07/2026") is captured immediately,
        # no extra round trip; otherwise the quote is withheld and the
        # deadline asked for first -- acknowledging an explicit price
        # question rather than ignoring it (§4.1's own "acknowledge it,
        # then ask" rule) or silently quoting anyway (the live-issue
        # transcript this whole fix responds to).
        # DBA portal-deadline flow bypasses the hard gate: the deadline is being
        # resolved from the portal by a human, so the quote proceeds without it.
        if conversation.confirmed_deadline is None and not conversation.dba_deadline_via_portal:
            explicit_deadline = negotiation_service.detect_explicit_deadline(message_text)
            if explicit_deadline:
                _set_confirmed_deadline(conversation, explicit_deadline)
            else:
                task_text = _set_task_text(conversation, task_text)
                conversation.pending_deadline_clarification = DEADLINE_GATE_SENTINEL
                conversation.sales_reask_count = 0
                logger.info(
                    "sales_stage_transition conversation_id={} product_id={} trigger=deadline_gate from=S1 to=S2",
                    conversation.id, customer_config.id,
                )
                prefix = "Sure — I can help with pricing for that. " if price_query is not None else ""
                return RouteResult(
                    verbatim_reply=f"{prefix}Could you let me know your deadline for this? Please include the year — for example 20/08/2026.",
                    extra_data={"awaiting_deadline_clarification": True, "deadline_gate": True},
                )
        # A price question / task restatement mid-negotiation is a RECAP, not
        # a new task -- without this a stray "what's the price again?" after a
        # negotiated price was agreed would wipe it and re-quote the opening
        # figure. _is_new_task_request is a no-op (always True) until a price
        # is actually agreed or a gateway chosen.
        return await _fetch_and_reply_quote(
            conversation,
            customer_config=customer_config,
            task_text=task_text,
            crm_client=crm_client,
            new_task=_is_new_task_request(
                conversation, message_text, explicit_task_signal=explicit_task_signal
            ),
        )

    # A TOPICLESS PLACEHOLDER MUST NOT PERMANENTLY BLOCK THE REAL DESCRIPTION.
    # "I have another task" is stored verbatim by the new-service branch, and
    # the last-resort capture below only writes when the field is empty -- so
    # once a placeholder is in there, the message that finally names the work
    # ("I want to make a wordpress website for a restaurant order system") was
    # dropped on the floor and the pricing lookup ran on the placeholder.
    # `_capture_task_from_deadline_message` already merges exactly this way,
    # but it is only reachable from the deadline-capture branch, so a
    # conversation that already had a deadline on file never got the upgrade.
    # Merged, not replaced, for that function's own reason: more client tokens
    # can only raise a pricing rule's match score, never lower it.
    # Skipped on an intake/client-type answer for the same reason
    # `topic_followup_signal` is: the merge it performs is exactly the one
    # that turned a degree ("bs se") into part of the task description.
    if (
        conversation.last_quoted_price is None
        and not _answering_profile_question
        and conversation.pending_order_task is not None
        and _task_text_lacks_topic(
            conversation.pending_order_task, client_name=conversation.client_name
        )
        and _looks_like_task_description(message_text)
        and not _task_text_lacks_topic(
            message_text, client_name=conversation.client_name
        )
    ):
        _detail = message_text.strip()[:200]
        if _detail.lower() not in conversation.pending_order_task.lower():
            _set_task_text(
                conversation, f"{conversation.pending_order_task} - {_detail}"
            )

    # ── S2 resumption: intake just finished, and the funnel has to carry on ──
    # The turn that ANSWERS the last intake question carries no price query
    # and no task signal of its own -- "bs se" is a degree, nothing more -- so
    # once the intake gate stops returning a question, that turn used to fall
    # all the way through to a generic LLM reply. It only appeared to work
    # because `topic_followup_signal` was absorbing the answer into the task
    # text and entering the quote block through the back door; with that
    # (correctly) closed, the ladder has to be resumed explicitly, exactly as
    # the S3 resumption below does for the post-deadline case.
    #
    # Same three placement properties as S3 resumption: at the END, so every
    # specific handler (task-description gate, length gate, deadline handlers,
    # objection, budget, escalation) has already had its turn and this can
    # only replace a reply that was about to be unscripted; before the
    # last-resort opportunistic capture, so it never prices text scraped off
    # this message; and skipped on a question of the client's own, which the
    # LLM should answer before the funnel resumes on the next turn.
    if (
        conversation.last_quoted_price is None
        and conversation.pending_order_task is not None
        and conversation.client_type is not None
        and sales_intake.next_missing_field(conversation) is None
        and conversation.confirmed_deadline is None
        and conversation.pending_deadline_clarification is None
        and not conversation.dba_deadline_via_portal
        and not conversation.pending_portal_for_deadline
        and not conversation.pending_task_description
        and not conversation.pending_length_question
        and not _looks_like_question(message_text)
    ):
        # Subject ("what's the assignment about?") then length, in that order.
        gathering = _ask_task_gathering_step(conversation, customer_config)
        if gathering is not None:
            return gathering
        # Both resolved and still no deadline: the S2 hard gate is the next
        # step (no price before a deadline is known).
        conversation.pending_deadline_clarification = DEADLINE_GATE_SENTINEL
        conversation.sales_reask_count = 0
        logger.info(
            "sales_stage_transition conversation_id={} product_id={} "
            "trigger=deadline_gate_after_intake from=S2 to=S2",
            conversation.id, customer_config.id,
        )
        return RouteResult(
            verbatim_reply=(
                "Could you let me know your deadline for this? Please include "
                "the year — for example 20/08/2026."
            ),
            extra_data={"awaiting_deadline_clarification": True, "deadline_gate": True},
        )

    # ── S3 resumption: everything needed for a price is on file, but no turn
    # ever carried the signal that triggers the quote ────────────────────────
    # The quote block above only fires on a message that ITSELF carries a
    # price query or a task signal. That is fine when the client states the
    # task and then asks for a price -- but S1 and S2 both RETURN their
    # question immediately, so the turn that carried the task signal is
    # consumed answering "have you ordered before?" and the client's later
    # replies ("that's too expensive") carry no task signal of their own.
    #
    # Live transcript: a client opened with "Hi, I'm Ahmed from the University
    # of Leicester, doing a BSc, I'm Emirati. My friend referred me. I need a
    # Business Management Assignment by 20 August 2026." -- name, university,
    # degree, nationality, referral, task AND deadline all captured correctly
    # by the unconditional capture above, client_type resolved, intake
    # complete, `confirmed_deadline` normalised to 20/08/2026 -- and then the
    # funnel simply stopped. Every following turn fell through to this
    # `return None` and got a generic LLM reply. The bot had everything it
    # needed to quote and never quoted, for the rest of the conversation.
    #
    # Placed near the very end on purpose: every specific handler
    # (objection, stated budget, decline, price recap, deadline change,
    # escalation) has already had its chance, so this can only ever replace
    # a turn that was about to become an unscripted LLM reply -- a
    # resumption of the script, not a new trigger competing with the ones
    # above. It sits BEFORE the last-resort opportunistic capture below,
    # though: a task scraped off THIS turn's message is exactly the
    # low-confidence guess that must not be priced without the client
    # asking ("Ok let's proceed" is not a task description).
    if (
        conversation.last_quoted_price is None
        and conversation.pending_deadline_clarification is None
        and conversation.confirmed_deadline is not None
        and conversation.pending_order_task is not None
        # Must name an actual SUBJECT. `_task_text_is_quotable` also
        # accepts a bare task-type word, and "I have another task" --
        # which the new-service branch stores verbatim -- is not
        # something to put a price on.
        and not _task_text_lacks_topic(
            conversation.pending_order_task, client_name=conversation.client_name
        )
        and conversation.client_type is not None
        and sales_intake.next_missing_field(conversation) is None
    ):
        # The deadline arrived (e.g. all in one opening message) without the
        # task-gathering step being run -- run it now before the resuming
        # quote (the resumption guard already ensures the task has a subject,
        # so in practice this only asks the length).
        gathering = _ask_task_gathering_step(conversation, customer_config)
        if gathering is not None:
            return gathering
        logger.info(
            "sales_stage_transition conversation_id={} product_id={} "
            "trigger=quote_resumption from=S2 to=S3",
            conversation.id, customer_config.id,
        )
        # `new_task=True` is the accurate label and costs nothing: there is no
        # quote on file (the guard above), so the reset it performs has
        # nothing to discard -- this IS the opening quote for the task that
        # was captured while the S1/S2 questions were being answered.
        return await _fetch_and_reply_quote(
            conversation,
            customer_config=customer_config,
            task_text=conversation.pending_order_task,
            crm_client=crm_client,
            new_task=True,
        )

    # Only capture when nothing is on file yet -- this is a low-confidence,
    # last-resort opportunistic capture (see ``_looks_like_task_description``'s
    # own docstring), and a later short, low-content reply reaching this
    # line (e.g. a requirement add-on like "just make it 20 pages," a live-
    # issue report) must never silently clobber a real task/topic already
    # captured by an earlier, more deliberate signal (explicit_task_signal,
    # the deadline-gate capture, etc.) further up this function.
    # ``_looks_like_task_description`` is only a word count, so a contentless
    # reply ("no that enough") passed it and became THE task whenever the real
    # description had arrived in a turn this line never saw -- e.g. a client
    # who typed their task as two fragments far enough apart that debounce
    # didn't fold them, leaving only "that" (1 word, not captured) here. The
    # quote then ran on "no that enough", matched no pricing rule, and the
    # client was told a human would price it manually. Requiring a task type
    # or a real subject keeps the capture opportunistic without letting filler
    # occupy the one field the pricing lookup reads.
    # An intake/client-type answer is excluded outright: "software
    # engineering" answers the degree question and passes both checks below.
    # Also excludes a message that reads as an off-topic question with no task
    # signal of its own -- `_looks_like_task_description` is JUST a word count
    # (per its own docstring, quoted above), so it has no way to tell "what is
    # today weather" (4 words, a real subject after stopwords) apart from an
    # actual task statement of the same length. Live: exactly that message got
    # captured as the task here, on the very FIRST turn that named nothing at
    # all yet, and the funnel proceeded as if the client had described an
    # assignment. Reuses the SAME exclusion as the two earlier capture sites
    # this incident also touched (`CLAUDE.md`'s §12.19).
    _last_resort_off_topic = (
        (_looks_like_question(message_text) or _mentions_a_question_word(message_text))
        and not _mentions_task_type_word(message_text)
        and not negotiation_service.detect_task_with_topic(message_text)
        and not negotiation_service.detect_task_topic_given(message_text)
        and not mode_detector.mentions_new_service(message_text)
    )
    if (
        conversation.last_quoted_price is None
        and not _answering_profile_question
        and conversation.pending_order_task is None
        and _looks_like_task_description(message_text)
        and _task_text_is_quotable(message_text)
        and not _last_resort_off_topic
    ):
        _set_task_text(conversation, message_text)

    return None  # general sales chat -- let the LLM handle it

