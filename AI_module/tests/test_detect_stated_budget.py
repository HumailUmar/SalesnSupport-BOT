"""``negotiation_service.detect_stated_budget`` -- pure unit tests, no Mongo
needed. Covers the 2026-08-06 gap: full-script mode has no LLM-based
semantic fallback for a stated budget (unlike the legacy pipeline's
``classify_sales_reply_intent``/``INTENT_BUDGET``), so this regex is the
ONLY thing that sets ``Conversation.client_stated_budget`` there -- a
missed phrasing here is a miss forever, and several turns later the bot
re-asks a budget the client already gave with no code-level memory of it.
"""
from __future__ import annotations

import pytest

from app.services.negotiation_service import detect_stated_budget


@pytest.mark.parametrize(
    "text,expected",
    [
        ("my budget is 500", 500.0),
        ("my budget is only 500 AED", 500.0),
        ("I can only afford 400", 400.0),
        ("I can pay up to 350", 350.0),
        ("I only have 200", 200.0),
        # Live gap found 2026-08-06: none of the above phrase-only patterns
        # matched this, and it's an entirely natural thing for a real
        # client to type.
        ("I have 300 AED for this, can you do it?", 300.0),
        ("I have 250 dhs, that's it", 250.0),
        ("300 AED is all I have", 300.0),
        ("300 is all I have", 300.0),
        ("500 is what I can pay", 500.0),
        ("my max is 450", 450.0),
        ("my limit is 600", 600.0),
    ],
)
def test_detects_budget(text, expected):
    assert detect_stated_budget(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "I have been waiting 3 days",
        "I have 2 questions",
        "it needs to be 3000 words",
        "reduce it by 10%",
        "the deadline is in 5 days",
        "",
        "hello",
    ],
)
def test_does_not_false_positive_on_unrelated_numbers(text):
    assert detect_stated_budget(text) is None


# ─── detect_counter_offer_budget -- the negotiation-context reader ───────
# Live transcript (DBA thesis, ladder 6000 -> 5400 -> 4900 -> 4165 ->
# 3800 break-even): the client countered five times and NOT ONE of those
# messages matched `detect_stated_budget` above, so
# `Conversation.client_stated_budget` was still `None` when the
# conversation ended -- verified against the persisted document. The Full
# Script's "accept their budget rather than lose the sale" rule had
# nothing to act on, and the client left.

from app.services.negotiation_service import detect_counter_offer_budget


@pytest.mark.parametrize(
    "text,expected",
    [
        # Every one of these is a real message from that transcript.
        ("how about 2000 that is my budget brother", 2000.0),
        ("i can not pay that however i can agree on 2300", 2300.0),
        ("2500 is my final price dear take it or leave it", 2500.0),
        ("how about 3000 /", 3000.0),  # the "/" is a mistyped "?", not a date
        ("3500 final ?", 3500.0),
        # Same shapes, other phrasings.
        ("can you do 1500 for me", 1500.0),
        ("3000", 3000.0),  # a bare number, mid-negotiation, is an offer
        ("make it 2800 and we have a deal", 2800.0),
        # Second live transcript (MBA assignment, break-even AED 1,300):
        # the client's SECOND and higher counter matched nothing, so the
        # bot kept negotiating against their first, lower figure --
        # `client_budget_history` on the persisted document was [200.0]
        # with no trace of the 500 they went on to offer.
        ("if i give you 500 ?", 500.0),
        ("i give you 2000", 2000.0),
        ("i pay 2400 for this", 2400.0),
        ("would you take 1800", 1800.0),
    ],
)
def test_reads_a_counter_offer_against_the_standing_price(text, expected):
    assert detect_counter_offer_budget(text, standing_price=3800.0) == expected


@pytest.mark.parametrize(
    "text,standing",
    [
        # Not money: a unit follows the number. The double-L American
        # spelling is the live one -- "brother I will pay in 5 installments
        # chapter wise but first we have to agree on the total price right ?"
        # carries a counter-offer cue ("agree on"), so its "5" was read as
        # money and the bot answered "your budget is AED 5.00".
        ("brother I will pay in 5 installments chapter wise but first we have"
         " to agree on the total price right ?", 6000.0),
        ("i can do 4 installments", 6000.0),
        ("70000 words", 6000.0),
        ("i need 2500 words by 20/08/2026", 6000.0),
        ("give me 10% off", 3800.0),
        ("4 instalments possible?", 3800.0),
        ("my deadline is in 2 months", 3800.0),
        # A date, not an offer.
        ("it will be 02 August 2028", 6000.0),
        # Above the standing price -- a counter never goes up, and an
        # agreement restating the current figure is not a budget.
        ("3800 agreed but 50/50 installment plan OK ?", 3800.0),
        ("what about 5000", 3800.0),
        # No number, or no negotiation cue at all.
        ("ok", 3800.0),
        ("that sounds expensive", 3800.0),
        ("", 3800.0),
        # Before any quote exists there is no context to disambiguate with,
        # which is exactly when a bare number is a word count or a year.
        ("how about 2000", None),
    ],
)
def test_does_not_read_a_counter_offer_where_there_is_none(text, standing):
    assert detect_counter_offer_budget(text, standing_price=standing) is None
