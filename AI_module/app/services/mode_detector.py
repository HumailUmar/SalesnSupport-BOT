"""Sales vs. support mode detection (Support Bot Script §2).

Mode is evaluated fresh on every inbound message, never locked for the
conversation, in this priority order:

1. A new-service enquiry always wins -> sales, even with active orders
   ("New service enquiry takes priority over support mode").
2. An Order ID mention in the message -> support.
3. A configured support keyword in the message -> support.
4. Otherwise defer to the CRM: an active order -> support (default);
   no active order (new/unknown client) -> sales (default).

Engine Room's ``POST /crm/client/find`` (ARCHITECTURE.md §3.1, "called on
every inbound message") backs step 4 and also attaches ``client_id`` /
``active_orders`` to the result for downstream callers (e.g. the Phase 6
order identifier). Talks to the mock server (``tests/mocks/engine_room.py``)
until Engine Room is deployed for real.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

import httpx
from loguru import logger

from app.mongo.documents.ai_config import AIConfig
from app.services.crm_client import CrmClient

SALES = "sales"
SUPPORT = "support"

# `ModeDetectionResult.reason` when the SALES verdict came from
# `classify_new_service_intent` rather than a keyword -- named so a caller
# can tell "the model already decided this is a new enquiry" without asking
# it the same question a second time in the same turn.
REASON_NEW_SERVICE_LLM = "new_service_enquiry_llm"

# Support Bot Script §2 "Examples of support keywords". Configurable per
# product via CustomerConfig.support_keywords (§11 "Support Trigger
# Keywords") — this is only the fallback when a product hasn't set its own.
DEFAULT_SUPPORT_KEYWORDS = [
    "feedback",
    "revision",
    "marks",
    "grade",
    "delivery",
    "file",
    "issue",
    "complaint",
    "problem",
    "submitted",
    "resubmission",
    "refund",
    "cancel",
]

# Support Bot Script §2 "Client mentions a new service, new assignment, or
# new enquiry". Not called out as product-configurable in the script, unlike
# support keywords, so this stays a module-level default.
NEW_SERVICE_KEYWORDS = [
    "new service",
    "new assignment",
    "new order",
    "new enquiry",
    "new inquiry",
    "new project",
    "another assignment",
    "different assignment",
    "place an order",
    "want to order",
    "another order",
    "one more order",
    "additional order",
    "extra order",
    "second order",
    "another task",
    "another project",
    "another website",
    "different task",
    "another request",
    # Live gap found 2026-08-06: "I need one more thing, a CV Creation
    # service" fell through both this list (no "another"/"new X" phrase)
    # and `_NEW_TASK_INTENT_RE` below (the task-type word "service" sits
    # just past that regex's 30-character adjacency window in this exact
    # phrasing) -- so the top-of-turn new-order-cycle reset in
    # `full_script_engine.py` never fired, `payment_confirmed_at` stayed
    # set from the previous, already-paid order into this whole turn, and
    # `execute_pricing_lookup`'s own later reset call (firing only once
    # pricing actually succeeds) wiped the deadline the client had just
    # stated moments earlier with nothing left to restore it. "one more
    # thing" is a generic, business-agnostic way of introducing another
    # item -- not tied to "order"/"task"/any specific noun -- exactly the
    # shape "one more order" above already covers, one level more general.
    "one more thing",
]

_ORDER_WORD_RE = re.compile(r"\border\b", re.IGNORECASE)
_ID_TOKEN_RE = re.compile(r"\b([A-Za-z]{0,4}-?\d{3,}[A-Za-z0-9\-]*)\b")
_HASH_ID_RE = re.compile(r"#\s*([A-Za-z0-9\-]{3,})\b")

# NEW_SERVICE_KEYWORDS above only catches an exact phrase like "new
# assignment" -- it misses two equally common constructions that read just
# as clearly as a brand new enquiry but don't contain any of those fixed
# phrases: "[task noun] that I want/need [to do]" (noun first, e.g.
# "assignment that I want to do") and "I want/need [to do] [a] [task noun]"
# (verb first, e.g. "I want to do an assignment"). Both require an actual
# intent verb ("want"/"need"/"would like"), not just any task noun, so a
# genuine support question that happens to mention the same noun without an
# existing-order marker nearby doesn't also fire (see
# _EXISTING_TASK_REFERENCE_RE below). Widened beyond the original short list
# -- a real client's very next words after "hi" cover a much broader set of
# service types (presentations, exams, portfolios...) than just the handful
# of academic-writing nouns this started with; a live-issue report showed
# "I need help with a viva voce presentation" and "I have a new task" both
# falling through this entirely. See also ``classify_new_service_intent``
# below, the general (non-keyword-list) fallback for whatever this still
# misses.
_TASK_TYPE_WORDS = (
    r"assignment|task|project|essay|report|paper|thesis|dissertation|"
    r"website|app|homework|assessment|presentation|viva|exam|quiz|"
    r"portfolio|proposal|case\s*study|coursework|capstone|article|"
    r"translation|design|poster|speech|seminar|manuscript|program|"
    r"software|analysis|research\s*paper|"
    # Generic, business-agnostic nouns -- deliberately not tied to any one
    # industry's vocabulary. "service" in particular closes a live gap
    # (2026-08-06): "a CV Creation service" named a real service type with
    # no more specific noun on this list, and fell through to the model's
    # own (less reliable, per this file's own documented history)
    # unassisted judgement. Deliberately NOT "order" here -- that word is
    # ambiguous in a way these aren't ("I have an order" plausibly means an
    # EXISTING one, and isn't reliably caught by `_EXISTING_TASK_REFERENCE_
    # RE`'s own qualifier-word requirement), so adding it risks the exact
    # opposite failure this list exists to prevent.
    r"service|booking|appointment|consultation|repair"
)
_NEW_TASK_INTENT_RE = re.compile(
    rf"(?:"
    rf"\b(?:an?\s+)?(?:new\s+)?(?:{_TASK_TYPE_WORDS})\b[^.!?]{{0,20}}?"
    rf"\bthat\s+i\s*(?:want|need|would\s*like|'d\s*like)\b"
    rf"|"
    rf"\bi\s*(?:want|need|have|would\s*like|'d\s*like)\b[^.!?]{{0,30}}?"
    rf"\b(?:an?\s+)?(?:new\s+)?(?:{_TASK_TYPE_WORDS})\b"
    rf"|"
    # Generic "new + task-noun" regardless of which verb precedes it ("I
    # have a new task", "there's a new project", "got a new assignment") --
    # the original pattern above required "want"/"need"/etc, which "have"/
    # "got" don't satisfy; "new" itself is already the strongest possible
    # signal of a brand new (as opposed to existing) task, independent of
    # phrasing.
    rf"\bnew\b[^.!?]{{0,15}}\b(?:{_TASK_TYPE_WORDS})\b"
    rf")",
    re.IGNORECASE,
)
_EXISTING_TASK_REFERENCE_RE = re.compile(
    rf"\b(my|existing|already|current|ongoing|previous|prev|this|that|submitted)\b"
    rf"[^.!?]{{0,20}}\b(order|{_TASK_TYPE_WORDS})\b",
    re.IGNORECASE,
)


@dataclass
class ModeDetectionResult:
    mode: str
    reason: str
    client_id: str | None = None
    is_recurring: bool = False
    active_orders: list[dict[str, Any]] = field(default_factory=list)
    order_id_mentioned: str | None = None


def extract_order_id(text: str) -> str | None:
    """Best-effort Order ID extraction: ``#4821``, ``order id ORD-4821``, ``order 4821``."""
    if not text:
        return None
    hash_match = _HASH_ID_RE.search(text)
    if hash_match:
        return hash_match.group(1)
    order_match = _ORDER_WORD_RE.search(text)
    if not order_match:
        return None
    # Look for a digit-bearing token shortly after the word "order" so plain
    # phrases like "place a new order" (no id nearby) don't false-positive.
    window = text[order_match.end() : order_match.end() + 40]
    id_match = _ID_TOKEN_RE.search(window)
    return id_match.group(1) if id_match else None


