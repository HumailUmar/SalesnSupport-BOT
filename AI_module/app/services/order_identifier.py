"""Order identification (Support Bot Script §3 -- Support Mode).

Before responding to any support query, the bot must know which of a
client's (possibly several) active orders the conversation concerns:

1. Bot checks CRM for all active orders linked to this client
   (``crm_client.CrmClient.get_orders``).
2. One active order -> proceed automatically with that order.
3. Multiple active orders -> ask: "Could you please share your Order ID so
   I can check the details for you?"
4. Client doesn't know their Order ID -> list up to 5 active orders
   briefly and ask which one they mean ("Do not show more than 5 orders at
   once -- if client has more, ask for Order ID directly.").
5. Order confirmed -> all subsequent CRM actions in this conversation
   reference that specific order.

``identify_order`` re-runs steps 1-4 on every call *until* a conversation
has a confirmed order persisted (``Conversation.order_id`` /
``confirmed_order_snapshot``, Phase 6's schema addition), at which point it
short-circuits straight to that order.

Mongo cutover note: no session/db parameter is threaded through this module
anymore -- Beanie documents talk to the database directly.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from app.mongo.documents.conversation import Conversation
from app.services.crm_client import CrmClient
from app.services.mode_detector import extract_order_id

MAX_ORDERS_TO_LIST = 5

# Support Bot Script §3 "Flow" -- verbatim.
ASK_ORDER_ID_MESSAGE = "Could you please share your Order ID so I can check the details for you?"
NO_ACTIVE_ORDERS_MESSAGE = (
    "I don't see any active orders linked to your account yet. Would you "
    "like to place a new order?"
)

STATUS_CONFIRMED = "confirmed"
STATUS_ASK_ORDER_ID = "ask_order_id"
STATUS_ASK_WHICH_ORDER = "ask_which_order"
STATUS_NO_ACTIVE_ORDERS = "no_active_orders"

_DONT_KNOW_RE = re.compile(
    r"\b(don'?t know|do ?n[o']?t know|not sure|no idea|can'?t remember|"
    r"cannot remember|do ?n[o']?t remember|don'?t remember|which one|"
    r"not certain|forg[oe]t|forgotten|no clue|lost (my|the) order)\b",
    re.IGNORECASE,
)
_DIGITS_RE = re.compile(r"\D")
_WORD_RE = re.compile(r"[A-Za-z']+")
# Connector words that don't count as "a real question" on their own --
# used by ``_is_bare_order_reference`` below.
_BARE_REFERENCE_FILLER_WORDS = {
    "order",
    "and",
    "about",
    "regarding",
    "on",
    "the",
    "my",
    "is",
    "it",
    "its",
    "that",
    "thats",
    "this",
    "yes",
    "please",
    "for",
    "also",
    "too",
    "check",
    "id",
    # Selection words: a client picking from the list says "the marketing one",
    # "the first one", "that other one" -- none of which is a question.
    "one",
    "ones",
    "first",
    "second",
    "last",
    "other",
    "want",
    "mean",
    "asking",
    "about",
}


@dataclass
class OrderIdentificationResult:
    status: str
    order: dict[str, Any] | None = None
    message: str | None = None
    active_orders: list[dict[str, Any]] = field(default_factory=list)
    # True when ``order`` was just resolved *this call* from the client
    # naming/selecting it (as opposed to a single-order auto-proceed, or an
    # already-confirmed order carried over from an earlier turn) -- callers
    # use this to tell "the client's message WAS the order selection" (not a
    # real question -- see ``support_pipeline._route_support``) apart from
    # "the client asked a real question that also happens to name an order".
    newly_confirmed_from_selection: bool = False
    # True when ``order`` was identified THIS call via its task NAME or its
    # list POSITION ("the marketing one", "the first one") rather than an
    # Order ID -- a strong, code-level signal that the message is about this
    # specific order, for callers whose own keyword detectors don't anticipate
    # a client naming an order instead of saying "my order". See
    # ``support_pipeline``'s use of this to answer "tell me about <task name>
    # order detail" instead of escalating it.
    matched_by_name_or_position: bool = False


def _is_bare_order_reference(message_text: str, order_id: str) -> bool:
    """True if the message is essentially just naming/selecting an order
    ("Order ORD-2001", "and order ORD-2003", "ORD-2002") with no other
    substantive content -- as opposed to a real question that happens to
    also mention the order id."""
    remainder = re.sub(re.escape(order_id), "", message_text or "", flags=re.IGNORECASE)
    words = [w.lower() for w in _WORD_RE.findall(remainder)]
    substantive = [w for w in words if w not in _BARE_REFERENCE_FILLER_WORDS]
    return len(substantive) == 0


def mentions_dont_know_order_id(text: str) -> bool:
    return bool(_DONT_KNOW_RE.search(text or ""))


def _order_line(order: dict[str, Any]) -> str:
    """Support Bot Script §3 "Order List Message Format": ``Order [ID] — [Service/Product Name] — [Status]``.

    ``task`` first (the specific work — "Marketing assignment"), since that is
    what the client recognises and what distinguishes two orders from each
    other; ``service_name`` is often the generic product line and would print
    the same label twice.
    """
    name = order.get("task") or order.get("task_name") or order.get("service_name") or "Order"
    status = order.get("status", "unknown")
    return f"Order {order.get('id')} — {name} — {status}"


def build_order_list_message(orders: list[dict[str, Any]]) -> str:
    header = (
        f"I can see you have {len(orders)} active orders with us. "
        "Could you let me know which one you are referring to?"
    )
    return "\n".join([header, *(_order_line(o) for o in orders)])


def _normalize_digits(value: str) -> str:
    return _DIGITS_RE.sub("", value or "")


def _match_order_id(mentioned: str | None, orders: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not mentioned:
        return None
    mentioned_lower = mentioned.strip().lower()
    for order in orders:
        if str(order.get("id", "")).strip().lower() == mentioned_lower:
            return order
    # Fall back to comparing digit sequences only, so "4821" matches an
    # order id of "ORD-4821" without a bare "1001" also matching "ORD-10010"
    # (a naive substring check would let that happen).
    mentioned_digits = _normalize_digits(mentioned)
    if mentioned_digits:
        for order in orders:
            if _normalize_digits(str(order.get("id", ""))) == mentioned_digits:
                return order
    return None


# Words every order's name shares, so they identify nothing on their own.
_TASK_NAME_STOPWORDS = frozenset({
    "assignment", "assignments", "report", "essay", "task", "project", "the",
    "and", "for", "with", "about", "part", "module", "coursework", "paper",
    "dissertation", "thesis", "presentation", "work", "order", "one", "my",
    "please", "check", "detail", "details", "status", "about", "that", "this",
})


def _order_work_name(order: dict[str, Any]) -> str:
    """The order's own description of the WORK.

    ``crm_client._map_order`` normalises the backend's ``task_name`` onto
    ``task``, but a caller can hand us a raw backend row -- reading both means a
    list never degrades to the word "Order" for want of a key rename.
    """
    return str(
        order.get("task") or order.get("task_name") or order.get("service_name") or ""
    )


def _order_has_real_task(order: dict[str, Any]) -> bool:
    """Does this order carry an actual task name, or is it a bare placeholder?

    Live: a client with 2 real orders (rich task/university/degree, created by
    THIS module's own ``create_order`` call) was told they had **4** — the
    other 2 carried ``task_name="Order"`` (this very module's own "nothing to
    call it" fallback string, meaning the backend returned no task name at
    all), no university/degree, and a generic deadline exactly 30 days out.
    Same `conversation_id` as the real orders, created 9-12 seconds after one
    of them — the signature of the gateway/reconciliation side creating its
    own placeholder record for a settled payment, independent of (and racing)
    the specific order this module creates with the real task attached (see
    CLAUDE.md's "Duplicate payment webhooks" note, the same class of problem
    one layer further out). A blank order tells the client nothing ("Order —
    Pending_CRM_Sync"), so it is excluded from anything they are SHOWN or
    COUNTED; an exact Order ID still resolves it directly, since that is a
    deliberate reference, not a guess from a list.
    """
    name = _order_work_name(order).strip()
    return bool(name) and name.lower() != "order"


def known_client_orders(orders: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The subset of ``orders`` worth ever listing, counting or auto-selecting.

    See ``_order_has_real_task``. Never filters when it would remove
    *everything* -- a client whose entire real history happens to lack task
    names should still see rows exist, rather than being told "no orders" when
    the CRM plainly has some.
    """
    known = [o for o in orders if _order_has_real_task(o)]
    return known or orders


def _task_name_tokens(value: str) -> set[str]:
    return {
        word.lower()
        for word in _WORD_RE.findall(value or "")
        if len(word) > 2 and word.lower() not in _TASK_NAME_STOPWORDS
    }


def find_order_by_task_name(
    message_text: str, orders: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """The order the client named by its WORK rather than its id.

    Once a client has more than one order, "the marketing one" / "my operations
    report" is how they actually refer to them — an Order ID is a string most
    people never look up. Requires a UNIQUE best match on the distinctive words
    of the order's own task name: a tie means the client has not narrowed it
    down and must be asked, because answering about the wrong order is worse
    than one more question.
    """
    if not message_text or len(orders) < 2:
        return None
    said = _task_name_tokens(message_text)
    if not said:
        return None
    scores = [
        len(_task_name_tokens(_order_work_name(order)) & said)
        for order in orders
    ]
    best = max(scores)
    if not best or scores.count(best) != 1:
        return None
    return orders[scores.index(best)]


def _is_selection_of(message_text: str, order: dict[str, Any]) -> bool:
    """Is this message just PICKING this order, rather than asking about it?

    Covers both ways a client answers "which one?": by id ("ORD-2001") and by
    the work's own name ("the marketing one"). The distinction matters because a
    bare selection gets the order confirmed back to them, while a real question
    that happens to name an order gets answered.
    """
    if _is_bare_order_reference(message_text, str(order.get("id", ""))):
        return True
    named = _task_name_tokens(_order_work_name(order))
    if not named:
        return False
    remainder = [
        word.lower()
        for word in _WORD_RE.findall(message_text or "")
        if word.lower() not in _BARE_REFERENCE_FILLER_WORDS and word.lower() not in named
    ]
    return not remainder


# "the first one" / "second" / "the last one" / "1" — how a client picks from a
# list they were just shown. Ordered, and deliberately without the cardinals
# "one"/"two": "the second one" and "the last one" both contain "one", and a
# scan that matched it first would pick the wrong order.
_POSITION_WORDS: tuple[tuple[str, int], ...] = (
    ("first", 1), ("1st", 1),
    ("second", 2), ("2nd", 2),
    ("third", 3), ("3rd", 3),
    ("fourth", 4), ("4th", 4),
    ("fifth", 5), ("5th", 5),
)
_LAST_RE = re.compile(r"\b(?:last|latter|bottom|final)\b", re.IGNORECASE)
_BARE_INDEX_RE = re.compile(r"(?:^|\b)(?:no\.?|number|option|#)?\s*([1-5])(?:\b|[).:])")


def find_order_by_position(
    message_text: str, orders: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """The order the client picked by its place in the list they were shown.

    Only safe while that question is open — a stray "2" in "2500 words" must
    never re-point the conversation at another order — so the caller gates this
    on ``Conversation.pending_prior_order_lookup``. Order IDs are UUIDs the
    client is not going to retype, which is exactly why "the first one" is the
    reply they actually send.
    """
    if not message_text or len(orders) < 2:
        return None
    for word, index in _POSITION_WORDS:
        if re.search(rf"\b{re.escape(word)}\b", message_text, re.IGNORECASE):
            return orders[index - 1] if index <= len(orders) else None
    if _LAST_RE.search(message_text):
        return orders[-1]
    bare = _BARE_INDEX_RE.search(message_text)
    if bare:
        index = int(bare.group(1))
        if index <= len(orders):
            return orders[index - 1]
    return None


def _find_order_by_direct_mention(
    message_text: str, orders: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """Scans the raw message directly for any of the client's *known* order
    ids as a substring -- unlike ``_match_order_id`` (which matches a
    pre-extracted candidate string), this doesn't depend on
    ``mode_detector.extract_order_id`` first finding the literal word
    "order" nearby."""
    lowered = (message_text or "").lower()
    for order in orders:
        order_id = str(order.get("id", "")).strip()
        if order_id and order_id.lower() in lowered:
            return order
    return None


def get_confirmed_order(conversation: Conversation) -> dict[str, Any] | None:
    if not conversation.order_id:
        return None
    return conversation.confirmed_order_snapshot


def _confirm(conversation: Conversation, order: dict[str, Any]) -> None:
    """Mutates ``conversation`` in place -- does NOT persist it. Beanie has no
    SQLAlchemy-style identity map, so re-fetching a fresh copy by id here (as
    a first draft of this module did) would silently mutate a *different*
    object than the one the rest of the pipeline (support_pipeline.py,
    bot/engine.py) is holding, losing the order-confirmation write entirely.
    The caller is responsible for eventually calling ``conversation.save()``
    (bot/engine.py does this once per turn), same as every other in-place
    mutation support_pipeline.py makes to the conversation object."""
    conversation.order_id = str(order.get("id"))
    conversation.confirmed_order_snapshot = order


async def identify_order(
    *,
    conversation: Conversation,
    client_id: str | None = None,
    message_text: str = "",
    crm_client: CrmClient | None = None,
    active_orders: list[dict[str, Any]] | None = None,
) -> OrderIdentificationResult:
    """Resolve which order a support-mode conversation is about.

    ``active_orders`` lets a caller that already fetched them this turn
    (e.g. ``mode_detector.detect_mode``'s ``ModeDetectionResult.active_orders``)
    pass them straight in and skip a duplicate CRM round trip, mirroring
    ``mode_detector.detect_mode``'s own ``client_info`` knob.
    """
    already_confirmed = get_confirmed_order(conversation)

    if active_orders is None:
        client = crm_client or CrmClient()
        active_orders = await client.get_orders(client_id) if client_id else []

    # Filter out gateway-side placeholder orders before anything below counts,
    # lists or matches against them -- see `known_client_orders`'s own
    # docstring. Never touches `already_confirmed` itself (a separate variable,
    # read straight from `conversation.confirmed_order_snapshot`), so a pinned
    # order that happens to be a bare one keeps working exactly as before.
    active_orders = known_client_orders(active_orders)

    # Positional selection ("the first one") only counts while the "which
    # order?" question is actually open -- see `find_order_by_position`.
    picker_open = bool(getattr(conversation, "pending_prior_order_lookup", False))

    def _by_position(orders: list[dict[str, Any]]) -> dict[str, Any] | None:
        return find_order_by_position(message_text, orders) if picker_open else None

    # A client can explicitly name a *different* one of their active orders
    # than the one already pinned to this conversation ("and order
    # ORD-2003", "what about ORD-2002") -- re-focus onto it instead of
    # silently continuing to answer for the old one.
    if already_confirmed is not None:
        # "I don't remember which order" with SEVERAL on file: list them again
        # rather than answering about whichever one happens to be pinned. A
        # client who has placed a second order in the same conversation is
        # pinned to one of them by construction, so without this the honest
        # answer to "you check and tell me" was a confident answer about the
        # wrong order.
        if (
            len(active_orders) > 1
            and mentions_dont_know_order_id(message_text)
            and find_order_by_task_name(message_text, active_orders) is None
        ):
            return OrderIdentificationResult(
                status=STATUS_ASK_WHICH_ORDER,
                message=build_order_list_message(active_orders[:MAX_ORDERS_TO_LIST]),
                active_orders=active_orders,
            )
        if active_orders:
            id_match = _match_order_id(extract_order_id(message_text), active_orders)
            direct_match = None if id_match else _find_order_by_direct_mention(
                message_text, active_orders
            )
            # By the work's own name, which is how a client with two orders
            # actually refers to them ("the marketing one").
            name_match = (
                None if (id_match or direct_match)
                else find_order_by_task_name(message_text, active_orders)
            )
            pos_match = (
                None if (id_match or direct_match or name_match)
                else _by_position(active_orders)
            )
            alt_match = id_match or direct_match or name_match or pos_match
            if alt_match is not None:
                changed = str(alt_match.get("id")) != str(already_confirmed.get("id"))
                selection = _is_selection_of(message_text, alt_match)
                # Naming the order that is ALREADY pinned still answers "which
                # one?" -- so it is confirmed back to the client rather than
                # falling through to the generic short-reply acknowledgement,
                # which told them "I've made a note of that on your order" about
                # a message that was choosing an order, not adding to it.
                if changed or selection:
                    _confirm(conversation, alt_match)
                    return OrderIdentificationResult(
                        status=STATUS_CONFIRMED,
                        order=alt_match,
                        active_orders=active_orders,
                        newly_confirmed_from_selection=selection,
                        matched_by_name_or_position=bool(name_match or pos_match),
                    )
                # Named/positioned to the order that was ALREADY pinned, and
                # not itself a bare selection ("tell me about Strategic
                # Management assignment order detail" when Strategic
                # Management is already confirmed): the order doesn't change,
                # but a caller still needs to know the message named THIS
                # order by name/position -- see the docstring on the field.
                # Without this, that exact signal was lost whenever the
                # client happened to name the order they were already on, and
                # the message fell through to escalation instead of the
                # detail summary.
                return OrderIdentificationResult(
                    status=STATUS_CONFIRMED,
                    order=already_confirmed,
                    active_orders=active_orders,
                    matched_by_name_or_position=bool(name_match or pos_match),
                )
        # Nothing in the message picked out a DIFFERENT (or the same, by name)
        # order this turn -- but `active_orders` (the client's real roster,
        # already fetched above) still has to be reported as itself, not
        # collapsed to the single pinned order. A generic "tell me about my
        # order(s)" with two orders on file needs to be told there ARE two,
        # so it can answer with both rather than guessing which one --
        # collapsing this to `[already_confirmed]` is what hid that.
        # `active_orders` can still be empty (a transient roster-fetch miss);
        # in that case fall back to the one order we already know is real.
        return OrderIdentificationResult(
            status=STATUS_CONFIRMED,
            order=already_confirmed,
            active_orders=active_orders or [already_confirmed],
        )

    if not active_orders:
        return OrderIdentificationResult(
            status=STATUS_NO_ACTIVE_ORDERS, message=NO_ACTIVE_ORDERS_MESSAGE, active_orders=[]
        )

    if len(active_orders) == 1:
        order = active_orders[0]
        _confirm(conversation, order)
        return OrderIdentificationResult(status=STATUS_CONFIRMED, order=order, active_orders=active_orders)

    # Multiple active orders -- Support Bot Script §3 Steps 3/4/5.
    id_match = _match_order_id(extract_order_id(message_text), active_orders)
    direct_match = None if id_match else _find_order_by_direct_mention(
        message_text, active_orders
    )
    name_match = (
        None if (id_match or direct_match)
        else find_order_by_task_name(message_text, active_orders)
    )
    pos_match = (
        None if (id_match or direct_match or name_match) else _by_position(active_orders)
    )
    matched = id_match or direct_match or name_match or pos_match
    if matched is not None:
        _confirm(conversation, matched)
        return OrderIdentificationResult(
            status=STATUS_CONFIRMED,
            order=matched,
            active_orders=active_orders,
            newly_confirmed_from_selection=_is_selection_of(message_text, matched),
            matched_by_name_or_position=bool(name_match or pos_match),
        )

    if len(active_orders) <= MAX_ORDERS_TO_LIST and mentions_dont_know_order_id(message_text):
        return OrderIdentificationResult(
            status=STATUS_ASK_WHICH_ORDER,
            message=build_order_list_message(active_orders),
            active_orders=active_orders,
        )

    return OrderIdentificationResult(
        status=STATUS_ASK_ORDER_ID, message=ASK_ORDER_ID_MESSAGE, active_orders=active_orders
    )
