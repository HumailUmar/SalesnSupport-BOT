"""Live-issue report: five conversational-quality gaps in the sales flow --
casual small talk, ambiguous deadline handling, delivery questions, and
negotiation-exhaustion escalation. Explicitly scoped by the report itself to
NOT touch pricing logic, the 13-stage negotiation ladder, or any other
prompt/instruction -- every fix here is either a new, narrowly-scoped
early-exit check in `support_pipeline.py`, or a new pure detector in
`negotiation_service.py`, reusing the existing escalation machinery for the
human hand-over (issue 4/5) rather than building a parallel one.

Pure-function tests need no DB; the full-flow tests reuse
`test_sales_payment_flow.py`'s own fixtures/mock-CRM setup.
"""

from __future__ import annotations

import uuid

import pytest
import pytest_asyncio

from app.mongo.documents.conversation import Conversation
from app.mongo.documents.customer import CustomerConfig
from app.mongo.documents.escalation_event import EscalationEvent
from app.mongo.documents.message import Message
from app.services import negotiation_service, support_pipeline
from app.services.crm_client import CrmClient
from app.services.support_pipeline import (
    _mentions_casual_smalltalk,
    DEFAULT_CASUAL_SMALLTALK_REPLY,
)
from tests.conftest import _make_user, satisfied_intake_fields
from tests.mocks import engine_room as mock_engine_room


# ─── Issue 1: casual small talk (pure) ─────────────────────────────────────

CASUAL_SMALLTALK_CASES = [
    "all good?",
    "All good?",
    "all god?",  # common one-letter typo for "good"
    "how are you?",
    "how are you doing?",
    "how r u",
    "whats up",
    "what's up?",
    "sup",
    "hope you're doing well",
    "hope all is well",
    "hope you had a good weekend",
    "everything good?",
    "everything ok?",
    "you good?",
]


@pytest.mark.parametrize("text", CASUAL_SMALLTALK_CASES)
def test_detects_casual_smalltalk(text):
    assert _mentions_casual_smalltalk(text) is True


NOT_CASUAL_SMALLTALK_CASES = [
    "hi",
    "hello",
    "good morning",
    "hi, what's my order status",
    "how are you doing with my order",
    "this is too much",
    "yes",
    "I need help with an essay",
]


@pytest.mark.parametrize("text", NOT_CASUAL_SMALLTALK_CASES)
def test_does_not_flag_business_messages_as_smalltalk(text):
    assert _mentions_casual_smalltalk(text) is False


def test_smalltalk_reply_redirects_to_the_service():
    """DSS Script §1 "Out-of-Context Query Handling": "respond politely and
    redirect to service-related assistance", with the script's own example
    redirect -- "I'm here to help with your academic needs. What can I assist
    you with today?"

    The previous ending ("How can I help you today?") was a generic
    pleasantry that redirected nowhere in particular, so an off-topic
    exchange had nothing pulling it back on topic.
    """
    assert "I'm here to help with your academic needs" in DEFAULT_CASUAL_SMALLTALK_REPLY
    assert "What can I assist you with today?" in DEFAULT_CASUAL_SMALLTALK_REPLY


@pytest.mark.asyncio
async def test_smalltalk_reply_honours_the_per_product_override(_crm_double):
    """`CustomerConfig.out_of_context_message` existed and was exposed through
    the Admin Panel schema, but nothing ever read it -- a product could
    configure this reply and see no effect at all."""
    product = await _seed_product(out_of_context_message="Let's stick to your order.")
    conversation_id = await _make_conversation(customer_id=product.id)
    message = await _add_message(conversation_id, "how are you?")
    conversation = await Conversation.get(conversation_id)

    result = await support_pipeline.route_message(
        conversation=conversation, message=message, customer_config=product, ai_config=None
    )

    assert result is not None
    assert result.extra_data.get("casual_smalltalk") is True
    assert result.verbatim_reply == "Let's stick to your order."


# ─── Issue 2: ambiguous deadline detection (pure) ──────────────────────────

# Ambiguous = does NOT pin one specific day, so the bot must ask rather than
# guess. A year-less written date belongs here too: "20th July" LOOKS
# explicit, which is exactly why it used to slip through and get stored with
# no ISO form at all.
AMBIGUOUS_DEADLINE_CASES = [
    "my deadline is on friday",   # this week's or next week's?
    "deadline is Friday",
    "next week",                  # a span, not a day
    "end of month",
    "deadline is 20th July",      # no year
    "deadline is July 20",        # no year
    "deadline is 24 july",        # no year
]


@pytest.mark.parametrize("text", AMBIGUOUS_DEADLINE_CASES)
def test_detects_ambiguous_deadline(text):
    assert negotiation_service.detect_ambiguous_deadline(text) is not None