def mentions_new_service(text: str) -> bool:
    lowered = (text or "").lower()
    # "an other order/assignment/task/..." is a common typo/spacing variant
    # of "another order/assignment/task/..." -- normalised BEFORE matching
    # so every existing "another X" keyword entry catches it too, rather
    # than needing a second, parallel "an other X" entry per keyword. Live
    # transcript: "i have an other order as wel" matched NONE of
    # NEW_SERVICE_KEYWORDS (no "another order") and, separately, "order"
    # itself is not one of _TASK_TYPE_WORDS below, so the fallback regex
    # missed it too -- the new-order-cycle reset this function gates never
    # fired, a stale price from the PREVIOUS (already-paid) order stayed
    # cached, and the model was left with no code-level signal at all that
    # a genuinely new, different task had just been named.
    lowered = re.sub(r"\ban\s+other\b", "another", lowered)
    if any(keyword in lowered for keyword in NEW_SERVICE_KEYWORDS):
        return True
    if _EXISTING_TASK_REFERENCE_RE.search(text or ""):
        return False
    return bool(_NEW_TASK_INTENT_RE.search(text or ""))


# Agreement/decline-catch-all audit (CLAUDE.md's "Live-issue fixes"
# section) -- the original pattern only matched bare "order" (not
# "ordered"/"ordering") preceded by a trigger word, and only recognised
# "order" itself, not the synonyms ("task"/"assignment"/"report"/
# "project"/"request") this codebase already treats interchangeably
# elsewhere (e.g. support_pipeline._INCOMPLETE_FRAGMENT_LEADING_RE's own
# "my order/name/assignment"). Missing "already ordered", "my current
# task", "the report I ordered before", etc. meant a real "asking about my
# existing work" digression could get swept into sales-mode agreement/
# continuity heuristics that are only meant to apply to an actual ongoing
# sales enquiry -- the exact failure mode this function exists to prevent.
_EXISTING_ORDER_RE = re.compile(
    r"\b(?:my|existing|already|current|ongoing|previous|prev)\b[^.!?]{0,20}"
    r"\b(?:order(?:ed|ing)?|task|assignment|report|project|request)\b|"
    r"\b(?:order|task|assignment|report|project|request)\b[^.!?]{0,15}"
    r"\bi\s+(?:placed|made|submitted|ordered|requested)\b",
    re.IGNORECASE,
)


