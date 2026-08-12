"""Full-script mode conversation turn (see ``FULL_SCRIPT_MIGRATION_PLAN.md``).

Entered from ``bot/engine.py::process_message`` only when
``CustomerConfig.full_script_mode`` is True. Replaces the entire
``support_pipeline``/``negotiation_service`` stage machine for that bot:
the generic ``system_prompt.CORE_SYSTEM_PROMPT`` plus the bot's fetched
Full Script are the sole source of persona/negotiation/pricing-policy/
escalation behavior. Yields plain text chunks under the exact same
contract ``process_message`` already does -- ``bot/handler.py`` consumes
both identically and doesn't know which path ran.

Pricing, payment-link, instalment preview/confirm, and escalation are all
wired as tool calls (``bot/full_script_tools.py``) -- a full-script-mode
conversation can go from enquiry through quote, negotiation, payment, and
(if needed) human hand-over entirely off the fetched script, with no
separate order-creation tool: order creation happens at payment
confirmation via the existing webhook path
(``order_fulfillment_service.confirm_payment_and_create_order``), which
runs outside conversation generation and is unaffected by which reply path
produced the agreement.
"""
from __future__ import annotations

import re
import uuid
from datetime import date, datetime, timezone
from typing import Any, AsyncGenerator

from loguru import logger

from app.bot import full_script_tools
from app.bot import messages as bot_messages
from app.bot.engine import LLMUnavailableError, _merge_tool_call, _stream_chat_with_retry
from app.bot.full_script_tools import (
    ADVANCE_NEGOTIATION_TOOL_SCHEMA,
    CHECK_OFFER_TOOL_SCHEMA,
    CHECK_ORDER_STATUS_TOOL_SCHEMA,
    CHECK_PAYMENT_STATUS_TOOL_SCHEMA,
    CONFIRM_INSTALMENT_TOOL_SCHEMA,
    ESCALATE_TOOL_SCHEMA,
    MATCH_SUPPORT_SCENARIO_TOOL_SCHEMA,
    PAYMENT_LINK_TOOL_SCHEMA,
    PREVIEW_INSTALMENT_TOOL_SCHEMA,
    PRICING_TOOL_SCHEMA,
    RECORD_CLIENT_DETAILS_TOOL_SCHEMA,
    TOOL_NAME_ADVANCE_NEGOTIATION,
    TOOL_NAME_CHECK_OFFER_AMOUNT,
    TOOL_NAME_CHECK_ORDER_STATUS,
    TOOL_NAME_CHECK_PAYMENT_STATUS,
    TOOL_NAME_CONFIRM_INSTALMENT_PLAN,
    TOOL_NAME_CREATE_PAYMENT_LINK,
    TOOL_NAME_ESCALATE_TO_HUMAN,
    TOOL_NAME_GET_PRICING_QUOTE,
    TOOL_NAME_MATCH_SUPPORT_SCENARIO,
    TOOL_NAME_PREVIEW_INSTALMENT_PLAN,
    TOOL_NAME_RECORD_CLIENT_DETAILS,
    execute_advance_negotiation,
    execute_check_offer_amount,
    execute_check_order_status,
    execute_check_payment_status,
    execute_confirm_instalment_plan,
    execute_escalate_to_human,
    execute_match_support_scenario,
    execute_payment_link,
    execute_preview_instalment_plan,
    execute_pricing_lookup,
    execute_record_client_details,
    _client_region_for,
    _reset_settled_order_state_for_new_cycle,
    is_urgent_order,
    redact_budget_reask,
    redact_fabricated_payment_link,
    redact_pricing_ladder_disclosure,
    redact_unverified_price_quote,
    repair_offer_out_of_bounds,
    repair_payment_amount_statement,
    repair_price_to_ladder,
    repair_stated_total,
    repair_zero_price_quote,
    track_lowest_stated_price,
)
from app.bot.provider import create_provider
from app.bot.system_prompt import CORE_SYSTEM_PROMPT
from app.mongo.documents.ai_config import AIConfig
from app.mongo.documents.conversation import Conversation
from app.mongo.documents.customer import CustomerConfig
from app.mongo.documents.message import Message
from app.services.crm_client import CrmClient, CrmClientError
from app.services import (
    conversation_state,
    escalation_service,
    full_script_service,
    language_detector,
    memory_service,
    mode_detector,
    negotiation_service,
    outbound_guard,
)

_TOOL_DISPATCH = {
    TOOL_NAME_GET_PRICING_QUOTE: execute_pricing_lookup,
    TOOL_NAME_CREATE_PAYMENT_LINK: execute_payment_link,
    TOOL_NAME_PREVIEW_INSTALMENT_PLAN: execute_preview_instalment_plan,
    TOOL_NAME_CONFIRM_INSTALMENT_PLAN: execute_confirm_instalment_plan,
    TOOL_NAME_ESCALATE_TO_HUMAN: execute_escalate_to_human,
    TOOL_NAME_ADVANCE_NEGOTIATION: execute_advance_negotiation,
    TOOL_NAME_CHECK_OFFER_AMOUNT: execute_check_offer_amount,
    TOOL_NAME_CHECK_PAYMENT_STATUS: execute_check_payment_status,
    TOOL_NAME_CHECK_ORDER_STATUS: execute_check_order_status,
    TOOL_NAME_MATCH_SUPPORT_SCENARIO: execute_match_support_scenario,
    TOOL_NAME_RECORD_CLIENT_DETAILS: execute_record_client_details,
}

# A tool-call round is one provider round-trip; each round can itself
# contain several tool calls (e.g. two pricing lookups for two tasks
# mentioned in one message). Capped so a misbehaving model can't loop
# forever -- degrades to an honest holding sentence instead (see the
# bottom of this function).
_MAX_TOOL_ROUNDS = 4

# A reply that DEFERS ("let me check", "one moment", "get back to you")
# rather than actually answering -- see the stall-detection block below in
# `process_full_script_turn` for the live incident this exists to catch,
# and the live incident (a completely healthy 5-message intake) that
# proved a purely structural check without this text signal was too
# broad. Deliberately generic wording, not tied to any business's
# vocabulary -- these are English filler phrases for "I'm not answering
# right now", the same shape regardless of what's being asked.
_STALL_PROMISE_RE = re.compile(
    r"\b(?:let\s+me\s+check|checking\s+(?:this|that|on)|i(?:'ll|\s+will)\s+check|"
    r"one\s+moment|hold\s+on|get\s+back\s+to\s+you|give\s+me\s+a\s+moment|"
    r"please\s+(?:wait|hold)|still\s+(?:working|checking|retrieving)|"
    r"shortly|momentarily|bear\s+with\s+me|i\s+need\s+a\s+moment)\b",
    re.IGNORECASE,
)

# Engine Room's 2026-08-07 negotiation-integrity report, item 2: a reply
# sent to the client with a value that was never actually filled in --
# either a currency code/symbol with nothing after it ("the price is
# AED  -- this includes...", the exact live example, the real figure
# arriving unprompted on the NEXT turn with no new information gathered in
# between -- the lookup worked, it just wasn't awaited before the reply was
# composed) or a literal template/placeholder token surviving into the
# client-facing text ("[Link will be sent once generated]", "undefined",
# "null", "NaN"). A currency code is only flagged when directly followed by
# punctuation/end-of-line with no digit in between, so "we accept AED and
# USD" (a currency NAME, not a price slot) is left alone. Markdown links
# ("[Click here](https://...)") are excluded via the negative lookahead --
# a real link's bracket is always immediately followed by "(".
_UNRESOLVED_PLACEHOLDER_RE = re.compile(
    r"\[[^\]]{1,80}\](?!\()|"
    r"\b(?:undefined|null|NaN)\b|"
    r"(?:AED|USD|GBP|EUR|SAR|PKR|CAD|AUD|INR|\$|€|£)\s*(?=[-–—,:;)\]]|$)",
    re.IGNORECASE | re.MULTILINE,
)

# Engine Room's 2026-08-07 negotiation-integrity report's walk-away rule,
# now live in this bot's Full Script: "if the client is leaving and has
# named a budget, accept it -- but only after Break-Even has been offered
# and refused." This is the DETECTOR half only -- see
# `full_script_tools._walk_away_budget_floor` for the code-verified
# exception this feeds, and its own docstring for why the other two
# conditions (a stated budget, break-even already offered) are checked
# separately rather than trusted from wording alone. Deliberately generic
# phrasing, not tied to any business's vocabulary. A bare "bye" matches
# regardless of what precedes it, which is deliberate: a live transcript
# had "if not hen bye" (a typo for "then bye") -- anchoring to the whole
# phrase would have missed it, while the standalone word does not.
_WALK_AWAY_RE = re.compile(
    r"\bbye\b|\bgoodbye\b|\bleave\s+it\b|\bnever\s*mind\b|\bforget\s+it\b|"
    r"\bi'?m\s+(?:out|done|leaving)\b|\bnot\s+interested\b|"
    r"\bi'?ll\s+(?:go|look)\s+elsewhere\b|\bi'?ll\s+find\s+(?:someone|somewhere)\s+else\b",
    re.IGNORECASE,
)

# Acceptance wording `negotiation_service.detect_price_agreement`'s own
# keyword list doesn't carry -- deliberately kept HERE rather than added
# there, because that detector is shared with the legacy pipeline where a
# looser reading of "agreed"/"done" would change routing decisions this
# module doesn't own. Live message this closes: "3800 agreed but 50/50
# installment plan OK ?" -- unmistakable acceptance, matched nothing.
# Narrow on purpose: only words that cannot mean anything but assent in a
# reply to a price. "proceed"/"confirm" are excluded -- they appear just as
# often inside a refusal ("I can't proceed at that price").
_EXTRA_AGREEMENT_RE = re.compile(
    r"\bagreed\b|\bi'?m\s+in\b|\bbook\s+it\b|\blet'?s\s+start\b|\bdone\s+deal\b",
    re.IGNORECASE,
)

# Pushback aimed at the STATUTORY/processing charges rather than at the
# price. These are pass-through amounts the business does not set and
# cannot waive, so they are not a negotiating position -- and answering
# them with a discount both loses margin for nothing and concedes a point
# that was never actually in dispute. Live: "why VAT and transaction fee?"
# read as an ordinary price objection and moved the ladder down a rung.
_FEE_OBJECTION_RE = re.compile(
    r"(?:\bvat\b|\btax(?:es)?\b|\btransaction\s+fee\b|\bprocessing\s+fee\b|"
    r"\bservice\s+charge\b|\bextra\s+charges?\b|\badditional\s+charges?\b)",
    re.IGNORECASE,
)

