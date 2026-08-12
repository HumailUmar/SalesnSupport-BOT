"""Sales-mode price objection handling + quote validity caching.

ARCHITECTURE.md §2's diagram draws a hard line: general sales conversation
(pitching, greeting, answering questions about the service) stays with the
LLM; only "Client objects during sales flow" is scripted, routed to Engine
Room's negotiation state machine (``POST /negotiation/advance``) and relayed
verbatim -- the actual 13-stage script content lives in Engine Room, this
module only detects the objection and carries the conversation's stage
number, per the Engine Room contract's exact fields (``conversation_id,
current_stage`` -> ``next_stage, script_text``, ARCHITECTURE.md §3.1). Full
per-task multi-order negotiation (Onboarding Guide §19.3) is out of scope --
the contract has no per-task id, only one stage per conversation.

Also implements Onboarding Guide §19.12 "Session Expiry and Pricing
Validity": a quote is honoured for ``CustomerConfig.price_validity_hours``
so a client who returns within that window gets the same price instead of a
silently different one if the pricing table changed underneath them.
"""

from __future__ import annotations

import calendar
import json
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any, NamedTuple

from loguru import logger

from app.mongo.documents.conversation import Conversation
from app.mongo.documents.ai_config import AIConfig
from app.services import prompt_safety
from app.services.crm_client import CrmClient

DEFAULT_OBJECTION_KEYWORDS = [
    "too expensive",
    "too much",
    "too high",
    "too costly",
    "too pricey",
    "too steep",
    "can you lower",
    "lower the price",
    "lower price",
    "any lower",
    "go lower",
    "come down on",
    "discount",  # bare word deliberately -- catches "any discount", "give me
    # discount", "give me a discount", "some discount", etc. in one keyword
    # rather than enumerating every phrasing; "discount" on its own is an
    # unambiguous negotiation signal, unlikely to appear in an unrelated reply.
    "cheaper",
    "better price",
    "reduce the price",
    "can't afford",
    "cannot afford",
    "out of budget",
    "over budget",
    "price is high",
    "that's a lot",
    "thats a lot",
    "kind of expensive",
    "quite expensive",
    "very expensive",
    "a bit expensive",
    "bit much",
    "pricey",
    "hefty price",
    "negotiate",
    "steep",
    "hefty",
    # Broader-audit additions (CLAUDE.md's "Live-issue fixes" section) --
    # specific, bounded phrases a client might type asking for the
    # negotiator's best offer rather than objecting to a number directly.
    # "deal" is deliberately NOT added bare -- "ok deal, let's proceed" is
    # an *agreement* phrase elsewhere in this file, so a bare "deal"
    # keyword here would collide with that meaning.
    "best price",
    "best offer",
    "best deal",
    "final price",
    "final offer",
    "lowest price",
    "any deals",
    "special rate",
    "special price",
    # NOTE deliberately not extended with hardship phrasings ("dont have
    # money", "im broke", ...): enumerating client wording does not scale and
    # was explicitly rejected. This list is only a zero-cost fast path for the
    # historically-common phrasings; ANYTHING it misses during an active
    # negotiation reaches ``classify_sales_reply_intent`` -- the contextual
    # intent layer -- which classifies by meaning, not wording.
]

# "to much"/"to expensive" etc. are common typos for "too much"/"too
# expensive" -- without this, a client's objection with that single typo
# falls through every keyword above, and support_pipeline._route_sales's own
# catch-all ("any reply after a proceed-offer that isn't a recognised
# objection/decline counts as agreement") then wrongly treats a real price
# complaint as the client agreeing to pay, skipping negotiation entirely.
_OBJECTION_TOO_X_RE = re.compile(
    r"\bto{1,2}\s+(?:much|expensive|high|costly|pricey|steep)\b",
    re.IGNORECASE,
)

# DEFAULT_OBJECTION_KEYWORDS above only has "reduce the price"/"lower the
# price"/"lower price" as fixed phrases -- a client typing "please reduce
# price" (no "the"), "can you lower it a bit more", "drop the cost a
# little", etc. falls through every keyword, and hits the exact same
# support_pipeline._route_sales catch-all _OBJECTION_TOO_X_RE's own comment
# describes: once a negotiation round has already happened
# (``_negotiation_round_happened``), ANY reply that isn't a recognised
# objection/decline is treated as agreement -- so an unrecognised second (or
# third) objection was silently read as "yes, proceed to payment" instead of
# advancing the negotiation stage again. This covers the whole
# reduce/lower/decrease/drop/cut + price/cost/rate/amount/quote family in
# one regex instead of enumerating every "the"/"it"/"a bit more" variant as
# a separate literal keyword.
_OBJECTION_REDUCE_PRICE_RE = re.compile(
    r"\b(?:reduce|lower|decrease|drop|cut)\b[^.!?]{0,20}\b(?:price|cost|rate|amount|quote)\b",
    re.IGNORECASE,
)

# DEFAULT_OBJECTION_KEYWORDS above only has the fixed phrase "price is
# high" -- a client dropping the copula in terse/typed-fast phrasing
# ("but price high", "price too high" is already covered by
# _OBJECTION_TOO_X_RE, but bare "price high" isn't) falls through every
# keyword and hits the exact same support_pipeline._route_sales catch-all
# described above: once a negotiation round has already happened, this
# unrecognised objection got silently read as "yes, proceed to payment"
# instead of advancing the negotiation stage again. Same bug class as the
# "reduce/lower price" family above, this time for "price" + adjective
# with no copula and no "too" in between.
_OBJECTION_PRICE_ADJECTIVE_RE = re.compile(
    r"\bprice\b[^.!?]{0,20}\b(?:high|expensive|costly|steep|pricey|much)\b",
    re.IGNORECASE,
)

# ─── Broader objection-phrasing audit (CLAUDE.md's "Live-issue fixes"
# section) -- this bug shape ("a real objection phrasing that doesn't match
# any keyword/regex above gets silently swallowed by support_pipeline.
# _route_sales's 'any reply after a proceed offer counts as agreement'
# catch-all") had recurred three times by report before this pass, each
# fixed by patching one more specific phrasing. Rather than wait for a
# fourth report, this audits the whole detector against a broad matrix of
# realistic objection phrasings (see the fix's own verification) and closes
# every family found missing, grouped by shape the same way the fixes
# above already were. ────────────────────────────────────────────────────

# "afford"/"affordable" negated or paired with difficulty -- keywords above
# only had the exact substrings "can't afford"/"cannot afford", so "hard to
# afford", "not affordable", "isn't affordable", or a negation separated
# from "afford" by extra words ("can't really afford that") all fell
# through.
_OBJECTION_AFFORD_RE = re.compile(
    r"\b(?:can'?t|cannot|couldn'?t|hard(?:ly)?|difficult|struggl\w*|"
    r"unable|not|isn'?t|n't)\b[^.!?]{0,20}\bafford(?:able)?\b",
    re.IGNORECASE,
)

# Budget-constraint phrasing where "my"/"the"/etc. sits between the
# constraint word and "budget" ("over MY budget", "out of THE budget") --
# the existing "out of budget"/"over budget" keywords are exact substrings
# that don't tolerate anything in between.
_OBJECTION_BUDGET_RE = re.compile(
    r"\b(?:over|out\s+of|beyond|outside|exceeds?|more\s+than|above|tight|"
    r"limited|small|low)\b[^.!?]{0,15}\bbudget\b",
    re.IGNORECASE,
)

# Comparison to a competitor/another source ("competitors charge less",
# "someone else quoted me less") -- "cheaper"/"better price" above already
# catch the common phrasing; this closes the "less"/"lower" variants.
_OBJECTION_COMPETITOR_RE = re.compile(
    r"\b(?:competitors?|someone\s+else|another\s+(?:company|place|site|"
    r"provider|freelancer)|other(?:s)?)\b[^.!?]{0,25}"
    r"\b(?:less|cheaper|lower|better\s+price|better\s+deal)\b",
    re.IGNORECASE,
)

# Intensifier + price-adjective, generalized -- DEFAULT_OBJECTION_KEYWORDS
# above hardcodes specific combinations ("kind of expensive", "quite
# expensive", "a bit expensive") that don't cover every intensifier/
# adjective pairing a client might actually type ("a bit steep", "a little
# high", "seems steep", "bit steep" without the leading "a"). One general
# pattern instead of enumerating every combination. "very" is deliberately
# NOT in this intensifier list -- "very expensive" is already a literal
# DEFAULT_OBJECTION_KEYWORDS entry, and adding bare "very" here caught
# false-positiving on "very much" in unrelated, often positive sentences
# ("I appreciate this very much, let's go ahead") since "much" is one of
# the adjectives below.
_OBJECTION_INTENSIFIER_ADJECTIVE_RE = re.compile(
    r"\b(?:(?:a\s+)?bit|(?:a\s+)?little|kind\s*of|sort\s*of|quite|seems?|"
    r"pretty|fairly|rather)\b[^.!?]{0,15}"
    r"\b(?:expensive|high|steep|pricey|costly|much)\b",
    re.IGNORECASE,
)

# Negotiation/flexibility requests beyond the bare "negotiate" keyword --
# "negotiate" as a literal substring doesn't match "negotiation"
# (different word form), and "room for negotiation"/"any flexibility on
# price"/"wiggle room" don't contain "negotiate" at all. "negotiat*" stays
# a standalone (no price-context required) trigger -- in a sales chat it
# essentially always means price/deal negotiation, unlike "flexib*", which
# very commonly describes something else entirely (a flexible schedule, a
# flexible deadline) -- that one only counts as an objection when it
# actually co-occurs with a price-related word nearby.
_OBJECTION_FLEXIBILITY_RE = re.compile(
    r"\bnegotiat\w*\b|\bwiggle\s*room\b|"
    r"\broom\s+(?:for|to)\s+(?:negotiat\w*|move\w*)\b|"
    r"\bflexib\w*\b[^.!?]{0,20}\b(?:price|rate|cost|payment|budget|amount|fee)\b|"
    r"\b(?:price|rate|cost|payment|budget|amount|fee)\b[^.!?]{0,20}\bflexib\w*\b",
    re.IGNORECASE,
)

# Expectation-mismatch ("more than I expected", "wasn't expecting it to be
# this much", "didn't expect it to be this expensive") -- a client
# comparing the quote to what they assumed it would cost, without using
# any word ("expensive", "high", "afford"...) the checks above look for.
# The trailing-word list is deliberately narrow (price-specific adjectives
# only) -- an earlier draft also included "this"/"that"/"more" as trailing
# words, which false-positived on completely unrelated, often positive
# sentences ("I expect this to work well", "I expect that to be fine",
# "that was more than expected in a good way") purely because they
# contain "expect" near a common pronoun, caught and fixed before shipping.
_OBJECTION_EXPECTATION_RE = re.compile(
    r"\b(?:more|higher)\s+than\s+(?:i\s+)?(?:expected|thought|anticipated)\b|"
    r"\bexpect\w*\b[^.!?]{0,25}\b(?:much|expensive|high|costly|steep|pricey)\b",
    re.IGNORECASE,
)

# "Knock/take X off", "N% off", "any percentage off" -- a specific ask for
# a discount amount, distinct from the bare "discount" keyword's wording.
_OBJECTION_TAKE_OFF_RE = re.compile(
    r"\b(?:knock|take)\s+(?:something\s+|some\s+)?off\b|"
    r"\d+\s*%\s*off\b|\bpercent(?:age)?\s+off\b",
    re.IGNORECASE,
)

# Terse "still not satisfied, keep negotiating" insistence, typed as few
# words as possible after already receiving one discount/script offer
# ("still more", "still high", "not enough", "do better") -- none of these
# mention "price"/"expensive"/"afford"/etc. at all, so every check above
# misses them, and support_pipeline._route_sales's own agreement catch-all
# then wrongly reads "still more" as the client finally agreeing to pay --
# the live-issue report this family closes. Deliberately does NOT include
# genuinely ambiguous-but-positive short replies ("ok fine", "sure why
# not") -- support_pipeline.py's own test suite
# (test_non_exact_agreement_phrase_still_asks_gateway) already covers, and
# depends on, those falling through to the agreement catch-all instead;
# only phrases with a clear negative/insisting polarity belong here. "keep
# going" was in an earlier draft and removed -- caught false-positiving on
# "yes keep going with the order"/"alright keep going" (encouragement to
# proceed, not a request to keep negotiating), too ambiguous to keep.
_OBJECTION_INSISTENCE_RE = re.compile(
    r"\bstill\b[^.!?]{0,20}\b(?:more|high|expensive|not\s+enough|too\s+much)\b|"
    r"\b(?:not\s+enough|not\s+good\s+enough|need\s+more|give\s+me\s+more|"
    r"more\s+please|any\s+more\s+off|do\s+better|"
    r"better\s+than\s+that)\b",
    re.IGNORECASE,
)

_OBJECTION_REGEXES = (
    _OBJECTION_TOO_X_RE,
    _OBJECTION_REDUCE_PRICE_RE,
    _OBJECTION_PRICE_ADJECTIVE_RE,
    _OBJECTION_AFFORD_RE,
    _OBJECTION_BUDGET_RE,
    _OBJECTION_COMPETITOR_RE,
    _OBJECTION_INTENSIFIER_ADJECTIVE_RE,
    _OBJECTION_FLEXIBILITY_RE,
    _OBJECTION_EXPECTATION_RE,
    _OBJECTION_TAKE_OFF_RE,
    _OBJECTION_INSISTENCE_RE,
)


def detect_price_objection(text: str, *, keywords: list[str] | None = None) -> str | None:
    """Returns the matched keyword, or None."""
    lowered = (text or "").lower()
    for keyword in keywords or DEFAULT_OBJECTION_KEYWORDS:
        if keyword and keyword.lower() in lowered:
            return keyword
    for pattern in _OBJECTION_REGEXES:
        match = pattern.search(text or "")
        if match:
            return match.group(0)
    return None


# ─── Demo/end-to-end sales flow: price query -> quote, agreement -> payment
# link. Not from a Support/Sales Bot Script section -- Engine Room's real
# contract has no formal "price agreed, generate a link now" signal, so
# these two detectors + support_pipeline._route_sales's use of them are a
# deliberately simple, clearly-scoped convention for exercising the full
# quote -> (objection -> negotiate)* -> agree -> payment-link loop against
# the mock Engine Room end to end. Treat this as a demo convenience, not a
# literal transcription of a Sales Bot Script rule the way DEFAULT_OBJECTION_
# KEYWORDS above is. ──────────────────────────────────────────────────────