def mentions_existing_order_reference(text: str) -> bool:
    """True for "my order" / "my existing order" / "my current order" /
    "previous order" / "already ordered" / "my current task" / "the
    report I ordered before" etc. -- a strong signal the client means a
    pre-existing order, as opposed to describing a brand new task
    ("another order") or agreeing to a quote ("ok fine"). Used by
    ``support_pipeline.py`` to stop a client asking about their existing
    order from getting swept up in sales-mode continuity/agreement
    heuristics that are only meant to apply to an actual ongoing sales
    enquiry."""
    return bool(_EXISTING_ORDER_RE.search(text or ""))


def mentions_support_keyword(
    text: str, keywords: list[str] | None = None
) -> str | None:
    """Returns the matched keyword, or None."""
    lowered = (text or "").lower()
    for keyword in keywords or DEFAULT_SUPPORT_KEYWORDS:
        if keyword and keyword.lower() in lowered:
            return keyword
    return None


async def find_client(
    phone_number: str,
    *,
    base_url: str | None = None,
    api_key: str | None = None,
    http_client: httpx.AsyncClient | None = None,
    timeout: float | None = None,
) -> dict[str, Any]:
    """``POST /crm/client/find`` on Engine Room (ARCHITECTURE.md §3.1).

    Thin wrapper around ``crm_client.CrmClient.find_client`` (Phase 6's
    shared client for every Engine Room endpoint) -- kept as a module-level
    function here since callers throughout this file and its tests already
    depend on this exact signature. Fails open (returns ``{}``) on any
    network/HTTP error so a CRM outage degrades mode detection to the "new
    client" default rather than blocking the conversation.
    """
    client = CrmClient(base_url=base_url, api_key=api_key, timeout=timeout, http_client=http_client)
    return await client.find_client(phone_number)


_NEW_SERVICE_INTENT_PROMPT = (
    "A client with an existing active order is messaging a sales/support "
    "chat bot. Decide whether their message is describing a BRAND NEW, "
    "different task/service they want help with, or whether it's about "
    "their EXISTING order (a status check, a question, a complaint, "
    "providing more detail about work already in progress, etc).\n\n"
    'Client message: "{text}"\n\n'
    "Respond with ONLY a JSON object, no other text: "
    '{{"new_service": true}} if this is clearly a new/different task, or '
    '{{"new_service": false}} if it is about the existing order or '
    "genuinely ambiguous."
)


