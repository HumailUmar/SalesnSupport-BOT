"""`O10` — the mutual-silence hand-over release (`I10`, decision **D-5**).

After an escalation the bot is silent BY DESIGN (S8), which is what makes
this failure mode so nasty: an abandoned hand-over looks exactly like a
working one. Nothing errors, nothing is logged, and a client who comes back
two days later with a simple question gets nothing at all.

Engine Room runs a release timer too, but theirs measures *agent* inactivity
only -- it cannot see the client half, which is why "mutual silence" has to
be measured here.

The four rules under test:
  1. Both sides quiet past the threshold -> released.
  2. Either side still talking -> NOT released (the bot must never barge in
     on a live human/client exchange).
  3. The clock runs from the LAST activity, not from the escalation.
  4. `handover_inactivity_minutes = 0` disables it entirely.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.mongo.documents.conversation import Conversation
from app.mongo.documents.customer import CustomerConfig
from app.mongo.documents.escalation_event import EscalationEvent
from app.mongo.documents.message import Message
from app.services import escalation_service
from tests.conftest import _make_user


async def _seed_product(**overrides) -> CustomerConfig:
    user = await _make_user(f"handover-user-{uuid.uuid4().hex[:8]}")
    product = CustomerConfig(
        name="Handover Product", user_id=user.id, enabled=True, **overrides
    )
    await product.insert()
    return product


async def _escalated_conversation(
    product: CustomerConfig, *, last_message_minutes_ago: int, role: str = "USER"
) -> str:
    conversation = Conversation(
        id=str(uuid.uuid4()), product_id=product.id, status="ACTIVE"
    )
    await conversation.insert()
    now = datetime.now(timezone.utc)
    await EscalationEvent(
        conversation_id=conversation.id,
        product_id=product.id,
        reason="Client requested a human",
        escalation_id=f"esc-{uuid.uuid4().hex[:6]}",
        escalated_at=now - timedelta(minutes=last_message_minutes_ago + 5),
    ).insert()
    message = Message(
        conversation_id=conversation.id, role=role, content="anything at all"
    )
    message.created_at = now - timedelta(minutes=last_message_minutes_ago)
    await message.insert()
    return conversation.id


async def _open_events(conversation_id: str) -> list[EscalationEvent]:
    return await EscalationEvent.find(
        EscalationEvent.conversation_id == conversation_id,
        EscalationEvent.released_at == None,  # noqa: E711
    ).to_list()


@pytest.mark.asyncio
async def test_mutual_silence_past_the_threshold_releases_the_conversation():
    product = await _seed_product(handover_inactivity_minutes=15)
    conversation_id = await _escalated_conversation(product, last_message_minutes_ago=20)

    released = await escalation_service.release_inactive_escalations()

    assert [e.conversation_id for e in released] == [conversation_id]
    assert await _open_events(conversation_id) == []


@pytest.mark.asyncio
async def test_a_recent_client_message_keeps_the_conversation_escalated():
    """Rule 2, from the client's side. The client is still typing to a human;
    the bot rejoining mid-exchange would be worse than the silence."""
    product = await _seed_product(handover_inactivity_minutes=15)
    conversation_id = await _escalated_conversation(product, last_message_minutes_ago=3)

    released = await escalation_service.release_inactive_escalations()

    assert conversation_id not in [e.conversation_id for e in released]
    assert len(await _open_events(conversation_id)) == 1


@pytest.mark.asyncio
async def test_a_recent_human_message_also_keeps_it_escalated():
    """Rule 2, from the human's side -- this is the half Engine Room's own
    timer already covers, asserted here so the two can't disagree."""
    product = await _seed_product(handover_inactivity_minutes=15)
    conversation_id = await _escalated_conversation(
        product, last_message_minutes_ago=2, role="ASSISTANT"
    )

    released = await escalation_service.release_inactive_escalations()

    assert conversation_id not in [e.conversation_id for e in released]


@pytest.mark.asyncio
async def test_the_clock_runs_from_last_activity_not_from_the_escalation():
    """Rule 3. Escalated an hour ago but someone spoke a minute ago -> still
    escalated. Measuring from the escalation would release conversations in
    the middle of an active hand-over."""
    product = await _seed_product(handover_inactivity_minutes=15)
    conversation = Conversation(
        id=str(uuid.uuid4()), product_id=product.id, status="ACTIVE"
    )
    await conversation.insert()
    now = datetime.now(timezone.utc)
    await EscalationEvent(
        conversation_id=conversation.id,
        product_id=product.id,
        reason="Refund request",
        escalated_at=now - timedelta(hours=1),
    ).insert()
    recent = Message(conversation_id=conversation.id, role="USER", content="still here")
    recent.created_at = now - timedelta(minutes=1)
    await recent.insert()

    released = await escalation_service.release_inactive_escalations()

    assert conversation.id not in [e.conversation_id for e in released]


@pytest.mark.asyncio
async def test_zero_minutes_disables_the_timer_entirely():
    """Rule 4 -- the opt-out. A product that wants a hand-over to stay with a
    human until someone clicks must be able to say so."""
    product = await _seed_product(handover_inactivity_minutes=0)
    conversation_id = await _escalated_conversation(
        product, last_message_minutes_ago=24 * 60
    )

    released = await escalation_service.release_inactive_escalations()

    assert conversation_id not in [e.conversation_id for e in released]
    assert len(await _open_events(conversation_id)) == 1


@pytest.mark.asyncio
async def test_release_leaves_the_system_marker_the_admin_panel_reads():
    """The Admin Panel reads conversation messages straight out of the shared
    database, so a hand-back with no row there is invisible to the operator --
    the same marker `POST /bot/mode/force-support` writes, tagged with WHY."""
    product = await _seed_product(handover_inactivity_minutes=15)
    conversation_id = await _escalated_conversation(product, last_message_minutes_ago=30)

    await escalation_service.release_inactive_escalations()

    markers = [
        m
        for m in await Message.find(Message.conversation_id == conversation_id).to_list()
        if (m.extra_data or {}).get("event") == "escalation_released"
    ]
    assert len(markers) == 1
    assert markers[0].role == "SYSTEM"  # never ASSISTANT: no channel sends it
    assert markers[0].extra_data["trigger"] == "inactivity_timeout"


@pytest.mark.asyncio
async def test_an_already_released_escalation_is_not_released_twice():
    product = await _seed_product(handover_inactivity_minutes=15)
    conversation_id = await _escalated_conversation(product, last_message_minutes_ago=30)

    first = await escalation_service.release_inactive_escalations()
    second = await escalation_service.release_inactive_escalations()

    assert len(first) == 1
    assert second == []
