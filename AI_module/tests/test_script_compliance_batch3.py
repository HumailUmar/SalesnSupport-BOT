"""S11 instalment propose/confirm (L9), S8 out-of-scope escalation (I5), and
§1's unanswered-query fallback (A16)."""

from __future__ import annotations

import uuid

import pytest
import pytest_asyncio

from app.mongo.documents.conversation import Conversation
from app.mongo.documents.customer import CustomerConfig
from app.mongo.documents.escalation_event import EscalationEvent
from app.mongo.documents.message import Message
from app.services import support_pipeline
from tests.conftest import _make_user, satisfied_intake_fields
from tests.mocks import engine_room as mock_engine_room


@pytest_asyncio.fixture
async def _crm_double(monkeypatch):
    client = mock_engine_room.build_async_client()
    original_init = support_pipeline.CrmClient.__init__

    def _patched_init(self, **kwargs):
        kwargs.setdefault("http_client", client)
        original_init(self, **kwargs)

    monkeypatch.setattr(support_pipeline.CrmClient, "__init__", _patched_init)
    yield client
    await client.aclose()


async def _seed_product(**overrides) -> CustomerConfig:
    user = await _make_user(f"batch3-user-{uuid.uuid4().hex[:8]}")
    product = CustomerConfig(name="DSS", user_id=user.id, enabled=True, **overrides)
    await product.insert()
    return product


async def _agreed_with_instalment_request(product: CustomerConfig) -> str:
    """Quote -> agree (full-payment link issued) -> the client then ASKS for
    instalments, which is the only way S11 ever offers a plan."""
    conversation_id = await _quoted(product)
    await _say(conversation_id, product, "yes let's proceed")
    await _say(conversation_id, product, "actually, can I pay in instalments?")
    return conversation_id


async def _quoted(product: CustomerConfig, **fields) -> str:
    conversation = Conversation(
        id=str(uuid.uuid4()),
        product_id=product.id,
        status="ACTIVE",
        confirmed_deadline="24/07/2026",
        confirmed_deadline_iso="2026-07-24",
        **satisfied_intake_fields(),
        **fields,
    )
    await conversation.insert()
    await _say(conversation.id, product, "how much for an essay?")
    return conversation.id


async def _say(conversation_id: str, product: CustomerConfig, text: str):
    message = Message(conversation_id=conversation_id, role="USER", content=text)
    await message.insert()
    conversation = await Conversation.get(conversation_id)
    result = await support_pipeline.route_message(
        conversation=conversation, message=message, customer_config=product, ai_config=None
    )
    await conversation.save()
    if result is not None and result.verbatim_reply:
        await Message(
            conversation_id=conversation_id, role="ASSISTANT", content=result.verbatim_reply
        ).insert()
    return result


# ═══ L9 — S11 "Bot proposes ... Client confirms or adjusts" ═════════════


@pytest.mark.asyncio
async def test_instalments_are_proposed_before_anything_reaches_the_crm(_crm_double):
    """S11: "Bot proposes the instalment plan with exact dates. Client
    confirms or adjusts. Bot enters the agreed plan into CRM automatically."

    The plan and first link used to be created the instant a client ASKED
    about instalments, so someone who asked "could I pay in instalments?"
    and then changed their mind already had a plan registered against their
    order.
    """
    product = await _seed_product()
    conversation_id = await _quoted(product)
    await _say(conversation_id, product, "yes let's proceed")

    result = await _say(conversation_id, product, "actually, can I pay in instalments?")

    assert result is not None
    schedule = result.extra_data.get("instalment_proposed")
    assert schedule, "the schedule must be proposed"
    # Exact dates and amounts are shown.
    for item in schedule:
        assert item["due_date"] in result.verbatim_reply
    assert "adjust the dates" in result.verbatim_reply

    conversation = await Conversation.get(conversation_id)
    assert conversation.pending_instalment_schedule  # held, not committed
    assert conversation.payment_plan != "instalment"  # nothing agreed yet
    assert conversation.instalment_plan_id is None  # no plan in the CRM


@pytest.mark.asyncio
async def test_confirming_the_schedule_registers_it_and_sends_the_link(_crm_double):
    product = await _seed_product()
    conversation_id = await _agreed_with_instalment_request(product)

    result = await _say(conversation_id, product, "yes that works")

    assert result is not None
    assert result.extra_data.get("instalment_schedule")
    assert "payment link" in result.verbatim_reply.lower()

    conversation = await Conversation.get(conversation_id)
    assert conversation.payment_plan == "instalment"
    assert conversation.payment_plan_schedule
    assert conversation.pending_instalment_schedule is None  # proposal consumed


@pytest.mark.asyncio
async def test_asking_to_change_the_dates_goes_to_a_human(_crm_double):
    """The dates are a real commitment against a real deadline ("All
    instalments must be completed before the actual deadline"), so the bot
    must not invent a revised schedule."""
    product = await _seed_product()
    conversation_id = await _agreed_with_instalment_request(product)

    result = await _say(conversation_id, product, "can we change the dates?")

    assert result is not None
    assert result.extra_data.get("escalation_reason") == (
        support_pipeline.REASON_INSTALMENT_DATES_ADJUSTMENT
    )
    conversation = await Conversation.get(conversation_id)
    assert conversation.pending_instalment_schedule is None
    events = await EscalationEvent.find(
        EscalationEvent.conversation_id == conversation_id
    ).to_list()
    assert [e.reason for e in events] == [support_pipeline.REASON_INSTALMENT_DATES_ADJUSTMENT]


