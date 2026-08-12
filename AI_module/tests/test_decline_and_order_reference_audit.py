"""Broader audit of the *other* two gates in support_pipeline._route_sales's
agreement catch-all — `negotiation_service.detect_decline_reply` and
`mode_detector.mentions_existing_order_reference`. Same bug shape as the
objection-phrasing and agreement-catch-all audits: a real signal that
doesn't match gets silently misread, in this case by *not* blocking the
catch-all when it should have (a client explicitly asking for a pause, or
digressing to ask about their existing order, gets swept into "agreeing to
proceed" or "wanting the price shown" instead).

`detect_decline_reply` previously required the WHOLE message to exactly
equal one of a dozen fixed phrases ("wait", "hold on", "let me think") --
any realistic variation ("wait a sec", "let me think about it", "I'll get
back to you") fell through entirely. `mentions_existing_order_reference`
only matched bare "order" (not "ordered"/"ordering") preceded by a trigger
word, and didn't recognise the task/assignment/report/project/request
synonyms this codebase already treats interchangeably elsewhere.

Pure functions, no DB/network involved.
"""

from __future__ import annotations

import pytest

from app.services.mode_detector import mentions_existing_order_reference
from app.services.negotiation_service import detect_decline_reply

# ─── detect_decline_reply ─────────────────────────────────────────────────

DECLINE_CASES = [
    # Regression guard for the original exact-phrase set.
    "no",
    "nope",
    "not yet",
    "not now",
    "wait",
    "hold on",
    # Realistic variations that didn't match the exact-phrase set.
    "wait a sec",
    "wait a second",
    "wait a minute",
    "hold on a sec",
    "hold on a second",
    "give me a second please",
    "give me a moment",
    "one moment",
    "just a sec",
    "just a moment",
    "one moment please",
    "let me think about it",
    "let me think for a sec",
    "let me get back to you",
    "can I get back to you",
    "I'll get back to you",
    "I need more time",
    "give me some time",
    "not right now",
    "hang on a sec",
    "actually wait",
    "hmm let me think",
    "I'm still thinking",
    "still thinking about it",
]


@pytest.mark.parametrize("text", DECLINE_CASES)
def test_detects_decline(text):
    assert detect_decline_reply(text) is True


NOT_DECLINE_CASES = [
    "yes",
    "ok deal lets proceed",
    "stripe",
    "this is too much",
    "no give me discount",  # objection, not a pure decline
    "no thanks I'll pass on that entirely and go elsewhere",
]


@pytest.mark.parametrize("text", NOT_DECLINE_CASES)
def test_does_not_flag_non_decline(text):
    assert detect_decline_reply(text) is False


# ─── mentions_existing_order_reference ────────────────────────────────────

ORDER_REFERENCE_CASES = [
    # Regression guard for the original pattern.
    "my order",
    "my existing order",
    "my current order",
    "previous order",
    "prev order",
    "what about my order",
    "checking on my order status",
    # "ordered"/"ordering" (verb form), not just bare "order".
    "already ordered",
    "I already ordered this",
    "the order I placed earlier",
    "the report I ordered before",
    # Synonyms this codebase already treats interchangeably elsewhere.
    "regarding my previous request",
    "my current task",
    "my existing task",
    "status of my task",
    "update on my project",
]


@pytest.mark.parametrize("text", ORDER_REFERENCE_CASES)
def test_detects_order_reference(text):
    assert mentions_existing_order_reference(text) is True


NOT_ORDER_REFERENCE_CASES = [
    "ok deal lets proceed",
    "I have another task",  # a NEW task, not an existing one
    "another order",  # a NEW order, per the function's own docstring
    "I need help with an essay",
    "yes",
    "stripe",
]


@pytest.mark.parametrize("text", NOT_ORDER_REFERENCE_CASES)
def test_does_not_flag_non_order_reference(text):
    assert mentions_existing_order_reference(text) is False
