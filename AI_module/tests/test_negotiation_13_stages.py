"""O6 — DSS Sales Bot Script S4 "Negotiation Flow — 13 Stages".

"Agent advances one stage per objection. Never skips stages. Never combines a
USP and a price drop in the same reply."

Scope note: the stage SCRIPTS themselves live in Engine Room (this module
relays `/negotiation/advance`'s `script_text` verbatim), so this file tests
what this module actually owns:

  - one objection advances exactly one stage, never more;
  - any wording counts, because intent is classified rather than matched;
  - the offer invariants hold on whatever Engine Room returns;
  - urgent orders don't get offered the 50/50 the code would then refuse;
  - the ladder never hands a budget disagreement to a human.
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
    user = await _make_user(f"stages-user-{uuid.uuid4().hex[:8]}")
    product = CustomerConfig(name="DSS", user_id=user.id, enabled=True, **overrides)
    await product.insert()
    return product


async def _quoted_conversation(product: CustomerConfig, **fields) -> str:
    conversation = Conversation(
        id=str(uuid.uuid4()),
        product_id=product.id,
        status="ACTIVE",
        confirmed_deadline="24/07/2026",
        # `_is_urgent_order` keys off the NORMALISED date only ("a deadline
        # that couldn't be normalised to ISO is never treated as urgent"), so
        # the raw string alone would silently disable the urgency tests.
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


# ─── "Advance one stage per objection only — never skip" ────────────────


@pytest.mark.asyncio
async def test_each_objection_advances_exactly_one_stage(_crm_double):
    product = await _seed_product()
    conversation_id = await _quoted_conversation(product)

    conversation = await Conversation.get(conversation_id)
    assert conversation.negotiation_stage == 1  # opening quote, nothing negotiated

    for expected_stage in (2, 3, 4):
        await _say(conversation_id, product, "that's too expensive")
        conversation = await Conversation.get(conversation_id)
        assert conversation.negotiation_stage == expected_stage


@pytest.mark.asyncio
async def test_agreement_never_advances_the_ladder(_crm_double):
    """Agreeing is not an objection -- burning a stage on it would hand the
    next real objection a discount it hadn't earned."""
    product = await _seed_product()
    conversation_id = await _quoted_conversation(product)

    await _say(conversation_id, product, "yes let's proceed")

    conversation = await Conversation.get(conversation_id)
    assert conversation.negotiation_stage == 1


@pytest.mark.asyncio
async def test_a_question_does_not_advance_the_ladder(_crm_double):
    """Scenario-matrix "client interrupts negotiation": a genuine question
    gets answered, it is not a pushback."""
    product = await _seed_product()
    conversation_id = await _quoted_conversation(product)

    await _say(conversation_id, product, "what exactly is included in that?")

    conversation = await Conversation.get(conversation_id)
    assert conversation.negotiation_stage == 1


@pytest.mark.parametrize(
    "objection",
    [
        "that's too expensive",
        "can you do better on the price",
        "hmm that's a lot for a student",
        "any discount?",
        "my friend got it cheaper elsewhere",
    ],
)
def test_objections_are_recognised_in_many_wordings(objection):
    """§4.2: unlimited wording is understood. The keyword list survives only
    as a zero-cost fast path -- anything it misses belongs to the classifier,
    so new phrasings must never be added here."""
    assert negotiation_service.detect_price_objection(objection) is not None


# ─── Offer invariants on whatever Engine Room returns ───────────────────


def test_an_offer_never_increases_within_a_quote_version():
    """Engine Room's six price points are not monotonic, so a percentage
    stage can undercut a later flat one."""
    conversation = Conversation(id=str(uuid.uuid4()), status="ACTIVE")
    conversation.last_quoted_price = {"extra1": 2200.0, "break_even": 600.0}
    conversation.lowest_offered_price = 1980.0

    response = negotiation_service._enforce_offer_invariant(
        conversation, {"current_price": 2000.0, "script_text": "I can offer 2000."}
    )
    assert conversation.negotiated_price == 1980.0
    assert "1980" in response["script_text"]


