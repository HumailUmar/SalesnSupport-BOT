"""``bot/full_script_engine.py``'s reply-completeness detection --
Engine Room's 2026-08-07 negotiation-integrity report, items 2 and 3: a
reply must never reach the client with an unresolved placeholder/blank
value, or as a bare "let me check" announcement with nothing actually
looked up. Pure regex tests -- the in-turn retry loop itself is exercised
live (see the fix's own comments in ``process_full_script_turn`` for why:
no existing mock harness for tool-call/streaming behaviour in this file).
"""
from __future__ import annotations

import pytest

from app.bot.full_script_engine import _STALL_PROMISE_RE, _UNRESOLVED_PLACEHOLDER_RE, _WALK_AWAY_RE


# ─── _UNRESOLVED_PLACEHOLDER_RE ──────────────────────────────────────────


@pytest.mark.parametrize(
    "text",
    [
        "The price for your business management assignment is AED  -- this includes a free plagiarism report.",
        "Here's your payment link: [Link will be sent once generated]",
        "Your order status is undefined.",
        "The total came to null after applying the discount.",
        "The price is $, plus VAT and fees.",
    ],
)
def test_detects_unresolved_placeholder(text):
    assert _UNRESOLVED_PLACEHOLDER_RE.search(text) is not None


@pytest.mark.parametrize(
    "text",
    [
        "The price for your business management assignment is AED 1,200. Shall I proceed?",
        "We accept payments in AED and USD.",
        "Here's your payment link: https://buy.stripe.com/test_abc123",
        "Based on the details provided, the price is AED 900.00. This includes a free plagiarism report.",
        "Click [here](https://buy.stripe.com/test_abc123) to complete your payment.",
    ],
)
def test_does_not_flag_a_complete_reply(text):
    """False-positive guard: a currency mention with a real number, a real
    link, and a markdown-style link (whose bracket is immediately followed
    by "(") must all pass through untouched."""
    assert _UNRESOLVED_PLACEHOLDER_RE.search(text) is None


# ─── _STALL_PROMISE_RE (existing regex, reused by the new in-turn retry) ─


def test_stall_promise_matches_the_engine_room_transcript_wording():
    assert _STALL_PROMISE_RE.search("Please hold on a moment while I get your quote.") is not None


def test_stall_promise_does_not_match_a_real_answer():
    assert _STALL_PROMISE_RE.search(
        "Based on the details provided, the price is AED 1,200. Shall I proceed?"
    ) is None


# ─── _WALK_AWAY_RE (Engine Room's 2026-08-07 walk-away rule, detector half) ─


@pytest.mark.parametrize(
    "text",
    [
        "ok leave it, bye",
        "500, i cant pay more, if you agree then ok, if not hen bye",  # live transcript's own typo
        "never mind, forget it",
        "not interested anymore",
        "I'm out, this is too expensive",
        "I'll go elsewhere then",
    ],
)
def test_walk_away_matches_leaving_phrasing(text):
    assert _WALK_AWAY_RE.search(text) is not None


@pytest.mark.parametrize(
    "text",
    [
        "that's too expensive",
        "my budget is only 500",
        "so you agree on 500?",
        "please just give me your absolute best price",
    ],
)
def test_walk_away_does_not_match_ordinary_negotiation(text):
    assert _WALK_AWAY_RE.search(text) is None
