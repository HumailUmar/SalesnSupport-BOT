"""``services/conversation_state.py`` -- pure unit tests, no Mongo needed.

Focused on the ``completed_orders`` surfacing added alongside the
full-script-mode multi-order fix: a client asking "what about my first
order?" after a second sale had nowhere for that answer to come from, since
the state block only ever surfaced the single CURRENT ``order_id``/
``confirmed_order_snapshot``, never the archived ``completed_orders`` list.
See CLAUDE.md's "A conversation can sell MORE THAN ONE order" section for
the archiving mechanism (``support_pipeline._archive_completed_order``,
called from ``order_fulfillment_service`` at each order's own payment
confirmation) this reads from.
"""
from __future__ import annotations

import uuid

from app.mongo.documents.conversation import Conversation
from app.services import conversation_state


def _conv(**overrides) -> Conversation:
    overrides.setdefault("id", str(uuid.uuid4()))
    overrides.setdefault("status", "ACTIVE")
    return Conversation(**overrides)


def test_empty_conversation_produces_no_state_block():
    assert conversation_state.build_state_context(_conv()) == ""


def test_completed_orders_excludes_the_currently_pinned_order():
    # Every order is archived into `completed_orders` at its OWN payment
    # confirmation (including the current one, at the moment it was
    # confirmed) -- so the current order_id often also appears in the
    # archive list. It must not be listed twice.
    conv = _conv(
        order_id="order-2",
        confirmed_order_snapshot={"status": "in_progress", "task": "Marketing assignment 2"},
        completed_orders=[
            {"order_id": "order-1", "task": "Marketing assignment", "amount": 550.0, "currency": "AED", "deadline": "26/08/2026"},
            {"order_id": "order-2", "task": "Marketing assignment 2", "amount": 550.0, "currency": "AED", "deadline": "18/08/2026"},
        ],
    )
    facts = conversation_state.extract_known_facts(conv)
    assert [e["order_id"] for e in facts["completed_orders"]] == ["order-1"]


def test_completed_orders_render_with_task_amount_and_deadline():
    conv = _conv(
        order_id="order-2",
        completed_orders=[
            {"order_id": "order-1", "task": "Marketing assignment", "amount": 550.0, "currency": "AED", "deadline": "26/08/2026"},
        ],
    )
    text = conversation_state.build_state_context(conv)
    assert "order-1" in text
    assert "Marketing assignment" in text
    assert "26/08/2026" in text
    assert "AED" in text


def test_no_completed_orders_key_when_only_the_current_order_was_ever_archived():
    conv = _conv(
        order_id="order-1",
        completed_orders=[{"order_id": "order-1", "task": "Marketing assignment"}],
    )
    facts = conversation_state.extract_known_facts(conv)
    assert "completed_orders" not in facts


# ─── support_pipeline._archive_completed_order -- amount field ────────────
#
# Live bug: an order listing showed an instalment-plan order's FIRST
# instalment share (e.g. AED 450) instead of its real total (AED 900), even
# though the order was fully paid and the CRM/payment records were correct.
# `payment_link_amount` is overwritten to the first instalment's amount the
# moment an instalment plan is confirmed (both pipelines do this -- see
# `execute_confirm_instalment_plan` in full_script_tools.py and the
# equivalent in support_pipeline.py), so it was the wrong field to archive
# as "the order's amount". `negotiated_price` (what `effective_total` reads)
# is always the real total in both plan types.


def test_archive_uses_total_not_first_instalment_share():
    from app.services import support_pipeline

    conv = _conv(
        order_id="order-1",
        pending_order_task="Marketing Assignment",
        last_quoted_price={"opening_price": 900.0, "break_even_cost": 550.0, "currency": "AED"},
        negotiated_price=900.0,  # the TOTAL, set when the instalment plan was confirmed
        payment_link_amount=450.0,  # the FIRST instalment's share only
        payment_confirmed_at=None,
    )
    entry = support_pipeline._archive_completed_order(conv)
    assert entry["amount"] == 900.0


def test_archive_full_payment_order_amount_unaffected():
    from app.services import support_pipeline

    conv = _conv(
        order_id="order-1",
        pending_order_task="Marketing Assignment",
        last_quoted_price={"opening_price": 900.0, "break_even_cost": 550.0, "currency": "AED"},
        negotiated_price=900.0,
        payment_link_amount=900.0,  # full payment: both fields already agree
    )
    entry = support_pipeline._archive_completed_order(conv)
    assert entry["amount"] == 900.0


def test_archive_falls_back_to_payment_link_amount_with_no_quote_on_file():
    from app.services import support_pipeline

    conv = _conv(order_id="order-1", payment_link_amount=450.0)
    entry = support_pipeline._archive_completed_order(conv)
    assert entry["amount"] == 450.0


# ─── client_attributes -- full-script mode's generic profile store ────────
# Unlike the named client_university/client_degree columns the pre-migration
# pipeline uses, full-script mode records whatever detail a business's own
# Full Script asks for under whatever key it uses (see
# Conversation.client_attributes's own comment and
# full_script_tools.execute_record_client_details).


def test_client_attributes_surfaced_in_state_block():
    conv = _conv(client_attributes={"university": "ARU", "degree": "MBA"})
    text = conversation_state.build_state_context(conv)
    assert "university: ARU" in text
    assert "degree: MBA" in text
    assert "never ask for any of these again" in text


def test_client_attributes_generic_for_any_business():
    conv = _conv(client_attributes={"company": "Acme Corp", "industry": "retail"})
    text = conversation_state.build_state_context(conv)
    assert "company: Acme Corp" in text
    assert "industry: retail" in text


def test_no_client_attributes_key_when_empty():
    conv = _conv()
    facts = conversation_state.extract_known_facts(conv)
    assert "client_attributes" not in facts