async def classify_new_service_intent(
    message_text: str, *, ai_config: AIConfig | None
) -> bool:
    """Last-resort LLM classification for the "does this ambiguous message
    describe a brand new task, or is it about the client's existing order?"
    question -- used only when a client has an active order and the message
    matched none of ``mentions_new_service``'s keyword/regex signals, none
    of the support-keyword signals, and no Order ID. A fixed keyword list
    can never cover every way a real client might phrase a new request
    ("I need help with a viva voce presentation", "I have a new task" --
    both live-issue reports that fell through every keyword) -- the LLM
    only ever returns a yes/no label here, it never composes the reply
    itself, the same "LLM classifies, code decides" split
    ``negotiation_service.classify_sales_reply_intent``/
    ``question_bank_service.default_intent_match`` already use elsewhere in
    this codebase. Degrades to ``False`` (stay in support, the existing
    default) on a missing/unusable AI config or any failure -- never risks
    silently dropping a genuine support question about an existing order.
    """
    if ai_config is None or not (ai_config.api_key or "").strip():
        return False

    from app.bot.provider import create_provider

    messages = [
        {
            "role": "system",
            "content": "You classify short chat messages into a fixed intent label.",
        },
        {"role": "user", "content": _NEW_SERVICE_INTENT_PROMPT.format(text=message_text)},
    ]
    collected: list[str] = []
    try:
        provider = create_provider(ai_config)
        async for chunk in provider.stream_chat(
            messages=messages, tools=None, temperature=0.0, max_tokens=40
        ):
            if chunk.get("type") == "content":
                token = chunk.get("content", "") or ""
                if not token.startswith("Error:"):
                    collected.append(token)
    except Exception as e:  # pragma: no cover - real network failure path
        logger.warning(f"New-service intent classification failed: {e}")
        return False

    raw = "".join(collected).strip()
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    if not match:
        return False
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return False
    return bool(data.get("new_service") is True)


async def detect_mode(
    message_text: str,
    *,
    phone_number: str | None = None,
    support_keywords: list[str] | None = None,
    client_info: dict[str, Any] | None = None,
    ai_config: AIConfig | None = None,
    base_url: str | None = None,
    api_key: str | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> ModeDetectionResult:
    """Evaluate mode for a single inbound message (called fresh every message).

    ``client_info`` lets a caller that already fetched ``/crm/client/find``
    this turn (e.g. the channel handler resolving the client) pass it in and
    skip a duplicate CRM round trip. ``ai_config``, when given, backs the
    last-resort ``classify_new_service_intent`` fallback below.
    """
    order_id = extract_order_id(message_text)
    matched_keyword = mentions_support_keyword(message_text, support_keywords)
    new_service = mentions_new_service(message_text)

    info = client_info
    if info is None and phone_number:
        info = await find_client(
            phone_number, base_url=base_url, api_key=api_key, http_client=http_client
        )
    info = info or {}
    active_orders = info.get("active_orders") or []
    client_id = info.get("client_id")
    is_recurring = bool(info.get("is_recurring"))

    def _result(mode: str, reason: str) -> ModeDetectionResult:
        return ModeDetectionResult(
            mode=mode,
            reason=reason,
            client_id=client_id,
            is_recurring=is_recurring,
            active_orders=active_orders,
            order_id_mentioned=order_id,
        )

    # Rule: new-service enquiry always wins, even with active orders.
    if new_service:
        return _result(SALES, "new_service_enquiry")

    if order_id:
        return _result(SUPPORT, "order_id_mentioned")

    if matched_keyword:
        return _result(SUPPORT, f"support_keyword:{matched_keyword}")

    if active_orders:
        # Ambiguous: no Order ID, no support keyword, no keyword/regex new-
        # service match, yet an active order exists -- the deterministic
        # signals above can't tell "new task, worded in a way the keyword
        # list doesn't cover" apart from "about the existing order, worded
        # in a way that doesn't mention 'order' at all". A message that
        # already reads as referencing something existing skips the LLM
        # call entirely (fast, and avoids a false new-service flip on a
        # genuine "how's my order going" that just doesn't say "order").
        if not mentions_existing_order_reference(message_text) and await classify_new_service_intent(
            message_text, ai_config=ai_config
        ):
            return _result(SALES, REASON_NEW_SERVICE_LLM)
        return _result(SUPPORT, "active_order_exists")

    return _result(SALES, "no_active_orders")