# Doubt about the BUSINESS -- legitimacy, reliability, whether the work
# will actually arrive. Answered with evidence, never with money: a client
# who is unsure you are real does not become sure because you got cheaper,
# and discounting an unproven service reads as exactly the desperation
# they were worried about.
# "someone else is doing it cheaper" / "I'll get it done elsewhere". The
# script answers this with its own Freelance-Alternatives stage (value and
# accountability), NOT with a discount -- matching a competitor's number on
# demand teaches the client that the price is whatever they claim someone
# else said, and there is always a cheaper someone else.
_COMPETITOR_RE = re.compile(
    r"\bfreelancer?s?\b|\bsomeone\s+else\b|\bsomebody\s+else\b|\banother\s+(?:company|"
    r"service|site|website|agency|provider|person|guy|writer|offer)\b|"
    r"\bother\s+(?:company|companies|service|services|site|sites|websites|agencies|"
    r"providers|writers|people|guys)\b|"
    r"\b(?:cheaper|less|lower)\s+(?:elsewhere|somewhere\s+else|outside)\b|"
    r"\b(?:i|we)\s+(?:can|will|'?ll|could)\s+(?:get|have|do)\s+(?:it|this)\s+"
    r"(?:done\s+)?(?:from|by|with|at)\b|"
    r"\b(?:offering|offered|quoted|charging|charges?|doing)\s+(?:me|it|this)\b|"
    r"\bi\s+(?:got|have|received)\s+(?:an?\s+)?(?:other|another|better|cheaper)\s+"
    r"(?:offer|quote|price|deal)\b",
    re.IGNORECASE,
)

_TRUST_OBJECTION_RE = re.compile(
    r"\btrust\s+(?:you|issues?|problems?)\b|\bdon'?t\s+trust\b|\bcan'?t\s+trust\b|"
    r"\b(?:are|r)\s+you\s+(?:a\s+)?(?:real|legit|genuine|scam|fake|fraud)\b|"
    r"\bis\s+(?:this|it)\s+(?:a\s+)?(?:real|legit|genuine|scam|fake|fraud)\b|"
    r"\bscam\b|\bfraud\b|\bfake\b|\brip\s*off\b|"
    r"\bhow\s+(?:do|can)\s+i\s+(?:know|be\s+sure|trust)\b|"
    r"\bwhat\s+if\s+you\s+(?:don'?t|dont|never)\s+deliver\b|"
    r"\bproof\b|\bguarantee\b|\breviews?\b|\btestimonials?\b|"
    r"\bhow\s+long\s+have\s+you\s+been\b|\breliable\b|\bcredibility\b",
    re.IGNORECASE,
)


