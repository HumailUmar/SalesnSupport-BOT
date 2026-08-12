"""Generic sales-workflow dependency invalidation (``services/sales_state.py``).

Built to close a live transcript: a client who agreed full payment, received
an AED 1000 link, then switched to instalments, was re-served the stale
full-amount link by the LLM (the plan-switch text was misread, the message
fell through to the LLM state-note path, and the old link was still stored)
and paid AED 1000 where the first instalment was AED 500. Root cause was
architectural, not local: every reset site cleared its own hand-maintained
subset of fields, so a stale downstream artifact always survived somewhere.

Pure unit tests -- no Mongo needed (``Conversation`` is instantiated as a
plain pydantic model, and the graph itself is just data).
"""

from __future__ import annotations

import uuid

import pytest

from app.mongo.documents.conversation import Conversation
from app.services.sales_state import (
    FIELD_RESET_VALUES,
    NODE_FIELDS,
    WORKFLOW_GRAPH,
    downstream_fields,
    downstream_nodes,
    invalidate_downstream,
)


def _conversation_with_full_funnel() -> Conversation:
    """A conversation at S8: everything decided, link issued."""
    conversation = Conversation(id=str(uuid.uuid4()), status="ACTIVE")
    conversation.pending_order_task = "business management assignment, 300 words"
    conversation.confirmed_deadline = "tomorrow"
    conversation.confirmed_deadline_iso = "2026-07-23"
    conversation.last_quoted_price = {"extra1": 1500.0, "break_even": 900.0}
    conversation.last_quoted_region = "UAE"
    conversation.last_quoted_university = "Any University"
    conversation.negotiation_stage = 7
    conversation.negotiated_price = 1000.0
    conversation.payment_method = "stripe"
    conversation.payment_plan = "full"
    conversation.payment_plan_schedule = [{"amount": 500.0, "due_date": "2026-07-22"}]
    conversation.payment_plan_instalment_count = 2
    conversation.instalment_plan_id = "plan-123"
    conversation.payment_link = "https://pay.example/abc"
    conversation.payment_link_amount = 1000.0
    return conversation


# ─── Graph/config integrity ────────────────────────────────────────────────


def test_every_graph_node_has_fields_and_every_child_is_a_node():
    assert set(WORKFLOW_GRAPH) == set(NODE_FIELDS)
    for node, children in WORKFLOW_GRAPH.items():
        for child in children:
            assert child in WORKFLOW_GRAPH, f"{node} -> {child} references an unknown node"


def test_every_configured_field_exists_on_conversation():
    """Field-name drift between the graph config and the Beanie document is
    exactly the silent breakage this guards against."""
    for node, fields in NODE_FIELDS.items():
        for field in fields:
            assert field in Conversation.model_fields, f"{node}.{field} is not a Conversation field"
    for field in FIELD_RESET_VALUES:
        assert field in Conversation.model_fields


def test_settled_facts_and_preferences_are_not_in_the_graph():
    """Confirmed payments/orders are real-world facts (webhook idempotency
    depends on them surviving); preferences survive re-quotes by design."""
    all_fields = {f for fields in NODE_FIELDS.values() for f in fields}
    for excluded in (
        "payment_confirmed_at",
        "order_id",
        "confirmed_order_snapshot",
        "preferred_payment_method",
        "preferred_payment_plan",
        "client_region",
        "client_university",
        "client_facts",
    ):
        assert excluded not in all_fields


def test_unknown_node_raises():
    with pytest.raises(KeyError):
        downstream_nodes("no_such_decision")


# ─── Reachability ──────────────────────────────────────────────────────────


def test_payment_plan_downstream_is_schedule_and_link_only():
    assert downstream_nodes("payment_plan") == ("payment_schedule", "payment_link")
    assert downstream_nodes("payment_plan", include_self=True) == (
        "payment_plan",
        "payment_schedule",
        "payment_link",
    )


def test_task_and_deadline_are_siblings():
    """A new task must NOT discard a confirmed deadline (existing business
    rule), and vice versa -- both feed the quote independently."""
    assert "deadline" not in downstream_nodes("task")
    assert "task" not in downstream_nodes("deadline")
    assert "quote" in downstream_nodes("task")
    assert "quote" in downstream_nodes("deadline")