DEFAULT_PRICE_QUERY_KEYWORDS = [
    "how much",
    "what's the price",
    "whats the price",
    "what is the price",
    "price for",
    "how much would it cost",
    "how much does it cost",
    "how much will it cost",
    "how much is it",
    "what's the cost",
    "whats the cost",
    "what would it cost",
    "get a quote",
    "give me a quote",
    "pricing",
    "cost of",
    "show me the price",
    "show the price",
    "show me price",
    "show price",
    "please show the price",
    "tell me the price",
    "let's see the price",
    "lets see the price",
]

DEFAULT_AGREEMENT_KEYWORDS = [
    "i agree",
    "sounds good",
    "let's proceed",
    "lets proceed",
    "let's do it",
    "lets do it",
    "i'll take it",
    "ill take it",
    "go ahead",
    "that works",
    "deal",
    "i accept",
    "okay let's",
    "ok let's",
    "yes let's proceed",
    "yes please proceed",
    "send me the payment link",
    "send the payment link",
]


def detect_price_query(text: str, *, keywords: list[str] | None = None) -> str | None:
    """Returns the matched keyword, or None. Only meaningful in sales mode
    with no quote already on the table -- see support_pipeline._route_sales."""
    lowered = (text or "").lower()
    for keyword in keywords or DEFAULT_PRICE_QUERY_KEYWORDS:
        if keyword and keyword.lower() in lowered:
            return keyword
    return None


# ─── Proactive quoting: a client who has given enough task detail to quote
# on shouldn't have to explicitly ask "how much" -- Support/Sales Bot Script
# intent is "gather the minimum, then quote", not "wait to be asked". These
# two signals are additional (OR'd with detect_price_query in
# support_pipeline._route_sales), not a replacement for it. ─────────────────

DEFAULT_TASK_TOPIC_SIGNALS = [
    "topic is",
    "topic:",
    "the topic",
    "topic about",
    "on the subject of",
    "my topic",
]

DEFAULT_REQUIREMENTS_COMPLETE_SIGNALS = [
    "no other requirement",
    "no further requirement",
    "no specific requirement",
    "no more requirement",
    "no additional requirement",
    "nothing else",
    "that's all",
    "thats all",
    "that is all",
    "you can choose",
    "you choose",
    "your choice",
    "up to you",
    "choose any",
    "any heading",
    "as you see fit",
    "no more requirements",
]


def detect_task_topic_given(text: str, *, keywords: list[str] | None = None) -> str | None:
    """Returns the matched signal, or None -- a client stating their subject/
    topic (e.g. "topic is X") on top of an already-mentioned task type
    (essay/report/assignment, established earlier in the conversation) is
    enough to quote on; see support_pipeline._route_sales for how this is
    combined with the rest of the turn's context.

    Requires actual content *after* the matched phrase -- a bare "the topic"
    or "my topic" with nothing following it used to match on the phrase
    alone, which is exactly a sentence fragment cut short mid-thought (e.g.
    someone typing "the topic" / "is about" / "X" as three separate
    messages), not a real topic statement -- that false match used to fire
    a full price quote off zero actual topic content."""
    lowered = (text or "").lower()
    for keyword in keywords or DEFAULT_TASK_TOPIC_SIGNALS:
        if not keyword:
            continue
        idx = lowered.find(keyword.lower())
        if idx == -1:
            continue
        remainder = lowered[idx + len(keyword):].strip(" .,:;!?")
        if remainder:
            return keyword
    return None


# A client very often states task type + topic in one natural sentence
# ("write a report on X", "essay about Y", "assignment regarding Z") without
# ever saying the literal word "topic" -- DEFAULT_TASK_TOPIC_SIGNALS above
# only catches the explicit phrasing. This regex catches the far more common
# "<task type> ... on/about/regarding <subject>" shape in a single message,
# so a fully-detailed first message can be quoted immediately instead of
# going through an unnecessary confirmation round-trip.
DEFAULT_TASK_TYPE_KEYWORDS = [
    "report",
    "essay",
    "assignment",
    "paper",
    "thesis",
    "dissertation",
    "dissertation chapter",
    "case study",
    "coursework",
    "homework",
    "project",
    "presentation",
    "viva",
    "viva voce",
    "exam",
    "quiz",
    "portfolio",
    "proposal",
    "capstone",
    "article",
    "translation",
    "poster",
    "speech",
    "seminar",
    "manuscript",
]

_TASK_WITH_TOPIC_PATTERN = re.compile(
    r"\b(" + "|".join(re.escape(k) for k in DEFAULT_TASK_TYPE_KEYWORDS) + r")\b"
    r"[^.!?]{0,25}\b(on|about|regarding|covering)\b\s+\S",
    re.IGNORECASE,
)


def detect_task_with_topic(text: str) -> str | None:
    """Returns the matched snippet, or None. Pure regex, no LLM call --
    matches e.g. "report on digital transformation", "essay about climate
    change", "assignment regarding X"."""
    match = _TASK_WITH_TOPIC_PATTERN.search(text or "")
    return match.group(0) if match else None


DEFAULT_DECLINE_SIGNALS = {
    "no",
    "no.",
    "nope",
    "not yet",
    "not now",
    "wait",
    "hold on",
    "one sec",
    "one second",
    "give me a second",
    "give me a minute",
    "let me think",
    "not really",
    "hang on",
}

# Agreement/decline-catch-all audit (CLAUDE.md's "Live-issue fixes"
# section) -- DEFAULT_DECLINE_SIGNALS above requires the WHOLE message to
# exactly equal one of a dozen fixed phrases, so any realistic variation
# ("wait a sec", "give me a moment", "let me think about it", "I'll get
# back to you") fell through entirely. The consequence isn't harmless --
# `detect_decline_reply` gates both `_route_sales` catch-alls (agreement-
# after-negotiation and confirmation-after-price-offer): a real "hold on,
# let me think" that isn't recognised gets read as the client *agreeing*
# to proceed or wanting the price shown, instead of asking for a pause.
# One general pattern per phrasing shape, matching this file's established
# style, rather than enumerating every "please"/"a sec"/"a moment" variant
# as its own fixed phrase.
_DECLINE_PAUSE_RE = re.compile(
    r"\b(?:wait|hold\s*on|hang\s*on|give\s+me)\b[^.!?]{0,20}"
    r"\b(?:sec|secs|second|seconds|min|mins|minute|minutes|moment|moments|time)\b|"
    r"\bone\s+moment\b|\bjust\s+a\s+(?:sec|second|moment)\b|"
    r"\bactually\s+wait\b|"
    r"\blet\s+me\s+think\b|"
    r"\b(?:let\s+me|can\s+i|i'?ll)\s+get\s+back\s+to\s+you\b|"
    r"\bi\s+need\s+more\s+time\b|\bgive\s+me\s+(?:some|a\s+bit\s+of)\s+time\b|"
    r"\bnot\s+right\s+now\b|\bstill\s+thinking\b",
    re.IGNORECASE,
)


def detect_decline_reply(text: str) -> bool:
    """True for a clear "not yet" / "wait" / "let me think" reply, asking
    for a pause rather than answering the question -- used to stop
    ``_last_bot_reply_offered_price_choice``'s broad "any reply counts as
    wanting the price" rule and ``_route_sales``'s agreement catch-all
    (support_pipeline.py) from firing when the client is explicitly asking
    for more time. The exact-phrase set above stays a fast, safe first
    check (deliberately strict -- a bare "no"/"wait" is only this
    unambiguous as the *entire* message); the regex below catches the
    realistic variations around it without needing the whole message to be
    only that phrase."""
    stripped = (text or "").strip()
    lowered = stripped.lower().rstrip(".!")
    if lowered in DEFAULT_DECLINE_SIGNALS:
        return True
    return bool(_DECLINE_PAUSE_RE.search(stripped))


def detect_requirements_complete(text: str, *, keywords: list[str] | None = None) -> str | None:
    """Returns the matched signal, or None -- a client saying "no other
    requirements" / "you choose" / "that's all" etc. is telling the bot to
    stop asking questions and move to pricing."""
    lowered = (text or "").lower()
    for keyword in keywords or DEFAULT_REQUIREMENTS_COMPLETE_SIGNALS:
        if keyword and keyword in lowered:
            return keyword
    return None


# A thumbs-up/OK-hand/checkmark emoji, and nothing else in the message, is
# an unambiguous "yes" when replying to "would you like to go ahead with
# this?" -- scenario-matrix item "client sends only an emoji, interpret
# based on context: if waiting confirmation, continue". Covers 👍 with every
# Unicode skin-tone modifier, 👌, and ✅.
_EMOJI_AGREEMENT_RE = re.compile(
    r"^[\U0001F44D\U0001F44C\U0001F3FB-\U0001F3FF✅\s]+$"
)


def detect_price_agreement(text: str, *, keywords: list[str] | None = None) -> str | None:
    """Returns the matched keyword, or None. Deliberately gated by the caller
    on an existing ``Conversation.last_quoted_price`` (support_pipeline.py) so
    a bare "yes"/"ok" elsewhere in a conversation can't accidentally trigger
    a payment link -- this function itself has no such context."""
    lowered = (text or "").strip().lower()
    for keyword in keywords or DEFAULT_AGREEMENT_KEYWORDS:
        if keyword and keyword.lower() in lowered:
            return keyword
    stripped = (text or "").strip()
    if stripped and _EMOJI_AGREEMENT_RE.match(stripped):
        return "emoji-agreement"
    # Bare "yes"/"ok"/"okay"/"sure" (and a few unambiguous casual variants --
    # "ok fine", "alright then", "sure why not") replies only count as
    # agreement when that's essentially the whole message -- avoids "yes but
    # can you tell me more" false-positiving into a payment link. These
    # specific casual phrasings are deterministic fast-path pre-checks (§5:
    # "keep the deterministic detectors as fast-path/high-confidence
    # pre-checks") for exactly the unambiguous shapes the sales-flow LLM
    # intent classifier's own prompt cites as its own worked examples of
    # "agreement" -- kept here too so this still resolves correctly with no
    # AI config configured at all (classify_sales_reply_intent's own
    # documented degrade-to-unclear guard would otherwise make these stop
    # working without an LLM, a real regression from the pre-existing,
    # already-tested "ok fine" behaviour).
    if lowered in {
        "yes", "ok", "okay", "sure", "yes please", "ok great", "okay great",
        "ok fine", "okay fine", "alright", "alright then", "sure why not",
    }:
        return lowered
    return None


PAYMENT_METHOD_KEYWORDS: dict[str, list[str]] = {
    # The client-facing labels below are what clients actually see, so they
    # must also be accepted as input -- someone shown "Direct Payment" will
    # reply "direct payment", not "stripe".
    "stripe": ["stripe", "direct payment", "direct pay"],
    "meezan": [
        "meezan",
        "meezanbank",
        "meezan bank",
        "bank transfer",
        "banktransfer",
        "transfer",
    ],
}

# Single source of truth for how each gateway is NAMED to the client. The
# stored/queried values stay "stripe"/"meezan" (Engine Room's contract and
# every existing row), only the display label changes -- previously ~12 sites
# each did their own .capitalize() or hardcoded "Stripe or Meezan".
PAYMENT_METHOD_LABELS: dict[str, str] = {
    "stripe": "Direct Payment",
    "meezan": "Bank Transfer (Meezan)",
}

# The "which gateway?" prompt, built from the labels so it can never drift.
PAYMENT_METHOD_CHOICE_TEXT = " or ".join(PAYMENT_METHOD_LABELS.values())


def payment_method_label(method: str | None) -> str:
    """Client-facing name for a stored gateway value. Unknown/absent values
    fall back to a capitalised form so nothing ever renders as ``None``."""
    if not method:
        return ""
    return PAYMENT_METHOD_LABELS.get(method.strip().lower(), method.capitalize())


def detect_payment_method(text: str) -> str | None:
    """Returns ``"stripe"``/``"meezan"`` (the Sales & Support Agent Script's
    two supported gateways) or ``None`` if the message doesn't clearly name
    one -- caller (support_pipeline.py) re-asks rather than guessing.

    Accepts both the internal names and the client-facing labels
    (``PAYMENT_METHOD_LABELS``), since clients reply with whatever the bot
    showed them. Meezan is matched first: its aliases are the more specific
    ones ("bank transfer"), and "transfer" alone should not be shadowed."""
    lowered = (text or "").lower()
    for method in ("meezan", "stripe"):
        if any(keyword in lowered for keyword in PAYMENT_METHOD_KEYWORDS[method]):
            return method
    return None


CONTINUE_PREVIOUS_ORDER_KEYWORDS = [
    "continue",
    "keep the old",
    "keep the previous",
    "keep previous",
    "stick with",
    "proceed with previous",
    "proceed with the previous",
    "previous one",
    "the old one",
    "old order",
    "existing order",
    "that one",
    "go with the previous",
]

CANCEL_PREVIOUS_ORDER_KEYWORDS = [
    "cancel",
    "start new",
    "start fresh",
    "new one",
    "the new one",
    "forget the old",
    "forget that one",
    "drop the old",
    "drop that one",
]


def detect_cancel_or_continue_choice(text: str) -> str | None:
    """Returns ``"cancel"``/``"continue"`` or ``None`` -- the answer to
    ``support_pipeline._route_sales``'s "you have an unpaid order on file,
    continue with that one or cancel it and start the new one?" question.
    Cancel keywords are checked first since "new one" / "start fresh" are
    common enough that they shouldn't be swallowed by an accidental overlap
    with a continue-flavored phrase in the same message."""
    lowered = (text or "").lower()
    if any(keyword in lowered for keyword in CANCEL_PREVIOUS_ORDER_KEYWORDS):
        return "cancel"
    if any(keyword in lowered for keyword in CONTINUE_PREVIOUS_ORDER_KEYWORDS):
        return "continue"
    return None


INSTALMENT_KEYWORDS = [
    "instalment",
    "installment",
    "instalments",
    "installments",
    "in parts",
    "split payment",
    "split it",
    "payment plan",
    "in installments",
    "in instalments",
    "monthly",
]

FULL_PAYMENT_KEYWORDS = [
    "full payment",
    "pay in full",
    "full amount",
    "one time",
    "one-time",
    "all at once",
    "full",
    "upfront",
    "up front",
]