# NOT ambiguous: either a fully-resolved date, a relative form that resolves
# to one ("tomorrow", "next Monday"), or no deadline mention at all.
EXPLICIT_DEADLINE_CASES = [
    "deadline is 20/07/2026",
    "deadline is 20 July 2026",
    "deadline is 2026-07-20",
    "tomorrow evening",
    "by tomorrow",
    "next Monday",
    "I need help with an essay",
    "this is too much",
]


@pytest.mark.parametrize("text", EXPLICIT_DEADLINE_CASES)
def test_does_not_flag_explicit_or_no_deadline(text):
    assert negotiation_service.detect_ambiguous_deadline(text) is None


# ─── Issue 3: delivery question detection (pure) ───────────────────────────

DELIVERY_QUESTION_CASES = [
    "when you deliver this?",
    "when will you deliver this",
    "when will it be ready",
    "when is it ready",
    "what's the delivery date",
    "when can I expect it",
    "when will I get it",
]


@pytest.mark.parametrize("text", DELIVERY_QUESTION_CASES)
def test_detects_delivery_question(text):
    assert negotiation_service.detect_delivery_question(text) is True


NOT_DELIVERY_QUESTION_CASES = ["this is too much", "yes", "stripe"]


@pytest.mark.parametrize("text", NOT_DELIVERY_QUESTION_CASES)
def test_does_not_flag_non_delivery_questions(text):
    assert negotiation_service.detect_delivery_question(text) is False


# ─── Issue 4: negotiation-exhaustion signal detection (pure) ──────────────

EXHAUSTION_SIGNAL_CASES = [
    "no i am student i cannot arrange that",
    "im a student",
    "I'm just a student",
    "as a student i cannot afford this",
    "can you make an exception",
    "any exception possible",
    "special exception please",
    "I can't arrange that",
    "i cannot manage that",
    "cannot do that",
    "can't do this",
]


@pytest.mark.parametrize("text", EXHAUSTION_SIGNAL_CASES)
def test_detects_negotiation_exhaustion_signal(text):
    assert negotiation_service.detect_negotiation_exhaustion_signal(text) is not None


NOT_EXHAUSTION_SIGNAL_CASES = [
    "this is too much",
    "yes",
    "stripe",
    "my budget is $1000",
    "I have a business plan",
]


@pytest.mark.parametrize("text", NOT_EXHAUSTION_SIGNAL_CASES)
def test_does_not_flag_non_exhaustion_messages(text):
    assert negotiation_service.detect_negotiation_exhaustion_signal(text) is None


# ─── Full-flow integration tests (mirrors test_sales_payment_flow.py's own
# fixtures/mock-CRM setup) ──────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def _reset_mock_crm():
    mock_engine_room.reset()
    yield
    mock_engine_room.reset()


async def _seed_product(**overrides) -> CustomerConfig:
    user = await _make_user(f"convo-behavior-user-{uuid.uuid4().hex[:8]}")
    product = CustomerConfig(name="Convo Behavior Product", user_id=user.id, enabled=True, **overrides)
    await product.insert()
    return product


async def _make_conversation(*, customer_id: str | None = None) -> str:
    """Pre-satisfies the DSS Script S1/S2 gates (client type + information
    gathering), which now run ahead of every quote. The subjects of this file
    -- deadline clarification and the break-even hold -- are stages that come
    after intake, so they establish that precondition rather than walking five
    intake questions before each assertion."""
    conversation = Conversation(
        id=str(uuid.uuid4()),
        product_id=customer_id,
        status="ACTIVE",
        **satisfied_intake_fields(),
    )
    await conversation.insert()
    return conversation.id


async def _add_message(conversation_id: str, content: str) -> Message:
    message = Message(conversation_id=conversation_id, role="USER", content=content)
    await message.insert()
    return message


async def _add_assistant_reply(conversation_id: str, content: str) -> None:
    await Message(conversation_id=conversation_id, role="ASSISTANT", content=content).insert()


@pytest_asyncio.fixture
async def _crm_double(monkeypatch):
    crm_http_client = mock_engine_room.build_async_client()
    await crm_http_client.__aenter__()

    def _fake_crm_client(*args, **kwargs):
        return CrmClient(http_client=crm_http_client)

    monkeypatch.setattr(support_pipeline, "CrmClient", _fake_crm_client)
    yield crm_http_client
    await crm_http_client.__aexit__(None, None, None)