async def process_full_script_turn(
    *,
    conversation: Conversation,
    message: Message,
    ai_config: AIConfig,
    customer_config: CustomerConfig,
    effective_text: str | None = None,
) -> AsyncGenerator[str, None]:
    # Once genuinely hand-over-escalated (not merely notify_only), the bot
    # stays silent until released -- same rule the old pipeline's
    # `route_message` gate enforces, so a full-script-mode conversation
    # doesn't keep replying over a human who has taken it. Checked BEFORE
    # any script fetch/LLM call: an escalated conversation must cost nothing
    # per turn, not just avoid saying something wrong.
    if await escalation_service.is_conversation_escalated(conversation.id) is not None:
        return

    text_for_processing = effective_text if effective_text is not None else (message.content or "")

    # New-order-cycle reset -- done ONCE, HERE, before any tool call this
    # turn, rather than inside `execute_pricing_lookup`/`execute_record_
    # client_details` individually. A live transcript exposed the race
    # those two call sites created: the model calls `record_client_details`
    # (setting the NEW order's real deadline) in one tool-call round, THEN
    # calls `get_pricing_quote` in a LATER round of the SAME turn --
    # `execute_pricing_lookup`'s own reset, seeing `payment_confirmed_at`
    # still set, fired AFTER that deadline was already correctly recorded
    # and wiped it right back out, since that function only ever restores
    # `pending_order_task`, never the deadline it doesn't own. The CRM
    # order created at payment confirmation then carried neither the old
    # nor the new deadline -- just `order_fulfillment_service`'s generic
    # today+14-days fallback. Resetting exactly once, before either tool
    # runs, removes the ordering dependency entirely: whichever tool the
    # model calls first now always sees a clean slate and (re)populates
    # only the field it is actually responsible for.
    if conversation.payment_confirmed_at is not None and mode_detector.mentions_new_service(text_for_processing):
        _reset_settled_order_state_for_new_cycle(conversation)
        await conversation.save()

    session_timeout_hours = getattr(customer_config, "session_timeout_hours", None)
    # `full_script_service.get_full_script` now reads `CustomerConfig.
    # full_script` directly (Engine Room pushes it on every customer-config
    # save -- see that module's docstring) rather than fetching over HTTP, so
    # there is no cache left to force-refresh; `session_timeout_hours` stays
    # here only because it's still used below for the memory-window load.
    try:
        script = await full_script_service.get_full_script(customer_config)
    except full_script_service.FullScriptUnavailable as exc:
        logger.error(
            "full_script_unavailable conversation_id={} product_id={}: {}",
            conversation.id, customer_config.id, exc,
        )
        yield (
            "I'm having trouble reaching my configuration right now -- "
            "please try again in a moment, or I can connect you with a "
            "team member."
        )
        return

    # Grounds the model in what's already known (task, deadline, quote/
    # negotiated price, payment state, order) so it never re-asks or
    # invents a fact -- the one piece of durable state tracking this
    # migration keeps outside the Full Script itself (§5 of the plan).
    # Computed BEFORE composing system_text so it can be placed in BOTH a
    # primacy position (immediately after the core instructions, before the
    # Full Script) and a recency position (after the Full Script, right
    # where the model is about to compose its reply) -- a live transcript
    # showed the model re-ask for university/degree/task/deadline that were
    # ALREADY listed in this exact block, positioned only at the end, after
    # the Full Script's own ~30K characters of intake-collection wording.
    # One appearance clearly wasn't enough weight against that; this is not
    # new business content, just repositioning/duplicating the same facts.
    state_block = conversation_state.build_state_context(conversation)

    # Explicit, code-sourced "today" fact -- the system prompt already
    # tells the model to resolve relative deadlines ("next month", "in 2
    # weeks") against the current date, but never actually TOLD it what
    # that date is, so it fell back to its own (wrong, apparently
    # ~2023-dated) internal sense of "today" -- a live transcript showed
    # "next month" resolve to a date almost three years in the PAST. Same
    # dual-position treatment as the state block below: this is a small,
    # unambiguous fact, but it clearly needs to be unmissable given how
    # badly wrong the guess was without it.
    today_note = (
        "[Current date] Today's date is "
        + datetime.now(timezone.utc).strftime("%A, %d %B %Y")
        + " (UTC). Resolve ANY relative deadline phrasing the client uses "
        "(\"next month\", \"in 2 weeks\", \"next Monday\", \"end of this "
        "month\", \"tomorrow\") against THIS date, never against any other "
        "date you might otherwise assume -- then record the resolved EXACT "
        "calendar date via record_client_details (deadline_iso, as "
        "YYYY-MM-DD)."
    )

    system_text = CORE_SYSTEM_PROMPT.rstrip() + "\n\n" + today_note
    if state_block:
        system_text += "\n\n" + state_block
    system_text += "\n\n## Full Script\n" + script.strip()

    system_text = system_text.rstrip() + "\n\n" + today_note

    if state_block:
        system_text = (
            system_text.rstrip()
            + "\n\n"
            + state_block
            # A live transcript showed the model told a client "I'm unable
            # to directly access or read documents" IMMEDIATELY AFTER its
            # own state block above already listed their university/degree/
            # task/deadline -- all correctly extracted from a file they'd
            # uploaded a turn earlier (`document_intake_service`, unrelated
            # to full-script mode, ran exactly as designed). The facts were
            # right there; the model reacted to the client's own words
            # ("it's in the file I sent") instead of its own context. This
            # is the same class of failure as the pricing-status
            # reinforcement below, one level more general: it doesn't
            # matter WHERE a fact above came from, only that it IS there.
            + "\n\nIf any fact above came from a file the client uploaded, "
            "you already effectively know it -- never tell the client you "
            "cannot access, open, or read their document for a detail "
            "that is already listed above. Only say you can't access a "
            "document for information that is genuinely NOT listed above."
        )

    # Explicit, code-grounded pricing-status fact -- NOT fuzzy text
    # detection, a direct read of whether a real quote is on file. A live
    # transcript showed the model state a plausible-looking price (AED
    # 1,200) with NO pricing tool call anywhere in the conversation and
    # nothing cached -- a pure fabrication. `CORE_SYSTEM_PROMPT`'s general
    # "call the tool before stating a number" rule alone did not prevent
    # this, so this is a second, per-turn, state-specific reinforcement of
    # the same rule, not new business content.
    if conversation.last_quoted_price:
        _quoted_task = getattr(conversation, "pending_order_task", None)
        _task_note = (
            f' The cached price above was for "{_quoted_task}".'
            if _quoted_task else ""
        )
        system_text = (
            system_text.rstrip()
            + "\n\n[Pricing status] A real price HAS already been looked up "
            "for this conversation (see the pricing figures above/in "
            "history) -- reuse those numbers rather than re-calling the "
            "tool, but ONLY if the client is still talking about that SAME "
            f"task.{_task_note} If they are now asking about a DIFFERENT "
            "task/order (a new order, especially after a previous one was "
            "already paid), that cached price does NOT apply -- you MUST "
            "call the pricing lookup tool again for the new task before "
            "quoting anything. Never state a number beyond what a tool "
            "actually returned."
        )
    else:
        system_text = (
            system_text.rstrip()
            + "\n\n[Pricing status] NO price has been looked up in this "
            "conversation yet. You have NOTHING to quote. You must call "
            "the pricing lookup tool before stating any price, discount, "
            "or number to the client -- any number you might otherwise "
            "produce right now would be fabricated, not real."
        )

        # Task not yet known AT ALL -- checked and reported FIRST, before
        # the profile-details note below, because it is the more
        # fundamental gap: a live transcript opened with "hi I have an
        # assignment" (a statement of intent, no subject) and the model
        # never once asked what the assignment actually was -- it asked
        # for a name/referral, then a university, then a deadline, then
        # (per the Full Script's own University-of-Europe semester-pricing
        # wording) a "package name", and finally tried pricing "business
        # ethics" (truncated, no "assignment") and "6th semester" against
        # the catalogue, neither of which exist. Every one of those
        # questions substituted for the one that was never asked. Fully
        # generic: it only checks whether `pending_order_task` was ever
        # set at all, never what it should contain.
        if not getattr(conversation, "pending_order_task", None):
            system_text = (
                system_text.rstrip()
                + "\n\n[Task not yet known] You do not yet know what the "
                "client actually wants -- `pending_order_task` is still "
                "empty, and a generic opener (\"I have an assignment\", "
                "\"I need a project\") does not count as knowing it. This "
                "question MUST be asked before you call the pricing lookup "
                "tool or quote any price -- but it does NOT jump the queue: "
                "ask it in the position the Full Script's own intake order "
                "puts it in, after whatever that order asks for first. Do "
                "not substitute a billing/programme question (e.g. \"which "
                "package?\", \"which semester?\") for actually learning "
                "what the client wants, and do not let the funnel reach a "
                "quote with this still unknown."
            )

        # No profile detail of ANY kind has been recorded yet, and no price
        # has been quoted yet either (this whole branch is pre-quote) --
        # generic, field-name-agnostic reminder to actually check the Full
        # Script's own intake instructions before pricing, rather than
        # jumping straight from task+deadline to a quote. Live transcript:
        # asked only for the task name and deadline, the model priced
        # immediately -- name, referral source, and every other intake
        # question the Full Script's Persona/Identity section asked for
        # was skipped outright, even though the pricing tool itself never
        # required any of it (a task+deadline-only lookup can still
        # resolve a real catalogue price, so nothing code-level forced the
        # question). This does not name a single field -- it points back
        # at whatever the Full Script itself defines, exactly like
        # CORE_SYSTEM_PROMPT's own intake rules already do, because
        # hardcoding a field list here would be the same mistake this
        # migration already removed once.
        if (
            not getattr(conversation, "client_attributes", None)
            and not getattr(conversation, "client_name", None)
            and not getattr(conversation, "referral_source", None)
        ):
            system_text = (
                system_text.rstrip()
                + "\n\n[No profile details recorded yet] Nothing has been "
                "recorded via record_client_details in this conversation "
                "so far -- not a name, not a referral source, nothing. "
                "Once you know what the client actually wants (see above "
                "if you don't yet), and before you quote a price, check "
                "whether the Full Script's Persona/Identity section (or "
                "its intake instructions, wherever they live in the "
                "script) asks you to collect anything about the client "
                "first. If it does, ask for those things now, one at a "
                "time, BEFORE calling the pricing lookup tool -- do not "
                "jump straight from the task/deadline to a quote just "
                "because pricing happens to "
                "be technically possible without them."
            )

    # Explicit, code-grounded region fact -- region is deterministically
    # derivable from the phone number (or an already-stated nationality) via
    # the exact same `_client_region_for` helper `execute_pricing_lookup`
    # itself calls to reach Engine Room -- so when it resolves, there is
    # nothing left for the client to tell the bot that would change it. A
    # live transcript showed the model ask "could you confirm your
    # nationality? this will help me fetch the correct pricing" for a
    # client whose phone number had already resolved cleanly to a region --
    # no pricing tool call, no region_unresolved error, just the Full
    # Script's own intake wording (whatever it lists for this business)
    # followed literally, over `CORE_SYSTEM_PROMPT`'s general "never ask
    # for an attribute the pricing lookup resolves automatically" rule.
    # Same per-turn, state-specific reinforcement pattern as the
    # pricing-status block above, for the one field that is both resolvable
    # ahead of time and already named in the prompt as something never to
    # solicit.
    _resolved_region = _client_region_for(conversation)
    if _resolved_region:
        system_text = (
            system_text.rstrip()
            + f'\n\n[Region already known] This client\'s pricing region '
            f'has already been resolved automatically ("{_resolved_region}") '
            "-- do NOT ask them for their nationality, country, or region "
            "for pricing purposes; the pricing lookup tool already uses "
            "this value on its own. Only acknowledge a nationality/"
            "location the client volunteers unprompted, never solicit it."
        )

    # Explicit, code-grounded deadline fact -- same shape and same reason
    # as the region note above. Live transcript: a client's deadline was
    # already recorded and had already been used to compute a real price
    # (visible in this exact state block, under "Deadline") -- and, mid-
    # negotiation, asked for an instalment plan, the model replied "I don't
    # have your deadline on file yet" and asked for it again. The fact was
    # never gone; the model just didn't look at its own context before
    # claiming it was missing -- the same failure this codebase already
    # fixed once for an uploaded document's extracted facts ("never tell
    # the client you cannot access a detail that is already listed above"),
    # recurring for a different field. Stating this explicitly, keyed off
    # the same field the state block itself reads, closes the gap without
    # duplicating or second-guessing what `record_client_details`/the
    # deadline-before-quoting gate already established.
    if getattr(conversation, "confirmed_deadline", None):
        system_text = (
            system_text.rstrip()
            + f'\n\n[Deadline already known] This client\'s deadline is '
            f'already on file ("{conversation.confirmed_deadline}", see '
            "the state block above) -- do NOT tell them you don't have "
            "it or ask them to confirm it again; use it directly (for an "
            "instalment preview, a recap, anything else). Only ask again "
            "if the client is explicitly changing it."
        )

    # How far away that deadline actually is, stated in days AND months.
    # Code supplies the FACT; the Full Script decides what to do at each
    # distance (its own "Deadline distance" rules) -- the same split every
    # other block here uses, so a business can change its policy by editing
    # its script rather than this file. Live transcript this closes: a DBA
    # thesis due 02/08/2028 (two years out) was offered "a 50/50 plan --
    # half now, half before the delivery deadline", describing a payment
    # schedule stretching two years, while the business's own instalment
    # plans all cap at a 12-month span. Nothing told the model how far away
    # that date was; "02/08/2028" alone reads no differently from
    # "02/08/2026" unless you do the arithmetic, which is exactly the kind
    # of thing a model does not reliably do mid-negotiation.
    _deadline_date = None
    _deadline_iso = getattr(conversation, "confirmed_deadline_iso", None)
    if _deadline_iso:
        try:
            _deadline_date = date.fromisoformat(str(_deadline_iso)[:10])
        except ValueError:
            _deadline_date = None
    if _deadline_date is not None:
        _days_away = (_deadline_date - datetime.now(timezone.utc).date()).days
        _months_away = _days_away / 30.44
        system_text = (
            system_text.rstrip()
            + f"\n\n[Deadline distance] The recorded deadline "
            f"({_deadline_date.strftime('%d/%m/%Y')}) is {_days_away} day(s) away -- "
            f"roughly {_months_away:.1f} month(s) from today. Read the Full Script's "
            "rules for a deadline this far out (urgency, whether to confirm the "
            "date, and what payment plans can actually fit) and follow them. Two "
            "things are always true regardless of how distant the date is: never "
            "describe an instalment schedule you have not previewed with the "
            "preview_instalment_plan tool, and a far-off deadline does NOT stretch "
            "a payment plan -- the plans in the Full Script's Instalment Plans "
            "section carry their own maximum span, and the tool computes the real "
            "dates within it."
        )

    # Explicit, code-grounded urgency fact -- config-driven
    # (`CustomerConfig.urgent_deadline_hours`), never a hardcoded threshold,
    # and a no-op for any product that hasn't set one. Live transcript: the
    # model offered a 50/50 instalment split mid-negotiation for an order
    # whose deadline made it urgent by this business's own configured
    # window -- `execute_preview_instalment_plan` now refuses to actually
    # build that schedule (see its own guard), but the OFFER itself is
    # plain LLM-composed negotiation text reciting the Full Script's stage
    # wording, not a tool call, so blocking the tool alone still lets the
    # client be told something untrue and then corrected a turn later.
    # `CORE_SYSTEM_PROMPT` already says a stage "marked skipped for urgent
    # orders" should be bypassed -- this makes the underlying fact
    # impossible to miss rather than depending on the Full Script's own
    # annotation being present and the model noticing it unprompted.
    if is_urgent_order(conversation, customer_config):
        system_text = (
            system_text.rstrip()
            + "\n\n[Urgent order] This order's deadline falls within this "
            "business's configured urgent-order window. Full payment ONLY "
            "applies -- do not offer, propose, or mention any instalment/"
            "split-payment plan (a '50/50' split or similar) for this "
            "order, even if the Full Script's negotiation stages include "
            "one; skip straight past that part of any stage script to the "
            "next applicable point. If the client asks for an instalment "
            "plan anyway, tell them it isn't available given how close the "
            "deadline is, and offer full payment instead."
        )

    # Explicit, code-detected NEW-TASK signal -- the `[Pricing status]`
    # block above already tells the model in prose not to reuse a cached
    # price for a different task, but a live transcript showed that alone
    # wasn't enough: after a paid order (Business Management Assignment,
    # AED 1200), the client said "I have another task - a Social Media
    # Marketing Assignment..." and the model, with NO pricing tool call
    # anywhere in that turn's logs at all, simply restated the OLD task's
    # cached AED 1200 as if it were this new task's price -- a pure
    # fabrication with no tool grounding whatsoever, worse than the
    # escalate-instead-of-quote failure this same gap also produced in
    # another transcript. `mode_detector.mentions_new_service` is a generic,
    # domain-agnostic "does this message introduce a task" detector -- used
    # here as a hard, per-turn trigger rather than relying on the model to
    # notice the task changed purely from re-reading its own history.
    if conversation.last_quoted_price and mode_detector.mentions_new_service(text_for_processing):
        system_text = (
            system_text.rstrip()
            + "\n\n[New task detected this turn] The client's message just "
            "now reads as naming a NEW or different task/order. Whatever "
            "price is cached above belongs to a PREVIOUS task and does NOT "
            "apply here, even if the client used similar wording. You MUST "
            "call the pricing lookup tool for the task named in THIS "
            "message before stating any price -- do not restate, adapt, or "
            "reuse the earlier cached figure, and do not tell the client "
            "pricing is unavailable without actually having called the "
            "tool and seen it fail."
        )

    # Explicit, code-detected budget signal -- reuses
    # `negotiation_service.detect_stated_budget`, an existing, already-
    # tested detector from the pre-migration pipeline (conservative: only
    # matches clearly budget-signposted phrasing -- "my budget is X", "I
    # can only afford X" -- never a bare number). A live transcript showed
    # the model, despite an explicit system-prompt rule, twice fail to
    # recognise a stated budget in free text: once ignoring it outright,
    # once asking the client to repeat it after they had already stated it
    # twice. This gives the model an unambiguous, code-verified signal for
    # THIS turn's message specifically, on top of (not instead of) the
    # general rule -- it does not decide how to respond, only confirms
    # whether a budget is present.
    # Currency: read from this conversation's own cached quote first (the
    # actual currency Engine Room priced in), falling back to the product's
    # configured default -- never hardcoded. A live transcript showed this
    # reinforcement literally say "AED" regardless of the business's own
    # currency (Engine Room's Generic SaaS brief item 5: "stop assuming
    # AED" -- this was the one place in this file that still did).
    _quote_currency = (
        conversation.last_quoted_price.get("currency")
        if isinstance(conversation.last_quoted_price, dict) else None
    ) or getattr(customer_config, "default_currency", None)

    # Two detectors, in order of confidence. The signposted one first (safe
    # with no context at all), then the negotiation-context counter-offer
    # reader -- which needs the standing price precisely so it can only ever
    # fire once a real quote is on the table. A live transcript's five
    # counters ("how about 2000 that is my budget brother", "i can agree on
    # 2300", "2500 is my final price", "how about 3000", "3500 final ?")
    # matched NONE of the signposted patterns, so `client_stated_budget`
    # stayed None all conversation and the Full Script's own "accept their
    # budget rather than lose the sale" rule had nothing to act on. See
    # `negotiation_service.detect_counter_offer_budget`.
    _standing_price = conversation.lowest_offered_price
    if _standing_price is None and isinstance(conversation.last_quoted_price, dict):
        _standing_price = conversation.last_quoted_price.get("opening_price")
    detected_budget = negotiation_service.detect_stated_budget(text_for_processing)
    if detected_budget is None and not conversation.payment_confirmed_at:
        detected_budget = negotiation_service.detect_counter_offer_budget(
            text_for_processing, standing_price=_standing_price
        )
    if detected_budget is not None:
        _previous_budget = conversation.client_stated_budget
        # The CURRENT budget is always the latest figure named, never the
        # first: a client who climbs 2000 -> 2500 -> 3000 is at 3000, and
        # holding their opening number against them for the rest of the
        # negotiation is what "never turn the client away" is meant to stop.
        conversation.client_stated_budget = detected_budget
        _history = list(conversation.client_budget_history or [])
        if not _history or _history[-1] != detected_budget:
            _history.append(detected_budget)
        conversation.client_budget_history = _history[-10:]
        _movement_note = ""
        if _previous_budget is not None and detected_budget != _previous_budget:
            _movement_note = (
                f" They have MOVED from "
                f"{negotiation_service.format_money(_previous_budget, _quote_currency)} to this "
                "figure -- treat this newest number as their budget from now on, and never "
                "quote an earlier, lower figure of theirs back at them."
            )
        system_text = (
            system_text.rstrip()
            + f"\n\n[Budget detected this turn] The client's message just now "
            f"states a budget of {negotiation_service.format_money(detected_budget, _quote_currency)}."
            + _movement_note
            + " Acknowledge it explicitly and respond per the STATED BUDGETS "
            "rule above -- do NOT ask them to repeat their budget or state "
            "it again; you already have it, right here."
        )
    elif conversation.client_stated_budget is not None:
        # Persistent reminder for every LATER turn, not just the one that
        # stated it -- the block above only fires when THIS turn's message
        # itself restates a number. Live transcript: the client stated a
        # budget (AED 1200) twice, the model correctly used it once, and
        # several turns later -- with no fresh number in that specific
        # message, only in conversation history -- asked "could you share
        # what budget you're working with?" again. The general "re-read the
        # last few messages" rule in CORE_SYSTEM_PROMPT alone did not
        # prevent this; this is the same per-turn, state-specific
        # reinforcement pattern already used for region/deadline/task.
        system_text = (
            system_text.rstrip()
            + f"\n\n[Budget already on file] The client already stated a "
            f"budget of {negotiation_service.format_money(conversation.client_stated_budget, _quote_currency)} "
            "earlier in this conversation. Do NOT ask them to state or "
            "repeat their budget again for this order -- use this figure "
            "directly wherever the STATED BUDGETS rule applies."
        )

    # Does THIS turn's message accept a price? Computed here rather than in
    # the per-turn signal block further down because the refusal signal
    # immediately below is its exact negation and must not drift from it.
    _agreed_signal = (
        negotiation_service.detect_price_agreement(text_for_processing) is not None
        or negotiation_service.detect_payment_link_query(text_for_processing)
        or bool(_EXTRA_AGREEMENT_RE.search(text_for_processing))
    )

    # Walk-away-with-budget detection -- per TURN (overwritten every turn,
    # never sticky), same shape as `detected_budget` above. Only the
    # DETECTOR half lives here; `execute_payment_link`/`execute_
    # preview_instalment_plan` independently verify the other conditions
    # (a stated budget on file, break-even already offered) before these
    # signals are allowed to relax the ordinary floor -- see
    # `full_script_tools._walk_away_budget_floor`'s own docstring.
    conversation.client_walk_away_signal = bool(_WALK_AWAY_RE.search(text_for_processing))
    # The broader of the two, and what actually gates the exception: this
    # turn did not AGREE. Refusal has no fixed vocabulary -- "sorry i can
    # not", "we can not have a deal", "price is still too much", a bare
    # "sorry", a counter-offer, or plain "bye" are all the same event -- so
    # it is defined as the ABSENCE of agreement rather than as a phrase
    # list, which is the only definition that covers "anything relevant".
    # Narrow by construction anyway: it is meaningless until a quote exists,
    # and conditions 1-3 (a budget below break-even, break-even already
    # offered) do the real gating.
    conversation.client_refused_this_turn = bool(
        conversation.last_quoted_price and not _agreed_signal
    )
    # Per-turn, same lifecycle: only THIS turn's own `advance_negotiation`
    # call may set a due rung. Left standing it would hold a later reply to
    # a rung resolved several turns ago.
    conversation.full_script_due_rung = None

    # Last-resort deterministic capture of the two pricing keys, filling
    # only what is still empty -- the model's own record_client_details
    # stays the primary path. Runs on EVERY turn (a client volunteers these
    # whenever they like, most often in their opening sentence) and costs
    # nothing when they are already known. See
    # `full_script_tools.capture_intake_from_message` for the transcript
    # where the client stated both in their first message, neither was
    # recorded, and the bot asked for both -- twice.
    full_script_tools.capture_intake_from_message(conversation, text_for_processing)

    # Objections that are NOT about the price, and so must never move it.
    # Both are computed here, once, and read in two places: the note added
    # to this turn's instructions, and the negotiation-round counter, which
    # they hold back so the ladder does not descend a rung for something
    # the client never actually disputed. A message that objects to BOTH
    # (a fee complaint alongside a real price objection) still counts as a
    # price objection -- the price half is genuine and is answered as such.
    _price_objection = negotiation_service.detect_price_objection(text_for_processing) is not None
    _fee_objection = bool(_FEE_OBJECTION_RE.search(text_for_processing))
    _trust_objection = bool(_TRUST_OBJECTION_RE.search(text_for_processing))
    _non_price_objection_only = (
        (_fee_objection or _trust_objection)
        and not _price_objection
        and detected_budget is None
    )
    # A price was already AGREED and the client is now asking for less. The
    # ladder is spent, so this is a fresh two-step negotiation: hold the
    # agreed figure once, then take theirs. Counted across turns (not
    # per-turn) and reset whenever a price is agreed again.
    _agreed_price = conversation.negotiated_price or conversation.payment_link_amount
    if (
        _agreed_price
        and not conversation.payment_confirmed_at
        and detected_budget is not None
        and float(detected_budget) < float(_agreed_price)
    ):
        conversation.post_agreement_reduction_attempts += 1
        _agreed_money = negotiation_service.format_money(_agreed_price, _quote_currency)
        _their_money = negotiation_service.format_money(detected_budget, _quote_currency)
        if conversation.post_agreement_reduction_attempts == 1:
            system_text = (
                system_text.rstrip()
                + "\n\n[They are re-opening a price you had already agreed] "
                f"You and the client had settled on {_agreed_money}, and they "
                f"are now asking for {_their_money}. Push back ONCE, warmly: "
                f"restate {_agreed_money} as what was agreed, remind them "
                "briefly what it includes, and ask them to go ahead on that "
                "basis. Do not offer anything lower in this reply, and do not "
                "walk down the ladder -- it is finished. If they hold their "
                "ground in their next message, you will be told to accept "
                "their figure, so do not close the door or say goodbye."
            )
        else:
            system_text = (
                system_text.rstrip()
                + "\n\n[They have held their ground -- take their figure] You "
                f"pushed back once on {_agreed_money} and the client has not "
                f"moved. Accept {_their_money} now: confirm it warmly as the "
                "new agreed price, call create_payment_link with "
                f"net_amount={float(detected_budget):.2f} THIS turn, and give "
                "them the new link. The earlier link is void -- do not repeat "
                "it. Do not push back a second time and do not restate the "
                "old figure."
            )

    if _non_price_objection_only:
        # Not a refusal of the PRICE, so it must not open either budget-
        # acceptance rule below. Otherwise a client sitting at break-even
        # with a budget on file who merely asks "why am I paying VAT?"
        # would have that question answered by dropping to their budget --
        # a concession bought with a question they never asked.
        conversation.client_refused_this_turn = False

    # A competitor claim with no figure of the client's own attached. The
    # script has a stage for exactly this (Freelance Alternatives) and it
    # is a VALUE answer, not a price move -- so the ladder is held, but
    # `client_refused_this_turn` is deliberately left alone: "I'll get it
    # done elsewhere" is also a leaving signal, and clearing it would shut
    # off the walk-away rescue for the client most likely to need it.
    # When they DO name their own figure alongside, the ordinary budget
    # rules own the turn and this only supplies the wording.
    _competitor_mention = bool(_COMPETITOR_RE.search(text_for_processing))
    _competitor_only = _competitor_mention and detected_budget is None
    if _competitor_mention and conversation.last_quoted_price:
        system_text = (
            system_text.rstrip()
            + "\n\n[The client says someone else is cheaper] Answer this with "
            "your Full Script's Freelance Alternatives stage -- the value and "
            "accountability argument -- not with a discount. In substance: "
            "freelance and cheaper alternatives often seem attractive on "
            "price but commonly lead to poor grades, missed deadlines and no "
            "accountability, whereas our track record speaks for itself. "
            "Matching a number someone else supposedly quoted teaches the "
            "client that the price is whatever they say it is, and there is "
            "always a cheaper someone else."
            + (
                " Hold your current price this turn -- do NOT move down the "
                "ladder, and do NOT offer a discount, purely because a "
                "competitor was mentioned."
                if _competitor_only
                else " They have also named a figure of their own, so handle "
                "that figure per the budget rules as normal -- this only "
                "shapes how you answer the comparison."
            )
        )

    if _fee_objection and conversation.last_quoted_price:
        system_text = (
            system_text.rstrip()
            + "\n\n[The client is questioning VAT / the transaction fee -- "
            "this is NOT a price objection] These are mandatory pass-through "
            "charges the business does not set and cannot waive, so there is "
            "nothing here to negotiate. Do NOT lower the price, do NOT offer "
            "a discount, do NOT move to the next rung of the ladder, and do "
            "NOT offer to absorb or split them. Explain them plainly and "
            "hold the price exactly where it is. Say, in substance: \"The "
            "VAT and transaction fee are mandatory charges applied to all "
            "payments as per UAE regulations and payment provider "
            "requirements. These are not charges we can remove or waive. If "
            "you have any other questions or need further clarification, "
            "please let me know.\" You may restate the exact amounts, and "
            "the correct total including them, but the price itself does "
            "not change."
        )

    if _trust_objection:
        system_text = (
            system_text.rstrip()
            + "\n\n[The client is expressing doubt about the business -- this "
            "is NOT a price objection] Answer it with evidence and "
            "reassurance, never with money. Do NOT lower the price, do NOT "
            "offer a discount and do NOT move down the negotiation ladder: "
            "discounting in reply to a trust concern reads as confirmation "
            "of it. Reassure them that this is an established service with a "
            "long track record, and include these figures and the website "
            "exactly as given:\n"
            "- 99% Client Satisfaction\n"
            "- 95% Client Retention Rate\n"
            "- 100+ Pool of Experts\n"
            "- https://egeeksglobal.com/\n"
            "Invite them to look at the site for themselves, and offer to "
            "answer any question they still have. Then continue from "
            "wherever the conversation was -- the standing price is "
            "unchanged."
        )

    # The last-resort acceptance, stated as a fact rather than as a
    # permission whose precondition the model cannot check. See
    # `full_script_tools.budget_rescue_amount` for the transcript that made
    # this unconditional: with the identical exception merely OFFERED
    # ("you may accept ... if and only if you have already offered
    # break-even"), the model held at break-even through four refusals and
    # closed the conversation instead.
    _break_even = full_script_tools.current_break_even(conversation)
    _rescue_budget = full_script_tools.budget_rescue_amount(conversation, _break_even)
    # The ordinary, profitable sibling of the rescue: a budget the client
    # named that is at or ABOVE the floor. Nothing needs excusing -- it is
    # simply money the business takes. Live transcript: standing at AED
    # 4,900 against a floor of 3,800, the client offered 4,000 twice and the
    # bot answered by descending to 3,800 and calling it its final offer,
    # negotiating the client down from their own number. See
    # `full_script_tools.acceptable_budget_amount`.
    _acceptable_budget = full_script_tools.acceptable_budget_amount(conversation, _break_even)
    if _rescue_budget is not None:
        _rescue_money = negotiation_service.format_money(_rescue_budget, _quote_currency)
        system_text = (
            system_text.rstrip()
            + "\n\n[Negotiation exhausted -- ACCEPT THE CLIENT'S BUDGET NOW] "
            "The system has verified all of this against stored state, so "
            "treat it as settled fact and do not re-derive it: you have "
            "already offered your genuine lowest price (break-even), the "
            f"client has refused it, and their standing budget is {_rescue_money}. "
            "The negotiation is over and there is no lower rung to go to. "
            f"Accept {_rescue_money} in this reply -- warmly and without "
            "grudging it, as a one-off you are making for them -- and call "
            f"create_payment_link with net_amount={_rescue_budget:.2f} THIS "
            "turn so the link goes out with the acceptance. Do NOT restate "
            "your old price, do NOT say it is the lowest you can do, do NOT "
            "ask them to meet you anywhere in between, do NOT say goodbye, "
            "wish them luck elsewhere or end the conversation. Turning a "
            "client away over a price you are permitted to accept is the one "
            "outcome the Full Script rules out."
        )
    elif _acceptable_budget is not None:
        _budget_money = negotiation_service.format_money(_acceptable_budget, _quote_currency)
        system_text = (
            system_text.rstrip()
            + "\n\n[The client's budget is ACCEPTABLE -- take it] The figure "
            f"the client has named, {_budget_money}, has been checked against "
            "this item's own floor and is at or above it. It is good "
            "business: accept it. Do NOT counter, do NOT continue down the "
            "negotiation ladder, and above all do NOT name any number lower "
            "than theirs -- offering less than the client just asked for "
            "gives away margin nobody requested and is never correct. Do not "
            "mention the floor, your cost, or how much room you had. Confirm "
            f"{_budget_money} warmly as the agreed price and call "
            f"create_payment_link with net_amount={_acceptable_budget:.2f} "
            "this turn (or preview_instalment_plan for that same total if "
            "they have asked to pay in instalments)."
        )
    elif conversation.client_walk_away_signal and conversation.client_stated_budget is not None:
        # Same situation, but at least one verified condition is missing --
        # most often the ladder still has rungs left. Keep the softer note:
        # the client is leaving, so the reply must still not be a goodbye.
        system_text = (
            system_text.rstrip()
            + "\n\n[Client appears to be walking away, budget already on file] "
            "You have NOT yet reached your genuine lowest price, so continue "
            "the ladder normally -- move to the next rung rather than "
            "holding, since they are about to leave. Do NOT say goodbye, do "
            "not wish them luck elsewhere, and do not end the conversation -- "
            "the Full Script forbids turning a client away while a rung or "
            "their budget is still on the table."
        )

    # Per-turn agreement / still-negotiating signals, read by the payment
    # tools (which only ever receive the conversation, never the raw client
    # text -- same reason `client_walk_away_signal` lives on the document).
    #
    # Live transcript: mid-ladder, holding at break-even, the client said
    # "2500 is my final price dear take it or leave it" -- a counter-offer,
    # not an acceptance -- and the reply restated 3800 WITH a payment link
    # attached. A link says "we are done negotiating"; sending one while the
    # client is still moving is both a broken close and, to the client,
    # proof nobody is reading their messages. The prompt rule alone is not
    # enough here (the model has just been handed a "shall I proceed?"
    # shaped stage script), so `execute_payment_link` refuses outright --
    # this only computes the evidence. `_agreed_signal` itself is computed
    # above, alongside the refusal signal that negates it.
    _objection_signal = (
        negotiation_service.detect_price_objection(text_for_processing) is not None
        or detected_budget is not None
        or conversation.client_walk_away_signal
    )
    conversation.client_agreed_this_turn = bool(_agreed_signal)
    conversation.client_negotiating_this_turn = bool(_objection_signal and not _agreed_signal)

    # Explicit, code-grounded payment-link status -- same shape as the
    # pricing-status block above, for the same reason. Live transcript: a
    # client said "yes proceed with full payment" to a real, just-quoted
    # price; the model, with no `create_payment_link` tool call anywhere in
    # that turn (confirmed absent from the tool-call log), composed a reply
    # containing a URL anyway -- caught and redacted by
    # `redact_fabricated_payment_link` (so the client was never sent a bad
    # link), but they then had to ask "where is the link?" a second time
    # before the model actually called the tool. `CORE_SYSTEM_PROMPT`'s
    # general "call the tool before stating a link" rule and the payment
    # tool's own description evidently weren't enough alone at the exact
    # moment agreement lands. Gated on a deterministic agreement detector
    # (the same fast-path keyword/emoji check the pre-migration pipeline
    # used) so this only fires on the turn it's actually relevant, not
    # every message once a quote exists.
    if (
        conversation.last_quoted_price
        and not conversation.payment_link
        and not conversation.payment_confirmed_at
        and negotiation_service.detect_price_agreement(text_for_processing) is not None
    ):
        system_text = (
            system_text.rstrip()
            + "\n\n[Payment link status] The client's message just now reads "
            "as agreement to proceed, and there is NO payment link on file "
            "for this conversation yet. If you are about to tell them a "
            "link is ready, you MUST call create_payment_link (or "
            "confirm_instalment_plan if an instalment schedule was just "
            "previewed and they are confirming it) THIS turn first, and use "
            "only the URL it returns -- do not describe, remember, or "
            "reconstruct a link from earlier in this conversation; a link "
            "from a previous order is not valid for this one."
        )

    # The client asking to pay in parts -- at ANY point, including after a
    # full-payment link has already gone out. Live transcript: the client
    # agreed at AED 3,800 and asked for a 50/50 plan, then a 4-instalment
    # plan, then "ok send me link for first installment" -- and was told
    # "you previously selected full payment and have already been sent the
    # payment link", with the stale full-amount link repeated. Nothing in
    # the code said the plan was locked; the model read `payment_plan:
    # full` + a link out of the state block and treated a provisional,
    # UNPAID state as a settled one. Two halves fix that: the state block
    # now says outright that both are provisional until payment confirms
    # (`conversation_state.build_state_context`), and this says what to do
    # about it on the turn it comes up.
    # Durable, not just a note for this turn. A client asks for instalments
    # once and then talks about something else for two turns before saying
    # "ok send me the link" -- and that turn carries no plan signal of its
    # own. Live: the client asked for instalments, agreed the 50/50 plan,
    # said "ok sen dme link", and was sent a link for the FULL amount,
    # because nothing on the conversation remembered the choice. Cleared
    # again the moment they actually choose full payment.
    _plan_choice = negotiation_service.detect_payment_plan_choice(text_for_processing)
    if _plan_choice and not conversation.payment_confirmed_at:
        conversation.preferred_payment_plan = _plan_choice

    if (
        conversation.last_quoted_price
        and not conversation.payment_confirmed_at
        and _plan_choice == "instalment"
    ):
        _switch_note = (
            " A full-payment link has already been issued for this order, but it is "
            "NOT paid -- it is superseded the moment an instalment plan is confirmed, "
            "so never tell the client their choice is locked in or re-send that link "
            "in answer to an instalment request."
            if conversation.payment_link and conversation.payment_plan != "instalment"
            else ""
        )
        # The total to split is the price THIS client agreed, never the
        # catalogue's. Live transcript: a client rescued at their own AED
        # 3,000 asked for a plan and was shown a schedule totalling AED
        # 3,800 -- the code floor has been fixed so the total can no longer
        # come out wrong, but the model still has to ASK for the right
        # number, so it is stated here outright rather than left to be
        # inferred from a state block further up.
        _agreed_total = (
            conversation.negotiated_price
            or conversation.payment_link_amount
            or conversation.lowest_offered_price
        )
        _agreed_note = (
            f" The agreed price for this order is "
            f"{negotiation_service.format_money(_agreed_total, _quote_currency)} -- the plan "
            "splits THAT figure, never the opening price and never any floor/catalogue "
            "number. Pass it as net_amount."
            if _agreed_total is not None else ""
        )
        system_text = (
            system_text.rstrip()
            + "\n\n[Instalment plan requested] The client's message just now asks to "
            "pay in instalments/parts." + _agreed_note + _switch_note + " Do this, in order: (1) check "
            "the Full Script's Instalment Plans section for which plans this task is "
            "actually eligible for -- never invent a shape or a count; (2) call "
            "preview_instalment_plan to get the REAL amounts and due dates (do not "
            "describe any schedule, split or date before that tool has returned one); "
            "(3) show what it returned and ask the client to confirm; (4) only once "
            "they confirm, call confirm_instalment_plan -- that tool, never "
            "create_payment_link, is what issues the first instalment's link."
        )

    # Explicit, code-counted negotiation round -- `Conversation.
    # negotiation_stage` already exists and `conversation_state.py` already
    # renders it into the state block ("Price negotiation is in progress
    # (stage N)") whenever it's above 1, but nothing in full-script mode
    # ever wrote to it, so it stayed permanently dead here. A live
    # transcript showed exactly the gap this leaves: at the Full Script's
    # own Stage 6 of 13 ("Revised Rate"), the client named a budget below
    # break-even, and the model jumped straight to Stage 13's exact wording
    # ("Given your situation, I will do my best to accommodate...") --
    # skipping stages 7-12 entirely. This violates two explicit
    # CORE_SYSTEM_PROMPT rules ("advance exactly one stage per objection",
    # "a stated budget does NOT let you skip ahead") that plainly weren't
    # enough on their own -- the model has no reliable way to count which
    # of 13 stages it's actually on purely by re-reading its own history
    # under pressure from a low-budget claim. This is a code-VERIFIED
    # counter, not a stage-machine: it counts objection/budget turns since
    # the quote, it never decides which stage that corresponds to or what
    # to say -- the model still reads the Full Script itself for that.
    #
    # Stands aside entirely once either budget rule is active. This block
    # ends with "State exactly <rung>. Do NOT state any other number", which
    # directly contradicts both of them on the same turn -- and a rung is by
    # construction LOWER than the standing price, so leaving it in place is
    # what made the bot answer a client's acceptable AED 4,000 with AED
    # 3,800. Once the client has named a figure the business can take, the
    # ladder has nothing left to do: there is no rung below the exception,
    # and no reason to descend past a number already on the table.
    if (
        conversation.last_quoted_price
        and not conversation.payment_confirmed_at
        and _rescue_budget is None
        and _acceptable_budget is None
        # A complaint about VAT/fees, doubt about the business, or a bare
        # "someone else is cheaper" is not a price objection and must not
        # consume a rung -- see the notes added above. Without this the
        # ladder descended for questions the client never asked about the
        # price at all, spending real margin on a point that was not in
        # dispute. A competitor claim is matched by
        # `_OBJECTION_COMPETITOR_RE` inside `detect_price_objection`, so
        # without the explicit exclusion it would keep discounting on
        # demand against a number nobody verified.
        and not _non_price_objection_only
        and not _competitor_only
        and (
            _price_objection
            or detected_budget is not None
        )
    ):
        conversation.negotiation_stage = (conversation.negotiation_stage or 1) + 1
        system_text = (
            system_text.rstrip()
            + f"\n\n[Negotiation round] This is round {conversation.negotiation_stage} "
            "of price negotiation counting the opening quote as round 1 -- i.e. you "
            "have advanced through this many stages of the Full Script's Negotiation "
            "Stages list so far, including this one. Advance by EXACTLY ONE stage "
            "from wherever you currently are in that list -- never skip ahead to a "
            "later stage (including the break-even/last-resort stage) just because "
            "the client named a low budget or pushed back hard. If this round number "
            "is lower than the stage you were about to jump to, you are about to "
            "skip stages -- go to the correct next one instead."
        )
        # The exact figure for this round, taken from Engine Room's own
        # `price_ladder`, stated outright rather than left to the model.
        #
        # This block is the deterministic half of Engine Room's 2026-08-07
        # "move the arithmetic to Engine Room" request. Their literal ask
        # was that the model CALL `/negotiation/advance` per objection --
        # and that tool now exists (`advance_negotiation`) -- but a live
        # ladder walk showed the model simply not calling it and inventing
        # figures anyway (stated 1250/1100/990 against a real ladder of
        # 1500/1350/1200/1080/960/900), which is the same
        # per-run-variance failure that motivated their request in the
        # first place. Asking the model to call a tool cannot be the
        # mechanism that guarantees the tool is called.
        #
        # This side, by contrast, needs no cooperation: the surrounding
        # objection counter is already code-verified (it fires on
        # `detect_price_objection`, not on the model's say-so), so the
        # correct rung is simply computed here and handed over on every
        # objection turn. `full_script_tools.repair_price_to_ladder` then
        # enforces it on the way out, so a model that ignores this still
        # cannot state an off-ladder figure.
        _ladder = full_script_tools.quote_price_ladder(conversation)
        if _ladder:
            # Keyed on the standing price, not the round counter -- a round
            # that quotes nothing (the script's USP / payment-plan stages)
            # must not consume a rung. See next_ladder_rung's docstring.
            _rung = full_script_tools.next_ladder_rung(
                _ladder, conversation.lowest_offered_price,
                # Never quote below a budget the client has already named
                # and we are able to take.
                floor=_acceptable_budget,
            )
            _is_floor = _rung <= _ladder[-1]
            _currency = (
                conversation.last_quoted_price.get("currency")
                if isinstance(conversation.last_quoted_price, dict) else None
            ) or getattr(customer_config, "default_currency", None)
            system_text = (
                system_text.rstrip()
                + f"\n\n[Price for this round] State exactly "
                f"{negotiation_service.format_money(_rung, _currency)} as the price "
                "this round -- this is the correct figure from the business's own "
                "price table for this stage. Do NOT state any other number, do not "
                "round it, and do not compute a discount yourself. "
                + (
                    "This IS the floor -- you may use finality wording ('the lowest "
                    "I can do', 'final offer') here."
                    if _is_floor
                    else "This is NOT the floor -- there is still room below it, so "
                    "you must NOT call it final, lowest, or best-and-final."
                )
            )

    default_language = getattr(customer_config, "language_default", "en") or "en"
    auto_detect = bool(getattr(customer_config, "language_auto_detect", True))
    respond_language = (
        language_detector.dominant_reply_language(text_for_processing, default_language=default_language)
        if auto_detect
        else default_language
    )
    lang_instruction = language_detector.reply_language_instruction(respond_language)
    if lang_instruction:
        system_text = system_text.rstrip() + lang_instruction

    message.language = respond_language
    await message.save()

    summary, recent = await memory_service.load_memory_context(
        conversation,
        getattr(customer_config, "memory_window_n", 20) or 20,
        session_timeout_hours=session_timeout_hours,
    )

    messages_list: list[dict[str, Any]] = [{"role": "system", "content": system_text}]
    if summary:
        messages_list.append({"role": "system", "content": f"Conversation summary so far: {summary}"})
    history_payload = [
        {"role": m.role, "content": m.content, "extra_data": m.extra_data} for m in recent
    ]
    messages_list.extend(bot_messages.sanitize_history_messages(history_payload))
    messages_list.append({"role": "user", "content": text_for_processing})

    provider = create_provider(ai_config)
    tools = [
        PRICING_TOOL_SCHEMA,
        ADVANCE_NEGOTIATION_TOOL_SCHEMA,
        CHECK_OFFER_TOOL_SCHEMA,
        PAYMENT_LINK_TOOL_SCHEMA,
        PREVIEW_INSTALMENT_TOOL_SCHEMA,
        CONFIRM_INSTALMENT_TOOL_SCHEMA,
        ESCALATE_TOOL_SCHEMA,
        CHECK_PAYMENT_STATUS_TOOL_SCHEMA,
        CHECK_ORDER_STATUS_TOOL_SCHEMA,
        MATCH_SUPPORT_SCENARIO_TOOL_SCHEMA,
        RECORD_CLIENT_DETAILS_TOOL_SCHEMA,
    ]

    # Cross-round tracker: did `get_pricing_quote` fire at ANY point during
    # THIS turn (a turn can span several tool-call rounds before the model
    # produces its final text)? Read by the unverified-price-quote
    # redaction below -- see that function's docstring for the live bug
    # this closes.
    pricing_lookup_called_this_turn = False

    # Every real order id this conversation could plausibly state this
    # turn, for `outbound_guard.repair_identifier_casing` below -- seeded
    # from durable state (the current order, every archived one) and
    # topped up as `check_order_status` returns real orders during the
    # round loop. See that function's own docstring for the live bug this
    # closes: asked for "the details of all my orders", every real Order ID
    # in an otherwise-correct reply came back with randomised
    # capitalisation.
    known_order_ids: set[str] = set()
    if getattr(conversation, "order_id", None):
        known_order_ids.add(str(conversation.order_id))
    for _entry in (getattr(conversation, "completed_orders", None) or []):
        if isinstance(_entry, dict):
            _oid = _entry.get("order_id") or _entry.get("id")
            if _oid:
                known_order_ids.add(str(_oid))

    # The real gross/net amount a payment tool ACTUALLY minted this turn, if
    # one ran -- for `repair_payment_amount_statement` below. A live
    # transcript showed the model state the client's own (below-standing-
    # price) budget in its reply text while the tool it called correctly
    # charged the real, higher amount server-side: the money was safe, the
    # client was told the wrong number. See that function's own docstring.
    payment_amount_verification: dict[str, float] | None = None

    for _round in range(_MAX_TOOL_ROUNDS):
        reasoning_content = ""
        tool_calls_map: dict[str, dict[str, Any]] = {}
        first_pass_content = ""
        try:
            async for chunk in _stream_chat_with_retry(
                provider,
                messages=messages_list,
                tools=tools,
                temperature=ai_config.temperature,
                max_tokens=ai_config.max_tokens,
            ):
                chunk_type = chunk.get("type")
                if chunk_type == "reasoning":
                    reasoning_content += chunk.get("content", "") or ""
                elif chunk_type == "content":
                    token = chunk.get("content", "")
                    if not token:
                        continue
                    # §1 output safety net kept from the pre-migration
                    # pipeline (see FULL_SCRIPT_MIGRATION_PLAN.md §7) --
                    # banned-phrase rewriting / emoji stripping / bank-detail
                    # redaction / payment-link-casing repair are last-line-
                    # of-defense output shaping, not business policy, so
                    # they still apply regardless of who owns the wording.
                    token = outbound_guard.scrub(token, customer_config)
                    if not token:
                        continue
                    first_pass_content += token
                elif chunk_type == "tool_call":
                    tc = chunk.get("tool_call", {})
                    tid = tc.get("id") or f"call_{uuid.uuid4().hex[:8]}"
                    if tid in tool_calls_map:
                        tool_calls_map[tid] = _merge_tool_call(tool_calls_map[tid], tc)
                    else:
                        tool_calls_map[tid] = {
                            "id": tid,
                            "name": tc.get("name", ""),
                            "arguments": tc.get("arguments") or {},
                        }
        except LLMUnavailableError:
            logger.error("full_script_llm_unavailable conversation_id={}", conversation.id)
            yield "I will be right with you."
            return

        tool_calls_list = list(tool_calls_map.values())
        if any(tc.get("name") == TOOL_NAME_GET_PRICING_QUOTE for tc in tool_calls_list):
            pricing_lookup_called_this_turn = True

        # Indefinite-stall detection -- a live transcript showed the model
        # reply "let me check the price and get back to you" (and near
        # variants) for FIVE consecutive client turns with ZERO tool calls
        # anywhere in the logs the entire time: no pricing lookup, no
        # record_client_details, nothing. The client kept saying "ok"/"??"
        # and got the same non-committal promise every time -- an
        # indefinite stall with no error to catch and nothing for any
        # existing redaction to touch (no fabricated price, no fabricated
        # link, just a promise never kept).
        #
        # An earlier version of this check was PURELY structural (task
        # known, no matching cached quote, no tool call this turn) with no
        # text matching, specifically to avoid pattern-matching the stall
        # wording. That was wrong: it also fired on completely ordinary,
        # correct intake progression -- asking for a name, then a
        # university, then a degree programme, one at a time, is exactly
        # what CORE_SYSTEM_PROMPT's "ask one thing at a time" rule wants,
        # and none of those turns need or should call a tool. Verified
        # live: a plain 5-message intake (task, name, university, degree)
        # tripped the structural-only version into escalating a client who
        # had answered every question correctly, on the third ordinary
        # profile question -- reported as a live bug, reproduced directly
        # against the running service. `pending_order_task` being set
        # without a matching quote is true for MOST of any pre-quote
        # conversation, not just genuine stalls, so it cannot be sufficient
        # on its own.
        #
        # Now requires BOTH the structural signal AND the reply actually
        # reading as a deferred promise ("let me check", "one moment",
        # "get back to you", "still working on it") rather than a genuine
        # next question -- the exact wording the real stalling incident
        # used, generic across any business rather than tied to a specific
        # phrase. A real intake question ("Could you tell me your degree
        # program?") never matches this pattern, so ordinary progression
        # still never increments the counter; an empty, repeated promise
        # does. Resets to 0 the instant a tool call happens.
        needed_pricing_this_turn = bool(
            getattr(conversation, "pending_order_task", None)
        ) and (
            not isinstance(conversation.last_quoted_price, dict)
            or str(conversation.last_quoted_price.get("task_name") or "").strip().lower()
            != str(conversation.pending_order_task).strip().lower()
        )
        reads_as_stall_promise = bool(_STALL_PROMISE_RE.search(first_pass_content or ""))
        if tool_calls_list:
            conversation.full_script_stall_count = 0
        elif needed_pricing_this_turn and reads_as_stall_promise:
            conversation.full_script_stall_count = (conversation.full_script_stall_count or 0) + 1
        else:
            conversation.full_script_stall_count = 0

        if not tool_calls_list and conversation.full_script_stall_count >= 3:
            logger.warning(
                "full_script_stall_escalated conversation_id={} stall_count={}",
                conversation.id, conversation.full_script_stall_count,
            )
            conversation.full_script_stall_count = 0
            await conversation.save()
            holding = escalation_service.holding_message(customer_config)
            try:
                await escalation_service.trigger_escalation(
                    conversation=conversation,
                    product_id=customer_config.id,
                    reason="Bot repeatedly failed to look up pricing (no tool call across "
                    "multiple turns) -- needs manual pricing/follow-up.",
                    trigger_text=text_for_processing,
                    crm_client=CrmClient.for_config(customer_config),
                )
            except CrmClientError as exc:
                logger.warning(
                    "full_script_stall_escalation_failed conversation_id={}: {}",
                    conversation.id, exc,
                )
            yield holding
            return

        # Engine Room's 2026-08-07 negotiation-integrity report, items 2
        # and 3 -- two shapes of the SAME underlying failure: a reply about
        # to be sent to the client isn't actually a complete answer, and
        # nothing before this point catches it because no tool call
        # failed, nothing raised.
        #   - Item 3: the model announces a lookup ("Please hold on a
        #     moment while I get your quote.") WITHOUT actually calling
        #     any tool this round. Since this function only ever yields a
        #     reply when a round has no tool_calls, that announcement
        #     itself becomes the FINAL, complete turn -- the client sees a
        #     promise, not an answer, and has to send another message
        #     ("ok") just to get the thing they already asked for.
        #   - Item 2: a value that was never actually filled in reaches
        #     the client verbatim -- a currency code with nothing after it
        #     ("the price is AED  -- this includes...", the real figure
        #     arriving unprompted on the NEXT turn with no new information
        #     gathered in between -- the lookup worked, it just wasn't
        #     awaited before the reply was composed) or a literal
        #     template/placeholder token ("[Link will be sent once
        #     generated]", "undefined", "null", "NaN").
        # The `full_script_stall_count` ratchet above is a separate,
        # MULTI-TURN safety net (three SEPARATE client messages in a row)
        # for a conversation that's persistently stuck; this is the
        # single-turn fix for both shapes -- retry WITHIN the current
        # turn, before the client ever sees an incomplete reply, rather
        # than waiting for a pattern to emerge across turns or trying to
        # text-repair a value nothing here actually has. Capped at
        # `_MAX_TOOL_ROUNDS - 1` so the LAST round is never retried -- if
        # the model still can't produce a complete reply, it falls through
        # to the honest "loop exhausted" fallback at the end of this
        # function instead of retrying forever.
        reads_as_placeholder = bool(_UNRESOLVED_PLACEHOLDER_RE.search(first_pass_content or ""))
        incomplete_reason = (
            "an unresolved placeholder/blank value" if not tool_calls_list and reads_as_placeholder
            else "an announced lookup with no tool call" if not tool_calls_list and reads_as_stall_promise
            else None
        )
        if incomplete_reason and _round < _MAX_TOOL_ROUNDS - 1:
            logger.warning(
                "full_script_incomplete_reply_retried_in_turn conversation_id={} "
                "round={} reason={!r}",
                conversation.id, _round, incomplete_reason,
            )
            messages_list.append({"role": "assistant", "content": first_pass_content})
            messages_list.append({
                "role": "system",
                "content": (
                    f"Your previous reply is incomplete ({incomplete_reason}) and "
                    "was NOT sent to the client. If you need a value (a price, a "
                    "link, an order detail), call the appropriate tool now and "
                    "state the value it actually returns -- never leave a slot "
                    "blank, never echo a template placeholder like '[...]' "
                    "verbatim, and never send a 'let me check' / 'one moment' / "
                    "'hold on' message without the real answer immediately "
                    "following it in the SAME reply. The client cannot see that "
                    "a lookup is happening -- from their side, an announcement "
                    "or a blank value with no real answer is the end of the "
                    "conversation until they prompt you again."
                ),
            })
            continue

        if not tool_calls_list:
            # Unverified-price-quote redaction -- BEFORE the ladder/link
            # redactions below, since a fabricated price for the wrong task
            # is the more fundamental problem (everything downstream, VAT/
            # fee math included, would be built on a number nothing
            # computed). Gated on "no pricing tool call anywhere in this
            # turn's rounds" plus EITHER of two deterministic, code-verified
            # signals that any price stated this turn cannot be trusted:
            # neither `conversation.last_quoted_price` NOR any archived
            # `completed_orders` entry exists (nothing has EVER been quoted
            # OR sold in this conversation, so there is no cached figure to
            # legitimately restate -- a live transcript showed the model
            # quote a plausible-sounding round number, e.g. "AED 1,200", as
            # its very first-ever price in the conversation, with no
            # `get_pricing_quote` call anywhere in the turn's logs and
            # `last_quoted_price` left `None`), or this turn's own message
            # reads as naming a new task (`mode_detector.mentions_new_
            # service`, generic and domain-agnostic -- catches restating a
            # STALE price cached for a DIFFERENT, earlier task). The
            # `completed_orders` half of the first signal was added after a
            # second live transcript: mid-way through a THIRD order in one
            # conversation (task not yet priced, `last_quoted_price` reset
            # for the new cycle), the client asked "give me the details of
            # all my orders" -- a question about the two already-PAID,
            # archived orders, whose real AED amounts the state-context block
            # explicitly tells the model to restate verbatim. The old
            # `not conversation.last_quoted_price` check couldn't tell that
            # apart from "no price has ever existed" and nuked the entire
            # reply, including the two legitimate archived amounts, down to
            # a generic non-answer. A reply with no currency figure in it is
            # untouched regardless (most replies to a new-task mention, or
            # mid-intake, ask a question, not a price).
            if not pricing_lookup_called_this_turn and (
                (not conversation.last_quoted_price and not conversation.completed_orders)
                or mode_detector.mentions_new_service(text_for_processing)
            ):
                first_pass_content = redact_unverified_price_quote(conversation, first_pass_content)

            # Ladder/floor-disclosure redaction FIRST, before anything else
            # reads this text -- a live transcript showed the model, asked
            # "show all pricing of this", relay the pricing lookup's raw six
            # values straight back to the client as a labelled list
            # including "Break-Even Price: AED 550", handing over the
            # negotiating floor outright. Must run before
            # `track_lowest_stated_price` below: that function scans every
            # currency figure in the text within [break_even, opening_price]
            # to ratchet the offer ceiling down, and the leaked message's own
            # gross totals could pollute it if it ran on the un-redacted
            # text.
            first_pass_content = redact_pricing_ladder_disclosure(
                conversation, first_pass_content, customer_config=customer_config
            )

            # Fabricated/stale payment link redaction -- also BEFORE
            # anything else reads this text. A live transcript showed the
            # model, asked to proceed with payment for a THIRD order (after
            # the new-order-cycle reset correctly cleared `payment_link` to
            # `None`), never actually call `create_payment_link` this turn
            # and instead compose a reply containing a PREVIOUS order's
            # already-paid link, re-typed with randomised capitalisation --
            # `outbound_guard.repair_payment_link` only fixes casing on a
            # link that matches the stored one; with nothing stored yet, the
            # stale link passed through completely unguarded.
            first_pass_content = redact_fabricated_payment_link(conversation, first_pass_content)

            # Narrow, phrase-anchored repair FIRST: catches a stated price
            # outside this quote's allowed bounds in EITHER direction --
            # below break-even ("Let me confirm AED 200 and proceed", the
            # single most-repeated failure this session) or above the
            # already-established ceiling ("I can offer a revised rate at
            # AED 900" after the conversation had already come down to
            # 550, observed after the client said goodbye and re-engaged).
            # The payment-link clamp always protects the actual charge in
            # both cases; this fixes the PRECEDING message so the client
            # is never told a wrong number in the first place.
            first_pass_content = repair_offer_out_of_bounds(conversation, first_pass_content)

            # Off-ladder price repair -- Engine Room's "only table-derived
            # figures may ever be quoted" rule, enforced rather than
            # requested. Runs AFTER the bounds repair above (which fixes
            # figures outside the allowed band entirely) so this only ever
            # sees in-band numbers and simply snaps them onto the nearest
            # real rung. See repair_price_to_ladder's own docstring for the
            # live ladder walk that showed neither the script nor the
            # advance_negotiation tool prevents invented figures on its own.
            first_pass_content = repair_price_to_ladder(conversation, first_pass_content)

            # An itemised total must equal the sum of its own parts. Runs
            # AFTER the ladder repair, whose exemption set already covers
            # every legitimate gross -- otherwise a total corrected here
            # would be snapped straight back onto a rung. See
            # `repair_stated_total` for the live "AED 40.50 VAT + AED 32.40
            # fee, total AED 810.00" incident.
            first_pass_content = repair_stated_total(conversation, first_pass_content)

            # Zero-price repair -- catches a bare "the price is AED 0.00"
            # statement, which `repair_offer_out_of_bounds` above cannot:
            # that function only fires on an agreement/offer VERB ("confirm/
            # accept/proceed at X"), deliberately, to avoid mis-firing on an
            # unrelated number -- a plain quote statement like "the price
            # for X is AED 0.00" has no such verb and passed through
            # untouched. Zero needs no verb anchor because no real quote is
            # ever legitimately zero. See full_script_tools.
            # repair_zero_price_quote's own docstring for the live incident.
            first_pass_content = repair_zero_price_quote(
                conversation, first_pass_content, customer_config=customer_config
            )

            # Budget-reask repair -- the client already stated their budget
            # earlier in this order's negotiation (`Conversation.
            # client_stated_budget` set), the `[Budget already on file]`
            # system-prompt reinforcement was confirmed present, and the
            # model asked for it again anyway. See full_script_tools.
            # redact_budget_reask's own docstring for the live incident.
            first_pass_content = redact_budget_reask(conversation, first_pass_content)

            # Payment-amount repair -- LAST among the price-related repairs,
            # since it corrects against the real transaction. Two sources,
            # checked in priority order: a payment/instalment tool call
            # THIS turn (`payment_amount_verification`, freshest and most
            # authoritative), or -- when no tool ran this turn but the
            # reply is restating an ALREADY-issued, stored link --
            # `conversation.payment_link_amount`/`gross_amount` directly.
            # Live transcript: a client repeated their walk-away budget on
            # a LATER turn (no NEW tool call -- the SAME link URL was
            # restated, not re-minted), and the model's text stated "AED
            # 900" -- break-even's own number -- while the real,
            # already-issued, still-unpaid link was for AED 500/545.
            # `payment_amount_verification` alone missed this completely,
            # since it only ever reflects THIS turn's own tool call; see
            # full_script_tools.repair_payment_amount_statement's own
            # docstring for the original (same-turn) incident this was
            # first built for.
            verification = payment_amount_verification
            if (
                verification is None
                and conversation.payment_link
                and conversation.gross_amount is not None
                and conversation.payment_link_amount is not None
                and conversation.payment_link.lower() in (first_pass_content or "").lower()
            ):
                verification = {
                    "gross_amount": conversation.gross_amount,
                    "net_amount": conversation.payment_link_amount,
                }
            if verification:
                first_pass_content = repair_payment_amount_statement(
                    conversation,
                    first_pass_content,
                    gross_amount=verification["gross_amount"],
                    net_amount=verification["net_amount"],
                )

            # Passive safety net: the model doesn't always call
            # check_offer_amount before stating a negotiation price (proven
            # live even with an explicit tool + prompt rule + gpt-4o) --
            # this scans whatever it DID say (now post-repair) and ratchets
            # the offer ceiling down so a LATER payment-link/instalment
            # call still can't exceed it. See
            # full_script_tools.track_lowest_stated_price.
            track_lowest_stated_price(conversation, first_pass_content)
            await conversation.save()

            # Payment-link case/formatting repair only works reliably on the
            # FULL final text (a URL can split across streamed chunks), so --
            # same as `bot/engine.py`'s own pipeline -- it runs once here,
            # never per-chunk. Reads `conversation.payment_link` fresh: if a
            # payment tool ran earlier THIS turn, it already reflects the
            # link just minted. See CLAUDE.md's "payment link must leave
            # EXACTLY as issued" section -- a model asked to repeat a link
            # commonly re-types it with randomised capitalisation, which is a
            # dead link at the exact moment the client is trying to pay.
            first_pass_content = outbound_guard.repair_identifier_casing(
                first_pass_content, known_order_ids
            )
            first_pass_content = outbound_guard.repair_payment_link(
                first_pass_content, getattr(conversation, "payment_link", None)
            )

            # Second completeness check, AFTER the full redaction chain --
            # the early check near the top of this loop only ever sees the
            # model's RAW draft, but a redaction can itself PRODUCE a
            # stall-shaped replacement (`redact_unverified_price_quote`'s
            # own canned "One moment -- let me check the exact pricing for
            # that and get right back to you." text, substituted for a
            # fabricated price). Live-verified: a fabricated-price draft
            # that didn't match the early stall-promise check (a confident,
            # if wrong, price statement reads nothing like "let me check")
            # got redacted into exactly that canned line, which then
            # reached the client unresolved -- Engine Room's item 3,
            # reproduced by a different path than the early check catches.
            # Skipped when a payment/instalment tool genuinely succeeded
            # THIS turn (`payment_amount_verification` set) -- retrying
            # then risks the model re-minting a SECOND link/plan for
            # something already done; that text has already been corrected
            # by `repair_payment_amount_statement` above if it needed to be.
            if (
                not payment_amount_verification
                and _STALL_PROMISE_RE.search(first_pass_content or "")
                and _round < _MAX_TOOL_ROUNDS - 1
            ):
                logger.warning(
                    "full_script_post_redaction_stall_retried_in_turn conversation_id={} round={}",
                    conversation.id, _round,
                )
                messages_list.append({"role": "assistant", "content": first_pass_content})
                messages_list.append({
                    "role": "system",
                    "content": (
                        "Your previous reply did not contain a real answer -- "
                        "it was either a 'let me check' style placeholder, or a "
                        "price/value that could not be verified and was "
                        "removed. If you need a value (a price, a link, an "
                        "order detail), call the appropriate tool now and state "
                        "the value it actually returns. Never send a 'let me "
                        "check' / 'one moment' message without the real answer "
                        "immediately following it in the SAME reply."
                    ),
                })
                continue

            # Last-resort safety net for Engine Room's item 2: the in-turn
            # retry above deliberately exempts the LAST round (so a
            # persistently broken model can't loop forever), which means a
            # placeholder could still reach here unrepaired on that final
            # attempt. Nothing above this point can FIX a blank value --
            # there is no correct number to substitute, unlike a price
            # mismatch -- so this degrades to an honest, generic line
            # rather than ever sending a blank slot or a literal template
            # token to the client.
            if _UNRESOLVED_PLACEHOLDER_RE.search(first_pass_content or ""):
                logger.warning(
                    "full_script_unresolved_placeholder_final_fallback conversation_id={}",
                    conversation.id,
                )
                first_pass_content = "One moment — let me confirm that and get right back to you."

            yield first_pass_content
            return

        messages_list.append(
            bot_messages.build_assistant_tool_call_message(
                first_pass_content, tool_calls_list, reasoning_content=reasoning_content or None
            )
        )
        for tc in tool_calls_list:
            tool_name = tc.get("name", "")
            arguments = tc.get("arguments") or {}
            if not isinstance(arguments, dict):
                arguments = {}
            handler = _TOOL_DISPATCH.get(tool_name)
            if handler is None:
                result = {"error": f"unknown tool {tool_name!r}"}
            else:
                result = await handler(
                    customer_config=customer_config, conversation=conversation, arguments=arguments
                )
            if tool_name == TOOL_NAME_CHECK_ORDER_STATUS and isinstance(result, dict):
                for _order in (result.get("orders") or []):
                    if isinstance(_order, dict):
                        _oid = _order.get("id") or _order.get("order_id")
                        if _oid:
                            known_order_ids.add(str(_oid))
            if (
                tool_name == TOOL_NAME_CREATE_PAYMENT_LINK
                and isinstance(result, dict)
                and "gross_amount" in result
                and "net_amount" in result
            ):
                payment_amount_verification = {
                    "gross_amount": float(result["gross_amount"]),
                    "net_amount": float(result["net_amount"]),
                }
            elif (
                tool_name == TOOL_NAME_CONFIRM_INSTALMENT_PLAN
                and isinstance(result, dict)
                and "amount" in result
                and result.get("amount") is not None
            ):
                # No separate VAT/fee breakdown at this step -- the
                # instalment share itself is both the gross and net figure
                # the model should state.
                payment_amount_verification = {
                    "gross_amount": float(result["amount"]),
                    "net_amount": float(result["amount"]),
                }
            messages_list.append(bot_messages.build_tool_result_message(tc["id"], result))

    # Exhausted _MAX_TOOL_ROUNDS without a final content reply -- degrade to
    # an honest holding sentence rather than loop forever or yield nothing
    # (the same "silence is worse than an admitted gap" rule the rest of
    # this codebase follows for LLM/backend failures).
    logger.warning("full_script_tool_loop_exhausted conversation_id={}", conversation.id)
    yield "One moment -- let me confirm that and get right back to you."