# A negation immediately preceding a keyword flips its meaning ("no need for
# installment", "not interested in a payment plan"). The trailing
# ``[^.!?;,]{0,15}$`` is load-bearing: it anchors the negator to the text
# *right before* the keyword and refuses to cross a clause boundary, so
# "no problem, instalments please" is NOT read as a negation (the comma
# blocks it) while "no need for installment option" is.
_NEGATION_PREFIX_RE = re.compile(
    r"\b(?:no|not|dont|don'?t|do\s+not|never|without|skip|avoid|"
    r"no\s+need\s+(?:for|of)|instead\s+of|rather\s+than|not\s+interested\s+in)\b"
    r"[^.!?;,]{0,15}$",
    re.IGNORECASE,
)


# A first-person affirmative clause between a bare "no" and the keyword
# means the "no" is a discourse marker rejecting the PREVIOUS offer, and the
# keyword is what the client is switching TO -- "no i go with installment
# plan" (live transcript: read as a negated mention, so the plan switch fell
# through to the LLM, which re-served the stale full-amount link). Only
# applies to the standalone "no"; "don't want", "not interested in" etc.
# carry their negation through the verb and stay negations.
_DISCOURSE_NO_SUBJECT_RE = re.compile(r"\b(?:i|we|i'?ll|i'?d|let'?s|lets)\b", re.IGNORECASE)


def _is_negated(lowered: str, idx: int, *, window: int = 25) -> bool:
    """True when the keyword starting at ``idx`` is directly negated by the
    text just before it. Generic -- used by ``detect_payment_plan_choice``;
    deliberately NOT retrofitted onto the other detectors in this module,
    each of which would need its own regression sweep first."""
    prefix = lowered[max(0, idx - window):idx]
    while True:
        match = _NEGATION_PREFIX_RE.search(prefix)
        if match is None:
            return False
        matched = match.group(0)
        # Bare discourse "no" + affirmative subject ("no i go with...",
        # "no we want...") -> not a negation of THIS keyword. Drop that "no"
        # and re-check the remainder, so a real negator sitting between it
        # and the keyword ("no i don't want instalments") still counts.
        if re.match(r"no\b", matched) and _DISCOURSE_NO_SUBJECT_RE.search(matched[2:]):
            prefix = prefix[match.start() + 2:]
            continue
        return True


def _first_unnegated_keyword(lowered: str, keywords: list[str]) -> int | None:
    """Index of the earliest occurrence of any keyword that is not negated,
    or ``None`` when the family is absent or every mention of it is negated."""
    best: int | None = None
    for keyword in keywords:
        start = 0
        while True:
            idx = lowered.find(keyword, start)
            if idx == -1:
                break
            if not _is_negated(lowered, idx):
                if best is None or idx < best:
                    best = idx
                break
            start = idx + 1
    return best


def detect_payment_plan_choice(text: str) -> str | None:
    """Returns ``"instalment"``/``"full"`` (ARCHITECTURE.md §3.1's
    ``POST /instalments/create`` row vs. the existing single-payment-link
    flow) or ``None`` if the message doesn't clearly say either -- caller
    (support_pipeline.py) re-asks rather than guessing.

    Negation-aware: a keyword the client explicitly ruled out doesn't count.
    "no need for installment option, give me full amount link" used to return
    ``"instalment"`` (instalment keywords were tested first, unconditionally,
    and that sentence contains both families) -- so the bot affirmatively
    confirmed the *opposite* of what was asked. Now only un-negated mentions
    are considered.

    A lone *negated* mention ("no instalments please") returns ``None`` rather
    than inferring the opposite -- ruling one option out is not the same as
    choosing the other, and the caller's existing re-ask path handles it. When
    both families appear un-negated, instalment still wins, since bare "full"
    is common filler elsewhere."""
    lowered = (text or "").lower()
    instalment_idx = _first_unnegated_keyword(lowered, INSTALMENT_KEYWORDS)
    full_idx = _first_unnegated_keyword(lowered, FULL_PAYMENT_KEYWORDS)
    if instalment_idx is not None:
        return "instalment"
    if full_idx is not None:
        return "full"
    return None


_PAYMENT_LINK_QUERY_RE = re.compile(
    r"\b(?:where|send|resend|re-send|share|give|get|didn'?t\s+get|"
    r"haven'?t\s+(?:got|received)|not\s+received|can'?t\s+find)\b[^.!?]{0,40}"
    r"\b(?:link|invoice|payment\s+page)\b|"
    r"\b(?:payment\s+link|link)\b[^.!?]{0,20}\b(?:again|please|pls)\b|"
    r"^\s*(?:link|payment\s+link)\s*\??\s*$",
    re.IGNORECASE,
)


def detect_payment_link_query(text: str) -> bool:
    """True when the client is asking for the payment link they were already
    sent ("where is the link?", "send it again", "didn't get the link").

    Deliberately simple: it is only ever consulted once a payment link has
    actually been issued AND the conversation is in the post-link stage, so
    the surrounding state carries the disambiguation and this pattern doesn't
    have to. Exists so that turn is answered from
    ``Conversation.payment_link`` deterministically -- previously it fell
    through to the LLM, which was told to "remind them the payment link is
    still valid" while having no access to the URL, and duly invented one."""
    return bool(_PAYMENT_LINK_QUERY_RE.search(text or ""))


# A client asserting they have PAID -- past tense / completed. Deliberately
# keyed on completed-payment wording ("i paid", "payment done", "transferred")
# and NOT on the verb "pay" (future/plan: "can i pay", "how do i pay", "i will
# pay"), so an offer to pay or a question about paying is never read as a
# claim. Only ever consulted in the post-link state, so the surrounding state
# carries the disambiguation.
_PAYMENT_CLAIM_RE = re.compile(
    r"\b(?:"
    r"paid"                                                        # i paid / paid it / already paid
    r"|payment\s+(?:is\s+)?(?:done|made|complete[d]?|sent|through|processed)"
    r"|(?:i|we)\s+(?:have\s+|just\s+|already\s+)?(?:made|sent|completed|did|finished)\s+(?:the\s+)?payment"
    r"|transferred(?:\s+the\s+(?:money|amount|payment|funds))?"
    r"|(?:money|amount|funds)\s+(?:sent|transferred)"
    r"|sent\s+(?:the\s+)?(?:money|payment|amount|funds)"
    r")\b",
    re.IGNORECASE,
)


# A first-person "pay" that, in broken/present-tense English, asserts a payment
# was made ("i pay the payment", "i pay it now", "we pay already"). Accepted as
# a claim ONLY when it is NOT a future/hypothetical/question -- the guard below
# rejects "i will pay", "can i pay", "how do i pay", "i want to pay".
_PAY_PRESENT_CLAIM_RE = re.compile(r"\b(?:i|we)\s+(?:just\s+|already\s+)?pay(?:ing|ed)?\b", re.IGNORECASE)
_PAY_FUTURE_OR_QUESTION_RE = re.compile(
    r"\b(?:will|shall|can|could|would|should|how|when|where|want\s+to|"
    r"going\s+to|gonna|let\s+me|may\s+i|to\s+pay|before\s+i|need\s+to|"
    r"have\s+to|about\s+to|ready\s+to)\b|'ll\b|\bpay\?",
    re.IGNORECASE,
)


def detect_payment_claim(text: str) -> bool:
    """True when the client asserts they have already PAID -- so the bot can
    verify against the real gateway status instead of taking their word (or,
    worse, an LLM's invented confirmation).

    Two shapes: the past-tense/completed forms (``_PAYMENT_CLAIM_RE`` -- "i
    paid", "payment done", "transferred"), and a first-person present-tense
    ``i/we pay`` assertion that ISN'T a future/question ("i pay the payment"
    means "I've paid"; "can i pay" / "i will pay" do not)."""
    t = text or ""
    if _PAYMENT_CLAIM_RE.search(t):
        return True
    if _PAY_PRESENT_CLAIM_RE.search(t) and not _PAY_FUTURE_OR_QUESTION_RE.search(t):
        return True
    return False


# A client ASKING whether their payment landed ("is my payment confirmed?",
# "did it go through?", "have you received it?"). Routed through the same real
# status check as a claim, so the answer is the gateway's, never the LLM's.
_PAYMENT_STATUS_QUERY_RE = re.compile(
    r"\b(?:"
    r"(?:is|has)\s+(?:my|the|it|this)?\s*payment\s+(?:been\s+)?(?:confirm|receiv|process|complet|go|went|through)"
    r"|payment\s+confirm(?:ed)?\??$"
    r"|did\s+(?:it|the\s+payment|my\s+payment|you\s+get)\s+(?:go\s+through|come\s+through|arrive|receive)?"
    r"|(?:have|did)\s+you\s+(?:receiv|get)"
    r"|any\s+(?:update|confirmation)\s+on\s+(?:my\s+)?payment"
    r")",
    re.IGNORECASE,
)


def detect_payment_status_query(text: str) -> bool:
    """True when the client is ASKING whether their payment has been
    received/confirmed -- answered from the real gateway status, never guessed."""
    return bool(_PAYMENT_STATUS_QUERY_RE.search(text or ""))


DEFAULT_INSTALMENT_COUNT = 2
INSTALMENT_INTERVAL_DAYS = 30


def build_instalment_schedule(
    total: float,
    *,
    count: int = DEFAULT_INSTALMENT_COUNT,
    interval_days: int = INSTALMENT_INTERVAL_DAYS,
    deadline: "date | None" = None,
    max_months: int | None = None,
) -> list[dict[str, Any]]:
    """Demo-only even split, same spirit as ``compute_total_price`` above --
    Engine Room owns the real instalment terms; this only needs to produce a
    schedule shape that satisfies ARCHITECTURE.md §3.1's ``POST
    /instalments/create`` contract row (``order_id, plan_type, schedule[]``).
    First instalment is due today (the sale date -- "paid upfront"); any
    rounding remainder is folded into the last instalment so the schedule
    always sums exactly to ``total``.

    S11's two hard date rules are enforced here:

    * **"All instalments must be completed before the actual deadline."** When
      a ``deadline`` is given, the LAST instalment lands on/just before it, and
      the instalments are spread evenly between today and that date. So a
      single assignment due in two weeks gets its 50% second payment *before*
      the deadline, not the naive one-month-later date that fell after it.
    * **DBA "maximum 1 year total".** ``max_months`` caps the span the same way.

    When neither bound bites, the cadence is the script's plain monthly one
    (``interval_days`` apart), unchanged from before -- so callers that pass no
    ``deadline``/``max_months`` (and the test contract) behave exactly as they
    did."""
    share = round(total / count, 2)
    today = datetime.now(timezone.utc).date()

    # The natural last-instalment date at the monthly cadence.
    last = today + timedelta(days=interval_days * (count - 1))
    # DBA "maximum 1 year total" (~30.4 days/month).
    if max_months:
        span_cap = today + timedelta(days=int(round(30.4 * int(max_months))))
        if last > span_cap:
            last = span_cap
    # "All instalments must be completed before the actual deadline." A one-day
    # buffer keeps the final payment strictly before it.
    if deadline is not None:
        deadline_cap = deadline - timedelta(days=1)
        if last > deadline_cap:
            last = deadline_cap
    # A very near (or past) deadline pulled the span to nothing -> everything is
    # effectively upfront; never emit a date before today. (Genuinely urgent
    # orders are already forced to full payment upstream.)
    if last < today:
        last = today

    span_days = (last - today).days
    schedule: list[dict[str, Any]] = []
    running_total = 0.0
    for i in range(count):
        amount = share if i < count - 1 else round(total - running_total, 2)
        running_total += amount
        # Evenly spaced today..last. With no bound this reproduces the exact
        # monthly cadence (span_days == interval_days*(count-1)); with a bound
        # it compresses evenly so the last instalment respects the deadline.
        offset = 0 if count <= 1 else round(span_days * i / (count - 1))
        due_date = today + timedelta(days=offset)
        schedule.append({"amount": amount, "due_date": due_date.isoformat()})
    return schedule


# ─── Deadline clarification + delivery questions (demo/conversation-
# quality convenience, same status as the price/negotiation detectors
# above -- not a Sales/Support Bot Script transcription, and explicitly
# scoped as "mock" logic per the live-issue report this closes: a real
# Backend Delivery module doesn't exist yet). A client stating a *relative*
# deadline ("Friday", "next week", "tomorrow evening") without an explicit
# date is genuinely ambiguous -- "Friday" could mean this Friday or next
# Friday depending on when it's said -- so it's confirmed once, stored, and
# never re-asked, matching `Conversation.confirmed_deadline`/`pending_
# deadline_clarification` in support_pipeline.py. An explicit date already
# given ("20/07/2026", "20th July") needs no clarification at all. ────────

_EXPLICIT_DATE_RE = re.compile(
    r"\b\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\b|"
    r"\b\d{4}-\d{1,2}-\d{1,2}\b|"
    r"\b\d{1,2}(?:st|nd|rd|th)?\s+(?:jan\w*|feb\w*|mar\w*|apr\w*|may|jun\w*|"
    r"jul\w*|aug\w*|sep\w*|oct\w*|nov\w*|dec\w*)\b|"
    r"\b(?:jan\w*|feb\w*|mar\w*|apr\w*|may|jun\w*|jul\w*|aug\w*|sep\w*|"
    r"oct\w*|nov\w*|dec\w*)\s+\d{1,2}(?:st|nd|rd|th)?\b",
    re.IGNORECASE,
)

_AMBIGUOUS_DEADLINE_RE = re.compile(
    r"\b(?:by|on|before|due)?\s*(?:this|next|coming)?\s*"
    r"(?:tomorrow\s+(?:morning|afternoon|evening|night)|tomorrow|tonight|"
    r"monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
    r"next\s+week|this\s+week|end\s+of\s+(?:the\s+)?(?:month|week))\b",
    re.IGNORECASE,
)


def detect_ambiguous_deadline(text: str) -> str | None:
    """A deadline mention that does NOT pin a single date, or ``None``.

    Returns ``None`` when the message already carries a fully-resolved date
    (nothing to clarify) or mentions no deadline at all.

    A **year-less written date** ("20 August", "24 July") counts as ambiguous
    here. It looks explicit and matches ``_EXPLICIT_DATE_RE``, so it used to
    suppress this check entirely -- the client got no clarification at all and
    the date was stored verbatim with no ISO form. Which year is a real
    question: a January enquiry about "20 August" could mean either, and being
    a year out is not a rounding error on something the price depends on."""
    if not text:
        return None
    # Fully resolved (carries a year, or is a resolvable relative form) --
    # nothing to clarify.
    if detect_explicit_deadline(text):
        return None
    # Looks like a date but didn't resolve -> the year is missing.
    match = _EXPLICIT_DATE_RE.search(text)
    if match:
        return match.group(0).strip()
    match = _AMBIGUOUS_DEADLINE_RE.search(text)
    return match.group(0).strip() if match else None


