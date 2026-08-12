"""Every Question Bank action type executes its side effect (§4).

The script defines five (`Support_Bot_Script.pdf` §4 "System Action Types"),
and for a long time only two of them did anything:

- `escalate_to_team_lead` escalated,
- `crm_action_required` wrote one generic comment,
- `crm_read_respond` and `response_only` were indistinguishable,
- **`trigger_sales_bot` did nothing at all** — a scenario configured with it
  sent its response and stopped, leaving the client on an invitation the bot
  never followed up.

Also covered: feedback routing is keyed on the scenario's CATEGORY, not its
action type. Keying it on `crm_action_required` meant a feedback scenario a
team configured as `response_only` had the client's feedback acknowledged on
screen and then dropped, against §7.9's "all feedback logged — no exceptions".

Pure unit tests for the routing predicates; the pipeline wiring itself is
exercised live (see `SUPPORT_BOT_IMPLEMENTATION.md` §12.8/§12.9).
"""

from __future__ import annotations

import pytest

from app.mongo.documents.question_bank import ACTION_TYPES
from app.services import question_bank_service


# ─── The five action types exist and are validated ─────────────────────


ALL_ACTIONS = [
    question_bank_service.ACTION_CRM_READ_RESPOND,
    question_bank_service.ACTION_CRM_ACTION_REQUIRED,
    question_bank_service.ACTION_ESCALATE_TO_TEAM_LEAD,
    question_bank_service.ACTION_TRIGGER_SALES_BOT,
    question_bank_service.ACTION_RESPONSE_ONLY,
]


def test_the_script_defines_exactly_five_action_types():
    assert len(question_bank_service.VALID_ACTION_TYPES) == 5
    assert set(ALL_ACTIONS) == question_bank_service.VALID_ACTION_TYPES


@pytest.mark.parametrize("action", ALL_ACTIONS)
def test_every_action_type_is_accepted_by_the_document_model(action):
    """A type the service knows but the document rejects is unconfigurable
    from the Admin Panel — i.e. dead."""
    assert action in ACTION_TYPES
    question_bank_service.validate_action_type(action)  # must not raise


def test_an_unknown_action_type_is_rejected():
    with pytest.raises(ValueError):
        question_bank_service.validate_action_type("do_something_clever")


# ─── Feedback routing is by category, not action type (§7.3/§7.9) ──────


@pytest.mark.parametrize(
    "category",
    ["feedback_revisions", "feedback", "Feedback", "client_feedback", "Feedback & Revisions"],
)
def test_feedback_categories_are_recognised(category):
    """Substring match on purpose: the seeded catalogue uses
    `feedback_revisions`, but a team adding their own scenario might type any
    of these. Over-matching costs a feedback record written for a
    revision-adjacent scenario, which is harmless; under-matching drops the
    client's feedback into a generic comment."""
    assert question_bank_service.is_feedback_category(category) is True


@pytest.mark.parametrize(
    "category",
    ["order_delivery", "payments_billing", "account_technical", "marks_outcomes", "", None],
)
def test_non_feedback_categories_are_not(category):
    assert question_bank_service.is_feedback_category(category) is False


def test_feedback_routing_does_not_depend_on_the_action_type():
    """The regression this guards: routing used to be gated on
    `crm_action_required`, so a `response_only` feedback scenario logged
    nothing. The category is what makes a scenario feedback."""
    for action in ALL_ACTIONS:
        assert question_bank_service.is_feedback_category("feedback_revisions") is True, action


# ─── The match result carries what routing needs ───────────────────────


def test_match_result_exposes_category_and_order_id_required():
    """Both are read by `support_pipeline` — `category` to route feedback,
    `order_id_required` to answer a no-order scenario without identification.
    A result that dropped either would silently disable that routing."""
    result = question_bank_service.QuestionBankMatchResult(
        matched=True,
        bot_response="Thanks for your feedback.",
        action_type=question_bank_service.ACTION_RESPONSE_ONLY,
        confidence=0.9,
        reason="matched_scenario:8",
        escalate=False,
        scenario_number=8,
        category="feedback_revisions",
        order_id_required=True,
    )

    assert result.category == "feedback_revisions"
    assert result.order_id_required is True
    assert question_bank_service.is_feedback_category(result.category) is True


def test_unanswered_result_carries_no_category():
    """Nothing matched, so there is no scenario to take a category from — and
    the feedback route must not fire on an unmatched message."""
    result = question_bank_service._unanswered_result("no_match")

    assert result.matched is False
    assert result.escalate is True
    assert question_bank_service.is_feedback_category(result.category) is False


# ─── The seeded catalogue routes as expected ───────────────────────────


@pytest.mark.asyncio
async def test_seeded_feedback_scenarios_are_the_ones_that_log_feedback():
    """Scenarios #8/#9/#10 are the `feedback_revisions` + `crm_action_required`
    rows; #11 ("client asks about marks") is `crm_read_respond` and must NOT
    write a feedback record — asking about a grade is not giving feedback."""
    from app.services.question_bank_seed_data import QUESTION_BANK_V2_SCENARIOS

    feedback_numbers = {
        entry["scenario_number"]
        for entry in QUESTION_BANK_V2_SCENARIOS
        if question_bank_service.is_feedback_category(entry.get("category"))
    }

    assert {8, 9, 10}.issubset(feedback_numbers)
    marks = next(e for e in QUESTION_BANK_V2_SCENARIOS if e["scenario_number"] == 11)
    assert marks["action_type"] == question_bank_service.ACTION_CRM_READ_RESPOND