def test_an_offer_never_drops_below_break_even():
    """Business policy (D-1), superseding both source documents: never price
    below the floor, never hand a budget disagreement to a human."""
    conversation = Conversation(id=str(uuid.uuid4()), status="ACTIVE")
    conversation.last_quoted_price = {"extra1": 2200.0, "break_even": 600.0}

    negotiation_service._enforce_offer_invariant(
        conversation, {"current_price": 450.0, "script_text": "Let me confirm 450."}
    )
    assert conversation.negotiated_price == 600.0


@pytest.mark.asyncio
async def test_the_ladder_never_escalates_a_budget_disagreement(_crm_double):
    """A client who keeps pushing is held at the floor, not transferred."""
    product = await _seed_product()
    conversation_id = await _quoted_conversation(product)

    for _ in range(6):
        await _say(conversation_id, product, "still too expensive, I can't afford that")

    events = await EscalationEvent.find(
        EscalationEvent.conversation_id == conversation_id
    ).to_list()
    assert events == []


# ─── S4 stage 4: urgent orders and the 50/50 offer ──────────────────────


@pytest.mark.asyncio
async def test_urgent_order_is_told_full_payment_when_a_stage_offers_fifty_fifty(
    _crm_double, monkeypatch
):
    """"Urgent order — 50/50 not applicable." `_issue_payment` already
    REFUSES an instalment plan for an urgent deadline, so without this the
    bot could offer a split it would then decline to honour."""
    product = await _seed_product(urgent_deadline_hours=24 * 365 * 50)  # everything is urgent
    conversation_id = await _quoted_conversation(product)

    async def _fifty_fifty(*args, **kwargs):
        return {
            "script_text": "I can arrange a flexible 50/50 payment plan — half now, half on delivery.",
            "next_stage": 3,
        }

    monkeypatch.setattr(
        negotiation_service, "advance_negotiation_for_conversation", _fifty_fifty
    )

    result = await _say(conversation_id, product, "that's too expensive")

    assert result is not None
    assert result.extra_data.get("urgent_overrides_fifty_fifty") is True
    assert "full payment upfront" in result.verbatim_reply


@pytest.mark.asyncio
async def test_a_non_urgent_order_keeps_the_fifty_fifty_offer_intact(
    _crm_double, monkeypatch
):
    """The override must not fire on an ordinary deadline -- stage 3 is a
    legitimate negotiation lever."""
    product = await _seed_product()  # urgency not configured -> never urgent
    conversation_id = await _quoted_conversation(product)

    async def _fifty_fifty(*args, **kwargs):
        return {
            "script_text": "I can arrange a flexible 50/50 payment plan — half now, half on delivery.",
            "next_stage": 3,
        }

    monkeypatch.setattr(
        negotiation_service, "advance_negotiation_for_conversation", _fifty_fifty
    )

    result = await _say(conversation_id, product, "that's too expensive")

    assert result is not None
    assert "urgent_overrides_fifty_fifty" not in result.extra_data
    assert "full payment upfront" not in result.verbatim_reply


# ─── "Never combine a USP and a price drop in the same reply" ───────────


@pytest.mark.asyncio
async def test_the_relayed_script_is_never_rewritten_by_this_module(_crm_double, monkeypatch):
    """Every stage's wording comes verbatim from Engine Room, so this module
    can neither combine a USP with a price drop nor invent one."""
    product = await _seed_product()
    conversation_id = await _quoted_conversation(product)
    script = "Our team follows a rigorous process — dedicated specialist assignment."

    async def _usp(*args, **kwargs):
        return {"script_text": script, "next_stage": 2}

    monkeypatch.setattr(negotiation_service, "advance_negotiation_for_conversation", _usp)

    result = await _say(conversation_id, product, "that's too expensive")

    assert result is not None
    assert result.verbatim_reply == script