# "today"/"tonight" and "tomorrow" are the only relative deadlines that are
# UNAMBIGUOUS relative to the current date -- unlike a named weekday
# ("Friday"/"Monday", which could be this week or next) or a vaguer range
# ("next week", "end of month"). These two can be auto-resolved to a real
# date; everything else must still be confirmed as an exact date by the
# caller. "tomorrow" is checked before "today" so "tomorrow" never matches
# the today branch.
_RELATIVE_TOMORROW_RE = re.compile(r"\btomorrow\b", re.IGNORECASE)
_RELATIVE_TODAY_RE = re.compile(r"\b(?:today|tonight)\b", re.IGNORECASE)


# A weekday is only an exact date when it carries a qualifier saying WHICH
# one: "next Friday", "this Friday", "upcoming Friday". A bare "Friday" is
# genuinely ambiguous (this week's or next week's?) and must be clarified,
# never guessed -- the whole price depends on the turnaround.
_WEEKDAY_NAMES = {
    "monday": 0, "mon": 0, "tuesday": 1, "tue": 1, "tues": 1,
    "wednesday": 2, "wed": 2, "thursday": 3, "thu": 3, "thur": 3, "thurs": 3,
    "friday": 4, "fri": 4, "saturday": 5, "sat": 5, "sunday": 6, "sun": 6,
}
_QUALIFIED_WEEKDAY_RE = re.compile(
    r"\b(?P<qualifier>next|this|coming|upcoming|following)\s+"
    r"(?P<weekday>monday|mon|tuesday|tues?|wednesday|wed|thursday|thurs?|thu|"
    r"friday|fri|saturday|sat|sunday|sun)\b",
    re.IGNORECASE,
)

# A duration stated relative to "now" -- "10 days", "in 2 weeks", "within 3
# months", "a week". Distinct from a SPAN like "next week"/"end of month"
# (``_AMBIGUOUS_DEADLINE_RE``): a duration names a quantity of time, which is
# exact once anchored to today, the same way "tomorrow" is.
_DURATION_RE = re.compile(
    r"\b(?:in|within|after)?\s*(?P<num>\d+|a|an)\s*"
    r"(?P<unit>day|week|month|hour)s?\b",
    re.IGNORECASE,
)


def _add_months(reference: date, months: int) -> date:
    """``reference`` shifted forward by ``months`` calendar months, clamping
    the day to the target month's length (31 Jan + 1 month -> 28/29 Feb)."""
    month_index = reference.month - 1 + months
    year = reference.year + month_index // 12
    month = month_index % 12 + 1
    day = min(reference.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def resolve_relative_deadline(text: str, *, today: date | None = None) -> str | None:
    """Resolve an unambiguous relative deadline into this project's
    ``DD/MM/YYYY`` display format.

    Resolvable (these ARE exact dates once anchored to today):
      - "today" / "tonight"
      - "tomorrow" (and "tomorrow morning/evening/...")
      - a **qualified** weekday: "next Friday", "this Monday", "upcoming Friday"
      - a duration: "10 days", "in 2 weeks", "within 3 months", "a week",
        "24 hours" -- added to ``today`` (or the reference date)

    Deliberately NOT resolvable, so the caller asks instead of guessing:
      - a bare weekday ("Friday") -- this week's or next week's?
      - "next week", "end of month" -- a SPAN, not a quantity
      - a bare number, a year-less date

    Only ever called from the deadline-handling paths (where the message is
    already about a deadline), so a stray "today"/"tomorrow"/"2 weeks"
    elsewhere can't be misread."""
    if not text:
        return None
    reference = today or datetime.now(timezone.utc).date()
    if _RELATIVE_TOMORROW_RE.search(text):
        target = reference + timedelta(days=1)
    elif _RELATIVE_TODAY_RE.search(text):
        target = reference
    else:
        match = _QUALIFIED_WEEKDAY_RE.search(text)
        if match is not None:
            wanted = _WEEKDAY_NAMES[match.group("weekday").lower()]
            # Always the NEXT occurrence, never today: a deadline stated as a
            # weekday means a day that hasn't happened yet. "next"/"following"
            # skips a further week when the day is still ahead this week,
            # which is how people use it in practice.
            ahead = (wanted - reference.weekday()) % 7
            if ahead == 0:
                ahead = 7
            if match.group("qualifier").lower() in ("next", "following") and ahead < 7:
                ahead += 7
            target = reference + timedelta(days=ahead)
        else:
            duration = _DURATION_RE.search(text)
            if duration is None:
                return None
            # A duration mention alongside an already-complete written date
            # ("20/08/2026, roughly 10 days of work") defers to the explicit
            # date rather than reinterpreting it as "10 days from today".
            if normalize_deadline(text) is not None:
                return None
            num_text = duration.group("num").lower()
            num = 1 if num_text in ("a", "an") else int(num_text)
            unit = duration.group("unit").lower()
            if unit == "hour":
                target = (
                    datetime.combine(reference, datetime.min.time())
                    + timedelta(hours=num)
                ).date()
            elif unit == "day":
                target = reference + timedelta(days=num)
            elif unit == "week":
                target = reference + timedelta(weeks=num)
            else:  # month
                target = _add_months(reference, num)
    return target.strftime("%d/%m/%Y")


# ─── Explicit-deadline date parsing (best-effort, DD/MM/YYYY -- this
# project's own convention, see every worked example throughout this file
# and CLAUDE.md) -- used only to catch a date that's clearly already in the
# past ("24/07/2002" when today is 2026), not as a real calendar/scheduling
# library. A year-less month-name date ("20th July") is deliberately left
# unparsed (returns None, "unknown, trust as given") rather than guessing
# which year was meant. ────────────────────────────────────────────────────
_EXPLICIT_DATE_NUMERIC_RE = re.compile(r"\b(\d{1,2})[/-](\d{1,2})[/-](\d{2,4})\b")
_EXPLICIT_DATE_ISO_RE = re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b")


def parse_deadline_date(text: str) -> date | None:
    """Best-effort parse of an explicit ``DD/MM/YYYY``-style or ISO date out
    of ``text`` into a ``date``, for past/future validation only. Returns
    ``None`` when nothing numerically date-shaped is found, the numbers
    don't form a valid calendar date, or the format is a year-less month
    name (no reliable year to validate against)."""
    if not text:
        return None
    iso = _EXPLICIT_DATE_ISO_RE.search(text)
    if iso:
        year, month, day = (int(g) for g in iso.groups())
        try:
            return date(year, month, day)
        except ValueError:
            return None
    numeric = _EXPLICIT_DATE_NUMERIC_RE.search(text)
    if numeric:
        day_s, month_s, year_s = numeric.groups()
        day, month, year = int(day_s), int(month_s), int(year_s)
        if year < 100:
            year += 2000
        # This project's own convention is DD/MM/YYYY -- if "month" is
        # impossible (>12) but "day" could validly be a month, the two are
        # almost certainly swapped (a client typing MM/DD out of habit)
        # rather than a nonsense date; swap instead of rejecting outright.
        if month > 12 and day <= 12:
            day, month = month, day
        try:
            return date(year, month, day)
        except ValueError:
            return None
    return None


_MONTH_NAME_TO_NUM = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}
# "26 July 2026", "26th July 2026" -> (day, month-name, year)
_MONTH_DMY_RE = re.compile(
    r"\b(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3,9})\.?\s*,?\s*(\d{4})\b",
    re.IGNORECASE,
)
# "July 26 2026", "July 26, 2026" -> (month-name, day, year)
_MONTH_MDY_RE = re.compile(
    r"\b([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?\s*,?\s*(\d{4})\b",
    re.IGNORECASE,
)


def normalize_deadline(text: str) -> str | None:
    """Best-effort canonicalisation of an accepted deadline into ISO
    ``YYYY-MM-DD`` (complete-sales-flow spec: "Normalize every accepted date
    into one canonical internal format"). Handles the four accepted shapes the
    spec lists -- ``26/07/2026`` / ``26-07-2026`` (this project's DD/MM
    convention), ``2026-07-26`` (already ISO), ``26 July 2026`` /
    ``26th July 2026``, and ``July 26 2026`` / ``July 26, 2026``.

    Returns ``None`` when the text has no confidently-parseable full date --
    e.g. a year-less ``20th July`` (the same "don't guess the year" convention
    ``parse_deadline_date`` already follows) -- so the caller can keep the
    original wording verbatim rather than storing a wrong canonical value.
    Purely a formatting helper: does no past/future or validity checking (the
    caller does that separately via ``deadline_is_in_past``).
    """
    if not text:
        return None

    # Numeric + ISO forms reuse the existing parser (handles DD/MM/YYYY,
    # 2-digit years, and the MM/DD-swap heuristic).
    parsed = parse_deadline_date(text)
    if parsed is not None:
        return parsed.isoformat()

    for regex, order in ((_MONTH_DMY_RE, "dmy"), (_MONTH_MDY_RE, "mdy")):
        match = regex.search(text)
        if not match:
            continue
        if order == "dmy":
            day_s, month_s, year_s = match.groups()
        else:
            month_s, day_s, year_s = match.groups()
        month = _MONTH_NAME_TO_NUM.get(month_s[:3].lower())
        if month is None:
            continue
        try:
            return date(int(year_s), month, int(day_s)).isoformat()
        except ValueError:
            return None
    return None


def deadline_is_in_past(text: str, *, today: date | None = None) -> bool:
    """True when ``text`` contains a parseable explicit date that's already
    before ``today`` (defaults to the real current UTC date). ``False`` for
    anything unparseable -- never blocks a deadline this module simply
    can't confidently read as a calendar date."""
    parsed = parse_deadline_date(text)
    if parsed is None:
        return False
    reference = today or datetime.now(timezone.utc).date()
    return parsed < reference


def detect_explicit_deadline(text: str, *, today: date | None = None) -> str | None:
    """An **exact** deadline, normalised to ``DD/MM/YYYY``, or ``None``.

    A deadline is a pricing input: turnaround time drives the price, and the
    instalment schedule has to complete before it. So only a date that
    identifies one specific day counts.

    **Accepted** (all normalise to ``20/08/2026``):
      - any written form carrying a YEAR -- ``20 Aug 2026``, ``20/8/2026``,
        ``aug 20 2026``, ``20-08-2026``, ``2026-08-20``
      - resolvable relative dates -- ``tomorrow``, ``next Friday``,
        ``upcoming Friday``
      - a duration added to today -- ``10 days``, ``in 2 weeks``,
        ``within 3 months``, ``a week`` (see :func:`resolve_relative_deadline`)

    **Rejected** (caller asks for a proper date instead of guessing):
      - a year-less date -- ``20 August``, ``24 July``. Which year? A
        January enquiry about "20 August" could plausibly mean either, and
        being wrong by a year is not a rounding error.
      - a bare weekday -- ``Friday``, ``Monday``
      - a bare number -- ``24``
      - vague spans -- ``next week``, ``end of July``, ``asap``

    Previously this returned the raw matched text with no year requirement,
    so "due 20 August" was stored verbatim as the deadline with no ISO form
    at all -- meaning every downstream date comparison (urgency, instalment
    validation) silently skipped it.
    """
    if not text:
        return None
    # A relative form resolves to a real date and is already DD/MM/YYYY.
    relative = resolve_relative_deadline(text, today=today)
    if relative:
        return relative
    if not _EXPLICIT_DATE_RE.search(text):
        return None
    # Normalise the WHOLE message, not the matched span: `_EXPLICIT_DATE_RE`'s
    # month-name branch stops before the year ("20 August 2026" matches only
    # "20 August"), so testing the span alone rejected every written date
    # that DID carry a year -- the commonest correct form there is.
    # `normalize_deadline` returns None for a genuinely year-less date, which
    # is exactly the test we want.
    iso = normalize_deadline(text)
    if not iso:
        return None
    try:
        return date.fromisoformat(iso).strftime("%d/%m/%Y")
    except ValueError:
        return None


# A client asking to move/change an already-confirmed deadline
# ("actually can you change the deadline", "can we push the deadline back",
# "I need to extend the deadline") -- distinct from stating a deadline for
# the first time. support_pipeline._route_sales uses this to invalidate the
# existing quote and re-quote once the new date is known (Backend TRD's
# pricing depends on turnaround time), rather than silently keeping the old
# quote against a now-wrong deadline.
_DEADLINE_CHANGE_RE = re.compile(
    r"\b(?:change|move|push|extend|reschedule|update|adjust)\b[^.!?]{0,20}"
    r"\bdeadline\b|"
    r"\bdeadline\b[^.!?]{0,20}\b(?:change|move|push|extend|reschedule)\w*\b|"
    r"\b(?:different|new|another)\s+deadline\b",
    re.IGNORECASE,
)


def detect_deadline_change_request(text: str) -> bool:
    """True for "change the deadline" / "push the deadline back" / "I need a
    different deadline" etc. -- a request to revise an *already-confirmed*
    deadline, not the first-time statement ``detect_ambiguous_deadline``/
    ``detect_explicit_deadline`` handle."""
    return bool(_DEADLINE_CHANGE_RE.search(text or ""))


# A client asking to be reminded of the price already quoted ("what was the
# price again?", "how much was it?", "remind me the price") -- answered from
# stored state (``Conversation.last_quoted_price``/``negotiated_price``)
# without disturbing any in-progress state, per the "backward moves are
# legal" rule.
_PRICE_RECAP_RE = re.compile(
    r"\bwhat\s+was\s+the\s+price\b|\bhow\s+much\s+was\s+it\b|"
    r"\bremind\s+me\s+the\s+price\b|\bwhat'?s\s+the\s+price\s+again\b|"
    r"\bprice\s+again\b|\bwhat\s+(?:did\s+)?(?:we|you)\s+agree(?:d)?\s+on\b|"
    # A short, bare repeat of the price question itself ("price?", "how
    # much?", "what's the price?", "cost?") once a quote already exists --
    # scenario-matrix item "client asks the same price question
    # repeatedly": should reuse the cached figure, not trigger a fresh
    # quote/negotiation-advance call (the caller only invokes this detector
    # once ``last_quoted_price`` is already set, so this is safely scoped
    # to "repeat" rather than "first ask").
    r"^\s*(?:price|cost|how\s+much(?:\s+is\s+it|\s+was\s+it)?|"
    r"what'?s\s+the\s+price|what\s+is\s+the\s+price)\s*[?.!]*\s*$",
    re.IGNORECASE,
)


def detect_price_recap_question(text: str) -> bool:
    """True for "what was the price again?" / "how much was it?" etc."""
    return bool(_PRICE_RECAP_RE.search(text or ""))


