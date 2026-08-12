"""Resolve ``[Placeholder]`` tokens in Question Bank ``bot_response`` text.

Question_Bank_v2.pdf's seeded scenarios (``question_bank_seed_data.py``) use
tokens like ``[Order Deadline Date]`` that PHASE_5_REPORT.md documented as
deliberately left unresolved -- "resolving them against real order data is
``services/crm_client.py``'s job" (Phase 6, which built the client but not
this resolution step). This module is that resolution step, run once an
order is confirmed (``Conversation.confirmed_order_snapshot``, Phase 6).

Tokens map onto ``GET /crm/orders``'s documented response fields
(ARCHITECTURE.md §3.1: ``id, status, deadline_date, revised_deadline_date``)
plus a couple of aliases the seed data's prose actually uses. A token with no
backing data (field absent from the order dict, or no order confirmed yet)
is left verbatim in the text -- matching Phase 5's existing documented
behavior, and honest about what the bot doesn't actually know yet rather
than fabricating a value.
"""

from __future__ import annotations

import re
from typing import Any

_TOKEN_RE = re.compile(r"\[([A-Za-z ]+)\]")

# Placeholder token (lowercased) -> order dict key(s) to try, in order.
_TOKEN_FIELD_MAP: dict[str, tuple[str, ...]] = {
    "order deadline date": ("deadline_date",),
    "due date": ("deadline_date",),
    "delivery time": ("deadline_date",),
    "revised deadline date": ("revised_deadline_date",),
    "revised date": ("revised_deadline_date",),
    "amount": ("price",),
    "order id": ("id",),
    "order status": ("status",),
}

_GRADE_TOKEN = "grade status"


def _normalize_key(token: str) -> str:
    """``"Word Count"`` -> ``"word_count"``, the shape an order dict uses."""
    return "_".join(token.strip().lower().split())

# Support Bot Script §7.6: "If revised date not yet set in CRM -> bot says:
# 'Our team will confirm the revised delivery date with you shortly.' and
# triggers team notification". These are the tokens that mean "the revised
# delivery date", so an unresolved one triggers exactly that.
_REVISED_DEADLINE_TOKENS = frozenset({"revised deadline date", "revised date"})

REVISED_DEADLINE_PENDING_MESSAGE = (
    "Our team will confirm the revised delivery date with you shortly."
)

# Used only when scrubbing removed EVERY sentence and the revised-deadline
# branch didn't apply -- e.g. "Your next payment of [Amount] is due on [Due
# Date]." with no instalment on file. Answering that with the revised-delivery
# line would be a non-sequitur, so it gets a neutral holding sentence instead.
MISSING_DETAIL_MESSAGE = (
    "Let me check that detail for you and come back to you shortly."
)

# Splits on sentence enders and hard line breaks, KEEPING the delimiter with
# the sentence it ends, so re-joining is lossless for text that resolved
# cleanly (the overwhelmingly common case).
_SENTENCE_RE = re.compile(r"[^.!?\n]*(?:[.!?]+|\n+|$)")


def resolve_placeholders(
    text: str,
    *,
    order: dict[str, Any] | None = None,
    grade_status: str | None = None,
    instalment: dict[str, Any] | None = None,
) -> str:
    """Replace known ``[Token]`` placeholders with data from ``order``.

    Any token this module doesn't recognise, or whose backing field is
    missing/empty on ``order``, is left untouched.

    ``instalment`` (``{"amount": "AED 600.00", "due_date": "2026-08-19"}``)
    scopes ``[Amount]``/``[Due Date]`` to the client's *next unpaid
    instalment* instead of the order's total price and delivery deadline.
    Only the seeded "Client asks about upcoming instalment" scenario uses
    those two tokens, so this never changes any other scenario's wording;
    without it that reply read "Your next payment of 1200.0 is due on
    [Due Date]" -- the order total, and an unresolved placeholder, because
    an order's ``deadline_date`` is when the work is due, not when money is.
    """
    if not text or "[" not in text:
        return text

    def _replace(match: re.Match[str]) -> str:
        token = match.group(1).strip().lower()
        if token == _GRADE_TOKEN:
            return grade_status if grade_status else match.group(0)
        if instalment:
            if token == "amount" and instalment.get("amount") not in (None, ""):
                return str(instalment["amount"])
            if token == "due date" and instalment.get("due_date") not in (None, ""):
                return str(instalment["due_date"])
        if not order:
            return match.group(0)
        fields = _TOKEN_FIELD_MAP.get(token)
        if fields:
            for field in fields:
                value = order.get(field)
                if value not in (None, ""):
                    return str(value)
            return match.group(0)
        # §4.7 "CRM read + respond": the curated map above covers the tokens
        # the seeded catalogue uses, but a team writing their own scenario in
        # the Admin Panel can reference any field the order record carries
        # ("[Word Count]", "[Assigned Writer]"). Fall back to matching the
        # token against the order's own keys by normalised name, so those
        # resolve instead of being dropped as unknown.
        #
        # Only the order dict is consulted -- nothing is invented, and an
        # unmatched token still falls through to `scrub_unresolved`.
        value = order.get(_normalize_key(token))
        if value not in (None, "") and not isinstance(value, (dict, list)):
            return str(value)
        return match.group(0)

    return _TOKEN_RE.sub(_replace, text)


