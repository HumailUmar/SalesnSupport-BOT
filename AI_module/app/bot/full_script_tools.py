"""Tool schemas + handlers for everything full-script mode still does in
code: pricing lookups, minting a payment link, previewing/confirming an
instalment plan, and escalating to a human (see
``FULL_SCRIPT_MIGRATION_PLAN.md`` §2/§4.3 and §7). Everything else the
model needs to run a conversation comes from the Full Script text itself
(``services/full_script_service.py``) plus the generic
``bot/system_prompt.py::CORE_SYSTEM_PROMPT`` -- this module intentionally
does not grow into a second copy of ``negotiation_service``'s business
logic (no negotiation ladder, no keyword detectors, no wording). What it
does keep, deliberately, as code rather than trusting the model:

1. The tool definitions + handlers themselves -- the model decides WHEN
   and with WHAT arguments to call them (per the Full Script), but the
   actual Engine Room API calls, request shapes, and response parsing are
   code, the same as before this migration.
2. The break-even floor clamp on any amount about to be charged --
   ``clamp_to_break_even``, reading the break_even value from the
   conversation's OWN last successful pricing lookup, never from a number
   the model merely states. This is the one hard-won invariant from the
   old pipeline (see CLAUDE.md's break-even section) worth keeping as a
   last-line-of-defense on money, not business policy.
3. The net/gross VAT+fee split at the moment a payment link is minted --
   the link is always minted for the NET amount, never the gross the
   client is quoted, mirroring the exact rule that prevented a real
   double-charge bug (see CLAUDE.md's "payment LINK is minted for the NET
   agreed price" section). The RATES themselves (vat_percent/
   transaction_fee_percent) are not hardcoded here -- they come from the
   Full Script's own ``## Pricing & Fees`` section, read by the model and
   passed as tool arguments; code only does the arithmetic.
4. The instalment plan's "preview, then confirm" split (S11: nothing
   reaches Engine Room until the client has actually agreed to the
   proposed schedule) -- a commit-safety pattern, not business wording.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from loguru import logger

from app.mongo.documents.conversation import Conversation
from app.mongo.documents.customer import CustomerConfig
from app.services import (
    escalation_service,
    negotiation_service,
    order_fulfillment_service,
    order_identifier,
    payment_polling_service,
    sales_state,
)
from app.services.crm_client import (
    CrmClient,
    CrmClientError,
    detect_region_from_phone,
    match_pricing_rule,
    _university_rank,
)
from app.services.order_fulfillment_service import PaymentConfirmationError
from app.services.sales_intake import nationality_to_region
from app.services.support_pipeline import PAYMENT_REFERENCE_PREFIX, _resolved_payment_link

TOOL_NAME_GET_PRICING_QUOTE = "get_pricing_quote"

PRICING_TOOL_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": TOOL_NAME_GET_PRICING_QUOTE,
        "description": (
            "Look up the real price points for a specific item/task (or a "
            "list of them for a bundle order).\n"
            "- If the result includes `price_ladder` (a list, highest price "
            "first, break-even ALWAYS last): this is the complete, "
            "pre-calculated set of every figure you may ever quote for this "
            "item, in order. Quote ONLY from this list, one entry per "
            "negotiation stage, in the order given -- never compute a "
            "discount yourself when this list is present, and never stop "
            "before its last entry (break-even) just because you've reached "
            "one of the other named fields below. This is the preferred, "
            "most reliable source when present.\n"
            "- Otherwise, fall back to the six older fields, of TWO "
            "DIFFERENT KINDS -- do not confuse them:\n"
            "  - opening_price, second_offer, break_even_cost are ABSOLUTE "
            "amounts, in this business's own configured currency -- state "
            "them directly, no calculation needed. The THIRD absolute price "
            "point (between second_offer and the discount stages) may come "
            "back as either third_offer OR fixed_cost depending on this "
            "business's own catalogue -- READ WHICHEVER KEY IS ACTUALLY "
            "PRESENT in the result and use that exact number; do not assume "
            "one name and do not estimate a number when the key you expected "
            "is missing -- check for the other name instead. Likewise "
            "break_even may come back as break_even_cost or break_even --  "
            "check both.\n"
            "  - first_discount, second_discount are PERCENTAGES (e.g. 10.0 "
            "means 10%), NOT amounts and NOT the same number as the floor, "
            "even when they happen to be close. You must compute the actual "
            "price yourself, following the Full Script's own stage wording "
            "for WHICH price the percentage applies to (commonly "
            "opening_price, but read the specific stage instruction -- some "
            "stages instead subtract a discount as a flat amount from the "
            "third absolute price point; the wording tells you which). "
            "Example: opening_price=900, first_discount=10.0, stage says "
            "'apply a 10% discount off the opening price' -> the price to "
            "state is 900 * (1 - 10/100) = 810, never the floor and never "
            "first_discount's raw value (10) itself. This manual-calculation "
            "path is exactly what previously caused negotiations to stop two "
            "rungs early, at the third absolute price point, as though it "
            "were the floor -- prefer `price_ladder` above whenever it is "
            "present, precisely to avoid this.\n"
            "Apply whichever price the Full Script's current negotiation "
            "stage calls for. Call this whenever the current stage needs a "
            "price and you don't already have one cached for this exact "
            "item in this conversation. Never invent, estimate, or round a "
            "price yourself -- every number you state must be a value that "
            "was literally present in this tool's own result (or an exact "
            "calculation from one, per the Full Script's own instruction, "
            "only when `price_ladder` is absent), never an approximation of "
            "it. A quoted price must never increase within the same "
            "negotiation, and must never fall below the ladder's/break_even's "
            "own floor value."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "task_name": {
                    "type": "string",
                    "description": (
                        "ONLY the item/task name itself, exactly as the client "
                        "would recognise it -- the identifier pricing is keyed "
                        "on. Never fold any other client attribute (a "
                        "programme/tier/model name, a quantity, etc.) into "
                        "this string; pass those separately via `attributes` "
                        "below, using whichever attribute names your Full "
                        "Script's Pricing & Fees section actually uses for "
                        "this business. Omit if task_names is given for a "
                        "bundle order."
                    ),
                },
                "task_names": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Multiple item/task names for a bundle order, same rule as task_name -- each entry is the bare name only.",
                },
                "attributes": {
                    "type": "object",
                    "additionalProperties": {"type": "string"},
                    "description": (
                        "Any client attribute THIS business's pricing depends "
                        "on beyond the item name -- named exactly as your Full "
                        "Script's own wording calls them (e.g. a programme/"
                        "tier/plan level). Only pass attributes the client has "
                        "actually stated or that you already have recorded "
                        "(via record_client_details) -- omit anything not yet "
                        "known rather than guessing, and never invent a value. "
                        "Which attributes matter, if any, is entirely up to "
                        "this business's own Full Script -- do not assume "
                        "every business needs the same ones."
                    ),
                },
            },
            "required": [],
        },
    },
}


def _client_region_for(conversation: Conversation) -> str | None:
    """Region is derived from the client's phone number or stated
    nationality, never asked for and never guessed by the model -- see
    CLAUDE.md's "Pricing region comes from the phone number, never from
    asking" section. The tool handler resolves this itself from stored
    conversation state rather than trusting a model-supplied value, the
    same way the pre-migration pipeline never let the LLM pick a region.

    Nationality (via ``sales_intake.nationality_to_region``, the same
    mapper the pre-migration pipeline uses) is the second signal, tried
    only when the phone number didn't resolve one -- e.g. a web-widget
    client with no phone-shaped identifier at all. Engine Room's real
    ``/pricing/calculate`` REQUIRES ``client_region`` to be literally
    ``"UAE"`` or ``"International"`` (verified live: a missing key, `null`,
    or `""` all 422) with no third "unknown, don't filter" option the way
    the pre-migration pipeline's local matching allowed -- so a client with
    neither a resolvable phone NOR a stated nationality genuinely cannot be
    priced yet, and this returns ``None`` for the caller to handle as a
    clean, honest error rather than sending a doomed request."""
    if conversation.client_region:
        return conversation.client_region
    region = detect_region_from_phone(getattr(conversation, "client_phone", None))
    if region:
        return region
    nationality = getattr(conversation, "client_nationality", None) or (
        getattr(conversation, "client_attributes", None) or {}
    ).get("nationality")
    return nationality_to_region(nationality)


def _fallback_param_attempts(
    university: str | None, degree: str | None
) -> list[tuple[str | None, str | None]]:
    """Progressively more general (university, degree) pairs to try.

    Engine Room's real ``/pricing/calculate`` requires an EXACT match on
    ``university``/``degree`` when either is given at all -- there is no
    server-side fuzzy/abbreviation matching the way the legacy pipeline's
    local ``match_pricing_rule`` used to do, and it only falls through to a
    catalogue's "Any University" wildcard row when the parameter is omitted
    entirely (verified directly: ``university="FAST"`` and
    ``university="FAST University"`` both 404, ``university=None`` finds the
    wildcard row). Without this, a client at any university/degree not
    typed byte-for-byte as the catalogue has it stored gets told their task
    is unpriceable and escalated for manual pricing -- far more often than
    the old pipeline ever did.

    This is a generic retry strategy, not business data: it encodes no task
    names, prices, or wording -- only "try the stated details first, then
    relax them" before giving up. Deduplicates automatically when a
    parameter is already ``None``.
    """
    seen: set[tuple[str | None, str | None]] = set()
    attempts: list[tuple[str | None, str | None]] = []
    for pair in ((university, degree), (university, None), (None, None)):
        if pair in seen:
            continue
        seen.add(pair)
        attempts.append(pair)
    return attempts


# An unambiguous degree/programme token. A closed set on purpose: these
# are the only strings allowed to be captured as a degree without the
# model's involvement, because a degree is a PRICING KEY and this module's
# history is full of free-text capture putting the wrong value in it (a
# client answering "Emirati" to a degree question had it stored as their
# degree, and one detector later as their nationality too -- see CLAUDE.md).
# Rejecting a real degree costs one question; accepting a wrong one prices
# the wrong row.
_DEGREE_TOKEN_RE = re.compile(
    r"\b(?:e?mba|dba|bba|ph\.?d|dphil|ll\.?[bm]|[bm]\.?(?:sc|eng|com|ed|a|s)|"
    r"bachelors?|masters?|doctorates?|undergraduate|postgraduate)\b",
    re.IGNORECASE,
)

# "... from ARU", "... at Cardiff Metropolitan University". Only two shapes
# are accepted after the preposition, both of which are hard to say by
# accident: something naming itself an institution, or a bare 2-6 letter
# acronym in caps (ARU, FAST, LSE, NYU). "from my friend" / "from your
# website" -- the ordinary answers to the REFERRAL question, which uses the
# same preposition -- match neither.
#
# The institution-name branches are case-insensitive via scoped `(?i:...)`
# groups rather than a flag on the whole pattern: the acronym branch MUST
# stay case-sensitive, or `[A-Z]{2,6}` would match any two-to-six letter
# word and turn "at home", "from work" and "with help" into universities.
# (First revision compiled with no flags at all, so the literal `university`
# never matched a capitalised "University" and only the acronym branch ever
# fired -- "at Cardiff Metropolitan University" captured nothing.)
_UNIVERSITY_PHRASE_RE = re.compile(
    r"\b(?:from|at|with)\s+("
    r"(?i:university\s+of\s+[a-z][\w&.'-]*(?:\s+[\w&.'-]+){0,3})"
    r"|(?i:(?:the\s+)?[\w&.'-]+(?:\s+[\w&.'-]+){0,4}\s+"
    r"(?:university|college|institute|academy|business\s+school))"
    r"|[A-Z]{2,6}"
    r")\b"
)

# The same acronym shape in ANY case. Clients type lowercase -- live, the
# first revision captured "from ARU" and missed "from aru" in the very same
# sentence shape, so the bot asked for the university again. Accepted ONLY
# when the message also names a degree (`_DEGREE_TOKEN_RE`), which is what
# makes it safe: "doing mba from aru" has the client's own "doing X from Y"
# shape, whereas a bare lowercase word after "from" could be anything.
_UNIVERSITY_ACRONYM_LOOSE_RE = re.compile(
    r"\b(?:from|at|with)\s+([A-Za-z]{2,6})\b"
)

# ...and even then, some short words follow "from"/"at" far too naturally to
# be an institution. Cheap belt-and-braces: the degree-token requirement
# already does the heavy lifting, and a miss here only costs one question.
_NOT_A_UNIVERSITY = frozenset({
    "home", "work", "here", "there", "you", "your", "us", "them", "me", "my",
    "now", "today", "next", "last", "this", "that", "the", "an", "and", "it",
    "day", "days", "week", "weeks", "month", "year", "years", "hour", "hours",
    "uae", "dubai", "abu", "sharjah", "india", "pak", "uk", "usa", "online",
    "scratch", "google", "chatgpt", "ai", "friend", "sir", "mr", "mrs", "ms",
    "phone", "email", "app", "web", "site", "start", "scr", "here's",
})


def capture_intake_from_message(conversation: Conversation, text: str) -> list[str]:
    """Deterministic, last-resort capture of the two Engine-Room-fixed
    pricing keys (``university``/``degree``) out of the client's own words.

    Fills ONLY empty attributes and never overwrites -- the model's own
    ``record_client_details`` remains the primary path, exactly as the
    module docstring describes. This is the backstop for when it simply
    does not run, which is not hypothetical: live, a client opened with
    *"i need help in Strategic Management doing MBA Strategic Management
    from ARU"* -- task, degree and university all in the first sentence --
    and `client_attributes` was still `{}` several turns later, so the bot
    asked which university and which degree, was told "i already told you"
    twice, and asked again. A prompt rule telling the model to record what
    it was given is a nudge; this module's whole history says the guarantee
    has to be in code (same reasoning as `repair_price_to_ladder` and
    `redact_budget_reask`).

    Deliberately narrow -- these two names are already special-cased at the
    transport boundary in `execute_pricing_lookup` for the same reason, so
    no NEW business vocabulary is introduced here. Returns the field names
    actually filled, for logging.
    """
    if not text:
        return []
    attributes = dict(getattr(conversation, "client_attributes", None) or {})
    filled: list[str] = []

    degree_match = _DEGREE_TOKEN_RE.search(text)

    if not _first_present_attribute(attributes, "university", "institution", "college", "school"):
        match = _UNIVERSITY_PHRASE_RE.search(text)
        if match:
            attributes["university"] = match.group(1).strip()
            filled.append("university")
        elif degree_match:
            # "doing mba from aru" -- the client's own "X from Y" shape, in
            # the lowercase they actually type. Only reachable because a
            # degree is named in the same message.
            loose = _UNIVERSITY_ACRONYM_LOOSE_RE.search(text)
            if loose and loose.group(1).lower() not in _NOT_A_UNIVERSITY:
                attributes["university"] = loose.group(1).strip().upper()
                filled.append("university")

    if not _first_present_attribute(
        attributes, "degree", "degree_programme", "degree_program",
        "programme", "program", "qualification", "qualification_level",
    ):
        if degree_match:
            attributes["degree"] = degree_match.group(0).strip().upper()
            filled.append("degree")

    if filled:
        conversation.client_attributes = attributes
        logger.info(
            "full_script_intake_captured_from_message conversation_id={} fields={} values={}",
            conversation.id, filled, {k: attributes.get(k) for k in filled},
        )
    return filled


def _reset_settled_order_state_for_new_cycle(conversation: Conversation) -> bool:
    """A SECOND order in the same conversation: once a PRIOR order is
    already paid/confirmed, anything that starts pricing/recording a new
    task can only mean a new order cycle has begun -- that prior order's
    identity/task/deadline/negotiation/payment state must not survive onto
    this one, or `execute_check_payment_status`'s (and the payment
    webhook's) `already_confirmed` short-circuit answers the NEW order's
    payment with the FINISHED order's id, and the new CRM order gets
    created with the OLD task/deadline. Returns whether anything was
    actually reset (``False`` when no prior order was confirmed -- the
    common case).

    Extracted so more than one entry point can trigger it. A live
    transcript showed `execute_pricing_lookup` alone wasn't enough: told
    (by the `[Pricing status]` reinforcement) that "a real price has
    already been looked up... reuse those numbers", the model skipped
    calling the pricing tool again for a second, DIFFERENT task after the
    first order was paid -- it just reused the cached price via
    `record_client_details` alone. Since this reset previously lived ONLY
    inside `execute_pricing_lookup`, skipping that tool call also skipped
    the reset entirely: the second order's payment came back reporting the
    FIRST order's Order ID, and no second CRM order was ever created --
    exactly the historic bug this mechanism exists to prevent, resurrected
    by a path that doesn't call the tool it was guarding.

    Also invalidates the "task" and "deadline" workflow-graph nodes
    (``pending_order_task``/``confirmed_deadline``/``confirmed_deadline_
    iso``), matching the pre-migration pipeline's own
    ``sales_state.start_new_order_cycle`` exactly -- an EARLIER version of
    this function deliberately left both alone (reasoning: a same-turn
    `record_client_details` call for the new task/deadline shouldn't be
    wiped by a reset running moments later). That reasoning doesn't hold:
    every caller of this function goes on to (re)assign the CORRECT new
    value for whichever field it owns immediately afterwards --
    `execute_pricing_lookup`'s own task-capture block only fires when
    `pending_order_task` is empty, and `execute_record_client_details`
    unconditionally overwrites it with the new task two lines later
    regardless. Leaving them uncleared instead let the OLD order's task
    and deadline silently survive onto the new one: live, verified
    directly, a client's THIRD order (Social Media Marketing Assignment,
    stated deadline 20 Sep 2026) was invoiced in the CRM as "Business
    Management Assignment" due "10 Sep 2026" -- the previous, already-PAID
    order's task and deadline, because `pending_order_task`/
    `confirmed_deadline_iso` were still non-empty when this reset ran, so
    neither call site's own "only fill if empty" / "only reset if
    genuinely different" logic ever got a chance to correct them.
    """
    if conversation.payment_confirmed_at is None:
        return False
    cleared = sales_state.invalidate_downstream(conversation, "task", include_self=True)
    cleared += sales_state.invalidate_downstream(conversation, "deadline", include_self=True)
    cleared += sales_state.invalidate_downstream(conversation, "negotiation", include_self=True)
    for field in sales_state.SETTLED_ORDER_FIELDS:
        reset = sales_state.FIELD_RESET_VALUES.get(field)
        if getattr(conversation, field, reset) != reset:
            setattr(conversation, field, reset)
            cleared.append(field)
    conversation.full_script_pending_instalment_params = None
    conversation.order_length = None
    conversation.first_stated_task = None
    conversation.client_stated_budget = None
    # A different task can be worth a different amount to the same client,
    # so their movement on the LAST one carries nothing into this one --
    # including a below-floor rescue, which was a concession on THAT order.
    conversation.client_budget_history = []
    conversation.accepted_below_floor_price = None
    logger.info(
        "full_script_new_order_cycle conversation_id={} cleared={}",
        getattr(conversation, "id", None), cleared,
    )
    return True


def _first_present_attribute(attributes: dict[str, Any], *keys: str) -> str | None:
    """Return the first non-empty value found under any of ``keys`` in
    ``attributes``. See :func:`execute_pricing_lookup`'s own comment for why
    this exists -- a free-form ``details`` dict has no fixed key spelling."""
    for key in keys:
        value = attributes.get(key)
        if value:
            return value
    return None


async def execute_pricing_lookup(
    *,
    customer_config: CustomerConfig,
    conversation: Conversation,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    """Handler for :data:`PRICING_TOOL_SCHEMA`'s tool call.

    Returns a plain dict (JSON-serialisable via
    ``bot.messages.build_tool_result_message``) with either the six price
    points or an ``"error"`` key -- the model is expected to read
    ``"error"`` and tell the client honestly / offer to escalate, per
    ``CORE_SYSTEM_PROMPT``'s "say so and offer to escalate rather than
    guess" rule. Never raises -- a tool result is what the model sees
    next, not an exception it can't do anything with.
    """
    client = CrmClient.for_config(customer_config)
    client_region = _client_region_for(conversation)
    is_recurring = bool(getattr(conversation, "client_type", None) == "recurring")
    client_id = getattr(conversation, "crm_client_id", None)

    task_names = arguments.get("task_names")
    task_name = arguments.get("task_name")
    # Generic attributes merged from what's already recorded plus whatever
    # this specific tool call passed (explicit argument wins). "university"/
    # "degree" are not special to this code -- they're just the attribute
    # names THIS business's Full Script happens to use; Engine Room's real
    # `/pricing/calculate` endpoint for this tenant is what actually keys on
    # those two specific names, so they're extracted here for the transport
    # call, not because this module assumes every business has them.
    stored_attributes = getattr(conversation, "client_attributes", None) or {}
    call_attributes = arguments.get("attributes")
    merged_attributes = {**stored_attributes, **(call_attributes if isinstance(call_attributes, dict) else {})}
    # Anything the model passed inline is now KNOWN -- persist it, or it is
    # known only for the length of this one call. Live: a client stated
    # their university and degree in their opening message, the model
    # passed both straight to this tool (the resulting quote carries
    # `university: ARU`) and never called `record_client_details`, so
    # `client_attributes` stayed `{}` and the bot went on to ask which
    # university and which degree -- about facts its own pricing call had
    # just used. Storing is generic: whatever keys the model chose are kept
    # verbatim, exactly as `record_client_details`'s `details` does.
    if isinstance(call_attributes, dict) and call_attributes:
        persisted = dict(stored_attributes)
        for raw_key, raw_value in call_attributes.items():
            key = str(raw_key or "").strip()
            value = str(raw_value or "").strip()
            if key and value and not persisted.get(key):
                persisted[key] = value
        if persisted != stored_attributes:
            conversation.client_attributes = persisted
    # `record_client_details`'s `details` argument deliberately lets the
    # model pick ANY key name ("keyed by whatever field name your Full
    # Script itself uses" -- see that tool's own schema description), so
    # nothing forces it to spell these two Engine-Room-fixed parameter names
    # exactly "university"/"degree". Live transcript: this bot's own Full
    # Script asks "confirm your degree program" -- the model reasonably
    # saved it as `degree_programme`, and this function silently read
    # `degree` as `None`, dropping known information. A short list of the
    # ordinary English synonyms for the same two concepts closes this
    # without hardcoding any business-specific vocabulary -- these are
    # generic phrasings any Full Script might reasonably use for "which
    # institution" / "which programme level".
    university = _first_present_attribute(merged_attributes, "university", "institution", "college", "school")
    degree = _first_present_attribute(
        merged_attributes, "degree", "degree_programme", "degree_program",
        "programme", "program", "qualification", "qualification_level",
    )

    is_bundle = isinstance(task_names, list) and len(task_names) > 1
    single_task = task_name or (task_names[0] if isinstance(task_names, list) and task_names else None)
    if not is_bundle and not single_task:
        return {"error": "task_name (or task_names) is required for a pricing lookup"}

    # Requires a real, recorded deadline first -- the same code-level
    # backstop `execute_preview_instalment_plan` already has, applied one
    # step earlier. A live transcript showed the model quote a price
    # (correctly, using the pricing tool) after only name+referral were
    # known -- no deadline had been given or asked for at all, violating
    # CORE_SYSTEM_PROMPT's "ESTABLISH THE DEADLINE BEFORE QUOTING" rule.
    # Unlike the instalment case there is no downstream number this could
    # silently corrupt (Engine Room's pricing endpoint takes no deadline
    # parameter), but turnaround time is exactly the kind of pricing input
    # the pre-migration pipeline made a hard S2 gate for precisely because
    # a prompt-only "ask first" instruction proved unreliable live -- the
    # same lesson this session's other fixes (intake bundling, the pricing
    # ladder leak) already re-learned for full-script mode.
    if not getattr(conversation, "confirmed_deadline_iso", None):
        return {
            "error": (
                "No deadline is recorded for this task yet. Ask the client "
                "for their deadline (resolve relative phrasing against "
                "today's date, then record it via record_client_details) "
                "before quoting a price -- a price must never be given "
                "before the deadline is known."
            ),
            "error_code": "deadline_unresolved",
        }

    # Engine Room's real pricing endpoint requires `client_region` to be
    # literally "UAE" or "International" -- a missing/null value 422s
    # outright rather than falling through to an "any region" wildcard the
    # way university/degree do. Checked here, BEFORE ever calling Engine
    # Room, so an unresolvable region degrades to one clear error message
    # instead of a confusing transport-level 422 the model has no way to
    # act on sensibly.
    if not client_region:
        logger.warning(
            "full_script_pricing_region_unresolved conversation_id={} "
            "phone={} nationality={}",
            conversation.id, getattr(conversation, "client_phone", None),
            getattr(conversation, "client_nationality", None),
        )
        return {
            "error": (
                "Client region could not be determined (no usable phone "
                "number and no stated nationality on file yet) -- pricing "
                "cannot be looked up until one of those is known."
            ),
            "error_code": "region_unresolved",
        }
    if not conversation.client_region:
        conversation.client_region = client_region

    # Task-NAME fallback candidates, tried in order -- mirrors
    # `_fallback_param_attempts`'s existing university/degree degradation,
    # one field over. The model doesn't always pass the client's task under
    # the exact same wording the pricing catalogue was built with (a live
    # transcript: it called this tool with "Bachelors Semester 1" -- a
    # billing-period label the Full Script used to EXPLAIN how a
    # semester-priced university is charged, not the item's own name -- and
    # gave up/escalated after that single attempt failed). The client's
    # actual task is already captured deterministically by
    # `execute_record_client_details` into `pending_order_task`
    # (independent of whatever the model just passed this tool), so it is
    # tried as a second, code-grounded attempt before surfacing an error --
    # the same "the deterministic capture is the fallback of last resort,
    # not the model's own wording" pattern this module already applies to
    # university/degree. Skipped for a bundle lookup (multiple named tasks
    # already came from the model in one call; there is no single stored
    # task to fall back to).
    stored_task = getattr(conversation, "pending_order_task", None)
    # `first_stated_task` (the client's ORIGINAL, usually broader, task
    # string -- see its own field comment) is the third and final fallback:
    # a live transcript showed pricing succeed for "marketing assignment"
    # but fail for "social media impact on marketing" and "matter
    # dispersion" (a later, more specific topic the client gave when asked
    # to confirm the exact subject) -- the catalogue is keyed on the task
    # TYPE, and a client's own specific subject is exactly the kind of
    # thing a business's pricing table was never going to have a row for.
    # Tried LAST, after the current call's own wording and the latest
    # stored task, so a genuinely correct specific/updated name is never
    # skipped past in favour of an earlier, narrower guess.
    first_task = getattr(conversation, "first_stated_task", None)
    task_candidates: list[str | None]
    if is_bundle:
        task_candidates = [None]
    else:
        task_candidates = [single_task]
        tried_lower = {str(single_task or "").strip().lower()}
        if stored_task and str(stored_task).strip().lower() not in tried_lower:
            task_candidates.append(str(stored_task).strip())
            tried_lower.add(str(stored_task).strip().lower())
        if first_task and str(first_task).strip().lower() not in tried_lower:
            task_candidates.append(str(first_task).strip())

    result: dict[str, Any] | None = None
    last_exc: CrmClientError | None = None
    matched_task_name: str | None = single_task if not is_bundle else None
    for candidate_task in task_candidates:
        for attempt_university, attempt_degree in _fallback_param_attempts(university, degree):
            try:
                if is_bundle:
                    result = await client.calculate_bundle_pricing(
                        task_names=[str(t) for t in task_names if t],
                        university=attempt_university,
                        degree=attempt_degree,
                        client_region=client_region,
                        is_recurring=is_recurring,
                        client_id=client_id,
                    )
                else:
                    result = await client.calculate_pricing(
                        task_name=str(candidate_task),
                        university=attempt_university,
                        degree=attempt_degree,
                        client_region=client_region,
                        is_recurring=is_recurring,
                        client_id=client_id,
                    )
                if attempt_university != university or attempt_degree != degree:
                    logger.info(
                        "full_script_pricing_fallback_matched conversation_id={} "
                        "requested_university={} requested_degree={} matched_university={} matched_degree={}",
                        getattr(conversation, "id", None), university, degree, attempt_university, attempt_degree,
                    )
                matched_task_name = candidate_task
                break
            except CrmClientError as exc:
                last_exc = exc
                continue
        if result is not None:
            break

    # Local fuzzy-match fallback, tried only after every exact-ish attempt
    # above has failed. Engine Room's real `/pricing/calculate` requires a
    # fairly close string match on `task_name` -- there is no "room for
    # error" for a client's own typo, abbreviation, or partial naming
    # ("business assignment" for a catalogue that only has "Business
    # Management Assignment" and "Business Ethics Assignment"). Rather than
    # invent new matching logic, this reuses `crm_client.match_pricing_rule`
    # -- the SAME token-weighted, typo-tolerant scorer (0.85 similarity
    # floor, rare-word weighting so "management"/"ethics" as the ONE word
    # that actually distinguishes two similar rows decides the match, not
    # the shared words) the legacy pipeline has used and had tested for a
    # long time. Fetches the bot's own pricing catalogue
    # (`GET /pricing/rules`, already bot-scoped) and matches locally
    # against it; a match's own EXACT `task_name` is then sent to the real
    # `/pricing/calculate` endpoint so Engine Room still computes the
    # authoritative price/VAT/fee figures -- this only finds the right
    # SEARCH TERM, it never substitutes for Engine Room's own calculation.
    # Region/university/degree are passed straight through to the same
    # ladder `match_pricing_rule` already applies for the legacy pipeline,
    # which is what disambiguates between two similarly-worded rows when
    # the university/degree tip the balance; a genuine tie between two
    # DIFFERENT subjects (e.g. "management" vs "ethics", neither of which
    # the client said) still isn't guessed at -- it falls through to the
    # ordinary escalation below like any other unresolvable case.
    if result is None and not is_bundle and single_task:
        try:
            rules = await client.get_pricing_rules()
        except CrmClientError:
            rules = []
        fuzzy = match_pricing_rule(
            rules,
            task_text=str(single_task),
            preferred_region=client_region,
            client_region=client_region,
            university=university,
            degree=degree,
        ) if rules else None
        if fuzzy is None and rules and university:
            # University-first retry. `match_pricing_rule` scores task-name
            # text against the WHOLE catalogue before ever applying the
            # university ladder -- so a rare, identifying word the client
            # never said (e.g. "Ethics", appearing in exactly one row) can
            # sink that row's score below the match threshold before
            # university disambiguation gets a chance, even when the
            # client's own stated university uniquely identifies it among
            # the ambiguous candidates. Live case: catalogue has "Business
            # Management Assignment" (Leicester) and "Business Ethics
            # Assignment" (University of Europe); a client at University of
            # Europe who says "business assignment" should resolve to the
            # Ethics row, but scored below threshold catalogue-wide because
            # "ethics" was never said. Narrowing the candidate pool to only
            # this client's OWN university's rows first -- a hard, known,
            # reliable signal, not a guess -- means the weight computation
            # runs over a tiny set where "business"/"assignment" carry far
            # more of each row's identifying weight, and the ambiguous
            # word doesn't have to be said at all. Still runs through the
            # exact same scorer/threshold, just over a pre-filtered list;
            # a client whose university matches nothing in the catalogue
            # falls through unchanged.
            own_university_rules = [
                r for r in rules if _university_rank(r.get("university"), university) >= 2
            ]
            if own_university_rules:
                fuzzy = match_pricing_rule(
                    own_university_rules,
                    task_text=str(single_task),
                    preferred_region=client_region,
                    client_region=client_region,
                    university=university,
                    degree=degree,
                )
                if fuzzy:
                    logger.info(
                        "full_script_pricing_fuzzy_university_narrowed conversation_id={} "
                        "university={!r} candidates={}",
                        getattr(conversation, "id", None), university, len(own_university_rules),
                    )
        if fuzzy:
            fuzzy_task_name = str(fuzzy.get("task_name") or "").strip()
            if fuzzy_task_name:
                for attempt_university, attempt_degree in _fallback_param_attempts(university, degree):
                    try:
                        result = await client.calculate_pricing(
                            task_name=fuzzy_task_name,
                            university=attempt_university,
                            degree=attempt_degree,
                            client_region=client_region,
                            is_recurring=is_recurring,
                            client_id=client_id,
                        )
                        matched_task_name = fuzzy_task_name
                        logger.info(
                            "full_script_pricing_fuzzy_matched conversation_id={} "
                            "requested_task={!r} matched_task={!r}",
                            getattr(conversation, "id", None), single_task, fuzzy_task_name,
                        )
                        break
                    except CrmClientError as exc:
                        last_exc = exc
                        continue

    if result is None:
        exc = last_exc
        logger.warning(
            "full_script_pricing_lookup_failed conversation_id={} error_code={}: {}",
            getattr(conversation, "id", None), exc.error_code if exc else "unknown", exc,
        )
        # Guidance for the model, not just the raw transport error -- a
        # live transcript showed the model escalate to a human on the
        # FIRST failed lookup, having tried only one (wrong) task name and
        # never having captured the client's own task-naming message via
        # `record_client_details` earlier in the conversation, so this
        # function's own task-name fallback (above) had nothing correct to
        # retry with either. Escalating a client to a human because the
        # BOT failed to remember what they already said, without ever
        # asking them to simply repeat it, is a worse experience than one
        # extra clarifying question -- so the tool result tells the model
        # explicitly what to do next instead of leaving it to guess (or
        # reach for the escalation tool, which every other failure path in
        # this file treats as a last resort, not a first response).
        base_error = str(exc) if exc else "pricing lookup failed"
        return {
            "error": (
                f"{base_error} -- none of the name(s) tried matched the "
                "pricing catalogue. Do NOT escalate to a human yet. Ask "
                "the client to confirm the exact name of the item/task "
                "they want, in their own words, then call this tool again "
                "with whatever they say (and record it via "
                "record_client_details so it is never lost). Only "
                "consider escalating if this still fails after the client "
                "has confirmed it explicitly."
            ),
            "error_code": exc.error_code if exc else "request_failed",
        }

    if not is_bundle and matched_task_name != single_task:
        logger.info(
            "full_script_pricing_task_name_fallback_matched conversation_id={} "
            "requested_task={!r} matched_task={!r}",
            getattr(conversation, "id", None), single_task, matched_task_name,
        )

    # Wildcard-fallback pricing-IDENTITY guard. `_fallback_param_attempts`'s
    # relaxed (None, None) step is meant to find a genuine university-
    # agnostic "Any University" catalogue row -- but Engine Room's real
    # `/pricing/calculate` doesn't always have one for every task, and when
    # it doesn't, omitting the filter can return the first/only row for
    # that task+region regardless of which SPECIFIC university it's
    # actually scoped to. Live, verified directly against the real backend:
    # a FAST University BSc client's "Business Management Assignment"
    # silently matched a row explicitly labelled university="University of
    # Leicester" -- a different institution entirely -- and was quoted
    # (and, in this same test session, PAID) AED 1200 believing it was
    # FAST University pricing; "Strategic Management Assignment" for the
    # same client matched university="ARU", degree="MBA" -- a different
    # institution AND a Masters-level row for a Bachelors client, priced
    # roughly double. Neither the client-facing quote nor the CRM order
    # record (which stores the CLIENT's stated university, not whichever
    # row actually priced it) carried any sign of the substitution.
    # A specific, KNOWN client university that disagrees with what the
    # matched row is actually scoped to is treated as UNPRICEABLE rather
    # than silently offered -- quoting the wrong institution's (or wrong
    # degree level's) rate is worse than admitting the task can't be
    # auto-priced. A row with no specific university at all (a genuine
    # "Any University" wildcard, e.g. Marketing Assignment) is unaffected --
    # this only fires when the match names a DIFFERENT, real institution.
    #
    # Runs whether or not the client's university is KNOWN. It used to be
    # gated on `if university:`, which quietly assumed the only way to match
    # the wrong row was to know the right one -- but the far more dangerous
    # case is not knowing at all. Live transcript: the client said
    # "Middlesex University and studying DBA Thesis"; the model never
    # recorded the university, so `university` was None here, this entire
    # guard was skipped, and the relaxed (None, None) attempt matched a row
    # scoped to "Cardiff Metropolitan University" -- quoted to the client as
    # AED 6,000 for their DBA thesis with nothing anywhere indicating it was
    # another institution's rate. The same client, one conversation earlier
    # with the university correctly recorded, was properly refused. An
    # unknown university must therefore be treated as strictly MORE
    # cautious than a known one, never less: a row scoped to a specific
    # institution says nothing about a client whose institution we have not
    # established, so the answer is to ask, not to quote.
    matched_university = str(result.get("university") or "").strip()
    # Engine Room's real genuine-wildcard row names itself literally
    # "Any University" (verified live -- Marketing Assignment's own
    # university-agnostic row), not an empty string -- an earlier
    # version of this guard only excluded an EMPTY value and rejected
    # every ordinary wildcard match as a false-positive "mismatch".
    is_wildcard_row = matched_university.lower() in ("", "any university", "any")
    # Same institution, allowing for a client typo, is NOT a mismatch --
    # `_university_rank` (rank >= 2: exact or abbreviation/typo-tolerant
    # expansion) is the SAME check `match_pricing_rule`'s own university
    # ladder already uses to accept a typo'd name as a real match one
    # step earlier. Live transcript: this guard's old naive
    # `matched_university.lower() != university.lower()` string
    # comparison couldn't tell "university of lecester" (client's own
    # typo) apart from a genuinely DIFFERENT institution, and refused a
    # match `match_pricing_rule` had already correctly resolved to the
    # right row -- the client was escalated to a human over their own
    # one-letter typo. The guard's real job (never silently price
    # against a DIFFERENT institution's row) is unweakened: rank 0 still
    # rejects it exactly as before.
    is_same_university = bool(university) and _university_rank(matched_university, university) >= 2
    if matched_university and not is_wildcard_row and not is_same_university:
        logger.warning(
            "full_script_pricing_university_mismatch conversation_id={} "
            "requested_university={!r} matched_university={!r} matched_degree={!r} task={!r}",
            getattr(conversation, "id", None), university, matched_university,
            result.get("degree"), single_task if not is_bundle else task_names,
        )
        if not university:
            # Nothing to compare against -- the row names a specific
            # institution and we have not established the client's. Ask,
            # rather than quoting another university's rate at them.
            return {
                "error": (
                    "This task's closest pricing entry is scoped to a specific "
                    f"university ({matched_university!r}), and no university is "
                    "recorded for this client yet -- so there is no basis for "
                    "quoting it to them. Ask the client which university they "
                    "are studying with, record it with record_client_details, "
                    "then look the price up again. Do not quote any price in "
                    "the meantime."
                ),
                "error_code": "pricing_university_unknown",
            }
        return {
            "error": (
                f"No pricing catalogue entry exists for {university!r} for "
                "this task -- the closest match found is scoped to a "
                f"different university ({matched_university!r}) and must "
                "not be used, since it may be priced differently."
            ),
            "error_code": "pricing_university_mismatch",
        }

    # A genuinely NEW/different quote (a different catalogue row than
    # whatever was cached before) resets the negotiation-offer ceiling to
    # this quote's own opening price -- a higher starting price for a new
    # task/scope is legitimate. Reusing the SAME quote never resets it, so
    # a mid-negotiation re-lookup can't undo downward progress. Read BEFORE
    # overwriting `last_quoted_price` below.
    previous_rule_id = (conversation.last_quoted_price or {}).get("pricing_rule_id")
    new_rule_id = result.get("pricing_rule_id") if isinstance(result, dict) else None
    is_new_quote = new_rule_id != previous_rule_id or conversation.lowest_offered_price is None

    # A SECOND order in the same conversation: a pricing lookup ever running
    # again while a PRIOR order is already paid/confirmed can only mean a NEW
    # order is being priced -- there is no legitimate reason to re-quote an
    # order that has already been paid. Deliberately NOT gated on `is_new_quote`
    # (same catalogue row -- e.g. two ordinary essays back to back -- must
    # still reset). That prior order's identity/negotiation/payment state must
    # not survive onto this one:
    # `execute_check_payment_status`'s `already_confirmed` short-circuit reads
    # `payment_confirmed_at`/`order_id` with no idea which order they belong
    # to -- left alone, it answers this new order's payment with the FINISHED
    # order's id (live bug: two orders paid, same order_id reported for both,
    # and no second CRM order ever created). The finished order is already
    # archived onto `completed_orders` --
    # `order_fulfillment_service.confirm_payment_and_create_order` does that
    # unconditionally at confirmation time, regardless of mode -- so only the
    # "current order" pointer fields need clearing here. Deliberately NOT
    # `pending_order_task`/`confirmed_deadline*`: the model may already have
    # called `record_client_details` for the new task earlier in this same
    # turn, and resetting those nodes here would wipe that.
    #
    # Whether that's actually true for a GIVEN turn depends on this reset
    # having already fired earlier -- see `full_script_engine.py`'s own
    # top-of-turn call to this same function (gated on `mode_detector.
    # mentions_new_service`): when that fires, `payment_confirmed_at` is
    # already cleared by the time any tool call in this turn runs, so this
    # site's own call below is a no-op and no deadline/task set moments
    # earlier is ever at risk. When it DOESN'T fire (a new-order phrasing
    # `mentions_new_service` doesn't recognise), this site's own call is
    # what finally catches it -- correctly clearing a genuinely STALE
    # deadline left over from the old, already-archived order (see the
    # sibling test `test_pricing_lookup_after_a_confirmed_order_clears_
    # stale_task_and_deadline`, a real live-invoicing incident). See
    # `mode_detector.mentions_new_service`'s own coverage -- the actual fix
    # for a specific missed phrasing belongs there, not here: broadening
    # what counts as "starting a new order" so the EARLY reset fires before
    # any deadline for the new order is ever recorded is what keeps this
    # site's own reset from ever having a same-turn deadline to conflict
    # with in the first place.
    if _reset_settled_order_state_for_new_cycle(conversation):
        # The reset just cleared `lowest_offered_price` unconditionally, so
        # the ceiling for THIS quote must be (re-)seeded from its own opening
        # price below regardless of what `is_new_quote` captured before the
        # reset ran.
        is_new_quote = True

    if is_new_quote:
        opening = result.get("opening_price") if isinstance(result, dict) else None
        conversation.lowest_offered_price = float(opening) if opening is not None else None

    # Capture the task name from the pricing lookup itself, never
    # overwriting a value already on file. A live transcript showed the
    # model reliably pass the correct task name to THIS tool (pricing
    # depends on it) and correctly reference it in every reply, yet never
    # separately call record_client_details with the same task -- so
    # `pending_order_task` stayed `None` for the whole conversation, and
    # the order created at payment confirmation fell back to the generic
    # "Order" placeholder (`order_fulfillment_service.
    # confirm_payment_and_create_order`'s own `... or "Order"` default),
    # silently losing the real task name from the CRM record. Bundle orders
    # join their task names so the order record names all of them, not just
    # the first.
    if not getattr(conversation, "pending_order_task", None):
        if is_bundle:
            joined = ", ".join(str(t).strip() for t in task_names if t)
            if joined:
                conversation.pending_order_task = joined
        elif single_task:
            conversation.pending_order_task = str(single_task).strip()

    # Engine Room's real /pricing/calculate response carries no `currency`
    # key at all (verified live). `negotiation_service.quote_currency`/
    # `format_conversation_money` -- used well beyond this module, including
    # the shared `payment_confirmation.compose_confirmation` that composes
    # the actual "Payment confirmed (...)" message for EVERY product -- read
    # currency from exactly this stored dict and fall back to a bare "$"
    # when it's absent. Backfilling it here, once, at the source, fixes
    # every downstream reader without touching `negotiation_service.py`
    # itself (whose "$" fallback existing tests assert against for the
    # flat mock contract). `CustomerConfig.default_currency` is the
    # configured, non-hardcoded source; a product that hasn't set one is
    # unaffected (result passes through exactly as Engine Room sent it).
    if isinstance(result, dict) and not result.get("currency"):
        default_currency = getattr(customer_config, "default_currency", None)
        if default_currency:
            result["currency"] = default_currency

    # Persisted so the break-even floor survives to whichever LATER turn
    # actually mints a payment link -- the clamp in `execute_payment_link`
    # reads this stored value, never a number the model merely repeats.
    conversation.last_quoted_price = result
    conversation.last_quoted_at = datetime.now(timezone.utc)
    conversation.last_quoted_region = client_region
    conversation.last_quoted_university = university

    # Open Engine Room's own negotiation state machine for this
    # conversation, so the LATER `advance_negotiation` tool (on the
    # client's first price objection) has real state to advance.
    # Full-script mode's pricing path never did this -- only the legacy
    # pipeline's `get_pricing_quote` opened one -- so Engine Room had no
    # negotiation state for these conversations at all, and the model had
    # nothing to ask for the next rung FROM. That is the structural cause
    # behind Engine Room's 2026-08-07 "same script, opposite outcomes"
    # finding: with no authority to consult, every ladder figure was the
    # model's own per-run judgement call. Idempotent server-side and
    # fail-open, so re-quoting is safe and a negotiation-service outage
    # can never block a quote.
    if not is_bundle:
        conversation.negotiation_started = await client.start_negotiation(
            conversation_id=str(conversation.id),
            task_name=str(matched_task_name or single_task or ""),
            client_region=client_region,
            pricing_rule_id=(result.get("pricing_rule_id") if isinstance(result, dict) else None),
            client_id=client_id,
        )

    await conversation.save()

    return result


def _current_break_even(conversation: Conversation) -> float | None:
    """Read the break-even floor off the conversation's own cached quote.

    Engine Room's real ``/pricing/calculate``/``/pricing/bundle`` responses
    key this ``break_even_cost`` -- confirmed directly against the live
    backend, whose response this handler stores VERBATIM (unlike the
    legacy pipeline's ``crm_client.get_pricing_quote``, which remaps it to
    ``break_even`` for its own internal shape). Reading the wrong key here
    silently disables the ENTIRE break-even guardrail -- `break_even is
    None` is treated as "no floor configured" by :func:`clamp_to_break_even`,
    which is indistinguishable from "the floor lookup is broken" from the
    caller's side. A live test caught this: a client's AED 300 counter
    (floor was AED 550) was minted verbatim with no clamp at all. Both key
    spellings are checked so this survives either contract shape.
    """
    quote = conversation.last_quoted_price or {}
    value = quote.get("break_even_cost")
    if value is None:
        value = quote.get("break_even")
    return float(value) if value is not None else None


def current_break_even(conversation: Conversation) -> float | None:
    """Public alias for :func:`_current_break_even` -- the floor read off
    this conversation's own cached quote. Exposed for `full_script_engine`,
    which needs the same number this module's payment tools enforce against
    in order to tell the model whether the last-resort exception is open."""
    return _current_break_even(conversation)


def budget_rescue_amount(conversation: Conversation, break_even: float | None) -> float | None:
    """The client's own stated budget, when accepting it is ACTUALLY allowed
    right now -- otherwise ``None``.

    The four conditions are exactly those documented on
    :func:`_walk_away_budget_floor` below, which is the enforcement half of
    this rule. This is the same determination made where it can be USED: the
    model needs to be told, in code-verified terms, that the exception is
    open on this turn. Live transcript this closes -- and it is the whole
    reason this function is public: every condition was already satisfied
    (break-even AED 1,300 offered and refused, client budget AED 200 on
    file, the client saying "sorry i can not" and then "ok bye"), so
    ``_walk_away_budget_floor`` would have authorised AED 200 the moment a
    payment tool ran. But the only thing telling the model about any of it
    was a system note reading "you MAY accept their budget IF -- and only if
    -- you have ALREADY offered break-even", and the model has no way to
    know whether it has: nothing in its context states that AED 1,300 was
    the floor. So it never called the tool, held at 1,300 through four
    refusals, and closed the conversation with "wishing you all the best" --
    the exception fully armed and never fired. A permission the model cannot
    verify the precondition of is not a usable permission; the precondition
    is checkable in code, so it is checked in code and the instruction is
    made unconditional.
    """
    if break_even is None:
        return None
    budget = conversation.client_stated_budget
    if budget is None or float(budget) >= float(break_even):
        return None
    lowest_offered = conversation.lowest_offered_price
    if lowest_offered is None or float(lowest_offered) > float(break_even):
        return None
    if not _client_refused_this_turn(conversation):
        return None
    # A re-opened negotiation runs the two-step in `acceptable_budget_amount`
    # -- one push-back on the agreed figure, then take theirs -- and this
    # rule must not short-circuit it. Live: agreed at AED 1,000 (itself a
    # below-floor rescue), the client came back with 800, and BOTH rules
    # fired at once: this one told the model to accept 800 immediately while
    # `_walk_away_budget_floor` still authorised only the already-accepted
    # 1,000. The model was handed two contradictory instructions, minted a
    # redundant link at 1,000, quoted the older link in its reply, and the
    # fabricated-link guard destroyed the message -- wedging the turn.
    if conversation.post_agreement_reduction_attempts == 1:
        return None
    return float(budget)


def _standing_price(conversation: Conversation) -> float | None:
    """The lowest figure currently on the table -- what the client would pay
    if they said yes right now. Falls back to the quote's own opening price
    before any discount has been offered."""
    standing = conversation.lowest_offered_price
    if standing is None and isinstance(conversation.last_quoted_price, dict):
        standing = conversation.last_quoted_price.get("opening_price")
    return float(standing) if standing is not None else None


def acceptable_budget_amount(
    conversation: Conversation, break_even: float | None
) -> float | None:
    """The client's stated budget when it is simply ACCEPTABLE BUSINESS --
    at or above the floor -- and so should be taken rather than negotiated
    against. ``None`` when there is no such budget.

    This is the ordinary, profitable case, and is NOT the below-floor
    last-resort exception (:func:`budget_rescue_amount`): nothing is being
    given away here beyond the discount the client asked for, and the amount
    is never below break-even.

    Live transcript this closes, ladder ``[6000, 5400, 4900, 4165, 3800]``
    with break-even AED 3,800: standing at 4,900 the client said *"i can
    agree on 4000 aed total"* and then *"i can pay 4000 yes or no ?"*. AED
    4,000 is 200 ABOVE the floor -- money the business would take happily --
    and the bot answered by descending the ladder anyway, first quoting the
    floor as though it were the client's own figure ("While I can't reach
    AED 3,800.00 yet") and then offering AED 3,800 outright as its "final
    offer". It negotiated the client DOWN from their own number, gave away
    200 nobody asked it to, and leaked the floor doing it.

    Nothing in full-script mode expressed "never offer below what the client
    just offered you" -- the ladder hint only knew how to descend one rung
    per objection, and a rung below the client's budget is a rung nobody
    needed. The legacy pipeline has had the equivalent rule for a long time
    (``min(budget, _effective_total)`` -- see CLAUDE.md's "A stated budget is
    a business EVENT" note); this brings full-script mode in line.

    Capped at the standing price, so a client naming a figure ABOVE the
    current offer is charged the offer, never their higher number -- the
    same "an offer never increases" invariant enforced everywhere else.

    NOT a licence to skip the ladder. Accepting fires only once the NEXT
    rung down would land at or below the client's figure -- i.e. when there
    is no discount left to offer that still sits above what they have
    already said they will pay. While rungs above their budget remain, the
    ordinary one-rung-per-objection negotiation continues, because a client
    who says 4,000 may well settle at 4,900 and has not been asked yet.
    First revision of this rule accepted the moment the budget landed at or
    above break-even: on the ladder ``[6000, 5400, 4900, 4165, 3800]`` a
    client who said 4,000 straight after the opening quote was taken at
    4,000 on the spot, and 5,400 / 4,900 / 4,165 -- three rungs the business
    was entitled to try, all of them above the client's own number -- were
    never offered at all.

    A budget BELOW break-even leaves every rung above it, so the ladder
    simply runs to the floor and the below-floor last-resort rule
    (:func:`budget_rescue_amount`) takes over there. The two rules meet
    exactly at break-even with no gap and no overlap.
    """
    if break_even is None:
        return None
    budget = conversation.client_stated_budget
    if budget is None:
        return None
    standing = _standing_price(conversation)
    if standing is None:
        return None
    amount = min(float(budget), standing)
    if amount < float(break_even):
        return None
    if not _client_refused_this_turn(conversation):
        # They have agreed to something -- the ordinary payment path owns
        # this turn, not the accept-their-counter-offer path.
        return None
    # Once a price has actually been AGREED, the ladder is finished -- there
    # are no rungs left to walk, because walking them is what produced the
    # agreement. A client coming back for less is a re-opened, much shorter
    # negotiation governed by `post_agreement_reduction_attempts`: one
    # push-back holding the agreed figure, and if they hold their ground,
    # their number is taken. Applying the rung test here instead would
    # restate the agreed price forever -- live, agreed at AED 900 with the
    # ladder's next rung at 810, the client asked for 800, then 800 again,
    # then 700, and every reply repeated 900.
    attempts = conversation.post_agreement_reduction_attempts
    if attempts >= 2:
        return amount
    if attempts == 1:
        # One push-back is owed first, and the ladder must not quietly
        # supply the acceptance in its place: when the client's figure
        # happens to coincide with the next rung the ordinary rule would
        # take it immediately, and the agreed price would never be
        # defended at all.
        return None

    ladder = _quote_price_ladder(conversation)
    if ladder and next_ladder_rung(ladder, standing) > float(budget):
        # There is still a discount to offer that stays above their number.
        return None
    return amount


def _client_refused_this_turn(conversation: Conversation) -> bool:
    """Whether THIS turn's message failed to agree to the standing price.

    Reads the broad `client_refused_this_turn` signal, falling back to the
    narrower walk-away wording for conversations persisted before that field
    existed (a Beanie document only gains a new field on its next save, so a
    negotiation already in flight can be missing it mid-conversation).
    """
    return bool(
        getattr(conversation, "client_refused_this_turn", False)
        or getattr(conversation, "client_walk_away_signal", False)
    )


def _walk_away_budget_floor(conversation: Conversation, break_even: float | None) -> float | None:
    """The floor to charge against for THIS payment/instalment call,
    allowing one narrow, documented exception to the ordinary break-even
    floor.

    Business rule, per Engine Room's 2026-08-07 Full Script update (now
    live in ``full_script`` -- see that module's own docstring: the script
    is opaque, tenant-authored content, and this rule is now part of it,
    not something invented here): *"if the client is leaving and has named
    a budget, accept it -- but only after Break-Even has been offered and
    refused."* This is DIFFERENT from the legacy academic pipeline's own
    hardcoded "never below break-even, no exceptions, ever" policy (a
    deliberate override of this exact DSS Script clause, documented at
    length in CLAUDE.md) -- full-script mode has no such override baked
    in; the script itself IS the business policy here, and this tenant's
    script now explicitly asks for this exception. Live transcript this
    closes: a client repeated a below-break-even budget three times,
    twice explicitly framed as a walk-away ("ok leave it, bye" / "...if
    you agree then ok, if not[,] bye"), break-even (AED 700) had already
    been offered and refused multiple times, and the bot never once
    produced a payment link for the client's stated AED 500 -- it kept
    holding at 700 indefinitely, contradicting the script's own rule with
    no way for the model to actually act on it: the unconditional floor
    clamp below would have silently overridden ANY amount the model tried
    to charge, regardless of what the script said.

    All three conditions are verified from stored/derivable state, not
    inferred from wording alone -- the same defense-in-depth this module
    applies everywhere else money moves (``_verified_charge_amount``,
    ``clamp_to_break_even`` itself). The exception narrows the floor down
    to the client's own stated budget specifically -- never lower, and
    never a different number the model might otherwise invent:
    1. A budget is actually on file (``Conversation.client_stated_budget``).
    2. It is genuinely below ``break_even`` (otherwise there is nothing to
       except -- the ordinary floor already permits it).
    3. Break-even has ALREADY been reached in this negotiation
       (``Conversation.lowest_offered_price <= break_even`` -- the running
       ceiling only ever ratchets down, so this is true once, and stays
       true, from the turn break-even was first offered onward).
    4. The CURRENT turn's message did not AGREE to the standing price
       (``Conversation.client_refused_this_turn``, set fresh every turn in
       ``full_script_engine.py`` from that turn's own text -- so an old
       refusal earlier in the conversation, with the client since coming
       round, does not keep this exception open forever).

       This condition used to be the much narrower ``client_walk_away_
       signal`` -- literal leaving words ("bye", "leave it", "not
       interested"). Clients refuse without ever reaching for them: a live
       transcript's four consecutive refusals ("i can not becasue i have to
       take care of my family", "ok then we can not have a deal", "if i give
       you 500 ?", "sorry i can not") matched none of that wording, so the
       exception stayed shut through every one of them. The rule the script
       states is about the client not agreeing; conditions 1-3 are what keep
       it narrow, and requiring particular vocabulary on top only made it
       miss the ordinary way people say no.
    """
    if break_even is None:
        return break_even
    # A concession already made and invoiced does not expire when the client
    # stops refusing. Once the rescue has actually minted a link at the
    # client's figure, THAT is this order's floor for every later call --
    # otherwise the very next message (an instalment request, a gateway
    # switch) is priced back up to break-even, which reads to the client as
    # the agreed price being withdrawn. See `Conversation.
    # accepted_below_floor_price` for the transcript this closes.
    budget = budget_rescue_amount(conversation, break_even)
    accepted = getattr(conversation, "accepted_below_floor_price", None)
    # A freshly authorised concession outranks an older one. `budget_rescue_
    # amount` only returns a figure once every condition is verified --
    # including the re-open two-step -- so when it does, that IS this
    # order's price now. Checking `accepted` first (as this did) pinned the
    # floor to the EARLIER concession and made a legitimately agreed lower
    # figure unchargeable: the client was told 800 was accepted and the
    # charge was silently repaired back to the previous 1,000.
    if budget is not None and (accepted is None or float(budget) < float(accepted)):
        logger.warning(
            "full_script_walk_away_budget_exception_applied conversation_id={} "
            "break_even={} budget={}",
            conversation.id, break_even, budget,
        )
        return float(budget)
    if accepted is not None and accepted < break_even:
        return float(accepted)
    if budget is None:
        return break_even
    return float(budget)


def _quoted_fee_rates(conversation: Conversation) -> tuple[float | None, float | None]:
    """The VAT and transaction-fee PERCENTAGES Engine Room itself used when
    it priced this task, or ``(None, None)``.

    Engine Room returns a fully-computed total block alongside every price
    point (``opening_total``/``second_total``/``break_even_total``, each
    carrying ``vat_percentage`` and ``transaction_fee_percentage``), so the
    real rates for this order are already on the conversation and never
    have to be taken on the model's word. They are read as a FALLBACK for
    when a payment tool is called without them: live transcript, a client
    agreed at AED 3,800 against a quote carrying 5% VAT and a 4% fee, and
    the reply read "with VAT and transaction fees, the total comes to AED
    3,800.00" -- the model had passed no rates at all (or passed the Full
    Script's "VAT rate: 0.05" verbatim, which as a *percent* is 0.05%), so
    the client was quoted a total 9% under the real one at the exact moment
    they were deciding to pay.
    """
    quote = conversation.last_quoted_price
    if not isinstance(quote, dict):
        return None, None
    for key in ("opening_total", "second_total", "third_total", "break_even_total"):
        block = quote.get(key)
        if isinstance(block, dict) and (
            block.get("vat_percentage") is not None
            or block.get("transaction_fee_percentage") is not None
        ):
            vat = block.get("vat_percentage")
            fee = block.get("transaction_fee_percentage")
            return (
                float(vat) if vat is not None else None,
                float(fee) if fee is not None else None,
            )
    return None, None


def _resolve_fee_percent(supplied: Any, quoted: float | None) -> float:
    """One rate, from the most trustworthy source available.

    The quote's own rate wins whenever there is one -- it comes from the
    pricing response, not from a model reading a number out of prose. A
    supplied value is used only in its absence, and a fraction (``0.05``,
    i.e. the script's "VAT rate: 0.05" copied verbatim into a field
    documented as a percent) is read as the percentage it obviously means
    rather than as 0.05%.
    """
    if quoted is not None:
        return float(quoted)
    try:
        value = float(supplied)
    except (TypeError, ValueError):
        return 0.0
    if 0.0 < value < 1.0:
        return value * 100.0
    return value


def _normalise_payment_method(value: str, customer_config: CustomerConfig) -> str | None:
    """The gateway name in the exact form Engine Room accepts, or ``None``.

    Their endpoint validates ``provider`` strictly (*"provider must be either
    'stripe' or 'meezan'"*) and 422s on anything else, and the model supplies
    this argument as free text -- so "Stripe", "Direct Payment", "card" or
    the Full Script's own client-facing label all reach the transport and
    fail. That failure is invisible to the model beyond an error string, and
    it kept announcing a link anyway, so the turn ended on the "one moment"
    holding line: live, a conversation repeated that line to four
    consecutive messages while every attempt 422'd on this exact validation.

    `detect_payment_method` already understands both the internal names and
    the client-facing labels (clients reply with what they see), so it does
    the matching; the product's configured default is the fallback, matching
    `_issue_payment`'s "the answer is the configured default, not a prompt"
    rule. Returns ``None`` only when nothing resolves AND no default is
    configured, which the caller reports as a real error rather than sending
    a value that cannot succeed.
    """
    resolved = negotiation_service.detect_payment_method(value or "")
    if resolved:
        return resolved
    default = getattr(customer_config, "default_payment_method", None)
    resolved = negotiation_service.detect_payment_method(str(default or ""))
    if resolved:
        logger.info(
            "full_script_payment_method_defaulted supplied={!r} using={!r}",
            value, resolved,
        )
        return resolved
    return None


def _client_has_not_agreed_yet(conversation: Conversation) -> bool:
    """True when THIS turn's message is the client still negotiating, with
    no acceptance in it -- the one state in which a payment link must not
    be minted, however the reply was about to be worded.

    Live transcript, ladder held at break-even: the client wrote "2500 is
    my final price dear take it or leave it" and the bot answered with its
    own 3800 *and a payment link*. A link is a close; issuing one while the
    client is still moving on price reads as not having been listened to,
    and it hands them a bill for a number they just refused. The signals
    are computed per-turn in ``full_script_engine`` from the client's own
    text (``client_agreed_this_turn``/``client_negotiating_this_turn``) --
    the payment tools only ever receive the conversation, never that text.

    Deliberately one-sided: it blocks only on POSITIVE evidence of an
    ongoing objection with no acceptance alongside it. An ambiguous turn is
    left to the model exactly as before, since blocking a real agreement
    costs the sale outright.
    """
    return bool(
        getattr(conversation, "client_negotiating_this_turn", False)
        and not getattr(conversation, "client_agreed_this_turn", False)
    )


def _verified_charge_amount(
    conversation: Conversation, requested: float, *, tag: str, minimum_floor: float | None = None,
) -> float:
    """Refuse to charge (or schedule) less than the client's actual standing
    price when nothing legitimate could have moved it there.

    ``Conversation.lowest_offered_price`` is the ceiling this module already
    enforces (never charge MORE than an already-offered number) -- but nothing
    previously enforced the mirror image. It starts at the quote's own
    ``opening_price`` the moment a quote is issued and is the ONLY value ever
    lowered by a genuinely tracked event: a stated ladder discount
    (``track_lowest_stated_price`` scanning the bot's own prior reply),
    ``execute_check_offer_amount`` verifying a new number, or a hold-at-floor.
    So at the moment a payment/instalment tool actually runs, any amount
    STRICTLY BELOW ``lowest_offered_price`` cannot correspond to anything the
    client was ever legitimately offered -- it is a fabrication, whatever
    number it happens to be.

    Two live incidents, same root cause, different numbers: a bare "ok" to a
    fresh AED 900 quote (zero negotiation, zero objections) produced a
    ``create_payment_link`` call for ``net_amount=0.0``; a separate
    conversation's instalment request, also with zero negotiation on file,
    produced ``net_amount=550`` for ``preview_instalment_plan`` -- exactly
    this quote's ``break_even_cost``, apparently misread off the pricing
    tool's own six-value response instead of the ``opening_price`` the
    client had actually agreed to. Both are "in bounds" by the floor/ceiling
    clamps alone (0 gets floor-clamped up to break-even; 550 sits validly
    between break-even and the ceiling) -- neither clamp has any way to know
    the number doesn't correspond to anything real. This closes that gap
    generically, for every caller, rather than special-casing zero or any
    other specific wrong value: repair UP to the standing price, never leave
    an unverified shortfall for the floor/ceiling clamps to rubber-stamp.

    ``minimum_floor``, when given, REPLACES ``lowest_offered_price``/
    ``opening_price`` as the threshold below which ``requested`` gets
    repaired up. Callers pass this when a narrower, independently-verified
    floor legitimately applies -- see ``_walk_away_budget_floor``. Without
    it, this function's own "repair up to the standing price" protection
    would silently re-raise the walk-away exception's already-authorised
    lower amount straight back to the ordinary standing price (which, in
    exactly that scenario, sits at or above break-even), defeating the
    exception before the floor clamp ever gets a chance to apply it.
    """
    standing_price = minimum_floor
    if standing_price is None:
        standing_price = conversation.lowest_offered_price
        if standing_price is None and isinstance(conversation.last_quoted_price, dict):
            standing_price = conversation.last_quoted_price.get("opening_price")
    if standing_price is not None and requested < float(standing_price):
        logger.warning(
            "full_script_{}_below_standing_price_repaired conversation_id={} "
            "requested={} standing_price={}",
            tag, conversation.id, requested, standing_price,
        )
        return float(standing_price)
    return requested


def is_urgent_order(conversation: Conversation, customer_config: CustomerConfig) -> bool:
    """True when the confirmed deadline falls within this product's
    configured urgent-order window (``CustomerConfig.urgent_deadline_hours``,
    a per-product config value -- not a hardcoded threshold, and unset by
    default means this check is always a no-op, same as an unconfigured
    VAT/fee rate elsewhere in this module).

    Full-script mode had no equivalent of this at all -- the pre-migration
    pipeline's own "an urgent order forces full payment, no instalment
    question" rule (``negotiation_service``) never carried over, so an
    order due in days could still be offered a 50/50 split. Deadline is a
    date only (no time-of-day), so the window is computed against the END
    of that day, UTC -- the more generous reading, since treating a
    same-day deadline as already past-due would be wrong.
    """
    hours = getattr(customer_config, "urgent_deadline_hours", None)
    deadline_iso = getattr(conversation, "confirmed_deadline_iso", None)
    if not hours or hours <= 0 or not deadline_iso:
        return False
    try:
        deadline_date = datetime.strptime(str(deadline_iso), "%Y-%m-%d").date()
    except ValueError:
        return False
    deadline_end = datetime(
        deadline_date.year, deadline_date.month, deadline_date.day,
        23, 59, 59, tzinfo=timezone.utc,
    )
    hours_until = (deadline_end - datetime.now(timezone.utc)).total_seconds() / 3600.0
    return hours_until <= float(hours)


TOOL_NAME_RECORD_CLIENT_DETAILS = "record_client_details"

RECORD_CLIENT_DETAILS_TOOL_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": TOOL_NAME_RECORD_CLIENT_DETAILS,
        "description": (
            "Save any client detail the moment they state it in chat -- "
            "BEFORE composing your reply. `name`/`referral_source` are "
            "near-universal and have their own dedicated arguments below; "
            "everything else your Full Script's Persona/Identity or "
            "Negotiation sections ask you to collect goes in `details`, "
            "keyed by whatever field name your Full Script itself uses. "
            "Only pass details the client actually just gave or that you "
            "can confidently read from their message; omit anything not "
            "mentioned. Once saved, a detail is remembered for the rest of "
            "the conversation and appears in your own state block on every "
            "later turn -- call this so you never ask for the same thing "
            "twice, even across several turns. This is separate from "
            "get_pricing_quote: call this to REMEMBER a detail, call the "
            "pricing tool separately once you actually need a price."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "The client's own name."},
                "referral_source": {"type": "string", "description": "Who referred the client (a friend, social media, etc.)."},
                "details": {
                    "type": "object",
                    "additionalProperties": {"type": "string"},
                    "description": (
                        "Any other client profile/intake detail your Full "
                        "Script asks you to collect, keyed by whatever field "
                        "name it uses (e.g. a programme/tier/plan the client "
                        "is on, their location, or anything else this "
                        "business's own script defines -- there is no fixed "
                        "list). Be confident which field a piece of text "
                        "actually answers before saving it under that key -- "
                        "a wrong guess silently overwrites whatever was "
                        "already stored there with no signal anything went "
                        "wrong; ask the client to clarify instead of "
                        "guessing when unsure."
                    ),
                },
                "unanswerable_details": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "Field names the client has told you they do NOT "
                        "know, cannot say, or would rather not answer (e.g. "
                        "they replied 'I don't know yet' when asked). Pass "
                        "the same field name you would have used in "
                        "`details`. Recording it here is what stops the "
                        "question being asked again -- 'I don't know' is a "
                        "complete answer, and re-asking reads as not "
                        "listening. Never pass a field the client simply has "
                        "not been asked about yet."
                    ),
                },
                "task": {"type": "string", "description": "The item/task name -- the bare subject, not any other detail."},
                "deadline_iso": {
                    "type": "string",
                    "description": "The deadline resolved to an exact calendar date, as YYYY-MM-DD. Resolve any relative phrasing against today's date first -- never pass something unresolved like 'next week'.",
                },
            },
            "required": [],
        },
    },
}

_CLIENT_DETAIL_FIELD_MAP: dict[str, str] = {
    "name": "client_name",
    "referral_source": "referral_source",
}

# What a declined/unknown intake detail is stored AS. Phrased as an
# instruction because it is read back verbatim by the model through
# `conversation_state.build_state_context`'s `client_attributes` line --
# this is the reinforcement, not just a marker.
_UNANSWERABLE_DETAIL_VALUE = "client does not know -- do not ask again"


async def execute_record_client_details(
    *,
    customer_config: CustomerConfig,
    conversation: Conversation,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    """Handler for :data:`RECORD_CLIENT_DETAILS_TOOL_SCHEMA`.

    Purely a persistence step -- the MODEL decides what the values are AND,
    for anything beyond name/referral_source/task/deadline, what field
    names to use, from its own reading of the Full Script and the
    conversation (full-script mode has no regex/keyword extraction or
    fixed profile-field list of its own, deliberately -- see the module
    docstring). Arbitrary details go into ``Conversation.client_attributes``
    (a generic key:value map, surfaced back to the model by
    ``conversation_state.build_state_context`` the same way named fields
    are), so a business whose Full Script asks for something this module
    has never heard of (a programme level, a trade-in vehicle, a company
    name) has somewhere to put it without a code change here.

    ``name``/``referral_source`` stay dedicated, named fields -- not
    because they're privileged business data, but because they are read
    directly by the actual CRM/payment transport calls elsewhere in this
    module and in ``order_fulfillment_service.collect_sales_details``.
    ``task``/``deadline_iso`` stay dedicated for the same reason: the
    money-safety guardrails kept in this module (the deadline-before-
    quoting gate, the past-date rejection below, the new-order-cycle
    reset) are wired directly to them.

    There is deliberately NO plausibility validation on `details` values
    (an earlier revision validated "university"/"nationality" specifically,
    which was itself hardcoded to one business's field names) --
    ``CORE_SYSTEM_PROMPT``'s "MAKE SURE A DETAIL GOES INTO THE RIGHT FIELD"
    rule is the only defence against a wrong-field guess now. That is a
    deliberate trade-off: validating an arbitrary, per-business field name
    would need business-specific knowledge of what a valid value looks
    like for that field, which is exactly what this module must not
    hardcode.
    """
    updated: list[str] = []
    rejected: list[str] = []
    reject_notes: list[str] = []
    for key, attr in _CLIENT_DETAIL_FIELD_MAP.items():
        value = arguments.get(key)
        if not value or not str(value).strip():
            continue
        setattr(conversation, attr, str(value).strip())
        updated.append(key)

    details = arguments.get("details")
    if isinstance(details, dict) and details:
        attributes = dict(getattr(conversation, "client_attributes", None) or {})
        changed = False
        for raw_key, raw_value in details.items():
            key = str(raw_key or "").strip()
            if not key or raw_value is None:
                continue
            value = str(raw_value).strip()
            if not value:
                continue
            attributes[key] = value
            changed = True
            updated.append(key)
        if changed:
            conversation.client_attributes = attributes

    # "I don't know" is an ANSWER, and has to be stored like one or the
    # question comes back. Live transcript: asked for a word count the
    # client said "i do not know yet about word count"; the model moved on
    # correctly, but nothing was written anywhere, so the state block kept
    # showing the field as simply absent and three turns later it asked
    # again -- "Could you please confirm if you have any approximate word
    # count or page count in mind" -- and got "dear i told you i have no
    # idea about the word count". Stored in the same `client_attributes` map
    # as a real answer, so it surfaces through the existing state block
    # every turn with no separate plumbing, and so nothing else has to know
    # which fields a given business's script even has.
    unanswerable = arguments.get("unanswerable_details")
    if isinstance(unanswerable, (list, tuple)) and unanswerable:
        attributes = dict(getattr(conversation, "client_attributes", None) or {})
        changed = False
        for raw_key in unanswerable:
            key = str(raw_key or "").strip()
            # An actual value already on file wins -- a client who answers
            # and is then misread as declining must not lose the answer.
            if not key or attributes.get(key):
                continue
            attributes[key] = _UNANSWERABLE_DETAIL_VALUE
            changed = True
            updated.append(key)
        if changed:
            conversation.client_attributes = attributes

    task = arguments.get("task")
    if task and str(task).strip():
        new_task = str(task).strip()
        # A genuinely DIFFERENT task named while a prior order is already
        # paid/confirmed starts a new order cycle -- see
        # `_reset_settled_order_state_for_new_cycle`'s own docstring for the
        # live bug this closes (the reset previously lived only inside
        # `execute_pricing_lookup`, so a turn that recorded the new task
        # WITHOUT re-calling the pricing tool -- because the model reused a
        # cached price instead -- skipped the reset too). Compared
        # case-insensitively so the model re-stating the SAME task verbatim
        # (a normal negotiation-turn occurrence) never triggers it.
        if (
            conversation.payment_confirmed_at is not None
            and (conversation.pending_order_task or "").strip().lower() != new_task.lower()
        ):
            _reset_settled_order_state_for_new_cycle(conversation)
        # Set once per order cycle, never overwritten by a later, more
        # specific refinement -- see `Conversation.first_stated_task`'s own
        # comment for why (`execute_pricing_lookup` retries against it when
        # the client's later, narrower topic doesn't match the catalogue).
        if not conversation.first_stated_task:
            conversation.first_stated_task = new_task
        conversation.pending_order_task = new_task
        updated.append("task")

    deadline_iso = arguments.get("deadline_iso")
    if deadline_iso:
        try:
            parsed = datetime.strptime(str(deadline_iso).strip(), "%Y-%m-%d")
        except ValueError:
            pass
        else:
            # A deadline is a pricing input (turnaround drives the price),
            # so a date that has already passed is not a deadline -- live
            # bug: "6 aug 2025" (today being 2026-08-04, a full year later)
            # was stored and priced verbatim with no check at all. Compared
            # on the DATE, not the full timestamp, so "today" itself is
            # still accepted (a same-day rush order is legitimate).
            if parsed.date() < datetime.now(timezone.utc).date():
                logger.warning(
                    "full_script_record_client_details_rejected conversation_id={} "
                    "field=deadline value={!r} reason=past_date",
                    conversation.id, deadline_iso,
                )
                rejected.append("deadline")
                reject_notes.append(
                    f'deadline ("{deadline_iso}") was NOT saved -- that date '
                    "is already in the past relative to today. Tell the "
                    "client the date they gave has already passed and ask "
                    "for a real future deadline before proceeding -- never "
                    "price against or confirm a past date."
                )
            else:
                conversation.confirmed_deadline = parsed.strftime("%d/%m/%Y")
                conversation.confirmed_deadline_iso = parsed.strftime("%Y-%m-%d")
                updated.append("deadline")

    if updated:
        await conversation.save()
    result: dict[str, Any] = {"saved": updated}
    if rejected:
        result["rejected"] = rejected
        result["note"] = " ".join(reject_notes)
    return result


TOOL_NAME_CREATE_PAYMENT_LINK = "create_payment_link"

PAYMENT_LINK_TOOL_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": TOOL_NAME_CREATE_PAYMENT_LINK,
        "description": (
            "Mint a real payment link for the price the client has just "
            "agreed to, in FULL. NEVER call this to finalise an "
            "instalment plan, even the FIRST instalment -- if you have "
            "shown the client an instalment schedule (via "
            "preview_instalment_plan) and they are confirming it, you "
            "MUST call confirm_instalment_plan instead, which mints the "
            "correct instalment-sized link. Calling this tool for an "
            "instalment produces a link for the FULL price instead of the "
            "instalment share -- the client would be charged roughly "
            "double what they agreed to pay for 'instalment 1'. Only call "
            "this for a genuine full, one-time payment. Only call this "
            "once the client has actually agreed to a specific net amount "
            "-- never speculatively. The rates you pass come from the "
            "Full Script's Pricing & Fees section."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "net_amount": {
                    "type": "number",
                    "description": "The agreed price BEFORE VAT/transaction fee.",
                },
                "payment_method": {
                    "type": "string",
                    "description": "The gateway/provider name exactly as the Full Script's Persona/Identity section names it (e.g. \"stripe\", \"meezan\").",
                },
                "vat_percent": {
                    "type": "number",
                    "description": "VAT rate as a percent (e.g. 5 for 5%), from the Full Script's Pricing & Fees section. 0 if none.",
                },
                "transaction_fee_percent": {
                    "type": "number",
                    "description": "Transaction fee rate as a percent, from the Full Script's Pricing & Fees section. 0 if none.",
                },
            },
            "required": ["net_amount", "payment_method"],
        },
    },
}


async def execute_payment_link(
    *,
    customer_config: CustomerConfig,
    conversation: Conversation,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    """Handler for :data:`PAYMENT_LINK_TOOL_SCHEMA`.

    Mirrors ``support_pipeline._generate_payment_link``'s two hard rules --
    the link is minted for NET, never gross, and the price can never be
    below break-even -- without depending on that module's stage machine.

    Redirects to :func:`execute_confirm_instalment_plan` whenever an
    instalment plan is currently PREVIEWED and awaiting confirmation. A
    live transcript showed the model, asked to finalise an instalment plan
    it had just shown the client (e.g. "AED 275 first instalment"), call
    THIS tool instead of ``confirm_instalment_plan`` -- with its own reply
    text still claiming "here is your first instalment link" -- and mint a
    link for the FULL negotiated amount (e.g. AED 550+VAT/fee) instead of
    the instalment share. The client was billed roughly double what they
    had just agreed to pay for "instalment 1". Since a pending preview
    means the client has ALREADY been shown and is confirming a specific
    schedule, treating a same-turn full-payment call as that confirmation
    protects the charge regardless of which tool name the model reached
    for -- the alternative (trusting tool-name selection alone) is exactly
    what produced the overcharge.
    """
    if conversation.full_script_pending_instalment_params:
        logger.warning(
            "full_script_payment_link_redirected_to_instalment_confirm conversation_id={} "
            "-- create_payment_link called while an instalment preview was pending",
            conversation.id,
        )
        return await execute_confirm_instalment_plan(
            customer_config=customer_config,
            conversation=conversation,
            arguments={"payment_method": arguments.get("payment_method")},
        )

    # The client has chosen to pay in instalments and no schedule exists
    # yet, so a FULL-payment link is the wrong instrument -- the redirect
    # above only covers the case where a plan was already previewed. Live:
    # the client asked for instalments, agreed the 50/50 plan, said "ok sen
    # dme link", and got a link for the entire AED 4,050; they had to ask a
    # second time before the instalment link arrived. Refusing here (rather
    # than trusting the reply's wording) is the same defence every other
    # money path in this module uses.
    if (
        getattr(conversation, "preferred_payment_plan", None) == "instalment"
        and conversation.payment_plan != "instalment"
        and not conversation.payment_confirmed_at
    ):
        logger.info(
            "full_script_payment_link_refused_instalment_preference conversation_id={}",
            conversation.id,
        )
        return {
            "error": (
                "No payment link was created: this client has asked to pay in "
                "instalments and no schedule has been prepared yet, so a "
                "full-payment link is not what they agreed to. Call "
                "preview_instalment_plan for the agreed total, show them the "
                "schedule it returns, and once they confirm it call "
                "confirm_instalment_plan -- that is what issues the first "
                "instalment's link. Only use this tool for the full amount if "
                "they explicitly switch back to paying in one payment."
            ),
            "error_code": "instalment_plan_expected",
        }

    try:
        requested_net_amount = float(arguments.get("net_amount"))
    except (TypeError, ValueError):
        return {"error": "net_amount must be a number"}
    payment_method = str(arguments.get("payment_method") or "").strip()
    if not payment_method:
        return {"error": "payment_method is required"}
    payment_method = _normalise_payment_method(payment_method, customer_config)
    if not payment_method:
        return {
            "error": (
                "That payment method is not one this business accepts, and no "
                "default gateway is configured. Ask the client which of the "
                "gateways your Full Script lists they would like to use."
            ),
            "error_code": "unknown_payment_method",
        }
    _quoted_vat, _quoted_fee = _quoted_fee_rates(conversation)
    vat_percent = _resolve_fee_percent(arguments.get("vat_percent"), _quoted_vat)
    fee_percent = _resolve_fee_percent(arguments.get("transaction_fee_percent"), _quoted_fee)

    # `break_even`/`effective_floor` computed BEFORE `_verified_charge_
    # amount` runs, and passed into it as `minimum_floor` whenever the
    # walk-away exception is active -- otherwise that function's own
    # "repair up to the standing price" protection (`lowest_offered_price`,
    # which in exactly this scenario sits AT break-even) would silently
    # raise the walk-away budget straight back up before the floor clamp
    # below ever got a chance to apply the exception. Verified live: this
    # was a real, second bug found WHILE building the walk-away fix --
    # the exception looked correct in isolation but was completely
    # neutralised by this earlier step until the ordering was fixed.
    break_even = _current_break_even(conversation)
    effective_floor = _walk_away_budget_floor(conversation, break_even)
    walk_away_active = (
        break_even is not None and effective_floor is not None and effective_floor < break_even
    )

    # An at-or-above-floor budget the client named is a legitimate target
    # BELOW the standing price, so `_verified_charge_amount` must not treat
    # it as an unverified shortfall and repair it back up. Without this the
    # accept-their-budget rule is silently undone at the charge: the client
    # is told "AED 4,000, here is your link" and billed the standing AED
    # 4,900 -- the same class of bug as the walk-away exception's own
    # ordering problem documented above, one branch over.
    acceptable_budget = acceptable_budget_amount(conversation, break_even)

    # A link is a close, so the client has to have actually agreed to
    # something first. Accepting the client's OWN figure is the one shape of
    # objection turn that SHOULD produce a link -- whether that figure is
    # below the floor (the walk-away exception) or comfortably above it
    # (their counter-offer, simply accepted) -- so both stand aside here.
    if (
        not walk_away_active
        and acceptable_budget is None
        and _client_has_not_agreed_yet(conversation)
    ):
        logger.info(
            "full_script_payment_link_refused_mid_negotiation conversation_id={} requested={}",
            conversation.id, requested_net_amount,
        )
        return {
            "error": (
                "No payment link was created: the client has NOT agreed to a "
                "price this turn -- their message is an objection, a "
                "counter-offer or a walk-away signal. Answer it per the Full "
                "Script's negotiation rules (next rung down, hold at your "
                "floor, or accept their budget once the script allows it). Do "
                "not send, mention, promise or describe a payment link in this "
                "reply. Once they actually accept a figure, call this tool "
                "again for that figure."
            ),
            "error_code": "client_has_not_agreed",
        }

    # `_verified_charge_amount` can silently repair a below-standing-price
    # request UP to the real standing price (e.g. a client's stated budget
    # of AED 100 repaired to the real AED 800 offer already on the table) --
    # that repair MUST count as a clamp for the `was_clamped`/`note` logic
    # below, or the model never learns its own intended number was wrong.
    # Live transcript: exactly this happened -- the actual charge minted
    # correctly at AED 800 (verified against the persisted Conversation),
    # but the reply text told the client "AED 100" because `was_clamped`
    # stayed False (this repair ran BEFORE the ceiling/floor clamps, whose
    # own booleans it wasn't folded into) and the model just stated the
    # number it had already decided on before the tool ever ran.
    net_amount = _verified_charge_amount(
        conversation, requested_net_amount, tag="payment_link",
        minimum_floor=(
            effective_floor if walk_away_active
            else acceptable_budget if acceptable_budget is not None
            else None
        ),
    )
    was_standing_price_repaired = net_amount != requested_net_amount

    # Ceiling first (never charge more than an already-offered number), THEN
    # floor (never charge less than break-even) -- break-even always wins if
    # the two ever disagree, same priority order the old pipeline's
    # `_enforce_offer_invariant` used ("break_even is clamped LAST").
    lowest_offered = conversation.lowest_offered_price
    ceiling_amount, was_ceiling_clamped = clamp_to_lowest_offered(net_amount, lowest_offered)
    if was_ceiling_clamped:
        logger.warning(
            "full_script_payment_above_lowest_offered conversation_id={} requested={} ceiling={}",
            conversation.id, net_amount, lowest_offered,
        )
    clamped_amount, was_floor_clamped = clamp_to_break_even(ceiling_amount, effective_floor)
    if was_floor_clamped:
        logger.warning(
            "full_script_payment_below_break_even conversation_id={} requested={} floor={}",
            conversation.id, net_amount, effective_floor,
        )
    was_clamped = was_ceiling_clamped or was_floor_clamped or was_standing_price_repaired

    breakdown = negotiation_service.compute_price_breakdown(
        clamped_amount, vat_percent=vat_percent, transaction_fee_percent=fee_percent
    )
    _note_offered_price(conversation, breakdown.net)

    client = CrmClient.for_config(customer_config)
    order_id = f"{PAYMENT_REFERENCE_PREFIX}{conversation.id}"
    try:
        link_response = await client.create_payment_link(
            order_id=order_id,
            amount=breakdown.net,
            payment_method=payment_method,
            client_id=conversation.crm_client_id,
            client_name=conversation.client_name,
            client_phone=conversation.client_phone,
        )
    except CrmClientError as exc:
        logger.warning(
            "full_script_payment_link_failed conversation_id={} error_code={}: {}",
            conversation.id, exc.error_code, exc,
        )
        return {"error": str(exc), "error_code": exc.error_code}

    payment_link = await _resolved_payment_link(link_response)
    if not payment_link:
        logger.warning(
            "full_script_payment_link_missing conversation_id={} keys={}",
            conversation.id,
            list(link_response.keys()) if isinstance(link_response, dict) else type(link_response).__name__,
        )
        return {"error": "Engine Room returned no usable payment link"}

    # Record a below-floor rescue as this order's standing floor, so the next
    # turn (instalments, a gateway switch, a recap) prices off the figure the
    # client was actually given rather than clamping back up to break-even.
    if break_even is not None and breakdown.net < break_even:
        conversation.accepted_below_floor_price = breakdown.net
        logger.warning(
            "full_script_below_floor_price_accepted conversation_id={} amount={} break_even={}",
            conversation.id, breakdown.net, break_even,
        )
    # A link at a new figure IS the new agreement, so the re-open counter
    # starts again from zero -- a client who negotiates down twice in one
    # conversation gets the same one push-back each time, rather than
    # having their second attempt honoured instantly because of the first.
    conversation.post_agreement_reduction_attempts = 0
    conversation.payment_method = payment_method
    conversation.payment_plan = "full"
    conversation.payment_link = payment_link
    conversation.payment_link_amount = breakdown.net
    conversation.payment_link_issued_at = datetime.now(timezone.utc)
    conversation.vat_amount = breakdown.vat
    conversation.transaction_fee_amount = breakdown.fee
    conversation.gross_amount = breakdown.gross
    conversation.negotiated_price = breakdown.net
    conversation.payment_id = (
        link_response.get("payment_id") or link_response.get("id")
        if isinstance(link_response, dict) else None
    )
    await conversation.save()
    payment_polling_service.start_polling(conversation, product_id=customer_config.id)

    result = {
        "payment_link": payment_link,
        "net_amount": breakdown.net,
        "vat_amount": breakdown.vat,
        "transaction_fee_amount": breakdown.fee,
        "gross_amount": breakdown.gross,
        "payment_method": payment_method,
        "clamped_to_break_even": was_floor_clamped,
        "clamped_to_lowest_offered": was_ceiling_clamped,
    }
    if was_clamped:
        # A live transcript showed the model correctly mint the link at a
        # clamped amount (the money is safe -- the ACTUAL charge always
        # matches net_amount here) but then describe the ORIGINAL requested
        # amount in its reply text -- a display/charge mismatch of exactly
        # the kind CLAUDE.md's negotiation offer-invariant work was written
        # to prevent, just on the model side instead of the old pipeline's
        # own code. This note is read by the model right where it composes
        # the reply, which is more reliable than a system-prompt rule alone.
        if was_ceiling_clamped:
            reason = (
                f"the amount requested ({requested_net_amount}) is HIGHER than a price "
                f"already offered earlier in this conversation -- an offer "
                f"must never increase"
            )
        elif was_floor_clamped:
            reason = "the amount requested is below the minimum this task can be sold for"
        else:
            reason = (
                f"the amount requested ({requested_net_amount}) is LOWER than the "
                f"client's actual standing/negotiated price and does not correspond "
                f"to anything legitimately offered in this conversation"
            )
        result["note"] = (
            f"The client's requested amount could not be honoured ({reason}). "
            f"The ACTUAL amount charged is net_amount ({breakdown.net}), gross "
            f"(including VAT/fees) is gross_amount ({breakdown.gross}) -- you "
            f"MUST state the gross_amount to the client as the price, never the "
            f"amount they originally asked for or any other number."
        )
    return result


TOOL_NAME_PREVIEW_INSTALMENT_PLAN = "preview_instalment_plan"

PREVIEW_INSTALMENT_TOOL_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": TOOL_NAME_PREVIEW_INSTALMENT_PLAN,
        "description": (
            "Preview a real, server-computed instalment schedule (exact "
            "due dates) WITHOUT committing anything. You MUST call this "
            "tool BEFORE describing any instalment plan, amount, or date "
            "to the client -- never describe a plan (e.g. \"50/50\", "
            "\"half now half later\") from your own reading of the Full "
            "Script without calling this first; the actual split and "
            "dates are computed by Engine Room, not by you, and can differ "
            "from a generic description. Nothing is saved until "
            "confirm_instalment_plan is called after the client agrees to "
            "what this tool returned."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "net_amount": {
                    "type": "number",
                    "description": "The agreed price BEFORE VAT/transaction fee, to be split across instalments.",
                },
                "order_type": {
                    "type": "string",
                    "description": (
                        "Which category of order this is, exactly as your Full "
                        "Script's Instalment Plans section names its own "
                        "categories (e.g. this business's own labels for "
                        "different order sizes/types) -- there is no fixed "
                        "list; use whatever term that section defines. If the "
                        "Full Script defines only one instalment-eligible "
                        "category, or doesn't name categories at all, pass a "
                        "single consistent label of your own (e.g. \"standard\")."
                    ),
                },
                "plan_type": {
                    "type": "string",
                    "description": (
                        "The shape of the instalment split this order_type "
                        "gets, exactly as your Full Script's Instalment Plans "
                        "section describes it (e.g. an even split, a "
                        "month-wise schedule, a milestone-based schedule -- "
                        "whatever terms that section uses). There is no fixed "
                        "list; use whatever term the script defines, or a "
                        "sensible label of your own (e.g. \"split\") if the "
                        "script doesn't name one."
                    ),
                },
            },
            "required": ["net_amount", "order_type", "plan_type"],
        },
    },
}


async def execute_preview_instalment_plan(
    *,
    customer_config: CustomerConfig,
    conversation: Conversation,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    """Handler for :data:`PREVIEW_INSTALMENT_TOOL_SCHEMA`. Persists the exact
    params used so :func:`execute_confirm_instalment_plan` reuses them
    VERBATIM -- Engine Room computes the schedule from these params itself,
    so a mismatch between preview and confirm means the client is shown one
    plan and a different one gets saved (a real backend bug this mirrors
    the existing pipeline's own fix for).

    Requires a real, recorded deadline first -- a live transcript showed
    the model propose (and then confirm) an instalment schedule with no
    deadline ever collected, so both instalment due dates were silently
    computed off Engine Room's own days-from-now fallback rather than the
    client's actual delivery date, and separately claimed the order was
    "urgent" with nothing to base that on. The system prompt already asks
    the model to establish a deadline before this point; this is the
    code-level backstop for when that doesn't happen, since (unlike a
    stated price) there is no way to display a placeholder schedule
    "safely" the way `clamp_to_break_even` does for money -- an unknown
    deadline has no correct fallback value at all.
    """
    if not getattr(conversation, "confirmed_deadline_iso", None):
        return {
            "error": (
                "No deadline is recorded for this task yet. Ask the client "
                "for their deadline (resolve relative phrasing against "
                "today's date, then record it via record_client_details) "
                "before proposing an instalment plan -- the schedule's due "
                "dates depend on it and cannot be computed correctly "
                "without one."
            )
        }
    # Urgent orders never get an instalment plan -- there isn't enough time
    # left before the deadline to split payment across it. Config-driven
    # (`CustomerConfig.urgent_deadline_hours`), not a hardcoded threshold;
    # a no-op for any product that hasn't set it. Code-level, not just a
    # prompt instruction, because `CORE_SYSTEM_PROMPT` already says a Full
    # Script stage "marked skipped for urgent orders" should be bypassed --
    # that depends on the script actually carrying that annotation, and a
    # live transcript showed the model offer a 50/50 split regardless.
    if is_urgent_order(conversation, customer_config):
        logger.info(
            "full_script_instalment_blocked_urgent conversation_id={} deadline={}",
            conversation.id, conversation.confirmed_deadline_iso,
        )
        return {
            "error": (
                "This order's deadline is within this business's urgent-order "
                "window -- instalment/split-payment plans are not available "
                "for urgent orders. Tell the client the tight deadline means "
                "full payment is required, and use create_payment_link for "
                "the full amount instead."
            ),
            "error_code": "urgent_order_no_instalments",
        }
    try:
        net_amount = float(arguments.get("net_amount"))
    except (TypeError, ValueError):
        return {"error": "net_amount must be a number"}
    order_type = str(arguments.get("order_type") or "")
    plan_type = str(arguments.get("plan_type") or "")
    if not order_type or not plan_type:
        return {"error": "order_type and plan_type are required"}

    # Engine Room scopes an instalment plan to a PRICING TASK, and the exact
    # task this order was priced against is already on file, in Engine Room's
    # own spelling, from its own pricing response. The model's `order_type`
    # is whatever category word it read in the script ("Single Assignment",
    # "MBA"), which is a different vocabulary -- live, that mismatch hid the
    # only plan the client was eligible for ("No instalment plan 'Monthly
    # Instalments' is available for 'MBA'"). Prefer the priced task name and
    # keep the model's label only when there is no quote to read one from.
    _quoted_task = (
        conversation.last_quoted_price.get("task_name")
        if isinstance(conversation.last_quoted_price, dict) else None
    )
    if _quoted_task:
        if str(_quoted_task).strip().lower() != order_type.strip().lower():
            logger.info(
                "full_script_instalment_order_type_from_quote conversation_id={} "
                "model_said={!r} priced_task={!r}",
                conversation.id, order_type, _quoted_task,
            )
        order_type = str(_quoted_task)

    # Live transcript: a client agreed to a fresh AED 900 quote with no
    # negotiation at all, then asked for an instalment plan -- the model
    # called this tool with net_amount=550, exactly this quote's
    # break_even_cost, apparently misread off the pricing tool's own
    # response instead of the agreed opening_price. AED 550 sits validly
    # between break-even and the ceiling, so neither clamp below would have
    # caught it; only checking against the real standing price does. See
    # `_verified_charge_amount`'s own docstring.
    requested_net_amount = net_amount
    # Computed BEFORE `_verified_charge_amount` -- see `execute_payment_
    # link`'s identical fix for why: that function's own standing-price
    # repair would otherwise silently defeat the walk-away exception
    # before the floor clamp below ever got a chance to apply it.
    break_even = _current_break_even(conversation)
    effective_floor = _walk_away_budget_floor(conversation, break_even)
    walk_away_active = (
        break_even is not None and effective_floor is not None and effective_floor < break_even
    )
    # An accepted at-or-above-floor budget is a legitimate target below the
    # standing price here too -- a client who negotiates a total and then
    # asks to split it must be shown a schedule for the total they agreed,
    # not one silently repaired back up to the pre-negotiation price.
    acceptable_budget = acceptable_budget_amount(conversation, break_even)
    net_amount = _verified_charge_amount(
        conversation, net_amount, tag="instalment_preview",
        minimum_floor=(
            effective_floor if walk_away_active
            else acceptable_budget if acceptable_budget is not None
            else None
        ),
    )
    was_standing_price_repaired = net_amount != requested_net_amount

    # Same ceiling-then-floor priority as `execute_payment_link` -- an
    # instalment plan's total is exactly as much a "charge" as a full
    # payment, so it must never exceed an already-offered number either.
    ceiling_amount, was_ceiling_clamped = clamp_to_lowest_offered(net_amount, conversation.lowest_offered_price)
    clamped_amount, was_floor_clamped = clamp_to_break_even(ceiling_amount, effective_floor)
    # `was_standing_price_repaired` folded in for the same reason as
    # `execute_payment_link`'s identical fix -- it runs BEFORE the ceiling/
    # floor clamps and was not previously reflected in `was_clamped`, so a
    # silent standing-price repair never triggered the `note` reinforcement
    # telling the model to state the corrected total.
    was_clamped = was_ceiling_clamped or was_floor_clamped or was_standing_price_repaired
    _note_offered_price(conversation, clamped_amount)

    order_id = f"{PAYMENT_REFERENCE_PREFIX}{conversation.id}"
    params: dict[str, Any] = {
        "order_id": order_id,
        "order_type": order_type,
        "plan_type": plan_type,
        "total_amount": round(clamped_amount, 2),
        "order_deadline": getattr(conversation, "confirmed_deadline_iso", None),
        "sale_date": datetime.now(timezone.utc).date().isoformat(),
    }

    client = CrmClient.for_config(customer_config)
    try:
        preview = await client.calculate_instalment_plan(
            order_id=order_id,
            order_type=order_type,
            plan_type=plan_type,
            total_amount=params["total_amount"],
            order_deadline=params["order_deadline"],
            sale_date=params["sale_date"],
            client_id=conversation.crm_client_id,
        )
    except CrmClientError as exc:
        logger.warning(
            "full_script_instalment_preview_failed conversation_id={} error_code={}: {}",
            conversation.id, exc.error_code, exc,
        )
        return {"error": str(exc), "error_code": exc.error_code}

    schedule = preview.get("calculated_instalments") if isinstance(preview, dict) else None
    conversation.full_script_pending_instalment_params = params
    conversation.pending_instalment_schedule = schedule if isinstance(schedule, list) else None
    await conversation.save()

    result = {
        "schedule": schedule or [],
        "clamped_to_break_even": was_floor_clamped,
        "clamped_to_lowest_offered": was_ceiling_clamped,
        "order_type": order_type,
        "plan_type": plan_type,
        "total_amount": params["total_amount"],
    }
    if was_clamped:
        result["note"] = (
            f"The requested total ({requested_net_amount}) could not be honoured as-is "
            f"-- the ACTUAL total_amount is {params['total_amount']}. State "
            f"THIS amount to the client, never the amount originally "
            f"requested."
        )
    return result


TOOL_NAME_CONFIRM_INSTALMENT_PLAN = "confirm_instalment_plan"

CONFIRM_INSTALMENT_TOOL_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": TOOL_NAME_CONFIRM_INSTALMENT_PLAN,
        "description": (
            "Commit the instalment plan the client just agreed to (after "
            "preview_instalment_plan showed it) and issue the payment "
            "link for the FIRST instalment ONLY -- a smaller amount than "
            "the full price. This is the ONLY correct tool for finalising "
            "any instalment plan, including the first instalment -- do "
            "NOT use create_payment_link for this, even for 'instalment "
            "1', or the client will be charged the full price instead of "
            "the instalment share. Never call this before the client has "
            "explicitly confirmed the previewed schedule."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "payment_method": {
                    "type": "string",
                    "description": "The gateway/provider name, as in create_payment_link.",
                },
            },
            "required": ["payment_method"],
        },
    },
}


async def execute_confirm_instalment_plan(
    *,
    customer_config: CustomerConfig,
    conversation: Conversation,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    """Handler for :data:`CONFIRM_INSTALMENT_TOOL_SCHEMA`. Reuses the exact
    params :func:`execute_preview_instalment_plan` stored -- never
    recomputed here -- and mints the FIRST instalment's payment link with
    the linkage fields Engine Room requires to ever mark it paid."""
    params = conversation.full_script_pending_instalment_params
    if not params:
        return {"error": "No previewed instalment plan on file -- call preview_instalment_plan first"}
    # Confirming mints the first instalment's link, so the same "the client
    # has to have actually agreed" rule as `execute_payment_link` applies --
    # a reply that objects to the price is not a confirmation of the
    # schedule that was shown.
    if _client_has_not_agreed_yet(conversation):
        logger.info(
            "full_script_instalment_confirm_refused_mid_negotiation conversation_id={}",
            conversation.id,
        )
        return {
            "error": (
                "The instalment plan was NOT confirmed: the client's message "
                "this turn is an objection or counter-offer, not agreement to "
                "the schedule you previewed. Answer it per the Full Script's "
                "negotiation rules first, and do not send or promise a payment "
                "link in this reply. The preview is still on file -- call this "
                "tool again once they actually confirm."
            ),
            "error_code": "client_has_not_agreed",
        }
    payment_method = str(arguments.get("payment_method") or "").strip()
    if not payment_method:
        return {"error": "payment_method is required"}
    payment_method = _normalise_payment_method(payment_method, customer_config)
    if not payment_method:
        return {
            "error": (
                "That payment method is not one this business accepts, and no "
                "default gateway is configured. Ask the client which of the "
                "gateways your Full Script lists they would like to use."
            ),
            "error_code": "unknown_payment_method",
        }

    client = CrmClient.for_config(customer_config)
    try:
        plan_response = await client.create_instalment_plan(
            order_id=params["order_id"],
            order_type=params["order_type"],
            plan_type=params["plan_type"],
            total_amount=params["total_amount"],
            order_deadline=params["order_deadline"],
            sale_date=params["sale_date"],
            client_id=conversation.crm_client_id,
        )
    except CrmClientError as exc:
        logger.warning(
            "full_script_instalment_confirm_failed conversation_id={} error_code={}: {}",
            conversation.id, exc.error_code, exc,
        )
        return {"error": str(exc), "error_code": exc.error_code}

    plan_id = None
    if isinstance(plan_response, dict):
        for key in ("id", "plan_id", "instalment_plan_id"):
            if plan_response.get(key):
                plan_id = str(plan_response[key])
                break

    schedule = conversation.pending_instalment_schedule or []
    first_amount = schedule[0].get("amount") if schedule else params["total_amount"]

    try:
        link_response = await client.create_payment_link(
            order_id=params["order_id"],
            amount=float(first_amount),
            payment_method=payment_method,
            client_id=conversation.crm_client_id,
            client_name=conversation.client_name,
            client_phone=conversation.client_phone,
            is_instalment=bool(plan_id),
            instalment_plan_id=plan_id,
            instalment_number=1,
        )
    except CrmClientError as exc:
        logger.warning(
            "full_script_instalment_first_link_failed conversation_id={} error_code={}: {}",
            conversation.id, exc.error_code, exc,
        )
        return {"error": str(exc), "error_code": exc.error_code}

    payment_link = await _resolved_payment_link(link_response)
    if not payment_link:
        return {"error": "Engine Room returned no usable payment link for the first instalment"}

    # Same rule as `execute_payment_link`: an instalment plan committed below
    # break-even is a concession the client now holds, so it becomes this
    # order's floor rather than something the next call clamps back up.
    _break_even = _current_break_even(conversation)
    if _break_even is not None and float(params["total_amount"]) < _break_even:
        conversation.accepted_below_floor_price = float(params["total_amount"])
    conversation.instalment_plan_id = plan_id
    conversation.order_type = params["order_type"]
    conversation.payment_method = payment_method
    conversation.payment_plan = "instalment"
    conversation.payment_plan_instalment_count = len(schedule) or None
    conversation.payment_link = payment_link
    conversation.payment_link_amount = float(first_amount)
    conversation.payment_link_issued_at = datetime.now(timezone.utc)
    conversation.negotiated_price = params["total_amount"]
    conversation.payment_id = (
        link_response.get("payment_id") or link_response.get("id")
        if isinstance(link_response, dict) else None
    )
    conversation.full_script_pending_instalment_params = None
    await conversation.save()
    payment_polling_service.start_polling(conversation, product_id=customer_config.id)

    return {
        "payment_link": payment_link,
        "instalment_number": 1,
        "instalment_count": len(schedule) or None,
        "amount": float(first_amount),
        "payment_method": payment_method,
    }


TOOL_NAME_ESCALATE_TO_HUMAN = "escalate_to_human"

ESCALATE_TOOL_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": TOOL_NAME_ESCALATE_TO_HUMAN,
        "description": (
            "Hand this conversation to a human, per the Full Script's "
            "Escalation section triggers. Use notify_only=true for the "
            "cases the script says should just NOTIFY a human while you "
            "keep talking (e.g. a milestone/status note); false for a "
            "genuine hand-over where you should stop responding."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "reason": {"type": "string", "description": "Why this is being escalated, in your own words."},
                "notify_only": {
                    "type": "boolean",
                    "description": "true = just notify a human, keep chatting; false = full hand-over.",
                },
            },
            "required": ["reason"],
        },
    },
}


async def execute_escalate_to_human(
    *,
    customer_config: CustomerConfig,
    conversation: Conversation,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    """Handler for :data:`ESCALATE_TOOL_SCHEMA`."""
    reason = str(arguments.get("reason") or "Escalated by full-script agent").strip()
    notify_only = bool(arguments.get("notify_only", False))
    try:
        event = await escalation_service.trigger_escalation(
            conversation=conversation,
            product_id=customer_config.id,
            reason=reason,
            trigger_text=reason,
            crm_client=CrmClient.for_config(customer_config),
            notify_only=notify_only,
        )
    except CrmClientError as exc:
        logger.warning(
            "full_script_escalation_failed conversation_id={} error_code={}: {}",
            conversation.id, exc.error_code, exc,
        )
        return {"error": str(exc), "error_code": exc.error_code}

    return {"escalated": True, "notify_only": notify_only, "event_id": str(getattr(event, "id", ""))}


TOOL_NAME_CHECK_PAYMENT_STATUS = "check_payment_status"

CHECK_PAYMENT_STATUS_TOOL_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": TOOL_NAME_CHECK_PAYMENT_STATUS,
        "description": (
            "Verify whether the payment link ALREADY SENT to this client "
            "this conversation has actually settled. You MUST call this "
            "and use only what it returns whenever the client says "
            "anything implying they have paid ('i paid', 'payment done', "
            "'sent it', a bare '?' after being sent a link, or any other "
            "claim of payment) -- NEVER take their word for it, and never "
            "state a payment is confirmed, share an Order ID, or share any "
            "account/login detail without first calling this tool THIS "
            "turn and getting paid=true back. If it returns paid=false, "
            "tell the client honestly that it hasn't come through yet -- "
            "do so every time they insist, however many times; never "
            "fabricate a confirmation. For a general question about an "
            "EXISTING order (its status, deadline, or details -- not "
            "specifically whether a just-sent payment link settled), use "
            "check_order_status instead."
        ),
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}


async def execute_check_payment_status(
    *,
    customer_config: CustomerConfig,
    conversation: Conversation,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    """Handler for :data:`CHECK_PAYMENT_STATUS_TOOL_SCHEMA`.

    Mirrors ``support_pipeline._handle_payment_claim`` exactly -- the fix
    for the ORIGINAL false-confirmation bug this whole mechanism exists to
    prevent -- without depending on that module's stage machine. A live
    full-script-mode transcript reproduced the identical bug: the client
    said "i paid" (never having actually paid) and the model, with no tool
    to check reality, invented "Payment confirmed... Order ID..." AND
    fabricated login credentials, none of which existed. This tool is the
    only source of truth for whether a payment actually settled.
    """
    if not conversation.payment_id:
        return {"error": "No payment link has been issued yet for this conversation -- nothing to check."}

    if conversation.payment_confirmed_at is not None and conversation.order_id:
        return {
            "paid": True,
            "already_confirmed": True,
            "order_id": conversation.order_id,
            "amount": negotiation_service.effective_total(conversation),
        }

    client = CrmClient.for_config(customer_config)
    settled = await payment_polling_service.check_once(conversation, crm_client=client)
    if settled is None:
        logger.info(
            "full_script_payment_claim_unconfirmed conversation_id={} payment_id={}",
            conversation.id, conversation.payment_id,
        )
        return {"paid": False}

    try:
        await order_fulfillment_service.confirm_payment_and_create_order(
            conversation=conversation, product_id=customer_config.id, crm_client=client,
        )
    except (PaymentConfirmationError, CrmClientError) as exc:
        logger.error(
            "full_script_payment_claim_confirm_failed conversation_id={}: {}",
            conversation.id, exc,
        )
        return {
            "paid": True,
            "order_pending": True,
            "note": "Payment has genuinely settled, but finalising the order failed -- tell the client their payment came through and their order is being finalised, WITHOUT stating an Order ID (you don't have one yet).",
        }

    return {
        "paid": True,
        "order_id": conversation.order_id,
        "amount": settled.get("amount") or negotiation_service.effective_total(conversation),
        "instalment_number": settled.get("instalment_number"),
    }


TOOL_NAME_CHECK_ORDER_STATUS = "check_order_status"

CHECK_ORDER_STATUS_TOOL_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": TOOL_NAME_CHECK_ORDER_STATUS,
        "description": (
            "Look up this client's REAL existing order(s) -- status, "
            "deadline, price, order id -- whenever they ask about an order "
            "already placed (a status check, 'where is my order', 'what's "
            "my order id', a deadline question, a complaint about existing "
            "work, or anything else about something already ordered, as "
            "opposed to a NEW task you haven't quoted or agreed a price for "
            "yet). NEVER state an existing order's status, deadline, id, or "
            "any other detail from memory or by guessing -- always call "
            "this tool first and use only what it returns. Returns a list "
            "(it may be empty, meaning this client has no orders on file -- "
            "say so honestly, never invent one)."
        ),
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}


async def execute_check_order_status(
    *,
    customer_config: CustomerConfig,
    conversation: Conversation,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    """Handler for :data:`CHECK_ORDER_STATUS_TOOL_SCHEMA`.

    Full-script mode's tool set previously had no way to answer an ordinary
    support question about a client's EXISTING order -- every other tool
    (pricing, payment link, instalment preview/confirm, check_payment_status)
    is scoped to a NEW task or to the payment this conversation itself just
    sent. `conversation_state.build_state_context`'s own comment already
    flags the gap this closes: "full-script mode has no separate
    order-history tool" -- it can only ever surface what THIS conversation
    happens to already have cached locally, never look anything up.

    Prefers the real CRM record (`CrmClient.get_orders`) when this
    conversation is linked to a known client -- filtered through
    `order_identifier.known_client_orders`, the SAME filter the legacy
    pipeline uses to drop gateway-side placeholder rows (a bare
    ``task_name="Order"``, no real task, created independently of this
    module's own order-creation call -- see CLAUDE.md's "Gateway-side
    placeholder orders must never be shown or counted" section). That
    failure mode is a property of Engine Room's own data, not specific to
    which reply pipeline is asking, so full-script mode needs the identical
    guard or it would show a client a phantom extra order the legacy
    pipeline already knows to hide.

    Falls back to whatever THIS conversation itself knows locally
    (``confirmed_order_snapshot``, ``completed_orders``) when there's no
    linked CRM client yet or the CRM lookup fails -- a conversation that
    just placed an order moments ago via ``execute_payment_link``/
    ``execute_confirm_instalment_plan`` should still be able to answer
    "what's my order status" about it even before, or without, a separate
    CRM roster lookup succeeding.
    """
    orders: list[dict[str, Any]] = []
    client_id = conversation.crm_client_id
    if client_id:
        client = CrmClient.for_config(customer_config)
        try:
            raw_orders = await client.get_orders(client_id)
        except CrmClientError as exc:
            logger.warning(
                "full_script_check_order_status_lookup_failed conversation_id={} "
                "error_code={}: {}",
                conversation.id, exc.error_code, exc,
            )
            raw_orders = []
        orders = order_identifier.known_client_orders(raw_orders)

    if not orders:
        local: list[dict[str, Any]] = []
        if isinstance(conversation.confirmed_order_snapshot, dict):
            local.append(conversation.confirmed_order_snapshot)
        for entry in (conversation.completed_orders or []):
            if isinstance(entry, dict):
                local.append(entry)
        orders = local

    if not orders:
        return {"orders": [], "note": "This client has no orders on file yet -- tell them so honestly."}
    return {"orders": orders}


TOOL_NAME_MATCH_SUPPORT_SCENARIO = "match_support_scenario"

MATCH_SUPPORT_SCENARIO_TOOL_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": TOOL_NAME_MATCH_SUPPORT_SCENARIO,
        "description": (
            "Check whether the client's message matches one of this "
            "business's own tenant-defined support scenarios -- a "
            "specific, known situation (a status/policy question, a "
            "complaint pattern, anything the business has predefined an "
            "exact answer and required action for in its Admin Panel) "
            "rather than ordinary open-ended conversation the Full Script "
            "already covers. Call this whenever the client asks something "
            "support-shaped that you are not otherwise confident how to "
            "answer from the Full Script alone -- BEFORE composing your "
            "own reply to it. Returns EITHER a matched scenario, in which "
            "case you MUST reply using its response_template (fill in any "
            "details you already have from state, never invent ones you "
            "don't) and follow its required action exactly as instructed "
            "in the result -- OR no match, which is a NORMAL, expected "
            "outcome meaning this is genuinely unrecognised: give a brief, "
            "honest holding reply and escalate, never improvise an answer "
            "to fill the gap."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "client_message": {
                    "type": "string",
                    "description": (
                        "The client's message (or the substance of what "
                        "they're asking) to match against this business's "
                        "own scenarios."
                    ),
                },
            },
            "required": ["client_message"],
        },
    },
}


async def execute_match_support_scenario(
    *,
    customer_config: CustomerConfig,
    conversation: Conversation,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    """Handler for :data:`MATCH_SUPPORT_SCENARIO_TOOL_SCHEMA`.

    New integration (Engine Room's "AI_module Generic SaaS Refactor Brief"
    items 2-3, 2026-08-06) -- AI_module never previously called Engine
    Room's scenario/question-bank endpoints at all; its own local
    `question_bank_service.py`/`QuestionBankScenario` collection is a
    separate, AI_module-owned feature serving the Admin Panel's Question
    Bank CRUD and is untouched by this. `scenario_code`/`action` are
    treated as OPAQUE strings throughout -- per the brief, "Do not
    hardcode, validate against, or branch on QB_nn codes anywhere" and the
    seven action primitives (`reply_only`/`crm_read`/`crm_write`/
    `escalate`/`log_feedback`/`create_order`/`notify_team`) are read
    generically, never switched on by name beyond routing escalation-shaped
    ones toward the existing `escalate_to_human` tool.

    Three of the seven primitives (`crm_write`/`log_feedback`/
    `create_order`) need a real CRM write this module has no dedicated tool
    contract for yet -- rather than guess at one, those degrade to
    "reply with the template, then notify a human to complete the write",
    the same fail-safe shape this codebase already uses everywhere a write
    it can't verify would otherwise happen silently (see e.g.
    `execute_escalate_to_human`'s own notify_only pattern).
    """
    client_message = str(arguments.get("client_message") or "").strip()
    if not client_message:
        return {"matched": False}

    client = CrmClient.for_config(customer_config)
    code = await client.match_scenario(raw_query=client_message)
    if not code:
        return {
            "matched": False,
            "note": (
                "No scenario matched -- this is genuinely unrecognised. "
                "Give a brief, honest holding reply and escalate; do not "
                "invent an answer."
            ),
        }

    scenarios = await client.list_scenarios()
    record = next(
        (s for s in scenarios if str(s.get("code")) == code), None
    ) if isinstance(scenarios, list) else None
    if record is None:
        logger.warning(
            "full_script_scenario_match_record_not_found conversation_id={} "
            "scenario_code={}",
            conversation.id, code,
        )
        return {
            "matched": False,
            "note": (
                "A scenario code matched but its full record could not be "
                "retrieved -- treat this as unrecognised: give a brief, "
                "honest holding reply and escalate."
            ),
        }

    action = str(record.get("action") or "reply_only")
    result: dict[str, Any] = {
        "matched": True,
        "scenario_code": code,
        "response_template": record.get("response_template") or "",
        "action": action,
        "action_params": record.get("action_params") or {},
    }
    if action in ("escalate", "notify_team"):
        result["note"] = (
            f"This scenario's action is '{action}' -- reply using the "
            "response_template above, then call escalate_to_human "
            + ("with notify_only=true (the team is informed, you keep "
               "talking to the client)" if action == "notify_team"
               else "for a full hand-over (notify_only=false)")
            + "."
        )
    elif action in ("crm_write", "log_feedback", "create_order"):
        result["note"] = (
            f"This scenario's action ('{action}') needs a real CRM write "
            "that you have no direct tool for. Reply using the "
            "response_template above, then call escalate_to_human with "
            "notify_only=true so a team member completes the write -- "
            "never claim the write happened."
        )
    else:
        result["note"] = (
            "Reply using the response_template above, verbatim or lightly "
            "adapted to the conversation's tone -- never invent additional "
            "facts beyond what it says."
        )
    return result


def next_ladder_rung(
    ladder: list[float], standing_price: float | None, *, floor: float | None = None
) -> float:
    """The next rung to offer, given the lowest price already offered.

    Keyed on the STANDING PRICE, deliberately not on a round/stage counter.
    A live ladder walk made the difference concrete: the negotiation script
    has non-price stages (a value/USP reply, a payment-plan offer) that
    legitimately consume an objection round without moving the price, so a
    round-indexed mapping descended the ladder faster than the script
    intends -- correct rungs, but 1350 and 1200 skipped outright and real
    margin given away two rounds early. Keying on the standing price means
    a round that quoted nothing simply doesn't consume a rung, and the
    ladder advances exactly once per price actually offered.

    Also self-healing and idempotent for free: it derives position from
    state the rest of this module already maintains
    (``lowest_offered_price``, ratcheted by ``_note_offered_price``), so it
    cannot drift out of sync with the guardrails, and re-asking twice in
    one round can never double-step. Holds at the floor (last entry) once
    there is nothing lower.
    """
    if not ladder:
        raise ValueError("next_ladder_rung requires a non-empty ladder")
    if standing_price is None:
        return ladder[0]
    lower_rungs = [rung for rung in ladder if rung < standing_price]
    rung = lower_rungs[0] if lower_rungs else ladder[-1]
    if floor is not None and rung < floor:
        # Never descend past a figure the client has already said they will
        # pay. Belt-and-braces against the standing price drifting down for
        # any reason: undercutting their own number is pure loss, and the
        # correct move once the ladder reaches them is to accept, not to
        # keep walking. Callers pass the client's acceptable budget here.
        return floor
    return rung


def quote_price_ladder(conversation: Conversation) -> list[float]:
    """Public alias of :func:`_quote_price_ladder` for callers outside this
    module (``full_script_engine``'s per-round price hint)."""
    return _quote_price_ladder(conversation)


def _quote_price_ladder(conversation: Conversation) -> list[float]:
    """This quote's authoritative descending price ladder, if Engine Room
    sent one (``price_ladder``, added on their side 2026-08-07: every
    quotable rung pre-calculated, highest first, floor always last).

    Returns ``[]`` when absent (older contract / the flat test mock), which
    callers treat as "no ladder available", never as an empty ladder that
    forbids every price. Sorted descending and de-duplicated defensively --
    the contract says it arrives that way, but a ladder that isn't
    monotonic would silently break the descend-one-rung logic below, and
    this module never trusts an upstream shape it can cheaply verify.
    """
    quote = conversation.last_quoted_price if isinstance(conversation.last_quoted_price, dict) else {}
    raw = quote.get("price_ladder")
    if not isinstance(raw, list):
        return []
    values: list[float] = []
    for entry in raw:
        try:
            values.append(float(entry))
        except (TypeError, ValueError):
            continue
    return sorted(set(values), reverse=True)


def _resolve_next_ladder_price(
    conversation: Conversation, response: dict[str, Any], break_even: float | None
) -> float | None:
    """The next price to offer for this objection.

    **Why this is not simply ``response["current_price"]``.** Engine Room's
    2026-08-07 request asked this module to stop choosing ladder figures
    and use ``/negotiation/advance``'s ``new_price`` instead. Verified
    directly against their live backend before wiring that up, their
    ``advance`` endpoint returns ``new_price`` UNCHANGED at the opening
    price for every stage -- stage advances 1→2→3…→10 correctly, the
    recommendation text and ``discount_applied`` advance correctly, but the
    price does not move. Their own stage-5 recommendation came back reading
    *"Let me apply a 10% loyalty discount. This brings the price down to
    AED 1,200.00"* against an opening price of AED 1,200 -- i.e. the
    discount is computed and reported, but never applied to the figure.
    Relaying ``new_price`` verbatim would therefore quote the opening price
    at every rung and never negotiate at all: strictly worse than the
    behaviour it was meant to replace. Reported back to Engine Room; this
    is their "if you already do this and it still went wrong, tell us --
    then it's ours" case.

    **What this does instead.** It still takes the arithmetic from Engine
    Room, just from the field that is actually correct: ``price_ladder``,
    which they added for exactly this purpose and which verifies clean
    against the same quote (``[1200, 1080, 1050, 900, 810, 720, 700]``,
    floor last). The next rung is the highest ladder entry strictly BELOW
    the lowest price already offered -- one step down per objection,
    monotonic by construction, floor-terminated. No new state is needed:
    ``lowest_offered_price`` already tracks where the conversation is, so
    this self-heals if a turn is lost and cannot drift out of sync with
    the rest of this module's guardrails.

    **When Engine Room fixes ``new_price``, this switches to it
    automatically** -- a returned price is preferred whenever it is a
    genuine step DOWN (strictly below the standing offer and not below the
    floor), which is precisely the condition their working contract would
    satisfy and their current broken one never does. No follow-up change
    will be needed here.

    Falls back to the returned price when there is no ladder at all (older
    contract, flat test mock) so nothing regresses for those.
    """
    returned: float | None
    try:
        returned = float(response["current_price"])
    except (KeyError, TypeError, ValueError):
        returned = None

    standing = conversation.lowest_offered_price
    ladder = _quote_price_ladder(conversation)
    # A budget the client has named and we can take is a hard floor for
    # every path below -- theirs is the lowest number worth quoting, from
    # either source.
    budget_floor = acceptable_budget_amount(conversation, break_even)

    # Engine Room's own figure wins whenever it is a real step down.
    if returned is not None and (standing is None or returned < standing):
        if break_even is None or returned >= break_even:
            if budget_floor is not None and returned < budget_floor:
                return budget_floor
            return returned

    if not ladder:
        # No ladder to fall back on -- relay whatever came back (still
        # floor-clamped by the caller). Unchanged behaviour for the older
        # contract and the flat test mock.
        return returned

    chosen = next_ladder_rung(ladder, standing, floor=budget_floor)
    if returned is not None and standing is not None and returned >= standing:
        logger.warning(
            "full_script_advance_negotiation_price_did_not_move conversation_id={} "
            "returned={} standing={} using_ladder_rung={}",
            conversation.id, returned, standing, chosen,
        )
    return chosen


_MONEY_AFTER_RE = r"[^\d\n]{0,40}?([\d,]+(?:\.\d{1,2})?)"
_VAT_AMOUNT_RE = re.compile(r"\bvat\b" + _MONEY_AFTER_RE, re.IGNORECASE)
_FEE_AMOUNT_RE = re.compile(
    r"\b(?:transaction|processing|service)\s+fee\b" + _MONEY_AFTER_RE, re.IGNORECASE
)
_TOTAL_AMOUNT_RE = re.compile(
    r"\btotal\b(?:\s+(?:comes\s+to|is|of|due|payable|amount))?" + _MONEY_AFTER_RE,
    re.IGNORECASE,
)


def repair_stated_total(conversation: Conversation, text: str) -> str:
    """Make an itemised total actually equal the sum of its own parts.

    Live: *"the price ... is AED 810. After adding 5% VAT (AED 40.50) and a
    4% transaction fee (AED 32.40), the total comes to AED 810.00."* The
    two components are right, the total is the figure from before either
    was added, and the client is quoted a number 72.90 under what they will
    be charged at checkout -- at the exact moment they decide to pay.

    The arithmetic is taken from the message's OWN numbers rather than from
    conversation state, which makes it self-contained and unambiguous: the
    stated VAT and fee amounts each imply a net (``amount / rate``), and if
    those two agree with one another there is only one total the sentence
    can mean. A reply that itemises nothing, or whose components disagree
    (so no single net is implied), is returned untouched -- this corrects a
    sum, it never invents one.

    Runs AFTER `repair_price_to_ladder`, whose exemption set already covers
    every legitimate gross, so the corrected figure is not snapped away
    again immediately afterwards.
    """
    if not text:
        return text
    vat_percent, fee_percent = _quoted_fee_rates(conversation)
    if not vat_percent or not fee_percent:
        return text

    def _first_match(pattern: re.Pattern[str]) -> tuple[float, int, int] | None:
        match = pattern.search(text)
        if not match:
            return None
        try:
            return (
                float(match.group(1).replace(",", "")),
                match.start(1),
                match.end(1),
            )
        except ValueError:
            return None

    vat_match = _first_match(_VAT_AMOUNT_RE)
    fee_match = _first_match(_FEE_AMOUNT_RE)
    total_match = _first_match(_TOTAL_AMOUNT_RE)
    if vat_match is None or fee_match is None or total_match is None:
        return text
    vat_amount = vat_match[0]
    fee_amount = fee_match[0]
    stated_total, total_start, total_end = total_match
    if vat_amount <= 0 or fee_amount <= 0:
        return text

    net_from_vat = vat_amount / (vat_percent / 100.0)
    net_from_fee = fee_amount / (fee_percent / 100.0)
    # The two components must describe the same net, or the sentence does
    # not have one unambiguous total and this must not guess at it.
    if abs(net_from_vat - net_from_fee) > max(0.02, net_from_vat * 0.01):
        return text

    net = (net_from_vat + net_from_fee) / 2.0
    expected_total = round(net + vat_amount + fee_amount, 2)
    if abs(stated_total - expected_total) <= 0.01:
        return text

    logger.warning(
        "full_script_stated_total_repaired conversation_id={} stated_total={} "
        "expected_total={} net={} vat={} fee={}",
        conversation.id, stated_total, expected_total, round(net, 2),
        vat_amount, fee_amount,
    )
    # Replace the total's OWN characters, never "the first occurrence of
    # this number": the net price appears earlier in the same sentence and
    # is frequently the identical figure (that is precisely the bug -- the
    # total was the net), so a value-based rewrite would correct the price
    # and leave the total wrong.
    original = text[total_start:total_end]
    replacement = f"{expected_total:,.2f}" if "," in original else f"{expected_total:.2f}"
    return text[:total_start] + replacement + text[total_end:]


def _agreed_off_ladder_prices(conversation: Conversation) -> set[float]:
    """Prices this conversation may legitimately state that are NOT ladder
    rungs, because the CLIENT named them and the bot accepted.

    Every entry originates from the client's own mouth or from an amount
    already committed to (a below-floor rescue actually invoiced, an
    instalment plan already previewed at a total) -- never from a figure the
    model chose. That is the distinction the ladder guard is really policing,
    and the reason this set can be exempted from it without weakening it.

    Deliberately NOT every figure the client has ever named: a budget is
    exempt only while one of the two acceptance rules actually authorises
    accepting it right now. Mid-ladder -- rungs still available above their
    number -- their budget is just an objection, and a reply stating it is
    the model jumping the ladder, which is exactly what this guard should
    still catch.
    """
    break_even = _current_break_even(conversation)
    prices: set[float] = set()
    for value in (
        acceptable_budget_amount(conversation, break_even),
        budget_rescue_amount(conversation, break_even),
        getattr(conversation, "accepted_below_floor_price", None),
        getattr(conversation, "negotiated_price", None),
    ):
        if value is not None:
            prices.add(round(float(value), 2))
    params = getattr(conversation, "full_script_pending_instalment_params", None)
    if isinstance(params, dict) and params.get("total_amount") is not None:
        try:
            prices.add(round(float(params["total_amount"]), 2))
        except (TypeError, ValueError):
            pass

    # The GROSS of every legitimate net figure -- what the client is told
    # they will actually pay, once VAT and the transaction fee are added.
    # `repair_price_to_ladder`'s docstring assumed gross is structurally
    # excluded by sitting above the opening price; that only holds while the
    # discount is smaller than VAT+fee. Live, ladder [900, 810, 800, 700,
    # 630, 560, 550] with 5% VAT + 4% fee: the model correctly wrote the
    # AED 810 rung's gross of 882.90, which sits INSIDE the band and on no
    # rung, and the guard snapped it back to 810 -- so the reply itemised
    # "AED 40.50 VAT" and "AED 32.40 fee" and then announced a total of
    # AED 810.00, which is the figure before either was added.
    vat_percent, fee_percent = _quoted_fee_rates(conversation)
    multiplier = 1.0 + ((vat_percent or 0.0) + (fee_percent or 0.0)) / 100.0
    if multiplier > 1.0:
        ladder = _quote_price_ladder(conversation)
        for net in list(prices) + list(ladder):
            prices.add(round(float(net) * multiplier, 2))
    return prices


def repair_price_to_ladder(conversation: Conversation, text: str) -> str:
    """Snap any off-ladder negotiation figure in an outgoing reply to the
    business's own price table.

    Engine Room's 2026-08-07 rule, verbatim: *"Only seven table-derived
    figures may ever be quoted — no invented or rounded numbers."* Verified
    live that neither the Full Script's own wording nor the dedicated
    ``advance_negotiation`` tool achieves this on its own -- across one
    ladder walk the model stated AED 1,250 / 1,100 / 990 against a real
    ladder of ``[1500, 1350, 1200, 1080, 960, 900]``, never once calling
    the tool. This is the enforcement half: whatever the model decided, an
    invented figure never reaches the client.

    Deliberately narrow, reusing the SAME range heuristic
    :func:`track_lowest_stated_price` already relies on -- only figures
    inside this quote's own ``[floor, opening]`` band are candidates, so
    VAT/fee components, gross totals (above opening) and non-money numbers
    (word counts, page counts, dates) are structurally excluded rather
    than pattern-matched around. An off-ladder figure is snapped DOWN to
    the nearest rung at or below it, never up: the client has already been
    shown a number, and honouring a slightly lower one is the only
    direction that cannot become a bait-and-switch. A figure already on
    the ladder, or a conversation with no ladder/quote, is returned
    byte-identical.

    A price the client themselves named and the bot ACCEPTED is legitimate
    and off-ladder by nature, so it is allowed through untouched (see
    :func:`_agreed_off_ladder_prices`). This rule exists to stop the model
    INVENTING figures; an accepted counter-offer is the opposite of
    invented. Live transcript: the client agreed at AED 4,000 (correctly
    stored -- ``total_amount: 4000.0``, schedule 4 x AED 1,000), and this
    function rewrote the reply's total to "AED 3,800.00" because 4,000 is
    not a rung. The client was shown a schedule of four 1,000s under a
    stated total of 3,800, and ``track_lowest_stated_price`` then read that
    3,800 back as the bot's own new standing offer -- so the snap did not
    just misreport the agreed price, it gave away the remaining 200 too.
    """
    if not text:
        return text
    ladder = _quote_price_ladder(conversation)
    if not ladder:
        return text
    floor, opening = ladder[-1], ladder[0]
    exempt = _agreed_off_ladder_prices(conversation)
    # The client's OWN figure is never rewritten, whether or not accepting
    # it is authorised yet. Repeating it back is how you show you heard
    # them, and this guard has no way to tell "your budget of AED 4,000"
    # from an offer of 4,000 -- but altering a number the client themselves
    # said is wrong in either reading. Live: the client offered AED 4,000
    # mid-ladder and the reply opened "Thank you for sharing your budget of
    # AED 3,800.00", a figure they had never mentioned. Premature
    # ACCEPTANCE is blocked where it actually costs money instead:
    # `acceptable_budget_amount` withholds authorisation while rungs remain
    # above their number, so `_verified_charge_amount` repairs any early
    # charge back up to the standing price.
    budget = conversation.client_stated_budget
    if budget is not None:
        exempt.add(round(float(budget), 2))
    # The rung this negotiation is actually due to offer. `advance_
    # negotiation`'s own resolved figure wins when this turn called it,
    # because that tool ratchets `lowest_offered_price` to the rung before
    # the reply is written -- re-deriving from the ratcheted value would
    # measure against a price the client has never been told, and wave
    # through the very rung-skip this is meant to catch.
    expected_rung = getattr(conversation, "full_script_due_rung", None)
    if expected_rung is None:
        expected_rung = next_ladder_rung(
            ladder, conversation.lowest_offered_price,
            floor=acceptable_budget_amount(conversation, _current_break_even(conversation)),
        )
    else:
        expected_rung = float(expected_rung)

    def _snap(match: re.Match[str]) -> str:
        try:
            value = float(match.group(1).replace(",", ""))
        except ValueError:
            return match.group(0)
        rounded = round(value, 2)
        if not (floor <= value <= opening) or rounded in exempt:
            return match.group(0)
        # Nearest rung at or below the stated figure -- the original snap.
        lower_or_equal = [rung for rung in ladder if rung <= value]
        target = lower_or_equal[0] if lower_or_equal else floor
        # ...but never PAST the rung this negotiation has actually reached.
        # Ladder membership alone cannot catch a model that skips ahead, and
        # a skipped rung is margin given away for nothing. Live: standing at
        # AED 6,000, the system computed and handed over the correct next
        # rung (`using_ladder_rung=5400.0`, logged), and the reply announced
        # "a 10% loyalty discount ... brings the price down to AED 4,900" --
        # two rungs down, and not 10% off anything. Every guard passed it,
        # because 4,900 is a perfectly valid entry in this ladder. Raising a
        # not-yet-sent figure is not an offer increase: the client has not
        # seen it, and `lowest_offered_price` is read from what actually
        # leaves, so the skipped rung is preserved rather than forfeited.
        if expected_rung is not None and target < expected_rung:
            target = expected_rung
        if round(target, 2) == rounded:
            return match.group(0)
        logger.warning(
            "full_script_off_ladder_price_repaired conversation_id={} stated={} "
            "repaired_to={} standing={} due_rung={} ladder={}",
            conversation.id, value, target, conversation.lowest_offered_price,
            expected_rung, ladder,
        )
        return match.group(0).replace(match.group(1), f"{target:,.2f}")

    return _CURRENCY_AMOUNT_RE.sub(_snap, text)


def _align_suggested_message(text: str | None, price: float) -> str | None:
    """Rewrite any currency figure in Engine Room's own stage wording to
    the price actually being offered.

    Their live ``recommendation`` text embeds the stage price, and that
    figure comes from the same ``new_price`` that currently does not move
    (see :func:`_resolve_next_ladder_price`) -- so the suggested wording
    for a 10%-discount stage literally reads "brings the price down to AED
    1,200.00" while the correct rung is AED 1,080. Handing that to the
    model verbatim would reintroduce the wrong number through the one
    channel specifically meant to be authoritative. Returns ``None`` for
    empty input so the caller simply omits the field.
    """
    if not text:
        return None
    return _CURRENCY_AMOUNT_RE.sub(
        lambda m: m.group(0).replace(m.group(1), f"{price:,.2f}"), text
    )


TOOL_NAME_ADVANCE_NEGOTIATION = "advance_negotiation"

ADVANCE_NEGOTIATION_TOOL_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": TOOL_NAME_ADVANCE_NEGOTIATION,
        "description": (
            "Call this EVERY time the client pushes back on price -- an "
            "objection, a request for a discount, a stated budget, or any "
            "'that's too expensive' in any wording. It returns the exact "
            "next price you are allowed to offer, already decided for you. "
            "Do NOT pick the next figure yourself from the script's price "
            "table, do not compute a discount, and do not repeat the "
            "current price when the client objects again -- call this and "
            "state the `price_to_offer` it returns.\n"
            "Key fields in the result:\n"
            "- `price_to_offer`: the ONLY figure you may state for this "
            "objection. Always say this number.\n"
            "- `is_final`: true ONLY when this price is the genuine floor. "
            "You may use finality wording ('the lowest I can do', 'final "
            "offer', 'I can't reduce it further') ONLY when this is true. "
            "When it is false, there is still room below -- never imply "
            "otherwise, and never call the price final.\n"
            "- `suggested_message`: the business's own wording for this "
            "stage, when provided. Prefer adapting it over inventing your "
            "own framing.\n"
            "- `can_offer_instalment`: whether an instalment plan may be "
            "offered at this stage.\n"
            "Pass `client_stated_budget` whenever the client has named a "
            "figure -- the stage logic uses it to decide whether it can be "
            "accepted."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "client_stated_budget": {
                    "type": "number",
                    "description": (
                        "The amount the client said they can pay, if they "
                        "have named one (this objection or earlier). Omit "
                        "entirely if they have never stated a figure -- "
                        "never guess or infer one from their tone."
                    ),
                },
            },
            "required": [],
        },
    },
}


async def execute_advance_negotiation(
    *,
    customer_config: CustomerConfig,
    conversation: Conversation,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    """Handler for :data:`ADVANCE_NEGOTIATION_TOOL_SCHEMA`.

    Engine Room's 2026-08-07 formal request, after they ran the SAME
    negotiation twice on the SAME stored script and got opposite outcomes
    (one run walked the ladder to break-even, the other stalled two rungs
    early and called a non-floor price "final"): move the price
    ARITHMETIC to Engine Room, leave the WORDING with the model. Their
    ``/negotiation/advance`` already implements one-rung-per-objection,
    floor enforcement, and the budget-acceptance policy deterministically,
    and it cannot drift between runs the way a prompt instruction does.

    This handler is deliberately thin -- it does not decide anything about
    price. It relays the client's stated budget in, relays Engine Room's
    decided figure out, and folds that figure into the SAME guardrails
    every other price in this module already passes through
    (``_note_offered_price``, which also invalidates a now-stale payment
    link). The one judgement it does make is a safety one: an authoritative
    price is still clamped to this quote's own break-even floor before
    being handed to the model, because ``_note_offered_price``'s ratchet
    and the payment-link clamps are this module's own last line of defence
    and must never be bypassed just because a number arrived from upstream.

    Degrades to an explicit ``error`` (never a fabricated price) so the
    model falls back to the Full Script's own ladder wording rather than
    inventing a figure -- the pre-existing behaviour, which the rest of
    this module's guardrails already constrain.
    """
    budget = arguments.get("client_stated_budget")
    if budget is None:
        budget = conversation.client_stated_budget
    try:
        budget_value = float(budget) if budget is not None else None
    except (TypeError, ValueError):
        budget_value = None

    quote = conversation.last_quoted_price if isinstance(conversation.last_quoted_price, dict) else {}
    client = CrmClient.for_config(customer_config)
    try:
        response = await client.advance_negotiation(
            conversation_id=str(conversation.id),
            current_stage=int(getattr(conversation, "negotiation_stage", 1) or 1),
            client_budget=budget_value,
            task_name=str(getattr(conversation, "pending_order_task", None) or "") or None,
            extra1=quote.get("opening_price"),
            extra2=quote.get("second_offer"),
            fixed_cost=quote.get("third_offer") or quote.get("fixed_cost"),
            discount1=quote.get("first_discount"),
            discount2=quote.get("second_discount"),
            break_even=_current_break_even(conversation),
            client_id=getattr(conversation, "crm_client_id", None),
        )
    except CrmClientError as exc:
        logger.warning(
            "full_script_advance_negotiation_failed conversation_id={} error_code={}: {}",
            conversation.id, exc.error_code, exc,
        )
        return {
            "error": (
                "The negotiation service is not reachable right now. Follow "
                "the Full Script's own negotiation ladder for this stage "
                "instead, and never state a price below the floor."
            ),
            "error_code": exc.error_code,
        }

    break_even = _current_break_even(conversation)
    price_value = _resolve_next_ladder_price(conversation, response, break_even)
    if price_value is None:
        logger.warning(
            "full_script_advance_negotiation_no_price conversation_id={} response_keys={}",
            conversation.id, sorted(response.keys()),
        )
        return {
            "error": (
                "The negotiation service did not return a usable price for "
                "this stage. Follow the Full Script's own ladder wording "
                "instead and never state a price below the floor."
            ),
            "error_code": "no_price_returned",
        }

    # Floor clamp even on an authoritative figure -- see docstring. Engine
    # Room enforces this on their side too; keeping it here means a
    # contract change or a bug upstream can never reach the client as a
    # below-floor offer through this path specifically.
    price_value, was_floor_clamped = clamp_to_break_even(price_value, break_even)
    if was_floor_clamped:
        logger.warning(
            "full_script_advance_negotiation_below_floor_clamped conversation_id={} "
            "returned={} floor={}",
            conversation.id, response.get("current_price"), break_even,
        )

    next_stage = response.get("next_stage")
    if isinstance(next_stage, int):
        conversation.negotiation_stage = next_stage

    # Same ratchet every other stated price goes through -- keeps the
    # "an offer never increases" ceiling honest and invalidates a payment
    # link that the price has now moved past (Engine Room's item 1).
    _note_offered_price(conversation, price_value)
    # ...but the ratchet above also moves the standing price BEFORE the
    # model has written its reply, so the outgoing-text guard can no longer
    # tell which rung this turn actually owes the client. Recording it
    # explicitly is what lets `repair_price_to_ladder` hold the reply to
    # THIS figure -- see `Conversation.full_script_due_rung` for the live
    # skipped-rung transcript.
    conversation.full_script_due_rung = float(price_value)
    await conversation.save()

    # `is_at_break_even` is Engine Room's own determination. When they
    # didn't send it (older contract, or a field they omit), fall back to
    # comparing against this quote's own floor rather than defaulting to
    # False -- claiming "not final" on a price that IS the floor is the
    # milder error, but claiming final on one that isn't is exactly the
    # defect this fixes, so the fallback is computed, never assumed.
    is_final = response.get("is_at_break_even")
    if is_final is None:
        is_final = break_even is not None and price_value <= break_even

    result: dict[str, Any] = {
        "price_to_offer": price_value,
        "is_final": bool(is_final),
        "stage": next_stage,
        "currency": quote.get("currency") or getattr(customer_config, "default_currency", None),
    }
    suggested = _align_suggested_message(response.get("script_text"), price_value)
    if suggested:
        result["suggested_message"] = suggested
    if response.get("can_offer_instalment") is not None:
        result["can_offer_instalment"] = response["can_offer_instalment"]
    if response.get("discount_applied") is not None:
        result["discount_applied"] = response["discount_applied"]
    if not is_final:
        result["note"] = (
            "This is NOT the floor -- there is still room below it. Do not "
            "call this price final, lowest, or best-and-final in your reply."
        )
    return result


TOOL_NAME_CHECK_OFFER_AMOUNT = "check_offer_amount"

CHECK_OFFER_TOOL_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": TOOL_NAME_CHECK_OFFER_AMOUNT,
        "description": (
            "Call this BEFORE stating any price, discount, or break-even "
            "figure to the client during negotiation -- every time, not "
            "just the very first quote (get_pricing_quote covers that "
            "one). Pass the number you are about to say. Returns the "
            "ACTUAL number you must state instead -- it may be LOWER than "
            "what you intended, if your number would otherwise be an "
            "INCREASE over a price you already offered earlier in this "
            "conversation (an offer must never go up), or would fall "
            "below break-even. Always say the returned amount, never your "
            "original one."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "amount": {
                    "type": "number",
                    "description": "The price/discount amount you are about to state to the client.",
                },
            },
            "required": ["amount"],
        },
    },
}


async def execute_check_offer_amount(
    *,
    customer_config: CustomerConfig,
    conversation: Conversation,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    """Handler for :data:`CHECK_OFFER_TOOL_SCHEMA`.

    This closes a gap the payment-link/instalment clamps alone don't cover:
    those only see a number at the moment money actually moves, but the
    negotiation ladder itself (discounts, break-even holds, revised offers)
    happens entirely in free text with no tool call of its own -- so
    ``Conversation.lowest_offered_price`` never saw the intermediate
    numbers. A live transcript showed the model correctly hold at
    break-even once, then on further pushback invent a NEW, HIGHER number
    instead of repeating the floor -- purely in text, no tool involved, so
    nothing caught it until (if) a payment link was actually minted. This
    tool gives every negotiation statement the same "check before you
    speak" enforcement `get_pricing_quote` already has for the opening
    quote.
    """
    try:
        amount = float(arguments.get("amount"))
    except (TypeError, ValueError):
        return {"error": "amount must be a number"}

    ceiling_amount, was_ceiling_clamped = clamp_to_lowest_offered(amount, conversation.lowest_offered_price)
    break_even = _current_break_even(conversation)
    final_amount, was_floor_clamped = clamp_to_break_even(ceiling_amount, break_even)
    was_capped = was_ceiling_clamped or was_floor_clamped
    if was_capped:
        logger.info(
            "full_script_offer_amount_capped conversation_id={} requested={} actual={} "
            "ceiling_clamped={} floor_clamped={}",
            conversation.id, amount, final_amount, was_ceiling_clamped, was_floor_clamped,
        )
    _note_offered_price(conversation, final_amount)
    await conversation.save()

    return {"amount_to_state": final_amount, "was_capped": was_capped}


def clamp_to_break_even(amount: float, break_even: float | None) -> tuple[float, bool]:
    """Never let a charged amount fall below the break-even floor.

    Returns ``(clamped_amount, was_clamped)``. This is deliberately the one
    numeric enforcement full-script mode still does in code -- see this
    module's own docstring. ``break_even is None`` (a quote whose response
    didn't carry one) is a no-op, same as the pre-migration pipeline's
    behaviour when a product hasn't configured break-even at all.
    """
    if break_even is None:
        return amount, False
    if amount < break_even:
        return break_even, True
    return amount, False


def clamp_to_lowest_offered(amount: float, lowest_offered: float | None) -> tuple[float, bool]:
    """Never let a charged amount EXCEED a price already offered earlier in
    this conversation's current negotiation -- "an offer never increases"
    (see CLAUDE.md's negotiation-offer-invariant section, and the old
    pipeline's ``negotiation_service._enforce_offer_invariant`` /
    ``Conversation.lowest_offered_price``, reused here unchanged).

    A live transcript showed the model correctly hold at break-even (AED
    600) on a below-floor budget, then -- on further pushback -- invent a
    NEW, HIGHER number (AED 850) instead of either re-asserting 600 or
    ending the negotiation. The client was then charged MORE after pushing
    back, which is backwards. ``lowest_offered is None`` (no offer has been
    made yet, or this is a fresh quote) is a no-op.
    """
    if lowest_offered is None:
        return amount, False
    if amount > lowest_offered:
        return lowest_offered, True
    return amount, False


def _note_offered_price(conversation: Conversation, amount: float) -> None:
    """Ratchet ``Conversation.lowest_offered_price`` DOWN only -- the
    running floor for :func:`clamp_to_lowest_offered`. Never raises it: a
    later, higher amount must still be capped against an earlier, lower
    one.

    Also invalidates a STALE, already-issued payment link when the
    negotiated price moves to a genuinely different figure. Engine Room's
    2026-08-07 report, confirmed conclusively on their own side (two
    consecutive bot messages carried the byte-identical link URL while
    the stated price/total changed both times, and neither new figure
    corresponded to any link Engine Room had actually created that
    session): the model does not call ``create_payment_link`` again when
    the agreed price changes -- it reuses the existing URL and rewrites
    the surrounding prose with new, sometimes-fabricated figures instead.
    That is indistinguishable from a bait-and-switch on the client's
    side, and no prompt rule fixed it on Engine Room's side either. This
    closes it BY CONSTRUCTION rather than trying to catch every way the
    model might restate a stale price in prose: once the negotiated price
    has moved, the OLD link is cleared outright, so there is nothing left
    to reuse or restate -- the model has no choice but to call
    ``create_payment_link`` again to produce a real one for the new
    price. Guarded on the amounts genuinely DIFFERING (a repeated
    identical price is not stale) and runs BEFORE
    ``execute_payment_link``/``execute_confirm_instalment_plan`` overwrite
    these same fields with the fresh mint's own values, so a legitimate
    same-call re-mint is unaffected -- this only ever fires for a link
    that predates the price that just changed.
    """
    current = conversation.lowest_offered_price
    if current is None or amount < current:
        conversation.lowest_offered_price = amount
        if (
            conversation.payment_link
            and conversation.payment_link_amount is not None
            and abs(conversation.payment_link_amount - amount) > 0.005
        ):
            logger.warning(
                "full_script_stale_payment_link_invalidated conversation_id={} "
                "old_amount={} new_amount={}",
                conversation.id, conversation.payment_link_amount, amount,
            )
            conversation.payment_link = None
            conversation.payment_link_amount = None
            conversation.payment_link_issued_at = None
            conversation.vat_amount = None
            conversation.transaction_fee_amount = None
            conversation.gross_amount = None


_CURRENCY_AMOUNT_RE = re.compile(
    r"(?:AED|USD|GBP|EUR|SAR|PKR|CAD|AUD|INR|\$|€|£)\s*([\d,]+(?:\.\d+)?)",
    re.IGNORECASE,
)


def track_lowest_stated_price(conversation: Conversation, text: str) -> None:
    """Passive safety net, called on every composed reply regardless of
    whether a tool was called: scan for currency-prefixed numbers and
    ratchet ``lowest_offered_price`` down to the smallest one found that
    plausibly IS a negotiation offer for the CURRENT quote.

    Exists because live testing showed, repeatedly -- with an explicit
    system-prompt rule, a dedicated ``check_offer_amount`` tool, AND the
    stronger ``gpt-4o`` model -- the model still sometimes states a new
    negotiation price without calling that tool first, so
    ``lowest_offered_price`` never saw the real intermediate offers and a
    later payment-link call couldn't catch a price that had drifted back
    up (a live transcript: correctly held at break-even AED 550, then on
    further pushback stated AED 750 with no tool call at all, and the
    payment link was minted for 750 uncaught).

    Deliberately conservative to avoid corrupting the ceiling from an
    unrelated number (a VAT/fee sub-amount, a word count): only currency-
    prefixed numbers within THIS quote's own [break_even, opening_price]
    range are considered a candidate offer; the reply's smaller sub-total
    components (VAT, fee) fall outside that range and are ignored. Never
    RAISES the ceiling, never rewrites the text -- it only protects
    whichever LATER turn actually mints a payment link/instalment plan.
    No-op until a real quote exists (so early small talk can't set a
    phantom ceiling) or when the quote carries no break_even/opening_price
    to range-check against.
    """
    if not text or not conversation.last_quoted_price:
        return
    quote = conversation.last_quoted_price
    opening = quote.get("opening_price")
    break_even = quote.get("break_even_cost")
    if opening is None or break_even is None:
        return
    matches = _CURRENCY_AMOUNT_RE.findall(text)
    if not matches:
        return
    try:
        values = [float(m.replace(",", "")) for m in matches]
    except ValueError:
        return
    in_range = [v for v in values if break_even <= v <= opening]
    # The client's OWN figure, quoted back to them, is not an offer the bot
    # made. Live: the client said "i can only pay 600", the reply said
    # "While I can't match AED 600 just yet, I can bring this down to AED
    # 800" -- a refusal of 600 and an offer of 800 -- and this function read
    # the 600 as the bot's own lowest stated price. `lowest_offered_price`
    # dropped to 600, so the very next round's rung was computed as the one
    # BELOW their budget (`standing=600.0 using_ladder_rung=560.0`, logged)
    # and the bot offered 560 to a client who had just said they would pay
    # 600. Acknowledging a number must never cost 40 dirhams. When their
    # budget is genuinely ACCEPTED the acceptance path calls
    # `_note_offered_price` itself, so nothing legitimate is lost here.
    budget = conversation.client_stated_budget
    if budget is not None:
        in_range = [v for v in in_range if round(v, 2) != round(float(budget), 2)]
    if not in_range:
        return
    _note_offered_price(conversation, min(in_range))


_CONFIRM_BELOW_FLOOR_RE = re.compile(
    r"\b(?:confirm|accept|agree(?:\s+to)?|proceed\s+(?:with|at)|(?:can|could|"
    r"will)\s+work\s+with|"
    r"offer(?:ing)?\s+(?:you\s+)?(?:a\s+)?(?:revised|final|special|new|reduced)?\s*"
    r"(?:rate|price|discount|reduction|offer)\s*(?:at|of|to|for)?|"
    r"(?:i(?:'ll|\s+will)|let'?s)\s+do\s+(?:it|this)\s+(?:at|for)|"
    r"(?:i(?:'ll|\s+will)|let'?s)\s+go\s+with|"
    r"(?:i\s+can|i(?:'ll|\s+will)|let'?s|let\s+me)\s+bring\s+(?:this|it|the\s+price)\s+down\s+to|"
    r"here(?:'s|\s+is)\s+(?:your\s+)?(?:secure\s+)?(?:payment\s+)?(?:price|link)\s+"
    r"(?:for|at|of))\s+"
    r"(?:AED|USD|GBP|EUR|SAR|PKR|CAD|AUD|INR|\$|€|£)?\s*([\d,]+(?:\.\d+)?)",
    re.IGNORECASE,
)

# A negated agreement verb ("I cannot ACCEPT AED 200") is describing what's
# being REJECTED, not what's being offered -- must not be touched, or "I
# cannot accept AED 200" (correct as written) becomes "I cannot accept AED
# 550" (backwards: now falsely rejecting the bot's own real floor). Checked
# in a short window immediately before the matched verb, the same
# clause-bounded-negation shape `negotiation_service._is_negated` already
# uses elsewhere in this codebase.
_NEGATION_BEFORE_RE = re.compile(r"\b(?:cannot|can't|will\s+not|won't|unable\s+to|not)\s*$", re.IGNORECASE)


def repair_offer_out_of_bounds(conversation: Conversation, text: str) -> str:
    """Rewrite a stated price that falls OUTSIDE the bounds this quote is
    allowed to move within -- below break_even (the floor) OR above
    ``lowest_offered_price`` (the ceiling: an offer must never increase
    once a lower one has been stated). Two live bugs, same shape and same
    fix:
    - "Let me confirm AED 200 and proceed" when break_even is 550 (floor)
      -- the single most-repeated failure found in live testing this
      session, on both gpt-4o and gpt-4o-mini, surviving two rounds of
      system-prompt reinforcement of "never agree below break-even".
    - "I can offer a revised rate at AED 900" AFTER the conversation had
      already come down to AED 550 -- observed after the client said
      goodbye and then re-engaged with a fresh objection. Reproducing this
      live confirmed ``Conversation.lowest_offered_price`` stayed correctly
      at 550 throughout (the ceiling-tracking mechanism itself is sound);
      this is pure text-generation drift, the model reverting to
      describing the ORIGINAL opening price as a "revised" offer, so the
      fix is the same shape as the floor case: catch the phrasing, rewrite
      the number.

    `execute_payment_link`'s own clamp always protects the actual CHARGE
    regardless of either bug; this repairs the PRECEDING message so the
    client is never told a wrong number in the first place.

    Deliberately anchored to an agreement/offer VERB immediately followed
    by the amount -- NOT a blind scan for any out-of-range number (which
    would also match a legitimate VAT/fee sub-amount like "AED 27.5 VAT"
    on the floor side, and would incorrectly touch a correct GROSS total
    like "AED 599.50" on the ceiling side, since gross is legitimately
    above the net ceiling). Reuses
    `negotiation_service._rewrite_offer_in_text` for the actual
    substitution, which preserves the matched token's own comma/decimal
    style. No-op when no such phrase is found, the amount is already
    within bounds, or there is no cached quote to check against.
    """
    if not text or not conversation.last_quoted_price:
        return text
    # The EFFECTIVE floor, not the raw break-even. Once a below-floor
    # concession has been accepted and invoiced, that figure IS this
    # order's floor -- `_walk_away_budget_floor` is the same authority the
    # payment tools charge against, so display and charge cannot diverge.
    # Live: rescued at AED 3,300 against a 3,800 break-even and a link
    # minted for it, and this guard -- still reading 3,800 raw -- rewrote
    # every later mention back UP to 3,800, including the bot's own correct
    # "AED 3,300" in the very message that closed the deal. The client, who
    # had already been invoiced 3,300, was then repeatedly told 3,800.
    break_even = _walk_away_budget_floor(
        conversation, _current_break_even(conversation)
    )
    ceiling = conversation.lowest_offered_price
    # A floor above the ceiling is not a band, it is a contradiction, and
    # resolving it towards the floor is what produced an offer INCREASE --
    # the exact move the ceiling exists to forbid. The ceiling wins: it is
    # a number the client has already been given, and raising a price
    # already offered is worse than holding one slightly too low. Logged
    # as `floor=3800.0 ceiling=3300.0` on the transcript above.
    if break_even is not None and ceiling is not None and break_even > ceiling:
        logger.warning(
            "full_script_floor_above_ceiling conversation_id={} floor={} ceiling={} "
            "-- honouring the already-offered ceiling",
            conversation.id, break_even, ceiling,
        )
        break_even = ceiling
    for match in _CONFIRM_BELOW_FLOOR_RE.finditer(text):
        preceding = text[max(0, match.start() - 20) : match.start()]
        if _NEGATION_BEFORE_RE.search(preceding):
            continue
        try:
            value = float(match.group(1).replace(",", ""))
        except ValueError:
            continue
        target: float | None = None
        if break_even is not None and value < break_even:
            target = break_even
        elif ceiling is not None and value > ceiling:
            target = ceiling
        if target is None:
            continue
        logger.warning(
            "full_script_offer_out_of_bounds_repaired conversation_id={} stated={} target={} "
            "floor={} ceiling={}",
            conversation.id, value, target, break_even, ceiling,
        )
        return negotiation_service._rewrite_offer_in_text(text, value, target)
    return text


_ZERO_PRICE_RE = re.compile(
    r"(?:AED|USD|GBP|EUR|SAR|PKR|CAD|AUD|INR|\$|€|£)\s*0+(?:\.0+)?(?!\d)",
    re.IGNORECASE,
)


def repair_zero_price_quote(
    conversation: Conversation, text: str, *, customer_config: CustomerConfig | None = None
) -> str:
    """Rewrite a reply that states a literal zero price (e.g. "AED 0.00")
    while a real, positive quote is already cached for this conversation.

    Live transcript: the pricing lookup tool had already succeeded and
    cached a real quote for this task (opening_price=900, break_even_cost=
    500, a genuine catalogue row for a semester-priced university) --
    verified directly in the stored ``Conversation`` record -- yet the
    model's own reply told the client "the price ... is AED 0.00". No
    catalogue row in this system is ever priced at exactly zero
    (``opening_price``/``break_even_cost`` both come from a real pricing
    rule; a RATE defaulting to 0.0, like an unconfigured VAT percentage, is
    not a price), so a literal zero stated alongside a real, positive
    cached quote has no legitimate case to protect against -- unlike
    :func:`repair_offer_out_of_bounds` (anchored to an agreement/offer verb
    specifically to avoid mis-firing on an unrelated in-range number) this
    needs no such anchor: zero is never a valid price whatever the
    surrounding phrasing, so any zero-price statement made while a real
    quote exists is corrected.
    """
    if not text or not conversation.last_quoted_price:
        return text
    if not _ZERO_PRICE_RE.search(text):
        return text
    quote = conversation.last_quoted_price if isinstance(conversation.last_quoted_price, dict) else {}
    price = conversation.lowest_offered_price
    if price is None:
        price = quote.get("opening_price")
    if not price:
        return text
    currency = quote.get("currency") or getattr(customer_config, "default_currency", None)
    logger.warning(
        "full_script_zero_price_quote_repaired conversation_id={} corrected={}",
        conversation.id, price,
    )
    return (
        f"Our price for this is {negotiation_service.format_money(price, currency)}. "
        "Would you like to proceed with this?"
    )


def repair_payment_amount_statement(
    conversation: Conversation,
    text: str,
    *,
    gross_amount: float,
    net_amount: float,
) -> str:
    """Rewrite a payment-link/instalment-confirmation reply that states a
    currency figure other than the amount the money actually moved for.

    Live transcript: a client's stated budget (AED 100) was well below the
    client's actual standing offer, so ``execute_payment_link``'s own
    ``_verified_charge_amount`` silently repaired the charge UP to AED 800
    before the link was minted (confirmed directly against the persisted
    ``Conversation``: ``payment_link_amount=800.0``, ``gross_amount=872.0``
    -- the money was never at risk). But that repair happened before the
    ceiling/floor clamp booleans were computed and was not folded into
    ``was_clamped``, so the tool result carried no reinforcement note --
    the model simply stated the AED 100 it had already decided on before
    the tool ever ran. That gap is fixed at the source now (see
    ``execute_payment_link``/``execute_preview_instalment_plan``), but a
    written reinforcement is still only a nudge, not a guarantee -- the
    same lesson this module has already learned for payment links
    (``redact_fabricated_payment_link``) and identifiers
    (``repair_identifier_casing``), just not yet applied to the amount
    itself. This is the code-level check: any currency figure in the reply
    that matches neither the real gross nor net amount is corrected in
    place to the gross amount (what the client is actually told to pay),
    preserving the surrounding text via
    ``negotiation_service._rewrite_offer_in_text``.
    """
    if not text:
        return text
    known = {round(gross_amount, 2), round(net_amount, 2)}
    for match in _CURRENCY_AMOUNT_RE.finditer(text):
        try:
            value = float(match.group(1).replace(",", ""))
        except ValueError:
            continue
        if round(value, 2) in known:
            continue
        logger.warning(
            "full_script_payment_amount_statement_repaired conversation_id={} "
            "stated={} actual_gross={} actual_net={}",
            conversation.id, value, gross_amount, net_amount,
        )
        return negotiation_service._rewrite_offer_in_text(text, value, gross_amount)
    return text


_BUDGET_REASK_RE = re.compile(
    r"\bwhat(?:'s|\s+is)?\s+(?:your\s+)?budget\b|"
    r"\b(?:share|tell\s+me|confirm|let\s+me\s+know)\b[^.!?]{0,20}\bbudget\b|"
    r"\bbudget\s+(?:you(?:'re|\s+are)?\s+working\s+with|you\s+have)\b",
    re.IGNORECASE,
)


def redact_budget_reask(conversation: Conversation, text: str) -> str:
    """Rewrite a reply that asks the client to state their budget when they
    already have, on file, earlier in this same order's negotiation.

    Live transcript: the client stated "my budget is only 1200" twice,
    `execute_pricing_lookup`'s sibling reinforcement (`[Budget already on
    file]`, injected into the system prompt on every later turn once
    `Conversation.client_stated_budget` is set) was verifiably present --
    confirmed directly, the field held ``1200.0`` at the exact turn this
    fired -- and the model asked "Could you share what budget you are
    working with?" anyway. The prose reinforcement alone was not enough,
    the same lesson as every other redaction in this module: a written
    instruction is a nudge, not a guarantee, so the reply itself is
    checked and repaired when it contradicts state the code already knows
    to be true.

    Deliberately does not invent a new price -- only strips the re-ask and
    replaces it with an honest acknowledgement of the number already on
    file, letting the model's NEXT reply (now with the reinforcement
    firing again unchanged) decide what to actually offer.
    """
    if not text or conversation.client_stated_budget is None:
        return text
    if not _BUDGET_REASK_RE.search(text):
        return text
    logger.warning(
        "full_script_budget_reask_redacted conversation_id={} known_budget={}",
        conversation.id, conversation.client_stated_budget,
    )
    quote = conversation.last_quoted_price if isinstance(conversation.last_quoted_price, dict) else {}
    currency = quote.get("currency")
    budget_text = negotiation_service.format_money(conversation.client_stated_budget, currency)
    return f"You already mentioned your budget is {budget_text} -- let me see what I can do within that."


_PRICE_STATEMENT_RE = re.compile(
    r"(?:AED|USD|GBP|EUR|SAR|PKR|CAD|AUD|INR|\$|€|£)\s*[\d,]+(?:\.\d+)?",
    re.IGNORECASE,
)


def redact_unverified_price_quote(conversation: Conversation, text: str) -> str:
    """Replace a reply that states a currency figure for what reads as a NEW
    task, when NO pricing-lookup tool call happened this turn -- a pure
    fabrication, not a genuine reuse of an already-cached price.

    Live, verified directly against the real backend, deep into a long
    multi-order conversation: told (per `[Pricing status]`/`[New task
    detected this turn]`) it must call the pricing tool again for a
    different task, the model instead simply restated "AED 900" -- the
    SAME figure a DIFFERENT, EARLIER task in this conversation happened to
    share -- with no `get_pricing_quote` call anywhere in the turn's logs.
    Because no tool ran, `execute_pricing_lookup`'s own new-order-cycle
    reset never got a chance to fire either: `pending_order_task` stayed
    on the PREVIOUS (already-paid) order, and that order's payment link/
    instalment-claim state survived onto the new one -- the very next
    payment webhook reported `already_confirmed` against the WRONG,
    previous order's id, silently losing the new order's payment
    attribution entirely. Both prompt reinforcements had already told the
    model exactly what to do and were ignored; this is the same "prose
    alone isn't enough" lesson as `redact_pricing_ladder_disclosure`/
    `redact_fabricated_payment_link`, applied one step earlier -- to the
    QUOTE itself, before any downstream state ever gets a chance to be
    built on top of a number nothing computed.

    The caller gates this on the deterministic, code-verified conditions
    (no pricing tool called this round AND the message reads as naming a
    new task) -- this function only does the text-level detection and
    redaction once those hold, so it never touches an ordinary reply that
    legitimately restates an already-verified price.
    """
    if not text:
        return text
    if not _PRICE_STATEMENT_RE.search(text):
        return text
    logger.warning(
        "full_script_unverified_price_quote_redacted conversation_id={}",
        getattr(conversation, "id", None),
    )
    return "One moment — let me check the exact pricing for that and get right back to you."


_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)

# A URL that is offering to take money, by its own shape. Deliberately
# broad on payment vocabulary and silent about everything else, so an
# ordinary link (the company website in the trust-objection answer, a
# university portal, a reference the client asked for) is not treated as a
# fabricated payment link.
_PAYMENT_URL_RE = re.compile(
    r"/pay(?:ment|ments|now)?\b|/checkout\b|/invoice|/billing|/order/[\w-]+/pay|"
    r"\bstripe\.com\b|\bcheckout\.|\bpay\.\w",
    re.IGNORECASE,
)

# Wording that means this reply is handing over a way to pay. Any unknown
# URL in such a reply is suspect regardless of its shape -- that is exactly
# how a fabricated link reaches a client.
_PAYMENT_INTENT_RE = re.compile(
    r"\bpayment\s+link\b|\bpay(?:ment)?\s+(?:here|now|via|through|using)\b|"
    r"\bsecure\s+link\b|\bcomplete\s+(?:your\s+)?payment\b|"
    r"\b(?:here|this)\s+is\s+your\s+(?:secure\s+)?(?:payment\s+)?link\b|"
    r"\bproceed\s+with\s+(?:the\s+)?payment\b|\bcheckout\b",
    re.IGNORECASE,
)


def redact_fabricated_payment_link(conversation: Conversation, text: str) -> str:
    """Replace a URL the model stated that is NOT the conversation's actual
    stored ``payment_link``, case-insensitively -- it is either a pure
    fabrication or a STALE link left over from a PREVIOUS order in this
    same conversation, never a legitimate one.

    `outbound_guard.repair_payment_link` already fixes case/formatting
    drift on a link that DOES match the stored one; its own docstring
    explicitly leaves a genuinely unrelated URL alone, calling it "a
    different problem, caught by the 'never state a fact you weren't given'
    rule" -- i.e. a prompt-only rule, with nothing in code backing it up.
    Live transcript this closes: after the new-order-cycle reset correctly
    cleared `payment_link` to `None` for a THIRD order in one conversation,
    the client said "yes" to proceed with payment -- the model never
    actually called `create_payment_link` this turn (no tool-call round
    for it in the logs) and instead composed a reply containing ORDER 1's
    original link, already paid and stale, re-typed with randomised
    capitalisation. Sending a client to pay via a stale, already-used link
    for a brand new order is silently worse than saying nothing: `repair_
    payment_link` alone rewrote the casing to match... nothing, since
    `conversation.payment_link` was `None` at the time, so the mangled
    stale link reached the client completely unguarded.

    Degrades to an honest "let me get that ready" holding line rather than
    inventing a link of its own -- silence-shaped, not a fabricated fact.
    """
    if not text:
        return text
    stored = (conversation.payment_link or "").strip()
    canonical = stored.rstrip("/").lower()

    def _clean(url: str) -> str:
        cleaned = url
        while cleaned and cleaned[-1] in ".,;:!?)\"'":
            cleaned = cleaned[:-1]
        return cleaned

    def _is_stored_link(url: str) -> bool:
        return bool(canonical) and _clean(url).rstrip("/").lower() == canonical

    # NOT every URL is a payment link. This used to redact any URL that
    # wasn't the stored one and replace the WHOLE reply with the stall line
    # below -- so the moment the script gained a trust-objection answer
    # carrying the business's own website, every such reply was wiped, the
    # post-redaction stall retry fired, and the conversation jammed on "One
    # moment — let me get that payment link ready for you." for every
    # message after it (live: `bad_url_count=1`, the URL being the company
    # site). A fabricated PAYMENT link is the thing worth destroying a reply
    # over; an ordinary link is not.
    payment_context = bool(_PAYMENT_INTENT_RE.search(text))

    def _is_suspect(url: str) -> bool:
        if _is_stored_link(url):
            return False
        # Payment-shaped on its own terms, or any unknown URL offered in a
        # reply that is talking about paying -- which is exactly how a
        # fabricated link reaches a client.
        return bool(_PAYMENT_URL_RE.search(_clean(url))) or payment_context

    matches = _URL_RE.findall(text)
    bad = [m for m in matches if _is_suspect(m)]
    if not bad:
        return text

    # When a real link IS on file, a wrong payment URL is almost always the
    # PREVIOUS one for this same conversation -- the model repeating a link
    # it remembers after a re-negotiation minted a new one. The stored link
    # is authoritative and is the only valid link there is, so correcting
    # the URL serves the client far better than deleting the whole reply:
    # live, that deletion turned a normal "here is your updated link" turn
    # into the stall line, and the retry loop then repeated it to every
    # following message. Destroying the reply stays the answer only when
    # there is no stored link to correct it to.
    if stored:
        corrected = text
        for url in bad:
            corrected = corrected.replace(url, stored)
        logger.warning(
            "full_script_stale_payment_link_corrected conversation_id={} "
            "replaced={} with_stored_link",
            conversation.id, len(bad),
        )
        return corrected
    logger.warning(
        "full_script_fabricated_payment_link_redacted conversation_id={} "
        "stored_link_present={} bad_url_count={}",
        conversation.id, bool(stored), len(bad),
    )
    return "One moment — let me get that payment link ready for you."


# Internal tool-field/stage labels -- exactly the six names
# `PRICING_TOOL_SCHEMA`'s own docstring gives the pricing lookup's return
# values (Opening Quote/Second Offer/Fixed Cost/1st Discount/2nd Discount/
# Break-Even) plus generic ordinal-stage phrasing ("third offer"). An
# ordinary conversational reply essentially never uses this exact
# tool-field vocabulary -- a live transcript showed the model, asked "show
# all pricing of this", relay the pricing lookup's raw six values straight
# back to the client as a labelled list, INCLUDING "Break-Even Price: AED
# 550" -- handing over the negotiating floor outright, the single most
# damaging thing this bot could ever say (every later objection in that
# negotiation has nothing left to hold, since the client now knows the
# true minimum). `break-even`/`break even` is redaction-worthy on its OWN
# (there is no legitimate reason to ever say that word to a client); the
# other labels only trigger together, 2+ of them, since a single natural
# "as a special second offer, I can do AED 800" sentence legitimately uses
# one of these words without dumping the ladder.
_BREAK_EVEN_LABEL_RE = re.compile(r"\bbreak[- ]?even\b", re.IGNORECASE)
_LADDER_STAGE_LABEL_RE = re.compile(
    r"\b(?:second|third|fourth|fifth)\s+offer\b|\bfixed\s+cost\b|"
    r"\b(?:1st|first)\s+discount\b|\b(?:2nd|second)\s+discount\b|"
    r"\bopening\s+(?:quote|price)\s*[:\-]",
    re.IGNORECASE,
)


def redact_pricing_ladder_disclosure(
    conversation: Conversation, text: str, *, customer_config: CustomerConfig | None = None
) -> str:
    """Replace a reply that leaked the internal negotiation ladder/floor
    with a single, safe restatement of the current price -- never the
    text the model actually composed. See the module comment above for why
    this exists and what triggers it.

    The safe restatement never uses ``break_even``: it prefers
    ``Conversation.lowest_offered_price`` (the lowest price genuinely
    stated to the client so far, tracked by :func:`track_lowest_stated_price`
    and every offer-issuing tool) and falls back to the quote's own opening
    price -- never the floor -- when nothing has been offered yet. Runs
    BEFORE :func:`track_lowest_stated_price` in the caller so the leaked
    text's own numbers (which could include a gross total inside the
    [break_even, opening_price] range that function scans) never reach the
    ceiling-tracking logic at all.
    """
    if not text:
        return text
    has_break_even_label = bool(_BREAK_EVEN_LABEL_RE.search(text))
    stage_label_hits = len(_LADDER_STAGE_LABEL_RE.findall(text))
    if not has_break_even_label and stage_label_hits < 2:
        return text

    quote = conversation.last_quoted_price if isinstance(conversation.last_quoted_price, dict) else {}
    price = conversation.lowest_offered_price
    if price is None:
        price = quote.get("opening_price")
    # Engine Room's real `/pricing/calculate` response carries no `currency`
    # key at all (verified live -- every field present except this one), so
    # `quote.get("currency")` is always `None` against the real backend and
    # `format_money` would fall back to "$" -- wrong for every deployment
    # whose actual currency isn't USD (this one prices in AED, per the Full
    # Script's own hardcoded wording). `CustomerConfig.default_currency` is
    # the configured, non-hardcoded source of truth for exactly this gap.
    currency = quote.get("currency") or getattr(customer_config, "default_currency", None)

    logger.warning(
        "full_script_ladder_disclosure_redacted conversation_id={} "
        "break_even_label={} stage_label_hits={}",
        conversation.id, has_break_even_label, stage_label_hits,
    )

    if price is None:
        return "Let me get you the exact price for this — one moment."
    return (
        f"Our price for this is {negotiation_service.format_money(price, currency)}. "
        "Would you like to proceed with this?"
    )