def format_money(amount: float, currency: str | None = None) -> str:
    """Render a price in the currency Engine Room actually quoted it in.

    ``pricing_rules.currency`` (``UNIFIED_DATABASE_SCHEMA.md``, default
    ``"AED"``) is carried through on the quote by
    ``CrmClient.get_pricing_quote`` and stored in
    ``Conversation.last_quoted_price`` -- every client-facing price string
    goes through here so the bot never shows "$" for an amount the backend
    priced in AED.

    Falls back to a bare ``$`` when no currency is known, which is exactly
    the legacy/mock contract (``tests/mocks/engine_room.py`` returns no
    ``currency`` field), so the existing test suite's ``"$100.00"``
    assertions keep passing unchanged."""
    if currency:
        return f"{currency} {amount:.2f}"
    return f"${amount:.2f}"


def quote_currency(conversation: Conversation) -> str | None:
    """The currency of this conversation's stored quote, or ``None`` when the
    quote carries no currency (legacy/mock contract -- see ``format_money``)."""
    quote = conversation.last_quoted_price
    if isinstance(quote, dict):
        currency = quote.get("currency")
        if currency:
            return str(currency)
    return None


def format_conversation_money(conversation: Conversation, amount: float) -> str:
    """``format_money`` bound to this conversation's own quoted currency."""
    return format_money(amount, quote_currency(conversation))


def effective_total(conversation: Conversation) -> float:
    """The amount actually owed right now -- ``Conversation.negotiated_price``
    if a negotiation round has actually set one, else the plain opening quote
    total. Single source of truth shared by ``support_pipeline._effective_total``
    (payment link / instalment generation) and
    ``order_fulfillment_service.confirm_payment_and_create_order`` (the CRM
    order's own price) -- these used to compute this independently, and
    ``order_fulfillment_service`` was still using the plain opening quote,
    so a client who negotiated a discount got charged the discounted amount
    via the payment link but the CRM order record silently showed the
    original, un-negotiated price. Callers only invoke this once
    ``conversation.last_quoted_price`` is already known to be set."""
    if conversation.negotiated_price is not None:
        return conversation.negotiated_price
    return compute_total_price(conversation.last_quoted_price or {})


# ══ DSS Script S3: VAT & transaction fee ═════════════════════════════════
# "5% VAT applies to all payments. 4% transaction fee applies to all
# payments. Applied to final agreed price only -- after all negotiation is
# complete. Example: AED 1,000 agreed -> +5% VAT (AED 50) + 4% fee (AED 40)
# = AED 1,090 total."
#
# Both percentages are read from CustomerConfig (vat_percent /
# transaction_fee_percent), never hardcoded -- the BRD's Phase 1 -> Phase 2
# gate is "all settings changeable from admin panel -- zero hardcoded
# values". Both default to 0.0, so a product that has not configured them
# behaves exactly as before and the entire existing test contract is
# unchanged.
#
# Both are computed off the NET agreed price independently (5% of 1000 and
# 4% of 1000), not compounded (4% of 1050) -- that is what the script's own
# worked example says, and it is the arithmetic the client will check.


class PriceBreakdown(NamedTuple):
    """The exact numbers a client is shown and charged. Rounded to 2dp at
    every step so the displayed parts always re-add to the displayed total --
    a breakdown whose components don't sum to its own gross is worse than no
    breakdown at all."""

    net: float
    vat: float
    fee: float
    gross: float


def compute_price_breakdown(
    amount: float, *, vat_percent: float = 0.0, transaction_fee_percent: float = 0.0
) -> PriceBreakdown:
    """Apply VAT and the transaction fee to a FINAL agreed price.

    Never call this with an intermediate negotiation offer: S3 is explicit
    that both charges land on the agreed price only, after negotiation is
    complete. Quoting a negotiation stage gross would make every stage of the
    ladder look 9% worse than the script intends.
    """
    net = round(max(float(amount), 0.0), 2)
    vat = round(net * (float(vat_percent or 0.0) / 100.0), 2)
    fee = round(net * (float(transaction_fee_percent or 0.0) / 100.0), 2)
    return PriceBreakdown(net=net, vat=vat, fee=fee, gross=round(net + vat + fee, 2))


def breakdown_for(conversation: Conversation, amount: float, customer_config: Any | None) -> PriceBreakdown:
    """:func:`compute_price_breakdown` bound to a product's configured rates."""
    return compute_price_breakdown(
        amount,
        vat_percent=getattr(customer_config, "vat_percent", 0.0) or 0.0,
        transaction_fee_percent=getattr(customer_config, "transaction_fee_percent", 0.0) or 0.0,
    )


def format_price_breakdown(conversation: Conversation, breakdown: PriceBreakdown) -> str:
    """The client-facing breakdown line. BRD §04(a) Function 5 requires the
    final amount to be "shown clearly", not delivered as a bare gross number
    the client cannot reconcile against the price they negotiated.

    Returns just the amount when neither charge applies, so products with VAT
    and fees switched off get no empty scaffolding."""
    money = lambda value: format_conversation_money(conversation, value)  # noqa: E731
    if breakdown.vat <= 0 and breakdown.fee <= 0:
        return money(breakdown.gross)
    parts = [f"{money(breakdown.net)} agreed"]
    if breakdown.vat > 0:
        parts.append(f"{money(breakdown.vat)} VAT")
    if breakdown.fee > 0:
        parts.append(f"{money(breakdown.fee)} transaction fee")
    return f"{money(breakdown.gross)} ({' + '.join(parts)})"


# ══ DSS Script S11/S12: order type -> which instalment rules apply ═══════
# The script does not offer one generic instalment menu: the legal plan
# shapes are a function of WHAT was ordered. Classifying once, up front,
# is what stops the bot offering a chapter-wise split on an essay or a
# 5-month plan on a single assignment.

ORDER_TYPE_DBA_THESIS = "dba_thesis"
ORDER_TYPE_MBA_DISSERTATION = "mba_dissertation"
ORDER_TYPE_SINGLE_ASSIGNMENT = "single_assignment"
ORDER_TYPE_MODULE_BUNDLE = "module_bundle"
ORDER_TYPE_SEMESTER_PACKAGE = "semester_package"
ORDER_TYPE_OTHER_SERVICE = "other_service"

ORDER_TYPES: frozenset[str] = frozenset({
    ORDER_TYPE_DBA_THESIS,
    ORDER_TYPE_MBA_DISSERTATION,
    ORDER_TYPE_SINGLE_ASSIGNMENT,
    ORDER_TYPE_MODULE_BUNDLE,
    ORDER_TYPE_SEMESTER_PACKAGE,
    ORDER_TYPE_OTHER_SERVICE,
})

# S3 "Other Services -- Separate Pricing Category": these are priced from
# their own table section and are never assignments.
OTHER_SERVICE_KEYWORDS = [
    "meeting with supervisor",
    "meeting with student",
    "supervisor meeting",
    "presentation recording",
    "viva bot training",
    "viva bot",
    "viva training",
    "publication",
    "reflective paper",
    "cv creation",
    "cv enhancement",
    "cv writing",
    "linkedin profile",
    "linkedin enhancement",
]

_DBA_THESIS_RE = re.compile(
    r"\bdba\b(?![\w-]*\s+(?:assignment|essay|report))|"
    r"\b(?:doctoral|doctorate)\s+(?:thesis|dissertation|project)\b",
    re.IGNORECASE,
)

# ANY mention of DBA / a doctoral programme -- broader than `_DBA_THESIS_RE`
# (which excludes "dba assignment", priced as a single assignment). Used by the
# DBA-only portal-deadline flow, which applies to a DBA assignment/task/thesis
# alike, not only the multi-chapter thesis.
_DBA_MENTION_RE = re.compile(r"\bdba\b|\b(?:doctoral|doctorate)\b", re.IGNORECASE)


def mentions_dba(text: str | None) -> bool:
    """True for any DBA / doctoral mention in the text (task or degree)."""
    return bool(_DBA_MENTION_RE.search(text or ""))
_MBA_DISSERTATION_RE = re.compile(
    r"\bmba\s+(?:dissertation|thesis|project)\b|"
    r"\b(?:dissertation|thesis)\b(?=[\s\S]{0,30}\bmba\b)|"
    r"\bmba\b(?=[\s\S]{0,30}\b(?:dissertation|thesis)\b)",
    re.IGNORECASE,
)

_MBA_DEGREE_RE = re.compile(r"\bmba\b", re.IGNORECASE)


def _mentions_mba_degree(degree: str | None) -> bool:
    """True when the client's own captured degree is MBA.

    S11's script line reads "MBA dissertation or major MBA project", which
    ``_MBA_DISSERTATION_RE`` matches literally -- but a live order (MBA
    degree, an ordinary "Strategic Management assignment", no "dissertation"
    wording anywhere) fell through to the generic single-assignment default
    (2 instalments, 50/50) instead of the MBA plan (max 3) the client
    expected. Business rule: any client on an MBA programme gets the MBA
    instalment cap, not only one who names their task a dissertation/project
    -- mirrors how a DBA degree already qualifies for the DBA plan regardless
    of the task's own wording.
    """
    return bool(_MBA_DEGREE_RE.search(degree or ""))
_MODULE_BUNDLE_RE = re.compile(
    r"\b(?:whole|full|complete|entire|all)\s+(?:the\s+)?(?:module|course|semester\s+module)\b|"
    r"\ball\s+(?:the\s+)?assignments?\b|"
    r"\b(?:module|course)\s+bundle\b",
    re.IGNORECASE,
)


def detect_other_service(text: str) -> str | None:
    """Which "Other Services" line item the client is asking about, if any."""
    lowered = (text or "").lower()
    for keyword in OTHER_SERVICE_KEYWORDS:
        if keyword in lowered:
            return keyword
    return None


def detect_module_bundle_request(text: str) -> bool:
    """S12: "Client says they want the whole module or all assignments for a
    course"."""
    return bool(_MODULE_BUNDLE_RE.search(text or ""))


def classify_order_type(
    task_text: str | None, *, degree: str | None = None, is_semester_package: bool = False
) -> str:
    """Pick the order type from the task description (and the client's degree
    when the task alone is ambiguous).

    Order of checks is deliberate: a semester package and a module bundle are
    decided by SCOPE and outrank the degree-based checks, since a UOE Masters
    semester is a semester package even though "masters" appears in it.
    Everything unrecognised falls to ``single_assignment`` -- the most
    restrictive plan shape (50/50, two instalments), so an unclassified order
    can never unlock a longer plan than the script allows.

    A client on an MBA programme always qualifies for the MBA instalment
    ruleset (``_mentions_mba_degree``), independent of whether the task text
    itself says "dissertation"/"project" -- see that helper's docstring.
    """
    if is_semester_package:
        return ORDER_TYPE_SEMESTER_PACKAGE
    text = task_text or ""
    if detect_module_bundle_request(text):
        return ORDER_TYPE_MODULE_BUNDLE
    if detect_other_service(text):
        return ORDER_TYPE_OTHER_SERVICE
    combined = f"{text} {degree or ''}"
    if _MBA_DISSERTATION_RE.search(combined) or _mentions_mba_degree(degree):
        return ORDER_TYPE_MBA_DISSERTATION
    if _DBA_THESIS_RE.search(combined):
        return ORDER_TYPE_DBA_THESIS
    return ORDER_TYPE_SINGLE_ASSIGNMENT


# S11 schedule shapes. "monthly" is the default everywhere; "chapter_wise" is
# a DBA-only alternative ("Monthly instalments only -- no chapter-wise option
# for MBA").
SCHEDULE_MONTHLY = "monthly"
SCHEDULE_CHAPTER_WISE = "chapter_wise"
SCHEDULE_DELIVERY_LINKED = "delivery_linked"


def instalment_rules(order_type: str | None, customer_config: Any | None) -> dict[str, Any]:
    """The instalment rules that apply to this order type, per S11/S12.

    Returns ``max_count`` (hard cap on instalments), ``schedule_kinds``
    (which shapes are offered -- more than one means the client picks),
    and ``max_months`` (``None`` == no span limit beyond the deadline rule).

    Every value comes from ``CustomerConfig`` so the admin panel owns them;
    the defaults on that document are the script's own numbers.
    """
    cfg = customer_config
    get = lambda name, default: getattr(cfg, name, default) or default  # noqa: E731

    if order_type == ORDER_TYPE_DBA_THESIS:
        return {
            "max_count": int(get("instalment_max_dba_monthly", 5)),
            # "Offered as an alternative to month-wise for DBA clients" --
            # DBA is the only order type where the client chooses a shape.
            "schedule_kinds": (SCHEDULE_MONTHLY, SCHEDULE_CHAPTER_WISE),
            "fixed_count_by_kind": {
                SCHEDULE_CHAPTER_WISE: int(get("instalment_count_dba_chapterwise", 4)),
            },
            # "If client prefers to spread over a longer period -- maximum 1
            # year total."
            "max_months": int(get("instalment_max_dba_monthly_months", 12)),
        }
    if order_type == ORDER_TYPE_MBA_DISSERTATION:
        return {
            "max_count": int(get("instalment_max_mba_monthly", 3)),
            "schedule_kinds": (SCHEDULE_MONTHLY,),
            "fixed_count_by_kind": {},
            "max_months": None,
        }
    if order_type == ORDER_TYPE_MODULE_BUNDLE:
        # S12: "Payment is split across assignments as they are delivered --
        # not one upfront payment. Total module price is divided equally
        # across the number of assignments."
        return {
            "max_count": None,  # decided by the assignment count, not a cap
            "schedule_kinds": (SCHEDULE_DELIVERY_LINKED,),
            "fixed_count_by_kind": {},
            "max_months": None,
        }
    # Single assignment, other services, and semester packages all use the
    # 50/50 split: "Maximum 2 instalments -- 50/50 split."
    return {
        "max_count": int(get("instalment_count_single_assignment", 2)),
        "schedule_kinds": (SCHEDULE_MONTHLY,),
        "fixed_count_by_kind": {},
        "max_months": None,
    }


def instalment_count_for(
    order_type: str | None,
    customer_config: Any | None,
    *,
    schedule_kind: str | None = None,
    requested: int | None = None,
    assignment_count: int | None = None,
) -> int:
    """How many instalments this order actually gets, honouring the caps.

    A client asking for more than the script allows is silently capped rather
    than refused -- the cap is a business rule, not something to negotiate in
    chat.
    """
    rules = instalment_rules(order_type, customer_config)
    fixed = rules["fixed_count_by_kind"].get(schedule_kind or "")
    if fixed:
        return int(fixed)
    if order_type == ORDER_TYPE_MODULE_BUNDLE and assignment_count:
        return max(int(assignment_count), 1)
    cap = rules["max_count"] or DEFAULT_INSTALMENT_COUNT
    if requested:
        return max(1, min(int(requested), int(cap)))
    return int(cap)