@pytest.mark.asyncio
async def test_declining_the_proposal_falls_back_to_full_payment(_crm_double):
    """S11's default is full payment; a client who backs out of instalments
    should get the link, not a dead end."""
    product = await _seed_product()
    conversation_id = await _agreed_with_instalment_request(product)

    result = await _say(conversation_id, product, "no, full payment is fine")

    assert result is not None
    assert "payment link" in result.verbatim_reply.lower()
    conversation = await Conversation.get(conversation_id)
    assert conversation.payment_plan == "full"
    assert conversation.pending_instalment_schedule is None


@pytest.mark.asyncio
async def test_the_instalment_count_is_not_asked_only_the_dates_confirmed(_crm_double):
    """S11: the COUNT comes from the order type, never from asking. The
    client confirms the dates, not the shape."""
    product = await _seed_product()
    conversation_id = await _quoted(product)
    await _say(conversation_id, product, "yes let's proceed")

    result = await _say(conversation_id, product, "actually, can I pay in instalments?")

    # A single assignment is exactly 2 (50/50), and the bot states it.
    assert result.extra_data["instalment_count"] == 2
    assert "how many" not in result.verbatim_reply.lower()


def test_a_pending_proposal_is_cleared_by_any_upstream_change():
    """A re-quote must not leave an old proposal standing, or the client's
    next "yes" would confirm dates computed for a price that no longer
    applies."""
    from app.services import sales_state

    assert "pending_instalment_schedule" in sales_state.NODE_FIELDS["payment_schedule"]
    assert "pending_instalment_schedule" in sales_state.downstream_fields("quote")
    assert "pending_instalment_schedule" in sales_state.downstream_fields("negotiation")


# ═══ I5 — S8 "outside the defined sales script" ════════════════════════


@pytest.mark.parametrize(
    "text",
    [
        "can I visit your office?",
        "I'd like an in-person meeting",
        "do you have any job vacancies?",
        "I'm interested in a partnership",
        "I'm a journalist, can I interview your CEO?",
        "we need a corporate invoice and a contract",
    ],
)
def test_out_of_scope_requests_are_detected(text):
    assert support_pipeline._mentions_out_of_scope_request(text) is True


@pytest.mark.parametrize(
    "text",
    [
        "I need an essay on marketing",
        "can you meet the deadline?",
        "my office management assignment is due friday",
        "how much for a report?",
        "I want to visit the topic of leadership in my essay",
    ],
)
def test_ordinary_sales_talk_is_not_out_of_scope(text):
    """A false positive here escalates a paying client mid-sale."""
    assert support_pipeline._mentions_out_of_scope_request(text) is False


@pytest.mark.asyncio
async def test_an_out_of_scope_request_escalates_and_offers_another_channel(_crm_double):
    """S8 lists this as its own trigger. §1 also requires guiding the client
    to WhatsApp or a call rather than a bare refusal (A20)."""
    product = await _seed_product()
    conversation_id = await _quoted(product)

    result = await _say(conversation_id, product, "can I visit your office tomorrow?")

    assert result is not None
    assert result.extra_data.get("escalation_reason") == (
        support_pipeline.REASON_OUTSIDE_SALES_SCRIPT
    )
    lowered = result.verbatim_reply.lower()
    assert "whatsapp" in lowered or "call" in lowered
    events = await EscalationEvent.find(
        EscalationEvent.conversation_id == conversation_id
    ).to_list()
    assert support_pipeline.REASON_OUTSIDE_SALES_SCRIPT in [e.reason for e in events]


def test_the_out_of_scope_reply_survives_the_core_rules_guard():
    """It must not trip §1's banned-phrase rewriting."""
    from types import SimpleNamespace

    from app.services import outbound_guard

    config = SimpleNamespace(emoji_enabled=False)
    assert (
        outbound_guard.scrub(support_pipeline.OUTSIDE_SCRIPT_HOLDING_MESSAGE, config)
        == support_pipeline.OUTSIDE_SCRIPT_HOLDING_MESSAGE
    )


# ═══ A16 — §1 "Fallback for Unanswered Queries" ════════════════════════


def test_unanswered_query_has_its_own_escalation_reason():
    """§1: "If the agent does not respond to a client message, the system
    re-triggers the query automatically to ensure it is addressed."

    Reaching the end of a turn with nothing to say means no error path fired
    and yet the client gets silence -- invisible in the logs otherwise,
    because nothing actually failed.
    """
    from app.bot import engine

    assert engine.REASON_UNANSWERED_QUERY == "Client message received no reply"


@pytest.mark.asyncio
async def test_deliberate_silence_is_never_retriggered(_crm_double):
    """A conversation handed to a human stays silent BY DESIGN (S8: "Bot goes
    completely silent"), so the fallback must not fire on it -- that would
    re-trigger the query straight back at the client the bot is supposed to
    have stopped answering."""
    product = await _seed_product()
    conversation_id = await _quoted(product)
    conversation = await Conversation.get(conversation_id)
    await support_pipeline.escalation_service.trigger_escalation(
        conversation=conversation,
        product_id=product.id,
        reason="test escalation",
        trigger_text="test",
    )

    result = await _say(conversation_id, product, "hello? anyone there?")

    assert result is not None
    assert result.silent is True
    assert result.verbatim_reply == ""
