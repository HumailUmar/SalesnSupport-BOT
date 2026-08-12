"""`O11` — the follow-up / proactive-outreach half this module actually owns.

BRD §08 assigns automation *sequences* to Engine Room: they run the scheduler,
decide when a client has gone quiet, and fire the trigger. This module owns
the other half — turning a trigger into a message a person would actually
send, and making sure the answer to it lands somewhere useful.

So this file does not test a scheduler. It tests:

- the outreach sentence itself (S6/S7 `G10`), including the lead-time phrase,
  which has to follow `CustomerConfig.outreach_lead_time_days` rather than
  parroting the script's "four weeks" at a client contacted 10 days out;
- the refusal to send a malformed one (an unsolicited message with a hole in
  it is worse than no message);
- and the part that makes the script's *"Confirm → quote immediately, no
  re-asking university/degree/task"* true — priming the funnel so a "yes"
  meets a conversation that already knows what it offered.
"""

from __future__ import annotations

import uuid

import pytest

from app.api import engine_room_bridge
from app.mongo.documents.conversation import Conversation
from app.mongo.documents.customer import CustomerConfig
from tests.conftest import _make_user


# ─── The outreach sentence (pure) ─────────────────────────────────────────


@pytest.mark.parametrize(
    "days, expected",
    [
        (28, "in four weeks"),
        (21, "in three weeks"),
        (14, "in two weeks"),
        (7, "in a week"),
        (35, "in 5 weeks"),
        (10, "in 10 days"),  # not a whole number of weeks
        (3, "in 3 days"),
    ],
)
def test_lead_time_phrase_follows_the_configured_lead_time(days, expected):
    """The script says "four weeks", but the lead time is configuration
    (BRD F8). Saying "four weeks" to a client contacted 10 days out is a
    factual error in the first line of an unsolicited message."""
    assert engine_room_bridge._lead_time_phrase(days) == expected


def test_outreach_text_is_the_scripts_sentence():
    text = engine_room_bridge._render_outreach_text(
        {"name": "Sara", "task_name": "Business Management Assignment"}, None
    )
    assert text == (
        "Hi Sara, your Business Management Assignment is coming up in four weeks. "
        "Would you like us to handle it for you?"
    )


def test_outreach_text_without_a_name_still_reads_naturally():
    text = engine_room_bridge._render_outreach_text({"task_name": "Dissertation"}, None)
    assert text.startswith("Hi, your Dissertation is coming up")


def test_outreach_text_is_refused_without_a_task_name():
    """An unsolicited message with a hole in it is worse than none -- the
    endpoint 400s rather than sending "your  is coming up in four weeks"."""
    assert engine_room_bridge._render_outreach_text({"name": "Sara"}, None) is None


@pytest.mark.asyncio
async def test_outreach_uses_the_products_own_lead_time():
    user = await _make_user(f"outreach-user-{uuid.uuid4().hex[:8]}")
    product = CustomerConfig(
        name="Outreach Product", user_id=user.id, enabled=True,
        outreach_lead_time_days=14,
    )
    await product.insert()

    text = engine_room_bridge._render_outreach_text({"task_name": "Essay"}, product)

    assert "in two weeks" in text


# ─── Priming the funnel so a "yes" is answerable ──────────────────────────


def _conversation(**kwargs) -> Conversation:
    return Conversation(id=str(uuid.uuid4()), status="ACTIVE", **kwargs)


def test_outreach_primes_the_task_and_deadline_so_a_yes_can_be_quoted():
    """S6: "Confirm -> quote immediately, no re-asking university/degree/
    task." Without this the client's "yes please" arrives at a conversation
    that has never heard of the task, and the bot asks them what they need --
    the exact re-asking the script forbids, in the one exchange we started."""
    conversation = _conversation()

    engine_room_bridge._prime_outreach_funnel(
        conversation,
        {"task_name": "Research Methods Assignment", "deadline": "20 August 2026"},
    )

    assert conversation.pending_order_task == "Research Methods Assignment"
    assert conversation.confirmed_deadline == "20/08/2026"  # normalised
    assert conversation.mode == "sales"


def test_outreach_never_overwrites_what_the_client_actually_said():
    """The outreach is a suggestion; anything the client stated outranks it.
    A client mid-funnel on one task must not have it swapped out by an
    automated nudge about a different one."""
    conversation = _conversation(
        pending_order_task="Marketing Assignment", confirmed_deadline="01/09/2026"
    )

    engine_room_bridge._prime_outreach_funnel(
        conversation, {"task_name": "Dissertation", "deadline": "20 August 2026"}
    )

    assert conversation.pending_order_task == "Marketing Assignment"
    assert conversation.confirmed_deadline == "01/09/2026"


def test_outreach_leaves_a_conversation_that_already_has_a_quote_alone():
    """A live negotiation must not be disturbed by a follow-up nudge."""
    conversation = _conversation(
        last_quoted_price={"extra1": 1200.0, "break_even": 700.0}
    )

    engine_room_bridge._prime_outreach_funnel(
        conversation, {"task_name": "Dissertation", "deadline": "20 August 2026"}
    )

    assert conversation.pending_order_task is None
    assert conversation.confirmed_deadline is None


def test_outreach_ignores_a_past_deadline_rather_than_storing_it():
    """A deadline is a pricing input. A stale schedule row pointing at last
    year must not become the date the job is priced against."""
    conversation = _conversation()

    engine_room_bridge._prime_outreach_funnel(
        conversation, {"task_name": "Essay", "deadline": "20 August 2020"}
    )

    assert conversation.pending_order_task == "Essay"
    assert conversation.confirmed_deadline is None