def chapter_wise_available(order_type: str | None) -> bool:
    """S11: chapter-wise instalments exist for DBA orders only."""
    return order_type == ORDER_TYPE_DBA_THESIS


_CHAPTER_WISE_RE = re.compile(
    r"\bchapter[\s-]?wise\b|\bper\s+chapter\b|\bby\s+chapter\b|\beach\s+chapter\b",
    re.IGNORECASE,
)
_MONTH_WISE_RE = re.compile(
    r"\bmonth[\s-]?wise\b|\bper\s+month\b|\bmonthly\b|\beach\s+month\b",
    re.IGNORECASE,
)


def detect_instalment_schedule_kind(text: str) -> str | None:
    """"chapter_wise" | "monthly" | None -- which DBA schedule shape the
    client picked. Chapter-wise is checked first: "chapter wise monthly
    payments" names a chapter split paid monthly, and the split is the
    decision."""
    if _CHAPTER_WISE_RE.search(text or ""):
        return SCHEDULE_CHAPTER_WISE
    if _MONTH_WISE_RE.search(text or ""):
        return SCHEDULE_MONTHLY
    return None


# ══ DSS Script S5: gateway fallback ══════════════════════════════════════
# The bot never asks which gateway the client wants -- it sends the default
# (Meezan) and offers the fallback (Stripe) only if the client refuses it or
# reports a problem. So what is needed here is not a "which one?" detector
# but a "this one isn't working for me" detector.

_GATEWAY_PROBLEM_RE = re.compile(
    # Negated verb + a "it didn't work" verb. The negator list MUST include
    # the contracted be-verbs: a live run showed "this link isn't working for
    # me" -- the single commonest way a client reports this -- falling through
    # to a generic LLM reply, because only "is not" was matched and never
    # "isn't". `isnt`/`arent` (no apostrophe) are how people actually type on
    # a phone.
    r"\b(?:isn'?t|aren'?t|wasn'?t|weren'?t|doesn'?t|does\s+not|didn'?t|did\s+not"
    r"|won'?t|will\s+not|can'?t|cannot|couldn'?t|is\s+not|are\s+not|not)\s+"
    r"(?:\w+\s+){0,3}(?:work|working|works|open|opening|opens|load|loading|loads|"
    r"accept|accepted|accepting|go\s+through|going\s+through|"
    r"process|processing|let\s+me|allow|allowing)\b"
    r"|\b(?:link|page|payment)\s+(?:is\s+|isn'?t\s+|does\s*n'?t\s+)?"
    r"(?:not\s+working|broken|dead|expired|invalid|failing|failed)\b"
    # Bare symptom words. The lookbehind is load-bearing: "problem", "issue"
    # and "trouble" are all commonly used to say the OPPOSITE ("no problem",
    # "that's not an issue", "the deadline is not a problem"), and without it
    # a client agreeing cheerfully gets handed a second payment link.
    r"|(?<!no )(?<!not a )(?<!not an )(?<!isn't a )(?<!wasn't a )"
    r"\b(?:error|failed|failing|declined|rejected|problem|issue|trouble)\b"
    r"|\b(?:another|other|different|alternative|alternate)\s+(?:way|method|option|gateway|link)\b"
    r"|\bdon'?t\s+have\s+(?:a\s+)?(?:meezan|bank)\b"
    r"|\b(?:any|some)\s+other\s+(?:way|option|method)\b",
    re.IGNORECASE,
)


def detect_gateway_problem(text: str) -> bool:
    """S5: "If client refuses or has issues with Meezan Bank -> send Stripe
    payment link as fallback."

    Deliberately broad on symptoms ("error", "not working", "any other
    way?") because the cost of a false positive is a second, equally valid
    payment link, while the cost of a miss is a client stuck at the
    checkout with a bot that keeps resending the link they just told it was
    broken.
    """
    return bool(_GATEWAY_PROBLEM_RE.search(text or ""))


# ══ DSS Script S11: the client ASKS for instalments ══════════════════════
# "The bot always quotes the full price first. Instalment plans are only
# offered when the client asks." So the bot must never present a
# full-vs-instalment choice -- it must recognise an unprompted request.

_INSTALMENT_REQUEST_RE = re.compile(
    r"\b(?:can|could|may|is\s+it\s+possible\s+to|possible\s+to|able\s+to|"
    r"want\s+to|wanna|like\s+to|prefer\s+to|need\s+to|"
    r"do\s+you\s+(?:offer|have|do|accept))\b[^.!?]{0,40}?"
    # ``instal+ment`` -- one OR MORE 'l', so BOTH the British "instalment" and
    # the American "installment" (double-l) the client actually typed match. A
    # single ``instal?ment`` (0-or-1 'l') silently missed every "installment",
    # so "i go with installment plan" wasn't recognised as an instalment
    # request and the client was issued a full-payment link instead.
    r"\b(?:instal+ments?|instal+ment\s+plan|payment\s+plan|split|parts|"
    r"partial|stages?|monthly|half\s+now|50\s*/\s*50)\b"
    r"|\b(?:instal+ment\s+plan|payment\s+plan|in\s+instal+ments?|"
    r"split\s+(?:the\s+)?payment|pay\s+in\s+parts|pay\s+partially|"
    r"half\s+now[^.!?]{0,20}half|50\s*/\s*50)\b",
    re.IGNORECASE,
)


def detect_instalment_request(text: str) -> bool:
    """True when the client has actually ASKED to pay in instalments.

    Stricter than :func:`detect_payment_plan_choice`, which answers "which of
    the two options did they pick?" once a choice has been offered. This one
    answers "did they raise instalments unprompted?", so it must not fire on
    a bare "monthly" in an unrelated sentence -- it requires either a request
    verb or an unambiguous instalment noun phrase. Negation-aware through the
    same clause-bounded window as the plan detector, so "no instalment plan,
    just send the full link" is not a request.
    """
    text = text or ""
    match = _INSTALMENT_REQUEST_RE.search(text)
    if not match:
        return False
    return not _is_negated(text.lower(), match.start())


# ══ DSS Script S4: "Discount offer is valid for 24 hours" ════════════════

# S4 stage 3 offers "a flexible 50/50 payment plan — half now, half on
# delivery"; stage 4 exists precisely to override it: "Urgent order — 50/50
# not applicable: For urgent orders we require full payment upfront to
# allocate resources immediately."
_FIFTY_FIFTY_OFFER_RE = re.compile(
    r"\b50\s*/\s*50\b|\bhalf\s+now\b|\bhalf\s+(?:up\s*front|upfront)\b"
    r"|\bsplit\s+(?:the\s+)?payment\s+in\s+(?:two|half)\b",
    re.IGNORECASE,
)


def mentions_fifty_fifty_offer(script_text: str) -> bool:
    """True when a relayed negotiation stage is offering the 50/50 plan.

    Read off the SCRIPT TEXT rather than the stage number because the stage
    sequencing is Engine Room's, and hardcoding "stage 3 is the 50/50 one"
    here would fork this module's assumptions from their configuration the
    first time a product reorders its ladder.
    """
    return bool(_FIFTY_FIFTY_OFFER_RE.search(script_text or ""))


URGENT_FULL_PAYMENT_NOTE = (
    "For urgent orders we require full payment upfront to allocate resources "
    "immediately. I can proceed as soon as payment is confirmed."
)


def offer_validity_hours(customer_config: Any | None) -> int:
    """How long a standing offer/discount is valid. Single source of truth
    for both the wording and the expiry check, so they can never drift."""
    return int(getattr(customer_config, "price_validity_hours", 24) or 24)


def offer_validity_sentence(customer_config: Any | None) -> str:
    """The sentence S4/S5 require whenever a discount or final price is put
    on the table."""
    hours = offer_validity_hours(customer_config)
    if hours == 24:
        return "This offer is valid for 24 hours."
    return f"This offer is valid for {hours} hours."


_DELIVERY_QUESTION_RE = re.compile(
    # "when did/will/do/would/can you deliver" -- "did" (past tense, a
    # client asking about delivery timing before it's even happened, e.g.
    # "when did you deliver this to me" meaning "when will this arrive")
    # was missing from the original modal list, so that exact live-issue
    # transcript fell through this detector entirely and was misread as
    # agreement by support_pipeline._route_sales's catch-all.
    r"\bwhen\s+(?:did\s+|will\s+|do\s+|would\s+|can\s+)?you\s+deliver\b|"
    r"\bwhen\s+(?:will\s+it(?:\s+be)?|is\s+it|will\s+this\s+be)\s+(?:ready|"
    r"done|delivered|complete\w*|finish\w*)\b|"
    r"\bdelivery\s+(?:time|date|schedule)\b|"
    r"\bwhen\s+(?:will\s+i|do\s+i|can\s+i)\s+(?:get|receive|expect)\s+"
    r"(?:it|this|the)\b",
    re.IGNORECASE,
)


def detect_delivery_question(text: str) -> bool:
    """True for "when will you deliver this?", "when will it be ready?",
    "what's the delivery date?" etc."""
    return bool(_DELIVERY_QUESTION_RE.search(text or ""))


# A client asking for an exception ("I'm a student", "make an exception",
# "I can't arrange that") is one of the "still pushing back" signals
# support_pipeline._handle_negotiation_exhaustion consults -- but ONLY once
# the negotiation has already reached its floor price or the end of the
# 13-stage ladder. It used to escalate on these UNCONDITIONALLY, which
# transferred a client to a human on their SECOND objection (a live
# transcript: "i am student i cannot afford this" at stage 2) -- §4.2's
# rule is the opposite: every objection advances the ladder one stage, and
# a human is the fallback only after the ladder has nothing left to offer.
_NEGOTIATION_EXHAUSTION_RE = re.compile(
    r"\b(?:i'?m|i\s+am|as\s+a)\s+(?:a\s+|just\s+a\s+)?student\b|"
    r"\b(?:make|any|special)\s+(?:an\s+)?exception\b|"
    r"\bcan(?:not|'?t)\s+(?:arrange|manage|do\s+(?:that|this))\b",
    re.IGNORECASE,
)


def detect_negotiation_exhaustion_signal(text: str) -> str | None:
    """Returns the matched phrase, or None -- "I'm a student", "make an
    exception", "I cannot arrange that" etc."""
    match = _NEGOTIATION_EXHAUSTION_RE.search(text or "")
    return match.group(0) if match else None


def compute_total_price(quote: dict[str, Any]) -> float:
    """Turns Engine Room's quote fields into the one number shown for the
    *opening* quote, before any negotiation has happened.

    Backend TRD §4.2.1 (the 13-stage negotiation script) is explicit that
    ``extra1``/``extra2``/``fixed_cost``/``discount1``/``discount2`` are
    five separate, progressively lower alternative offers used one at a
    time as a client objects (stage 1 quotes ``extra1`` alone; stage 6
    quotes ``extra2`` alone; stage 8 quotes ``fixed_cost`` alone; stage 10
    quotes ``discount1`` alone -- see ``scripts/mock_negotiation_engine.py``,
    which already substitutes each field individually into its own stage's
    script text) -- never amounts to sum together. The *first* quote a
    client sees, before any objection, is ``extra1`` on its own, floored at
    ``break_even`` so a quote is never shown below Engine Room's own stated
    minimum. An earlier version of this function summed all three price
    fields and treated discount1/discount2 as fractional multipliers (e.g.
    ``0.1`` for "10% off") -- harmless while every mock's extra1/extra2
    were 0, but produces nonsense once a mock returns TRD-realistic
    non-zero values for all five fields (e.g. `scripts/mock_pricing_engine.py`).
    """
    extra1 = float(quote.get("extra1") or 0)
    break_even = quote.get("break_even")
    total = extra1
    if break_even is not None:
        total = max(total, float(break_even))
    return round(max(total, 0.0), 2)


# Any numeric token, with optional thousands separators and decimals --
# used to locate a price already embedded in an Engine Room stage script so
# the DISPLAYED offer can be held in lockstep with the clamped state value.
_OFFER_TOKEN_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")


def note_offered_price(conversation: Conversation, price: float | None) -> None:
    """Record ``price`` as an offer shown to the client, keeping
    ``Conversation.lowest_offered_price`` at the running minimum for the
    current quote version. The negotiation-offer invariant reads this floor;
    it is reset with the rest of the negotiation node whenever a new quote is
    generated (see ``services/sales_state.py``)."""
    if price is None:
        return
    price = float(price)
    prev = getattr(conversation, "lowest_offered_price", None)
    conversation.lowest_offered_price = price if prev is None else min(prev, price)


def _rewrite_offer_in_text(text: str, from_price: float, to_price: float) -> str:
    """Replace the first numeric token equal to ``from_price`` with
    ``to_price``, preserving the matched token's own comma/decimal style
    (``AED 2,000.00`` -> ``AED 1,980.00``, ``$2000`` -> ``$1980``).

    Contract-based, not mock-based: Engine Room's ``/negotiation/advance``
    returns both ``current_price`` (structured) and ``script_text`` (the
    verbatim line, with that price embedded). When the invariant clamps
    ``current_price`` down, this keeps the client-facing sentence consistent
    with the clamped value without re-wording anything else. Returns the text
    unchanged if no token matches ``from_price`` (unknown formatting -- the
    caller then declines to clamp so display and charge never diverge)."""
    if not text:
        return text
    for m in _OFFER_TOKEN_RE.finditer(text):
        token = m.group(0)
        try:
            value = float(token.replace(",", ""))
        except ValueError:
            continue
        if abs(value - from_price) > 0.005:
            continue
        decimals = len(token.split(".", 1)[1]) if "." in token else 0
        if "," in token:
            replacement = f"{to_price:,.{decimals}f}"
        else:
            replacement = f"{to_price:.{decimals}f}"
        return text[: m.start()] + replacement + text[m.end():]
    return text


