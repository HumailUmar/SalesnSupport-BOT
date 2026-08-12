"""Broader objection-phrasing audit — `services/negotiation_service.py::
detect_price_objection`.

This bug shape recurred three times by live-issue report before this pass:
a real client objection phrasing that matched no keyword/regex fell through
to `support_pipeline._route_sales`'s "any reply after a proceed offer that
isn't a recognised objection/decline counts as agreement" catch-all, and got
silently treated as the client agreeing to pay instead of continuing
negotiation ("please reduce price", a stage-11 budget reply, "but price
high" — each fixed as its own report). Rather than wait for a fourth report,
this audits the whole detector against a broad matrix of realistic
objection phrasings, closes every family found missing (afford/budget/
competitor/intensifier/flexibility/expectation/take-off-a-discount), and
locks the result in here so a regression shows up in CI, not in production.

Pure function, no DB/network involved.
"""

from __future__ import annotations

import pytest

from app.services.negotiation_service import detect_price_objection


# ─── Every phrasing below must be recognised as an objection ─────────────

OBJECTION_CASES = [
    # Regression guard for the three prior live-issue fixes.
    "this is too much",
    "to much",
    "but price high",
    "please reduce price",
    "can you lower it a bit more",
    # "afford"/"affordable", negated or paired with difficulty, not just
    # the exact substrings "can't afford"/"cannot afford".
    "hard to afford",
    "not affordable for me",
    "struggling to afford this",
    "this isn't affordable",
    "I can't really afford that",
    # Budget-constraint phrasing with a word between the constraint and
    # "budget" ("over MY budget"), not just the exact substrings "out of
    # budget"/"over budget".
    "that's over my budget",
    "out of my budget",
    "beyond my budget",
    "outside my budget",
    "exceeds my budget",
    "more than my budget",
    "tight budget right now",
    # Comparison to a competitor/another source, "less"/"lower" variants.
    "competitors charge less",
    "someone else quoted me less",
    # Intensifier + price-adjective, generalized beyond the specific
    # hardcoded combinations.
    "seems steep",
    "a bit steep",
    "a little expensive",
    "a little high",
    "quite steep",
    "bit steep",
    # Negotiation/flexibility requests beyond bare "negotiate".
    "is there room for negotiation",
    "any flexibility on price",
    "any wiggle room",
    # "Best price"/"best offer"/"final price" family.
    "what's your best price",
    "what's your best offer",
    "final price please",
    "any special rate",
    "any deals available",
    # Expectation-mismatch phrasing.
    "that's more than I expected",
    "more than I thought it would be",
    "higher than I expected",
    "wasn't expecting it to be this much",
    "didn't expect it to be this expensive",
    # "Knock/take X off" a discount amount.
    "can you knock off some",
    "can you take off some",
    "any percentage off",
    "10% off possible",
    # Bare adjectives.
    "steep",
    "hefty",
    # Terse "still not satisfied, keep negotiating" insistence -- the exact
    # reported bug case is "still more" (a client, just handed one
    # discount, pushing for another in the fewest possible words, no
    # "price"/"expensive"/"afford"/etc. anywhere in the message).
    "still more",
    "still high",
    "still not enough",
    "not enough",
    "need more",
    "give me more",
    "more please",
    "any more off",
    "can you do better",
    "do better",
    "better than that",
    "not good enough",
    "still not good enough",
    "you can do better than that",
]


@pytest.mark.parametrize("text", OBJECTION_CASES)
def test_detects_objection(text):
    assert detect_price_objection(text) is not None


# ─── Must NOT be flagged — false-positive guards ──────────────────────────

NOT_OBJECTION_CASES = [
    "hi",
    "hello there",
    "yes please",
    "ok deal lets proceed",
    "sounds good lets do it",
    "stripe",
    "meezan",
    "full payment",
    "instalments please",
    "my budget is $1000",
    "my budget is only $500",
    "I can afford it",
    "I can definitely afford this",
    "what is my order status",
    "can I get an update on my order",
    # "flexib*" only counts as an objection when it co-occurs with a
    # price-related word -- a flexible schedule/deadline is not one.
    "I have a flexible schedule this week",
    "the deadline is flexible for me",
    "let's move forward with this",
    "thanks for the quote",
    "what does the price include",
    "how long will it take",
    "can you send the payment link",
    "I already paid",
    "is this the final version",
    "this is my final answer, yes lets go",
    "I expect the report by friday",
    "I was expecting you to reply sooner",
    "please cancel my order",
    "talk to a human please",
    # Genuinely ambiguous-but-positive short replies MUST keep falling
    # through to support_pipeline._route_sales's own agreement catch-all --
    # test_sales_payment_flow.py::test_non_exact_agreement_phrase_still_
    # asks_gateway depends on exactly this ("ok fine" doesn't match any
    # exact agreement keyword either, but must still be read as agreement,
    # not objection insistence).
    "ok fine",
    "sure why not",
    "alright lets do it",
    "yes that works",
    "ok deal",
    # Agreement-catch-all audit -- real collisions caught and fixed before
    # shipping, from the objection-family regexes above being broader than
    # intended:
    # - bare "very" in the intensifier regex matched "very much" in
    #   unrelated, often positive sentences (removed; "very expensive" is
    #   still a literal DEFAULT_OBJECTION_KEYWORDS entry).
    "I appreciate this very much, let's go ahead",
    "thank you so much, lets proceed",
    # - "keep going" in the insistence regex matched encouragement to
    #   proceed, not a request to keep negotiating (removed).
    "yes keep going with the order",
    "alright keep going",
    # - the expectation regex's trailing-word list originally included
    #   "this"/"that"/"more" (too generic -- almost any sentence
    #   mentioning "expect" near a common pronoun matched); narrowed to
    #   price-specific adjectives only.
    "I expect this to work well",
    "I expect that to be fine",
    "yes I expect more updates like this",
    "as expected, thank you",
]


@pytest.mark.parametrize("text", NOT_OBJECTION_CASES)
def test_does_not_flag_non_objections(text):
    assert detect_price_objection(text) is None