@pytest.mark.asyncio
async def test_deadline_clarified_then_stored_and_used_for_delivery_question(_crm_double):
    """Issues 2 + 3 end to end: an ambiguous deadline gets clarified once,
    stored, never re-asked, and a later delivery question answers from the
    stored value instead of falling through to the agreement catch-all."""
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)

    m1 = await _add_message(conversation_id, "I have an assignment, deadline is Friday")
    conversation = await Conversation.get(conversation_id)
    r1 = await support_pipeline.route_message(
        conversation=conversation, message=m1, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert r1 is not None
    # The clarification must name the missing piece -- a bare "which date?" is
    # what let year-less answers back in.
    assert "confirm the exact deadline" in r1.verbatim_reply.lower()
    assert "year" in r1.verbatim_reply.lower()
    conversation = await Conversation.get(conversation_id)
    assert conversation.pending_deadline_clarification is not None
    assert conversation.confirmed_deadline is None
    await _add_assistant_reply(conversation_id, r1.verbatim_reply)

    m2 = await _add_message(conversation_id, "24/07/2026")
    conversation = await Conversation.get(conversation_id)
    r2 = await support_pipeline.route_message(
        conversation=conversation, message=m2, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert r2 is not None and "noted your deadline" in r2.verbatim_reply.lower()
    conversation = await Conversation.get(conversation_id)
    assert conversation.confirmed_deadline == "24/07/2026"
    assert conversation.pending_deadline_clarification is None
    await _add_assistant_reply(conversation_id, r2.verbatim_reply)

    m3 = await _add_message(conversation_id, "how much for an essay on climate change")
    conversation = await Conversation.get(conversation_id)
    r3 = await support_pipeline.route_message(
        conversation=conversation, message=m3, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert r3 is not None and "go ahead with this" in r3.verbatim_reply.lower()
    await _add_assistant_reply(conversation_id, r3.verbatim_reply)

    m4 = await _add_message(conversation_id, "when will you deliver this?")
    conversation = await Conversation.get(conversation_id)
    r4 = await support_pipeline.route_message(
        conversation=conversation, message=m4, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert r4 is not None
    assert "24/07/2026" in r4.verbatim_reply
    assert "stripe" not in r4.verbatim_reply.lower()
    conversation = await Conversation.get(conversation_id)
    assert conversation.payment_method is None  # never wrongly jumped to payment


@pytest.mark.asyncio
async def test_negotiation_holds_at_break_even_instead_of_transferring(_crm_double):
    """Business policy update: negotiation NEVER transfers to a human. An
    explicit "I'm a student, can't arrange that" after the floor was already
    offered holds firmly at break_even (reinforce value, ask to proceed at
    the floor) instead of escalating -- and the conversation stays live, not
    silenced."""
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)
    # Sales flow logic fix: quoting now requires a known deadline first
    # (S2 hard gate) -- pre-satisfy it here since this test is about the
    # floor-hold behaviour, not the deadline gate itself (that has its own
    # dedicated coverage in tests/test_sales_flow_stage_machine.py).
    conversation = await Conversation.get(conversation_id)
    conversation.confirmed_deadline = "24/07/2026"
    await conversation.save()

    m1 = await _add_message(conversation_id, "how much for an essay on climate change")
    conversation = await Conversation.get(conversation_id)
    r1 = await support_pipeline.route_message(
        conversation=conversation, message=m1, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert r1 is not None and "go ahead with this" in r1.verbatim_reply.lower()
    await _add_assistant_reply(conversation_id, r1.verbatim_reply)

    # Mock quote is extra1=100, break_even=60 -- below-break-even budget
    # lands on the "counter, don't cave" floor-price branch.
    m2 = await _add_message(conversation_id, "my budget is only $30")
    conversation = await Conversation.get(conversation_id)
    r2 = await support_pipeline.route_message(
        conversation=conversation, message=m2, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert r2 is not None and "authorised to give" in r2.verbatim_reply.lower()
    await _add_assistant_reply(conversation_id, r2.verbatim_reply)

    m3 = await _add_message(conversation_id, "no i am student i cannot arrange that")
    conversation = await Conversation.get(conversation_id)
    r3 = await support_pipeline.route_message(
        conversation=conversation, message=m3, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert r3 is not None
    assert "consultant" not in r3.verbatim_reply.lower()  # never transferred
    assert r3.extra_data.get("held_at_break_even") == 60.0
    assert "stripe" not in r3.verbatim_reply.lower()  # never jumped to payment
    conversation = await Conversation.get(conversation_id)
    assert conversation.payment_method is None  # stays in negotiation
    assert conversation.negotiated_price == 60.0  # never priced below the floor

    events = await EscalationEvent.find(EscalationEvent.conversation_id == conversation_id).to_list()
    assert events == []  # no human escalation

    # The conversation stays live -- a follow-up is still answered, not
    # silenced behind an escalation gate.
    m4 = await _add_message(conversation_id, "hello?")
    conversation = await Conversation.get(conversation_id)
    r4 = await support_pipeline.route_message(
        conversation=conversation, message=m4, customer_config=product, ai_config=None
    )
    assert not (r4 is not None and r4.silent)