def _enforce_offer_invariant(conversation: Conversation, response: dict[str, Any]) -> dict[str, Any]:
    """Clamp an Engine Room negotiation offer to the two floors that bound
    every price this module is allowed to show.

    **Floor 1 — monotonic (never increase within a quote version).** Engine
    Room's six price points are not guaranteed monotonic, so a later stage's
    ``current_price`` can exceed an earlier stage's (a "10% loyalty discount"
    off the opening quote can be lower than the next stage's flat rate). The
    offer is held at ``Conversation.lowest_offered_price`` instead.

    **Floor 2 — ``break_even``, the absolute business floor.** *Business
    policy (supersedes both source documents):* the bot NEVER prices below
    ``break_even`` and NEVER hands a budget disagreement to a human -- it
    holds and keeps negotiating until the client agrees at ``break_even`` or
    above. The script's stage 13 ("Client budget below break-even — accept as
    last resort") and the BRD's human-in-the-loop approval path are BOTH
    rejected in favour of holding.

    Floor 2 matters here specifically because stage 13's script text is
    *"Given your situation, I will do my best to accommodate. Let me confirm
    [client budget] and proceed."* -- and the client's budget is passed to
    ``/negotiation/advance`` by the stage-11 branch, so Engine Room can echo
    a below-floor number straight back as ``current_price``. Without this
    clamp the bot would relay it verbatim and charge it: the policy would be
    enforced in ``support_pipeline``'s own branches but bypassed entirely by
    the relayed script. (BRD §09 makes the same point for a different reason:
    "the break-even floor is enforced server-side, not in the prompt".)

    Floor 2 is applied LAST, so it wins if the two ever disagree -- a legacy
    ``lowest_offered_price`` sitting below ``break_even`` must not drag a new
    offer under the floor.

    Mutates ``conversation.negotiated_price``/``lowest_offered_price`` and
    returns ``response`` (with ``script_text`` rewritten when clamped). Purely
    a function of the structured contract fields (``current_price``/
    ``script_text``) and stored state -- never of chat text or any mock
    behaviour."""
    current_price = response.get("current_price")
    if not isinstance(current_price, (int, float)):
        # No structured price this stage (value-prop / process line) -- the
        # offer didn't move, nothing to enforce.
        return response
    current_price = float(current_price)

    target = current_price
    reason = ""
    floor = getattr(conversation, "lowest_offered_price", None)
    if floor is not None and target > float(floor):
        target, reason = float(floor), "offer_would_increase"
    break_even = (conversation.last_quoted_price or {}).get("break_even")
    if break_even is not None and target < float(break_even):
        target, reason = float(break_even), "below_break_even"

    if target == current_price:
        conversation.negotiated_price = current_price
        note_offered_price(conversation, conversation.negotiated_price)
        return response

    rewritten = _rewrite_offer_in_text(response.get("script_text") or "", current_price, target)
    if rewritten != response.get("script_text"):
        response["script_text"] = rewritten
        logger.info(
            "negotiation_offer_clamped conversation_id={} backend_price={} held_at={} reason={}",
            conversation.id, current_price, target, reason,
        )
        conversation.negotiated_price = target
    elif reason == "below_break_even":
        # The displayed number could not be located in the script, but this
        # floor is not negotiable: charge break_even regardless. Display and
        # charge diverging is bad; charging below the floor the business can
        # afford is worse, and it is the one the client would hold us to.
        logger.warning(
            "negotiation_below_break_even_text_unrewritten conversation_id={} backend_price={} "
            "charging={} -- price token not found in script_text",
            conversation.id, current_price, target,
        )
        conversation.negotiated_price = target
    else:
        # Monotonic clamp only: couldn't locate the price token in the script
        # (unexpected formatting) -- leave the backend response untouched
        # rather than let the displayed number and the charged number
        # diverge. Still never below break_even, since that floor is checked
        # against `target` above and would have taken the branch instead.
        logger.warning(
            "negotiation_offer_increase_unclamped conversation_id={} backend_price={} floor={} "
            "-- price token not found in script_text, relaying backend offer as-is",
            conversation.id, current_price, floor,
        )
        conversation.negotiated_price = current_price
    note_offered_price(conversation, conversation.negotiated_price)
    return response


async def advance_negotiation_for_conversation(
    conversation: Conversation, *, crm_client: CrmClient | None = None, client_budget: float | None = None
) -> dict[str, Any]:
    """Call ``POST /negotiation/advance`` and persist the returned stage
    (and, when present, the negotiated price).

    ``client_budget`` (Backend TRD §4.2.1 stages 11-13) is forwarded as-is --
    ``None`` unless the caller (``support_pipeline._route_sales``) has
    already parsed one out of the client's reply to stage 11's "what budget
    are you working with?" question via ``detect_client_budget`` below.

    Also forwards this conversation's own cached quote
    (``Conversation.last_quoted_price``, from ``GET /pricing/quote`` --
    Backend TRD §4.1's six price points) and ``pending_order_task`` as
    ``task_name`` on every call, not just the first -- Engine Room's
    negotiation state machine only actually applies them the first time it
    sees this ``conversation_id`` (crm_client.py's own docstring), so this
    is what makes the negotiation ladder operate on the price this specific
    client was quoted instead of a disconnected generic default. Without
    this, the client's stage-1 quote and the negotiation script's own
    numbers were two entirely unrelated figures -- a real, previously
    undocumented gap, not the "mock only, real Engine Room already does
    this right" kind.

    ``response["current_price"]``, when the backend returns one, is
    persisted onto ``Conversation.negotiated_price`` via
    ``_enforce_offer_invariant`` -- the amount this conversation has actually
    settled on right now (starts at the opening quote, only moves when a stage
    explicitly re-prices), which ``support_pipeline._effective_total`` prefers
    over the plain opening quote total once a negotiation has actually
    happened. The invariant guarantees this number, and the number shown in
    ``script_text``, never INCREASE within the same quote version even when
    Engine Room's non-monotonic price points would otherwise produce a higher
    later stage.

    Raises ``CrmClientError`` on failure (mutation/quote path, per
    crm_client.py's policy) -- caller decides how to degrade.
    """
    client = crm_client or CrmClient()
    quote = conversation.last_quoted_price or {}
    response = await client.advance_negotiation(
        conversation_id=conversation.id,
        current_stage=conversation.negotiation_stage,
        client_budget=client_budget,
        task_name=conversation.pending_order_task,
        extra1=quote.get("extra1"),
        extra2=quote.get("extra2"),
        fixed_cost=quote.get("fixed_cost"),
        discount1=quote.get("discount1"),
        discount2=quote.get("discount2"),
        break_even=quote.get("break_even"),
        client_id=conversation.crm_client_id,
    )
    next_stage = response.get("next_stage")
    if isinstance(next_stage, int):
        conversation.negotiation_stage = next_stage
    # Persist current_price onto negotiated_price, but never let a later
    # stage's offer exceed one already made in the same quote version
    # (Engine Room's price points aren't guaranteed monotonic). This also
    # rewrites the displayed number in script_text when it clamps.
    return _enforce_offer_invariant(conversation, response)


# ─── Stage 11-13 (Backend TRD §4.2.1): once the discount ladder (stages
# 1-10) is exhausted, Engine Room's own state machine asks the client what
# budget they're working with, then accepts at/above break-even (stage 12)
# or as a last resort below it (stage 13, "never turn client away" per
# §4.2.2). Bot Engine has to actually read a number out of the client's next
# reply and forward it -- Engine Room's `/negotiation/advance` contract has
# no other way to learn it (it only ever receives `conversation_id,
# current_stage[, client_budget]`, never the raw message text). ────────────

_BUDGET_NUMBER_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")


def detect_client_budget(text: str) -> float | None:
    """Returns the first plausible number in the client's reply, or ``None``
    if the message doesn't contain one -- caller
    (``support_pipeline._route_sales``) only ever calls this while
    ``Conversation.negotiation_stage == 11``, a narrow, controlled context
    (the bot's own previous reply just asked "what budget are you working
    with?"), so a permissive "first number in the message" match is safe
    here in a way it wouldn't be as a general-purpose parser elsewhere in
    the conversation. A message with no number at all (``None``) is exactly
    stage 11's own "keep asking until a budget is actually given" case
    (``mock_negotiation_engine.py::_compute_next_stage``) -- the caller
    re-advances with no budget and gets the same question back.

    Demo-scoped like ``compute_total_price``/``build_instalment_schedule``
    above -- no currency-unit disambiguation (AED vs. USD etc., no word
    numbers like "five hundred"), just the raw first number.
    """
    match = _BUDGET_NUMBER_RE.search(text or "")
    if not match:
        return None
    try:
        return float(match.group(0).replace(",", ""))
    except ValueError:
        return None


# A client very often volunteers their budget unprompted, in the same
# breath as an early objection ("but this is too high, my budget is
# $1000") -- stages 1-10 not far apart, long before the ladder would ever
# reach stage 11's dedicated "what's your budget?" ask. The generic
# objection branch (support_pipeline._route_sales) used to call
# ``advance_negotiation_for_conversation`` with no budget at all in this
# case, silently discarding the number entirely -- the reply correctly
# continued the ladder (Backend TRD §4.2.2: "one stage per objection, never
# skip stages" -- stage 3's 50/50 offer *is* the right next script, not a
# bug on its own), but the stated budget was gone for good, so the client
# got asked the exact same question all over again once stage 10 was
# eventually reached, despite already having answered it. This only fixes
# that -- forwarding a clearly budget-signposted number on every objection
# turn, not just at stage 11, so Engine Room's own state (`mock_negotiation_
# engine.py::_STATE[...]["client_budget"]`) remembers it and the ladder
# naturally skips the redundant re-ask once it gets there.
#
# Unlike ``detect_client_budget`` above (deliberately permissive -- safe
# ONLY in the narrow post-"what's your budget?" reply context, where any
# number in the message is unambiguously the answer), this is meant to be
# called on ANY objection message in ANY stage, so it must not mistake a
# stray unrelated number for a budget ("reduce it by 10%", "I've been
# waiting 3 days" don't carry reliable budget language) -- only fires when
# clearly signposted by budget-stating phrasing.
_BUDGET_PHRASE_RE = re.compile(
    r"\b(?:my\s+budget\s+is|budget\s+is|budget\s+of|i\s+can\s+(?:only\s+)?afford|"
    # bare "i have" is too generic on its own ("I have been waiting 3
    # days" isn't a budget) -- unlike "afford"/"pay", "have" only reliably
    # signals money when paired with "only", so "only" is mandatory here.
    r"i\s+can\s+(?:only\s+)?pay(?:\s+up\s+to)?|i\s+only\s+have)\b"
    r"[^.!?\d]{0,15}\$?\s*(\d[\d,]*(?:\.\d+)?)",
    re.IGNORECASE,
)

# Currency token/symbol required immediately after the number for these
# patterns specifically -- unlike the "only"/"afford"/"pay" trigger words
# above, plain "i have" or a bare number alone is too ambiguous ("I have 3
# days", "I have 2 questions", a word count, a page count) to safely treat
# as a budget without something anchoring the number to MONEY. Requiring an
# explicit currency word/symbol right next to the number is what makes
# these safe to add. Live gap this closes (2026-08-06): "I have 300 AED for
# this, can you do it?" matched NONE of the phrase-only patterns above (no
# "only", no "afford", no "pay"), so `Conversation.client_stated_budget`
# never got set even though the client unambiguously stated a budget --
# full-script mode has no LLM-based semantic fallback for this (unlike the
# legacy pipeline's `classify_sales_reply_intent`/`INTENT_BUDGET`), so this
# regex is the ONLY thing that populates that field there, and a miss here
# is a miss forever: the "[Budget already on file]" reinforcement never
# fires, and several turns later the bot re-asks for a budget the client
# already gave, with no code-level memory that they ever said it.
_CURRENCY_RE = r"(?:aed|usd|dhs|dh|dirhams?|rs|rupees?|dollars?|gbp|eur|sar|pkr)"
_BUDGET_MONEY_FIRST_RE = re.compile(
    rf"\b(\d[\d,]*(?:\.\d+)?)\s*{_CURRENCY_RE}?\s*(?:is\s+)?(?:all|what)\s+i\s+"
    r"(?:have|can\s+(?:pay|afford|spend|offer))\b",
    re.IGNORECASE,
)
_BUDGET_HAVE_WITH_CURRENCY_RE = re.compile(
    rf"\bi\s+(?:have|(?:'m|am)\s+offering)\s+\$?\s*(\d[\d,]*(?:\.\d+)?)\s*{_CURRENCY_RE}\b",
    re.IGNORECASE,
)
_BUDGET_MAX_LIMIT_RE = re.compile(
    r"\bmy\s+(?:max(?:imum)?|limit)\s+is\s+\$?\s*(\d[\d,]*(?:\.\d+)?)\b",
    re.IGNORECASE,
)


def detect_stated_budget(text: str) -> float | None:
    """Returns a client-stated budget number, but ONLY when clearly
    signposted by budget language ("my budget is X", "I can only afford
    X", "I can pay up to X", "I only have X", "X is all I have", "I have X
    AED", "my max is X") -- see the module comment above for why this is
    intentionally more conservative than ``detect_client_budget``. Safe to
    call unconditionally on every objection-driven turn, not just while
    ``negotiation_stage == 11``.
    """
    text = text or ""
    for pattern in (
        _BUDGET_PHRASE_RE,
        _BUDGET_MONEY_FIRST_RE,
        _BUDGET_HAVE_WITH_CURRENCY_RE,
        _BUDGET_MAX_LIMIT_RE,
    ):
        match = pattern.search(text)
        if match:
            try:
                return float(match.group(1).replace(",", ""))
            except ValueError:
                continue
    return None


