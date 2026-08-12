"""`O9` — S12 whole-module pricing, from THIS module's side of the line.

The Σ Fixed Cost opening and the Σ Fixed Cost → Σ Discount 1 → Σ Discount 2 →
Σ Break-Even ladder are Engine Room's arithmetic (`M3`–`M5`), and testing
their sums from here would only test a mock. What this module owns for a
module bundle is:

- recognising the request at all (`detect_module_bundle_request`),
- classifying it as `module_bundle` so the instalment shape follows S12 —
  **one instalment per assignment, delivery-linked**, not the 50/50 default,
- refusing to invent a number when Engine Room can't price the whole module,
  escalating with the bundle-specific reason so the human knows they are
  pricing a bundle rather than a single task,
- and relaying whatever price does come back without ever letting an offer
  increase.

That last one matters more for a bundle than anywhere else: a module total is
the largest number in the funnel, so a stage that came back higher would be
the most expensive possible instance of the invariant failing.
"""

from __future__ import annotations

import uuid

import pytest

from app.mongo.documents.conversation import Conversation
from app.services import negotiation_service


# ─── Recognising the request (pure) ───────────────────────────────────────

MODULE_BUNDLE_REQUESTS = [
    "I want the whole module",
    "can you do all assignments for this course",
    "I need the complete module done",
    "do the entire module for me",
    "all the assignments in my module please",
]


@pytest.mark.parametrize("text", MODULE_BUNDLE_REQUESTS)
def test_detects_a_whole_module_request(text):
    assert negotiation_service.detect_module_bundle_request(text) is True


NOT_MODULE_BUNDLE_REQUESTS = [
    "I need an assignment",
    "one essay on marketing please",
    "what's the price for a dissertation chapter",
    "how much is my DBA thesis",
]


@pytest.mark.parametrize("text", NOT_MODULE_BUNDLE_REQUESTS)
def test_a_single_task_is_not_a_module_bundle(text):
    assert negotiation_service.detect_module_bundle_request(text) is False


def test_module_bundle_outranks_the_degree_based_classification():
    """Scope decides, not the degree words in the sentence. "all assignments
    for my DBA module" is a BUNDLE priced across deliveries, not a DBA thesis
    on the month-wise ladder -- getting this backwards would offer a 5-month
    plan on work that is delivered piece by piece."""
    assert (
        negotiation_service.classify_order_type(
            "all assignments for my DBA module", degree="DBA"
        )
        == negotiation_service.ORDER_TYPE_MODULE_BUNDLE
    )


def test_an_unclassifiable_task_falls_back_to_the_most_restrictive_shape():
    """Never the other way round: an unknown order must not be able to unlock
    a longer instalment plan than the script allows."""
    assert (
        negotiation_service.classify_order_type("something vague")
        == negotiation_service.ORDER_TYPE_SINGLE_ASSIGNMENT
    )


# ─── S12 instalment shape ─────────────────────────────────────────────────


def test_module_bundle_pays_one_instalment_per_assignment():
    """S12: "Payment is split across assignments as they are delivered -- not
    one upfront payment." The count comes from the number of assignments, and
    is deliberately NOT capped at the single-assignment 50/50 default."""
    count = negotiation_service.instalment_count_for(
        negotiation_service.ORDER_TYPE_MODULE_BUNDLE,
        None,
        assignment_count=6,
    )
    assert count == 6


def test_module_bundle_schedule_is_delivery_linked_not_monthly():
    rules = negotiation_service.instalment_rules(
        negotiation_service.ORDER_TYPE_MODULE_BUNDLE, None
    )
    assert negotiation_service.SCHEDULE_DELIVERY_LINKED in rules["schedule_kinds"]
    assert negotiation_service.SCHEDULE_MONTHLY not in rules["schedule_kinds"]
    # No cap: the assignment count decides, so a 6-assignment module is not
    # squeezed into the single-assignment maximum.
    assert rules["max_count"] is None


def test_chapter_wise_is_not_offered_for_a_module_bundle():
    """S11 puts chapter-wise on DBA orders only. A module bundle already has
    its own delivery-linked split; offering chapters as well would produce two
    competing schedules for one order."""
    assert negotiation_service.chapter_wise_available(
        negotiation_service.ORDER_TYPE_MODULE_BUNDLE
    ) is False
    assert negotiation_service.chapter_wise_available(
        negotiation_service.ORDER_TYPE_DBA_THESIS
    ) is True


# ─── The offer invariant, on the largest number in the funnel ─────────────


def _conversation(**kwargs) -> Conversation:
    return Conversation(id=str(uuid.uuid4()), status="ACTIVE", **kwargs)


def test_a_module_total_is_never_relayed_above_one_already_offered():
    """Engine Room's six price points are not guaranteed monotonic, and a
    module bundle sums all six -- so a percentage stage can undercut a later
    flat stage on the largest total in the system. The clamp is what stops a
    client being shown 12,000 after they were shown 11,400."""
    conversation = _conversation(
        order_type=negotiation_service.ORDER_TYPE_MODULE_BUNDLE,
        lowest_offered_price=11400.0,
        last_quoted_price={"break_even": 9000.0, "currency": "AED"},
    )
    out = negotiation_service._enforce_offer_invariant(
        conversation,
        {
            "next_stage": 6,
            "current_price": 12000.0,
            "script_text": "I can offer AED 12,000.00 for the full module.",
        },
    )
    # The charged number is held at the floor, and the DISPLAYED number is
    # rewritten to match -- display and charge diverging is its own bug.
    assert conversation.negotiated_price == 11400.0
    assert "12,000" not in out["script_text"]
    assert "11,400" in out["script_text"]


def test_a_module_total_is_never_relayed_below_break_even():
    """The floor is absolute and applied LAST, so it beats the running
    minimum if the two ever disagree -- and it is enforced on the charged
    number, not just the displayed one."""
    conversation = _conversation(
        order_type=negotiation_service.ORDER_TYPE_MODULE_BUNDLE,
        lowest_offered_price=9500.0,
        last_quoted_price={"break_even": 9000.0, "currency": "AED"},
    )
    negotiation_service._enforce_offer_invariant(
        conversation,
        {
            "next_stage": 13,
            "current_price": 8000.0,
            "script_text": "Final offer: AED 8,000.00.",
        },
    )
    assert conversation.negotiated_price == 9000.0