def unresolved_tokens(text: str) -> list[str]:
    """The ``[Token]`` names still present after ``resolve_placeholders``.

    Lowercased and de-duplicated, in the order they appear. Only tokens this
    module actually knows about are reported plus any other bracketed word --
    the regex is the same one that drives substitution, so anything it matches
    is something a client would see as a raw placeholder.
    """
    if not text or "[" not in text:
        return []
    seen: list[str] = []
    for match in _TOKEN_RE.finditer(text):
        token = match.group(1).strip().lower()
        if token not in seen:
            seen.append(token)
    return seen


def scrub_unresolved(text: str) -> tuple[str, list[str]]:
    """Guarantee no raw ``[Token]`` ever reaches a client.

    A Question Bank ``bot_response`` is sent verbatim, so a token whose backing
    CRM field is empty used to be delivered as-is -- a client asking about a
    delayed order was told *"Your updated file will be ready by [Revised
    Date]."* (observed live against the real Engine Room, where the order had
    no ``revised_deadline_date``).

    Two rules, both sentence-scoped so the rest of the approved wording
    survives untouched:

    - a sentence whose only problem is a **revised-deadline** token becomes
      §7.6's scripted line, *"Our team will confirm the revised delivery date
      with you shortly."* -- the script's own answer for "revised date not yet
      set in CRM";
    - any **other** unresolved token drops its sentence entirely. A sentence
      built around a fact we do not have is a sentence we cannot honestly say,
      and dropping it is strictly better than either leaking brackets or
      inventing a value. If that empties the message, the same holding line is
      used rather than returning nothing.

    Returns ``(text, unresolved_token_names)``. The caller uses the names to
    trigger §7.6's team notification and to log the CRM gap; an empty list
    means nothing was touched and ``text`` is byte-identical to the input.
    """
    tokens = unresolved_tokens(text)
    if not tokens:
        return text, []

    kept: list[str] = []
    revised_line_used = False
    for match in _SENTENCE_RE.finditer(text):
        sentence = match.group(0)
        if not sentence:
            continue
        in_sentence = unresolved_tokens(sentence)
        if not in_sentence:
            kept.append(sentence)
            continue
        if any(t in _REVISED_DEADLINE_TOKENS for t in in_sentence) and not revised_line_used:
            # Keep the original sentence's surrounding whitespace. The regex
            # leaves the separating space at the START of the following
            # sentence, so dropping it here is what glued "...refinement." to
            # "Our team will..." with no space between them.
            stripped = sentence.strip()
            leading = sentence[: len(sentence) - len(sentence.lstrip())]
            trailing = sentence[len(sentence.rstrip()):] if stripped else ""
            kept.append(leading + REVISED_DEADLINE_PENDING_MESSAGE + trailing)
            revised_line_used = True

    cleaned = "".join(kept).strip()
    if not cleaned:
        # Everything was dropped. Only answer with the revised-delivery line if
        # that is actually what the client was told about.
        cleaned = (
            REVISED_DEADLINE_PENDING_MESSAGE
            if mentions_revised_deadline(tokens)
            else MISSING_DETAIL_MESSAGE
        )
    return cleaned, tokens


def mentions_revised_deadline(tokens: list[str]) -> bool:
    """True when §7.6's "revised date not yet set" branch applies."""
    return any(token in _REVISED_DEADLINE_TOKENS for token in tokens)