# ─── Counter-offer numbers during an ACTIVE negotiation ──────────────────
# `detect_stated_budget` above only fires on explicitly budget-signposted
# wording ("my budget is X", "I can only afford X"). Live transcript, DBA
# thesis, ladder 6000 -> 5400 -> 4900 -> 4165 -> 3800(break-even): the
# client countered five times -- "how about 2000 that is my budget
# brother", "i can agree on 2300", "2500 is my final price take it or
# leave it", "how about 3000", "3500 final ?" -- and NOT ONE of them
# matched any pattern above ("that is my budget" is not "my budget is";
# "i can agree on" is not "i can pay"). `Conversation.client_stated_budget`
# stayed `None` for the whole conversation (verified against the persisted
# document), so the walk-away exception in `full_script_tools.
# _walk_away_budget_floor` -- whose FIRST condition is "a budget is
# actually on file" -- could never fire, and the bot held at break-even
# and let the client leave while their own figure sat unrecorded.
#
# Enumerating more phrasings is what failed here, so this doesn't: during
# an active negotiation the CONTEXT does the disambiguating, exactly the
# way `detect_client_budget`'s docstring describes for stage 11. A number
# is a counter-offer when a real quote is already on the table, the number
# is strictly BELOW the standing offer (a counter never goes up), and it
# isn't attached to a unit or a date. The caller supplies the standing
# price, so this can never fire before a quote exists.
_COUNTER_OFFER_CUE_RE = re.compile(
    r"\b(?:how\s+about|what\s+about|how\s+much\s+about|can\s+you\s+do|could\s+you\s+do|"
    r"can\s+we\s+do|do\s+it\s+for|make\s+it|settle\s+(?:on|at|for)|let'?s\s+say|"
    r"i\s+can\s+(?:go|do|manage|stretch|agree|offer)|i'?ll\s+(?:go|do|take|pay|give)|"
    # Present-tense/conditional forms of the same offer. "if i give you 500 ?"
    # is a live message that matched nothing here -- the client's second, and
    # higher, counter-offer -- so it never reached `client_stated_budget` and
    # the bot went on negotiating against their FIRST, lower figure.
    # The number is required via LOOKAHEAD, not consumed: every alternative
    # in this group sits inside a `\b(?:...)\b` wrapper, and a trailing `\d`
    # puts that closing boundary mid-number ("i give you 2|000"), where it
    # can never match. Requiring it at all is what keeps "i pay by card" and
    # "i'll give you a call" out.
    r"i\s+(?:give|pay|offer)(?=\s+(?:you\s+)?\d)|"
    r"(?:would|will)\s+you\s+(?:take|accept|do\s+it\s+for)|"
    r"agree(?:d|ing)?\s+(?:on|to|at)|my\s+(?:price|offer|final)|"
    r"final|last\s+offer|take\s+it\s+or\s+leave\s+it|give\s+it\s+(?:to\s+me\s+)?(?:for|at)|"
    r"maximum|max\b|most\s+i\s+can)\b",
    re.IGNORECASE,
)

# A unit immediately AFTER the number means it counts something, not money
# ("2500 words", "40 pages", "10% off", "3 days", "4 instalments").
_NUMBER_UNIT_SUFFIX_RE = re.compile(
    r"^\s*(?:%|percent|words?|pages?|paragraphs?|chapters?|sections?|slides?|"
    r"references?|sources?|days?|weeks?|months?|years?|hours?|hrs?|mins?|"
    # `instal?ments?` covered "instaments"/"instalments" but NOT the ordinary
    # double-L American spelling "installments" -- `l?` makes the FIRST l
    # optional rather than the second. Live consequence: "brother I will pay
    # in 5 installments chapter wise but first we have to agree on the total
    # price right ?" had its "5" read as money (the message carries a
    # counter-offer cue, "agree on"), and the bot replied "You already
    # mentioned your budget is AED 5.00 -- let me see what I can do within
    # that." A unit word that only half-matches is worse than one that is
    # missing: it looks covered.
    r"minutes?|am|pm|install?ments?|payments?|parts?|splits?|"
    r"st|nd|rd|th)\b",
    re.IGNORECASE,
)

# A date around the number ("02 August 2028", "20/08/2026") -- a deadline is
# not a counter-offer. The separator forms require a digit on the other
# side, so a client typing "how about 3000 /" (a live message: a slash typed
# for "?") is NOT mistaken for a date.
_NUMBER_DATE_CONTEXT_RE = re.compile(
    r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w*\b|"
    r"\d\s*[/-]\s*$|^\s*[/-]\s*\d",
    re.IGNORECASE,
)


def detect_counter_offer_budget(text: str, *, standing_price: float | None) -> float | None:
    """The amount the client is countering with this turn, or ``None``.

    Only meaningful mid-negotiation, which is why ``standing_price`` (the
    lowest figure currently on the table) is REQUIRED rather than optional:
    it is both the gate that stops this firing before a quote exists and
    the test that makes a bare number safe to read as money. Complements
    -- never replaces -- :func:`detect_stated_budget`, which stays the
    zero-context detector for explicitly signposted budgets.

    A number qualifies when it is strictly below ``standing_price``, is not
    followed by a unit, is not part of a date, and either the message is
    essentially just that number ("3500") or it carries counter-offer
    phrasing ("how about 3000", "2500 is my final price").
    """
    if not text or standing_price is None or standing_price <= 0:
        return None
    stripped = text.strip()
    bare_number_message = bool(
        re.fullmatch(r"[^\dA-Za-z]{0,4}\d[\d,]*(?:\.\d+)?[^\dA-Za-z]{0,4}", stripped)
    )
    if not bare_number_message and not _COUNTER_OFFER_CUE_RE.search(stripped):
        return None
    for match in _BUDGET_NUMBER_RE.finditer(stripped):
        after = stripped[match.end(): match.end() + 14]
        before = stripped[max(0, match.start() - 14): match.start()]
        if _NUMBER_UNIT_SUFFIX_RE.match(after):
            continue
        if _NUMBER_DATE_CONTEXT_RE.search(before) or _NUMBER_DATE_CONTEXT_RE.search(after):
            continue
        try:
            value = float(match.group(0).replace(",", ""))
        except ValueError:
            continue
        if value <= 0 or value >= float(standing_price):
            continue
        return value
    return None


def _quote_is_valid(
    conversation: Conversation,
    *,
    price_validity_hours: int,
    client_region: str | None = None,
    university: str | None = None,
    degree: str | None = None,
) -> bool:
    if conversation.last_quoted_price is None or conversation.last_quoted_at is None:
        return False
    # Region/university are pricing INPUTS, so a quote priced for one is not a
    # valid cache hit for another. Without this the cached quote is returned
    # before any parameter is even looked at, so a price computed for one
    # region would be reused verbatim after the region resolved differently.
    if (getattr(conversation, "last_quoted_region", None) or None) != (client_region or None):
        return False
    if (getattr(conversation, "last_quoted_university", None) or None) != (university or None):
        return False
    if (getattr(conversation, "last_quoted_degree", None) or None) != (degree or None):
        return False
    quoted_at = conversation.last_quoted_at
    if quoted_at.tzinfo is None:
        quoted_at = quoted_at.replace(tzinfo=timezone.utc)
    age = datetime.now(timezone.utc) - quoted_at
    return age < timedelta(hours=price_validity_hours)


async def get_or_refresh_quote(
    conversation: Conversation,
    *,
    product_id: str,
    university: str | None,
    degree: str | None,
    task: str,
    nationality: str | None,
    price_validity_hours: int,
    crm_client: CrmClient | None = None,
    client_region: str | None = None,
) -> dict[str, Any]:
    """Reuse the cached quote within ``price_validity_hours``, else fetch fresh.

    Onboarding Guide §19.12: "If client returns within 24 hours: same quote
    honoured... If pricing table is updated while a negotiation is in
    progress: current session uses old price, new sessions use new price" --
    the cache-then-reuse behavior here is exactly that "current session"
    half; a brand new conversation always starts with no cached quote, so it
    naturally gets the "new sessions use new price" half for free.
    """
    if _quote_is_valid(
        conversation,
        price_validity_hours=price_validity_hours,
        client_region=client_region,
        university=university,
        degree=degree,
    ):
        return conversation.last_quoted_price  # type: ignore[return-value]

    client = crm_client or CrmClient()
    quote = await client.get_pricing_quote(
        product_id=product_id,
        university=university,
        degree=degree,
        task=task,
        nationality=nationality,
        client_id=conversation.crm_client_id,
        conversation_id=conversation.id,
        client_region=client_region,
    )
    conversation.last_quoted_price = quote
    conversation.last_quoted_at = datetime.now(timezone.utc)
    # Cache keys: what this quote was actually priced FOR (see _quote_is_valid).
    conversation.last_quoted_region = client_region
    conversation.last_quoted_university = university
    conversation.last_quoted_degree = degree
    return quote


def quote_is_unpriceable(quote: dict[str, Any] | None) -> bool:
    """True when Engine Room's ``/pricing/quote`` returned a generic
    fallback band instead of a real quote (``"fallback": true`` -- see
    ``scripts/mock_pricing_engine.py``'s own docstring: "the real Engine
    Room escalates to a human for manual pricing when this happens" per
    Backend TRD §4.1.2). ``tests/mocks/engine_room.py``'s flat placeholder
    never sets this key at all, so this is safely ``False`` against every
    existing test's mock."""
    return bool((quote or {}).get("fallback"))


# ─── Sales-reply intent classification -- last-resort fallback ────────────
# support_pipeline._route_sales's old "any reply after a proceed offer that
# isn't a recognised objection/decline counts as agreement" catch-all
# silently assumed agreement for genuinely unclassifiable replies (a delivery
# question with unusual phrasing, a shrugged-off non-answer, a digression) --
# the root cause CLAUDE.md's "Live-issue fixes" section documents recurring
# across seven separate reports, each one another missing keyword/phrasing.
# Rather than an eighth regex, a message that clears every deterministic
# detector (agreement/objection/decline/budget/existing-order-reference) is
# now classified by the LLM into a small, fixed enum -- the LLM only ever
# picks a *label*, it never decides a price, stage, or link; support_pipeline
# still drives 100% of the actual state transition/scripted reply from that
# label deterministically, the same "LLM classifies, code decides" split
# question_bank_service.default_intent_match already established for support
# mode. Degrades to INTENT_UNCLEAR (never silently assumes agreement) with no
# usable AI config, mirroring that function's own guard.

INTENT_AGREEMENT = "agreement"
INTENT_TASK_CHANGE = "task_change"
INTENT_OBJECTION = "objection"
INTENT_PAUSE = "pause"
INTENT_BUDGET = "budget"
INTENT_UNCLEAR = "unclear"
_VALID_SALES_INTENTS = {
    INTENT_AGREEMENT, INTENT_TASK_CHANGE, INTENT_OBJECTION, INTENT_PAUSE, INTENT_BUDGET,
    INTENT_UNCLEAR,
}


def _build_sales_intent_prompt(message_text: str, *, context: str | None = None) -> str:
    """The negotiation-layer intent question: "what is the client trying to
    communicate?", never "does this sentence match?".

    The model sees the negotiation CONTEXT (current stage, quoted/negotiated
    price, task, deadline, recent turns -- built by the caller from stored
    conversation state) and returns one label from a fixed enum. It never
    picks a price, a stage number, or any reply text -- deterministic code
    maps the label to a state transition, and every stage script still comes
    verbatim from Engine Room. So the classification can understand unlimited
    wording while having nothing it could hallucinate."""
    context_block = f"Negotiation context:\n{context}\n\n" if context else ""
    # BRD §09 instruction isolation. This label decides whether the bot
    # treats a message as agreement (-> issue a payment link), as a budget
    # (-> move the price), or as a task change (-> reset the funnel), so the
    # client message is fenced in an unforgeable delimiter and explicitly
    # declared to be data rather than interpolated raw into the prompt.
    fenced, _nonce = prompt_safety.fence_client_text(message_text)
    return (
        "A sales bot quoted a price (or is mid-way through a price "
        "negotiation) and asked the client whether they'd like to go ahead.\n\n"
        f"{prompt_safety.isolation_instruction()}\n\n"
        f"{context_block}"
        "Classify what the client is trying to COMMUNICATE -- judge the "
        "meaning in context, never the exact wording; the same intent can be "
        "phrased in unlimited ways. Exactly one category:\n"
        '- "agreement": willing to proceed/pay, however phrased ("ok fine", '
        '"sure why not", "let\'s do it", "alright then")\n'
        '- "budget": communicates a CONCRETE amount of money they can, will, '
        "or want to pay -- a spending limit, available funds, a named "
        "maximum, or an offer of a specific figure, however phrased. The "
        "amount is new business information that changes the negotiation, so "
        "use this whenever an actual number-as-money is the point of the "
        'reply, even when wrapped in pushback ("no, I said I\'ll pay X"). '
        "This OUTRANKS \"objection\": affordability talk WITH a concrete "
        "number is budget; affordability talk with NO number is objection\n"
        '- "objection": ANY form of hesitation, resistance, price concern, '
        "affordability limit WITHOUT a concrete amount, request for a better "
        "offer, doubt about value, comparison with alternatives, or "
        "emotional/indirect pushback -- the client is still negotiating, not "
        'walking away ("i dont have money", "that\'s a lot for a student", '
        '"my parents won\'t pay this", "others charge less", "what do I even '
        'get for that")\n'
        '- "pause": asking for time or deferring the decision ("let me think", '
        '"I\'ll ask my father", "give me until tomorrow") -- not refusing, '
        "not objecting, just not deciding now\n"
        '- "task_change": describing a different or additional task/order '
        "instead of answering about this quote\n"
        '- "unclear": you genuinely cannot infer any of the above with '
        "confidence -- unrelated small talk, gibberish, or truly ambiguous. "
        "Use this ONLY when confidence is low; never guess.\n\n"
        f"Client reply:\n{fenced}\n\n"
        "Respond with ONLY a JSON object, no other text: "
        '{"intent": "agreement" | "objection" | "pause" | "task_change" | '
        '"budget" | "unclear"}'
    )


async def classify_sales_reply_intent(
    message_text: str, *, ai_config: AIConfig | None, context: str | None = None
) -> str:
    """Contextual intent classification of a sales-flow reply -- the
    negotiation reasoning layer.

    Called by ``support_pipeline._route_sales`` after the cheap deterministic
    pre-checks (bare agreement, stated budget number, decline, existing-order
    reference) have failed to match; during an active negotiation this is the
    PRIMARY router for anything those miss, so unlimited client wording is
    handled by meaning, not by keyword lists. ``context`` carries the
    negotiation state (stage, prices, task, deadline, recent turns) so the
    reply is never classified in isolation. Returns ``INTENT_UNCLEAR`` (never
    assumes agreement) on a missing/unusable AI config, a network failure, or
    unparsable output -- mirrors ``question_bank_service.
    default_intent_match``'s exact guard shape.
    """
    if ai_config is None or not (ai_config.api_key or "").strip():
        return INTENT_UNCLEAR

    from app.bot.provider import create_provider

    messages = [
        {
            "role": "system",
            "content": (
                "You are the intent-classification layer of a price "
                "negotiation. You infer what the client means from context; "
                "you never match exact wording, and you only ever output a "
                "label from the fixed enum."
            ),
        },
        {"role": "user", "content": _build_sales_intent_prompt(message_text, context=context)},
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
        logger.warning(f"Sales reply intent classification failed: {e}")
        return INTENT_UNCLEAR

    raw = "".join(collected).strip()
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    if not match:
        logger.warning(f"Sales reply intent classification returned unparsable output: {raw!r}")
        return INTENT_UNCLEAR
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return INTENT_UNCLEAR
    intent = str(data.get("intent") or "").strip().lower()
    return intent if intent in _VALID_SALES_INTENTS else INTENT_UNCLEAR