def test_gateway_switch_keeps_the_chosen_plan():
    """Existing S8 business rule: naming a different gateway regenerates the
    link for the SAME plan -- so payment_plan must not be downstream of
    payment_method."""
    assert "payment_plan" not in downstream_nodes("payment_method")
    # The exact field list is deliberately pinned -- the point of this test is
    # that a gateway switch clears the schedule and the link and NOTHING that
    # belongs to the plan or the negotiation. VAT/fee/gross joined the
    # payment_link node when DSS Script S3's charges landed: they are computed
    # off the agreed net at link-issue time, so regenerating the link must
    # recompute them rather than carry the old gateway's figures over.
    assert downstream_fields("payment_method") == (
        "payment_plan_schedule",
        "payment_plan_instalment_count",
        "instalment_plan_id",
        # S11's proposed-but-unconfirmed schedule: a gateway change must not
        # leave a proposal standing whose dates were computed for the old one.
        "pending_instalment_schedule",
        "payment_link",
        "payment_link_amount",
        "payment_link_issued_at",
        "vat_amount",
        "transaction_fee_amount",
        "gross_amount",
    )
    assert "payment_plan" not in downstream_fields("payment_method")
    assert "instalment_schedule_kind" not in downstream_fields("payment_method")


def test_quote_invalidation_reaches_every_payment_artifact():
    fields = set(downstream_fields("quote"))
    assert {
        "negotiation_stage",
        "negotiated_price",
        "payment_method",
        "payment_plan",
        "payment_plan_schedule",
        "payment_plan_instalment_count",
        "instalment_plan_id",
        "payment_link",
        "payment_link_amount",
        "payment_link_issued_at",
    } <= fields
    assert "last_quoted_price" not in fields  # exclusive of the node itself


# ─── invalidate_downstream behaviour ───────────────────────────────────────


def test_plan_change_invalidates_every_payment_artifact_and_nothing_above():
    conversation = _conversation_with_full_funnel()
    cleared = invalidate_downstream(conversation, "payment_plan")

    assert conversation.payment_plan_schedule is None
    assert conversation.payment_plan_instalment_count is None
    assert conversation.instalment_plan_id is None
    assert conversation.payment_link is None
    assert conversation.payment_link_amount is None
    assert conversation.payment_link_issued_at is None
    assert set(cleared) == {
        "payment_plan_schedule",
        "payment_plan_instalment_count",
        "instalment_plan_id",
        "payment_link",
        "payment_link_amount",
    }
    # Upstream decisions untouched.
    assert conversation.payment_plan == "full"
    assert conversation.payment_method == "stripe"
    assert conversation.negotiated_price == 1000.0
    assert conversation.negotiation_stage == 7
    assert conversation.last_quoted_price is not None
    assert conversation.pending_order_task is not None
    assert conversation.confirmed_deadline == "tomorrow"


def test_deadline_change_invalidates_quote_negotiation_and_payment_state():
    conversation = _conversation_with_full_funnel()
    invalidate_downstream(conversation, "deadline")

    assert conversation.last_quoted_price is None
    assert conversation.last_quoted_region is None
    assert conversation.last_quoted_university is None
    assert conversation.negotiation_stage == 1  # reset value, not None
    assert conversation.negotiated_price is None
    assert conversation.payment_method is None
    assert conversation.payment_plan is None
    assert conversation.payment_link is None
    assert conversation.instalment_plan_id is None
    # The deadline itself survives (include_self defaults to False -- the
    # caller applies the new date).
    assert conversation.confirmed_deadline == "tomorrow"
    assert conversation.confirmed_deadline_iso == "2026-07-23"
    # And the sibling task survives too.
    assert conversation.pending_order_task is not None


def test_settled_payment_facts_survive_any_invalidation():
    conversation = _conversation_with_full_funnel()
    conversation.order_id = "order-1"
    conversation.preferred_payment_plan = "instalment"
    from app.mongo.documents.base import utcnow

    conversation.payment_confirmed_at = utcnow()
    invalidate_downstream(conversation, "task", include_self=True)

    assert conversation.order_id == "order-1"
    assert conversation.payment_confirmed_at is not None
    assert conversation.preferred_payment_plan == "instalment"
    assert conversation.pending_order_task is None  # include_self honoured


def test_invalidation_is_idempotent():
    conversation = _conversation_with_full_funnel()
    first = invalidate_downstream(conversation, "quote")
    assert first  # something was cleared
    second = invalidate_downstream(conversation, "quote")
    assert second == []  # nothing stale left -> reported as a no-op


def test_fresh_conversation_is_a_noop():
    conversation = Conversation(id=str(uuid.uuid4()), status="ACTIVE")
    assert invalidate_downstream(conversation, "task", include_self=True) == []
    assert conversation.negotiation_stage == 1
