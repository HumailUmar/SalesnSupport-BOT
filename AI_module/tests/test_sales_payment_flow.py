"""Sales flow: price query -> quote -> (objection -> negotiate)* -> agree ->
payment link (services/negotiation_service.py's new detectors + the
restructured support_pipeline._route_sales). Demo-oriented, requested to let
streamlit_app.py/scenario.md exercise a full "how much? / that's too
expensive / ok deal" -> payment link loop end to end against the mock Engine
Room -- see negotiation_service.py's own module docstring for why this is a
deliberately simple convention, not a literal Sales Bot Script transcription
like DEFAULT_OBJECTION_KEYWORDS.
"""

from __future__ import annotations

import uuid

import pytest
import pytest_asyncio

from app.api import engine_room_bridge
from app.core.config import settings
from app.mongo.documents.ai_config import AIConfig
from app.mongo.documents.conversation import Conversation
from app.mongo.documents.customer import CustomerConfig
from app.mongo.documents.escalation_event import EscalationEvent
from app.mongo.documents.message import Message
from app.services import (
    app_credentials_service,
    escalation_service,
    negotiation_service,
    order_fulfillment_service,
    support_pipeline,
)
from app.services.crm_client import CrmClient, CrmClientError
from tests.conftest import _make_user, satisfied_intake_fields
from tests.mocks import engine_room as mock_engine_room


@pytest.fixture(autouse=True)
def _reset_mock_crm():
    mock_engine_room.reset()
    yield
    mock_engine_room.reset()


async def _seed_product(**overrides) -> CustomerConfig:
    user = await _make_user(f"sales-flow-user-{uuid.uuid4().hex[:8]}")
    product = CustomerConfig(
        name="Sales Flow Product", user_id=user.id, enabled=True, **overrides
    )
    await product.insert()
    return product


async def _make_conversation(
    *, customer_id: str | None = None, confirmed_deadline: str | None = "24/07/2026"
) -> str:
    """``confirmed_deadline`` defaults to a fixed test date -- this file is
    entirely about the post-quote payment flow (gateway/plan/link/
    instalments), not the S2 deadline gate itself (that lives in
    ``tests/test_sales_flow_stage_machine.py``), so every test here
    pre-satisfies the gate by default rather than needing its own deadline
    round-trip before every quote it exercises. Pass ``confirmed_deadline=
    None`` to opt out for a test that specifically wants the gate active."""
    conversation = Conversation(
        id=str(uuid.uuid4()),
        product_id=customer_id,
        status="ACTIVE",
        confirmed_deadline=confirmed_deadline,
        # Same reasoning as the deadline default above, for the DSS Script
        # S1/S2 gates (client type + information gathering) that now precede
        # every quote: this file is about the post-quote payment flow, so it
        # pre-satisfies them rather than walking intake before each test.
        **satisfied_intake_fields(),
    )
    await conversation.insert()
    return conversation.id


async def _add_message(conversation_id: str, content: str) -> Message:
    message = Message(conversation_id=conversation_id, role="USER", content=content)
    await message.insert()
    return message


async def _add_assistant_reply(conversation_id: str, content: str) -> None:
    """route_message() only returns a RouteResult -- persisting the
    assistant Message row is bot/engine.py's job, not exercised by these
    tests. Several sales-flow steps look at the last *persisted* assistant
    message (e.g. _last_bot_reply_asked_to_proceed), so tests exercising
    those need to insert it manually to simulate what engine.py would have
    done with the previous turn's RouteResult."""
    await Message(conversation_id=conversation_id, role="ASSISTANT", content=content).insert()


@pytest_asyncio.fixture
async def _crm_double(monkeypatch):
    crm_http_client = mock_engine_room.build_async_client()
    await crm_http_client.__aenter__()

    def _fake_crm_client(*args, **kwargs):
        return CrmClient(http_client=crm_http_client)

    for mod in (
        escalation_service,
        support_pipeline,
        order_fulfillment_service,
        engine_room_bridge,
        app_credentials_service,
    ):
        monkeypatch.setattr(mod, "CrmClient", _fake_crm_client)

    yield crm_http_client

    await crm_http_client.__aexit__(None, None, None)


# ─── Pure functions ───────────────────────────────────────────────────────


def test_detect_price_query_matches_common_phrasings():
    assert negotiation_service.detect_price_query("How much would this cost?") == "how much"
    assert negotiation_service.detect_price_query("What's the price for an essay?")
    assert negotiation_service.detect_price_query("Hi there") is None


def test_detect_price_objection_matches_bare_discount_mentions():
    assert negotiation_service.detect_price_objection("no give me discount") == "discount"
    assert negotiation_service.detect_price_objection("give me discount first, price is too high") is not None
    assert negotiation_service.detect_price_objection("give me discount on it") == "discount"
    assert negotiation_service.detect_price_objection("it's too high for me") == "too high"
    assert negotiation_service.detect_price_objection("Hi there") is None


def test_detect_price_agreement_matches_phrases_and_bare_yes():
    assert negotiation_service.detect_price_agreement("Ok let's proceed") is not None
    assert negotiation_service.detect_price_agreement("yes") == "yes"
    assert negotiation_service.detect_price_agreement("okay") == "okay"
    # Not a bare agreement -- shouldn't false-positive.
    assert negotiation_service.detect_price_agreement("yes but can you tell me more?") is None
    assert negotiation_service.detect_price_agreement("Hi there") is None


def test_detect_payment_method_matches_stripe_and_meezan():
    assert negotiation_service.detect_payment_method("Let's use Stripe") == "stripe"
    assert negotiation_service.detect_payment_method("I'll pay via Meezan bank") == "meezan"
    assert negotiation_service.detect_payment_method("whichever is easiest") is None


def test_compute_total_price_uses_extra1_alone_floored_at_break_even():
    quote = {"extra1": 100.0, "extra2": 90.0, "fixed_cost": 80.0, "discount1": 70.0, "discount2": 65.0, "break_even": 60.0}
    assert negotiation_service.compute_total_price(quote) == 100.0

    # extra1 below break_even -> floored up to the stated minimum.
    quote_floor = {"extra1": 40.0, "extra2": 35.0, "fixed_cost": 30.0, "discount1": 25.0, "discount2": 20.0, "break_even": 60.0}
    assert negotiation_service.compute_total_price(quote_floor) == 60.0


def test_detect_payment_plan_choice_matches_instalment_and_full():
    assert negotiation_service.detect_payment_plan_choice("I'd like an instalment plan") == "instalment"
    assert negotiation_service.detect_payment_plan_choice("can I pay in installments?") == "instalment"
    assert negotiation_service.detect_payment_plan_choice("full payment please") == "full"
    assert negotiation_service.detect_payment_plan_choice("pay upfront") == "full"
    assert negotiation_service.detect_payment_plan_choice("whichever is easiest") is None


@pytest.mark.parametrize(
    "text,expected",
    [
        # A ruled-out keyword must not count, and the surviving family wins.
        ("no need for installment option, give me full amount link", "full"),
        ("not interested in a payment plan, I'll pay upfront", "full"),
        # A lone negated mention is a rejection, not a choice of the opposite.
        ("no instalments please", None),
        ("no i don't want installments", None),
        # A bare discourse "no" rejects the PREVIOUS offer; the keyword after
        # an affirmative first-person clause is what the client is switching
        # TO ("no i go with installment plan" is the live transcript where
        # this was misread and the client was re-served the stale
        # full-amount link).
        ("no i go with installment plan", "instalment"),
        ("no i want to pay in installments", "instalment"),
        ("no we'd prefer the instalment plan", "instalment"),
        ("no i'll pay the full amount", "full"),
        # Clause boundary still blocks the negation entirely.
        ("no problem, instalments please", "instalment"),
    ],
)
def test_detect_payment_plan_choice_negation_handling(text, expected):
    assert negotiation_service.detect_payment_plan_choice(text) == expected


def test_build_instalment_schedule_sums_to_total_with_remainder_on_last():
    schedule = negotiation_service.build_instalment_schedule(90.0, count=2)
    assert len(schedule) == 2
    assert sum(item["amount"] for item in schedule) == pytest.approx(90.0)
    assert schedule[0]["due_date"] < schedule[1]["due_date"]

    # A total that doesn't divide evenly still sums exactly (remainder on the last).
    odd_schedule = negotiation_service.build_instalment_schedule(100.0, count=3)
    assert sum(item["amount"] for item in odd_schedule) == pytest.approx(100.0)


def test_detect_cancel_or_continue_choice_matches_both_directions():
    assert negotiation_service.detect_cancel_or_continue_choice("cancel it please") == "cancel"
    assert negotiation_service.detect_cancel_or_continue_choice("start fresh with the new one") == "cancel"
    assert negotiation_service.detect_cancel_or_continue_choice("continue with the old one") == "continue"
    assert negotiation_service.detect_cancel_or_continue_choice("keep the previous order") == "continue"
    assert negotiation_service.detect_cancel_or_continue_choice("whichever is easiest") is None


# ─── Full route_message loop against the mock Engine Room ────────────────


@pytest.mark.asyncio
async def test_price_query_then_agreement_sends_the_default_gateway_link(_crm_double):
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)

    message = await _add_message(conversation_id, "Hi, how much would an essay cost?")
    conversation = await Conversation.get(conversation_id)
    result = await support_pipeline.route_message(
        conversation=conversation, message=message, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert result is not None
    assert "$100.00" in result.verbatim_reply  # mock's extra1 (opening price), unadjusted

    conversation = await Conversation.get(conversation_id)
    assert conversation.last_quoted_price is not None

    # DSS Script S5: agreement goes STRAIGHT to a link on the DEFAULT gateway
    # ("Default: Meezan Bank secure payment link sent first"). The bot no
    # longer asks which gateway, and S11 means it no longer asks full-vs-
    # instalment either ("The bot always quotes the full price first.
    # Instalment plans are only offered when the client asks") -- so one
    # agreement produces the link, where this flow previously cost two more
    # round trips.
    message2 = await _add_message(conversation_id, "Ok let's proceed")
    conversation = await Conversation.get(conversation_id)
    result2 = await support_pipeline.route_message(
        conversation=conversation, message=message2, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert result2 is not None
    assert "payment link" in result2.verbatim_reply.lower()
    assert "https://pay.example.com/stripe/" in result2.verbatim_reply
    assert result2.extra_data["quoted_amount"] == 100.0
    assert result2.extra_data["payment_method"] == "stripe"
    # The two removed questions must not reappear in any form.
    assert "instalment" not in result2.verbatim_reply.lower()
    assert negotiation_service.PAYMENT_METHOD_CHOICE_TEXT.lower() not in result2.verbatim_reply.lower()

    conversation = await Conversation.get(conversation_id)
    assert conversation.payment_method == "stripe"
    assert conversation.payment_plan == "full"

    # S5 step 2: the client reports a problem with the default gateway ->
    # the fallback link is sent, unprompted and for the same amount.
    message3 = await _add_message(conversation_id, "this link is not working for me")
    conversation = await Conversation.get(conversation_id)
    result3 = await support_pipeline.route_message(
        conversation=conversation, message=message3, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert result3 is not None
    assert "https://pay.example.com/meezan/" in result3.verbatim_reply
    assert result3.extra_data["gateway_fallback"] == "meezan"

    conversation = await Conversation.get(conversation_id)
    assert conversation.payment_method == "meezan"
    assert conversation.payment_plan == "full"
    assert conversation.payment_fallback_offered is True


@pytest.mark.asyncio
async def test_non_exact_agreement_phrase_still_reaches_payment(_crm_double):
    """Regression test: "ok fine" doesn't match any exact DEFAULT_AGREEMENT_
    KEYWORDS phrase, but it's answering the bot's own "would you like to go
    ahead with this?" quote reply -- must still be treated as agreement
    (Step 3's broadened fallback), not fall through to the LLM and produce a
    hallucinated, unscripted payment conversation."""
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)

    m1 = await _add_message(conversation_id, "how much for a report on population")
    conversation = await Conversation.get(conversation_id)
    r1 = await support_pipeline.route_message(
        conversation=conversation, message=m1, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert r1 is not None and "go ahead with this" in r1.verbatim_reply.lower()
    await _add_assistant_reply(conversation_id, r1.verbatim_reply)

    m2 = await _add_message(conversation_id, "ok fine")
    conversation = await Conversation.get(conversation_id)
    r2 = await support_pipeline.route_message(
        conversation=conversation, message=m2, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert r2 is not None
    assert "payment link" in r2.verbatim_reply.lower()

    conversation = await Conversation.get(conversation_id)
    assert conversation.payment_method == "stripe"  # the configured default


@pytest.mark.asyncio
async def test_ambiguous_agreement_after_budget_counter_offer_still_reaches_payment(_crm_double):
    """Agreement-catch-all audit regression test: a client's very first
    reply to a quote can be a below-break-even stated budget
    (`_handle_stated_budget`'s own "counter, don't cave" branch) -- a
    purely local Bot Engine decision that never calls Engine Room's
    `/negotiation/advance`, so `negotiation_stage` never moves and
    `_negotiation_round_happened` stays False even though a real
    back-and-forth just happened. An ambiguous "ok fine" agreeing to that
    countered price used to fall through the whole agreement catch-all
    (neither `_last_bot_reply_asked_to_proceed` nor `_negotiation_round_
    happened` was True) all the way to the plain LLM, which had no idea a
    price had already been negotiated and produced an unrelated,
    hallucinated reply instead of asking which payment gateway to use."""
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)

    m1 = await _add_message(conversation_id, "how much for an essay on climate change")
    conversation = await Conversation.get(conversation_id)
    r1 = await support_pipeline.route_message(
        conversation=conversation, message=m1, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert r1 is not None and "go ahead with this" in r1.verbatim_reply.lower()
    await _add_assistant_reply(conversation_id, r1.verbatim_reply)

    # Mock quote is extra1=100, break_even=60 -- $30 is below break-even,
    # so this must land on the "counter, don't cave" branch, not accept.
    m2 = await _add_message(conversation_id, "my budget is only $30")
    conversation = await Conversation.get(conversation_id)
    r2 = await support_pipeline.route_message(
        conversation=conversation, message=m2, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert r2 is not None
    assert "authorised to give" in r2.verbatim_reply.lower()
    assert "stripe" not in r2.verbatim_reply.lower()
    conversation = await Conversation.get(conversation_id)
    assert conversation.negotiation_stage == 1  # never touched Engine Room
    await _add_assistant_reply(conversation_id, r2.verbatim_reply)

    m3 = await _add_message(conversation_id, "ok fine")
    conversation = await Conversation.get(conversation_id)
    r3 = await support_pipeline.route_message(
        conversation=conversation, message=m3, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert r3 is not None
    assert "payment link" in r3.verbatim_reply.lower()

    conversation = await Conversation.get(conversation_id)
    assert conversation.payment_method == "stripe"  # the configured default


@pytest.mark.asyncio
async def test_discount_request_triggers_negotiation_not_gateway_ask(_crm_double):
    """Regression test: "no give me discount" is a negotiation request, not
    agreement -- must relay Engine Room's negotiation script (Step 2), not
    fall through to Step 3's broadened agreement fallback and ask for a
    payment gateway the client never agreed to."""
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)

    m1 = await _add_message(conversation_id, "give me the price for an assignment on deep learning")
    conversation = await Conversation.get(conversation_id)
    r1 = await support_pipeline.route_message(
        conversation=conversation, message=m1, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert r1 is not None and "go ahead with this" in r1.verbatim_reply.lower()
    await _add_assistant_reply(conversation_id, r1.verbatim_reply)

    m2 = await _add_message(conversation_id, "no give me discount")
    conversation = await Conversation.get(conversation_id)
    r2 = await support_pipeline.route_message(
        conversation=conversation, message=m2, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert r2 is not None
    assert "negotiation stage" in r2.verbatim_reply.lower()
    assert "stripe" not in r2.verbatim_reply.lower()
    assert "meezan" not in r2.verbatim_reply.lower()

    conversation = await Conversation.get(conversation_id)
    assert conversation.payment_method is None  # never touched -- no agreement happened
    assert conversation.negotiation_stage == 2


@pytest.mark.asyncio
async def test_unpaid_order_prompts_cancel_or_continue_before_new_quote(_crm_double):
    """Regression test: starting a new task/order while a previous quote's
    payment link was generated but never confirmed paid must ask whether to
    continue the previous one or cancel it -- not silently overwrite the
    pending quote, and not proceed to quote the new task without asking."""
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)

    m1 = await _add_message(conversation_id, "how much for an essay on climate change")
    conversation = await Conversation.get(conversation_id)
    await support_pipeline.route_message(
        conversation=conversation, message=m1, customer_config=product, ai_config=None
    )
    await conversation.save()

    # S5/S11: agreement + a named gateway issues the link immediately -- no
    # gateway question and no full-vs-instalment question in between.
    m2 = await _add_message(conversation_id, "ok deal, let's proceed with stripe")
    conversation = await Conversation.get(conversation_id)
    r2 = await support_pipeline.route_message(
        conversation=conversation, message=m2, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert r2 is not None and "payment link" in r2.verbatim_reply.lower()

    conversation = await Conversation.get(conversation_id)
    assert conversation.payment_confirmed_at is None  # never actually paid

    # A brand new, unrelated task request -- must trigger the cancel/continue
    # prompt instead of silently overwriting the unpaid essay quote.
    m4 = await _add_message(conversation_id, "I have another task, a report on population growth")
    conversation = await Conversation.get(conversation_id)
    r4 = await support_pipeline.route_message(
        conversation=conversation, message=m4, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert r4 is not None
    assert "unpaid order" in r4.verbatim_reply.lower()
    assert "climate change" in r4.verbatim_reply.lower()

    conversation = await Conversation.get(conversation_id)
    assert conversation.pending_cancel_choice == "pending"
    # The original (unpaid) quote/task must still be intact, untouched.
    assert conversation.pending_order_task == "how much for an essay on climate change"[:200]

    # Choosing to cancel -> quotes the new task immediately.
    m5 = await _add_message(conversation_id, "cancel it, start fresh")
    conversation = await Conversation.get(conversation_id)
    r5 = await support_pipeline.route_message(
        conversation=conversation, message=m5, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert r5 is not None
    assert "$" in r5.verbatim_reply

    conversation = await Conversation.get(conversation_id)
    assert conversation.pending_cancel_choice is None
    assert conversation.payment_method is None  # sales state reset for the new quote
    assert conversation.payment_plan is None
    assert "population growth" in conversation.pending_order_task


@pytest.mark.asyncio
async def test_cancel_with_no_real_task_content_asks_what_the_new_task_is(_crm_double):
    """Regression test: a bare "I have another order" trigger (no actual
    task description) must not get quoted against that meaningless text once
    "cancel" is chosen -- it should ask what the new task is instead."""
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)

    m1 = await _add_message(conversation_id, "how much for an essay on climate change")
    conversation = await Conversation.get(conversation_id)
    await support_pipeline.route_message(
        conversation=conversation, message=m1, customer_config=product, ai_config=None
    )
    await conversation.save()

    m2 = await _add_message(conversation_id, "ok deal, let's proceed with stripe")
    conversation = await Conversation.get(conversation_id)
    await support_pipeline.route_message(
        conversation=conversation, message=m2, customer_config=product, ai_config=None
    )
    await conversation.save()

    m3 = await _add_message(conversation_id, "full payment")
    conversation = await Conversation.get(conversation_id)
    await support_pipeline.route_message(
        conversation=conversation, message=m3, customer_config=product, ai_config=None
    )
    await conversation.save()

    # No actual task description -- just a generic "another order" trigger.
    m4 = await _add_message(conversation_id, "i have another order")
    conversation = await Conversation.get(conversation_id)
    r4 = await support_pipeline.route_message(
        conversation=conversation, message=m4, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert r4 is not None and "unpaid order" in r4.verbatim_reply.lower()

    conversation = await Conversation.get(conversation_id)
    assert conversation.pending_new_task_text is None  # no real content to stash

    m5 = await _add_message(conversation_id, "i want to cancel that and start new request")
    conversation = await Conversation.get(conversation_id)
    r5 = await support_pipeline.route_message(
        conversation=conversation, message=m5, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert r5 is not None
    # Must NOT be a quote for the meaningless trigger text -- must ask what
    # the new task actually is.
    assert "$" not in r5.verbatim_reply
    assert "what type of task" in r5.verbatim_reply.lower()

    conversation = await Conversation.get(conversation_id)
    assert conversation.payment_method is None
    assert conversation.payment_plan is None
    assert conversation.last_quoted_price is None


@pytest.mark.asyncio
async def test_asking_about_existing_order_mid_sales_switches_to_support(_crm_double):
    """Regression test: a client who describes a new task, then before
    paying asks about their EXISTING order ("I want to know about my
    order"), must get routed to support (and a real order-status answer),
    not swept up as "agreement" to the pending quote (which produced a
    hallucinated "how would you like to pay" reply) or trapped in sales
    mode by the mode-continuity heuristic."""
    product = await _seed_product()
    mock_engine_room.register_client(
        "15550779999",
        client_id="crm-client-existing-order-2",
        is_recurring=True,
        active_orders=[{"id": "ORD-9002", "status": "in_progress", "task": "Essay", "deadline_date": "2026-08-01"}],
    )
    conversation_id = await _make_conversation(customer_id=product.id)
    conversation = await Conversation.get(conversation_id)
    conversation.client_id = "15550779999"
    await conversation.save()

    m1 = await _add_message(conversation_id, "I have another task")
    conversation = await Conversation.get(conversation_id)
    await support_pipeline.route_message(
        conversation=conversation, message=m1, customer_config=product, ai_config=None
    )
    await conversation.save()

    m2 = await _add_message(conversation_id, "an essay on climate change")
    conversation = await Conversation.get(conversation_id)
    r2 = await support_pipeline.route_message(
        conversation=conversation, message=m2, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert r2 is not None and "go ahead with this" in r2.verbatim_reply.lower()
    await _add_assistant_reply(conversation_id, r2.verbatim_reply)

    # Now asks about their EXISTING order instead of agreeing to the quote.
    m3 = await _add_message(conversation_id, "I want to know about my order")
    conversation = await Conversation.get(conversation_id)
    r3 = await support_pipeline.route_message(
        conversation=conversation, message=m3, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert r3 is not None
    assert "stripe" not in r3.verbatim_reply.lower()
    assert "meezan" not in r3.verbatim_reply.lower()

    conversation = await Conversation.get(conversation_id)
    assert conversation.mode == "support"
    assert conversation.payment_method is None  # never touched by the agreement fallback


@pytest.mark.asyncio
async def test_unpaid_order_continue_choice_resends_the_previous_link(_crm_double):
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)

    m1 = await _add_message(conversation_id, "how much for an essay on climate change")
    conversation = await Conversation.get(conversation_id)
    await support_pipeline.route_message(
        conversation=conversation, message=m1, customer_config=product, ai_config=None
    )
    await conversation.save()

    m2 = await _add_message(conversation_id, "ok deal, let's proceed with stripe")
    conversation = await Conversation.get(conversation_id)
    await support_pipeline.route_message(
        conversation=conversation, message=m2, customer_config=product, ai_config=None
    )
    await conversation.save()

    m3 = await _add_message(conversation_id, "full payment")
    conversation = await Conversation.get(conversation_id)
    await support_pipeline.route_message(
        conversation=conversation, message=m3, customer_config=product, ai_config=None
    )
    await conversation.save()

    m4 = await _add_message(conversation_id, "I have another task, a report on population growth")
    conversation = await Conversation.get(conversation_id)
    await support_pipeline.route_message(
        conversation=conversation, message=m4, customer_config=product, ai_config=None
    )
    await conversation.save()

    m5 = await _add_message(conversation_id, "continue with the previous one")
    conversation = await Conversation.get(conversation_id)
    r5 = await support_pipeline.route_message(
        conversation=conversation, message=m5, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert r5 is not None
    assert "payment link" in r5.verbatim_reply.lower()
    assert "https://pay.example.com/stripe/" in r5.verbatim_reply

    conversation = await Conversation.get(conversation_id)
    assert conversation.pending_cancel_choice is None
    # Still the original essay quote, not the population growth one.
    assert conversation.pending_order_task == "how much for an essay on climate change"[:200]


@pytest.mark.asyncio
async def test_new_service_enquiry_continues_in_sales_mode_across_turns(_crm_double):
    """Regression test: a client with an existing active order who starts a
    NEW service enquiry ("I have another task") correctly switches to sales
    mode for that trigger message (mode_detector.NEW_SERVICE_KEYWORDS), but
    their very next reply (answering the bot's own "what type of task?"
    follow-up) has no such trigger phrase of its own -- mode_detector
    evaluates fresh every call, so without the continuation fix an existing
    active order would silently flip it back to support mid-sales-conversation,
    and Question Bank matching the task description against 40 assignment
    scenarios would escalate instead of continuing the sales chat."""
    product = await _seed_product()
    mock_engine_room.register_client(
        "15550771234",
        client_id="crm-client-existing-order",
        is_recurring=True,
        active_orders=[{"id": "ORD-9001", "status": "in_progress", "task": "Essay"}],
    )
    conversation_id = await _make_conversation(customer_id=product.id)
    conversation = await Conversation.get(conversation_id)
    conversation.client_id = "15550771234"
    await conversation.save()

    m1 = await _add_message(conversation_id, "I have another task")
    conversation = await Conversation.get(conversation_id)
    r1 = await support_pipeline.route_message(
        conversation=conversation, message=m1, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert r1 is None  # general sales chat -- no explicit trigger, LLM asks for detail

    conversation = await Conversation.get(conversation_id)
    assert conversation.mode == "sales"

    # No explicit "new task"/order-id/support-keyword signal in this reply --
    # without the fix, this would flip back to support (active order exists)
    # and Question Bank would escalate on an unrecognised task description.
    m2 = await _add_message(
        conversation_id, "I want to make a wordpress website for a restaurant order system"
    )
    conversation = await Conversation.get(conversation_id)
    r2 = await support_pipeline.route_message(
        conversation=conversation, message=m2, customer_config=product, ai_config=None
    )
    await conversation.save()
    # Still sales -- falls through to general LLM chat, not an escalation.
    # No quote yet on purpose: this description was captured by the
    # last-resort opportunistic capture, which is explicitly low-confidence,
    # so the S3-resumption branch stands aside on the turn that captures and
    # quotes on the next one instead.
    assert r2 is None

    conversation = await Conversation.get(conversation_id)
    assert conversation.mode == "sales"
    assert conversation.pending_order_task is not None
    events = await EscalationEvent.find(
        EscalationEvent.conversation_id == conversation_id
    ).to_list()
    assert events == []


@pytest.mark.asyncio
async def test_agreement_naming_gateway_inline_issues_that_gateways_link(_crm_double):
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)

    m1 = await _add_message(conversation_id, "How much for an essay?")
    conversation = await Conversation.get(conversation_id)
    await support_pipeline.route_message(
        conversation=conversation, message=m1, customer_config=product, ai_config=None
    )
    await conversation.save()

    m2 = await _add_message(conversation_id, "Ok let's proceed with meezan")
    conversation = await Conversation.get(conversation_id)
    r2 = await support_pipeline.route_message(
        conversation=conversation, message=m2, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert r2 is not None
    # A gateway named inline with the agreement is honoured -- it just isn't
    # solicited (S5). One turn, one link, no plan question (S11).
    assert "payment link" in r2.verbatim_reply.lower()
    assert "https://pay.example.com/meezan/" in r2.verbatim_reply
    assert r2.extra_data["payment_method"] == "meezan"
    assert "instalment" not in r2.verbatim_reply.lower()

    conversation = await Conversation.get(conversation_id)
    assert conversation.payment_method == "meezan"
    assert conversation.payment_plan == "full"


@pytest.mark.asyncio
async def test_switching_from_full_to_instalment_after_link_already_generated(_crm_double):
    """Regression test: a client who already picked "full" (and got a real
    payment link) can still change their mind and ask for an instalment plan
    -- this must be handled deterministically (a real schedule + link), never
    left to the LLM to freelance its own unscripted "how much upfront?"
    negotiation (which the contract has no way to act on)."""
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)

    m1 = await _add_message(conversation_id, "How much for an essay?")
    conversation = await Conversation.get(conversation_id)
    await support_pipeline.route_message(
        conversation=conversation, message=m1, customer_config=product, ai_config=None
    )
    await conversation.save()

    # Agreement -> full-payment link on the named gateway, in one turn.
    m2 = await _add_message(conversation_id, "Ok let's proceed with stripe")
    conversation = await Conversation.get(conversation_id)
    r2 = await support_pipeline.route_message(
        conversation=conversation, message=m2, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert r2 is not None
    assert "payment link" in r2.verbatim_reply.lower()

    conversation = await Conversation.get(conversation_id)
    assert conversation.payment_plan == "full"

    # Changes their mind -- must be routed deterministically, not to the LLM.
    m4 = await _add_message(conversation_id, "actually i want to go with installment plan")
    conversation = await Conversation.get(conversation_id)
    r4 = await support_pipeline.route_message(
        conversation=conversation, message=m4, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert r4 is not None
    # S11: the switch proposes first; the schedule is registered only once
    # the client confirms the dates.
    assert r4.extra_data.get("instalment_proposed")

    m5 = await _add_message(conversation_id, "yes that works")
    conversation = await Conversation.get(conversation_id)
    r5 = await support_pipeline.route_message(
        conversation=conversation, message=m5, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert r5 is not None
    assert "instalments" in r5.verbatim_reply.lower()
    assert len(r5.extra_data["instalment_schedule"]) == 2

    conversation = await Conversation.get(conversation_id)
    assert conversation.payment_plan == "instalment"


@pytest.mark.asyncio
async def test_unrelated_llm_reply_mentioning_price_after_quote_does_not_reset_flow(_crm_double):
    """Regression test: once a quote exists, an unrelated LLM-composed reply
    that happens to contain the word "price" (e.g. while freelancing about
    upfront payments) must not make the next client message fall into the
    pre-quote "does the bot's last reply offer a price choice?" fuzzy rule
    and silently reset the conversation back to the flat quote reply."""
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)

    m1 = await _add_message(conversation_id, "How much for an essay?")
    conversation = await Conversation.get(conversation_id)
    await support_pipeline.route_message(
        conversation=conversation, message=m1, customer_config=product, ai_config=None
    )
    await conversation.save()

    # Simulate an unrelated assistant message mentioning "price" (as an LLM
    # freelancing off-script might) landing in history after the quote.
    await Message(
        conversation_id=conversation_id,
        role="ASSISTANT",
        content="The upfront payment exceeds the total price. The total is 90.",
    ).insert()

    m2 = await _add_message(conversation_id, "$20")
    conversation = await Conversation.get(conversation_id)
    r2 = await support_pipeline.route_message(
        conversation=conversation, message=m2, customer_config=product, ai_config=None
    )
    # Not caught by any explicit sales signal -> falls through to the LLM,
    # not back into the deterministic quote reply.
    assert r2 is None


@pytest.mark.asyncio
async def test_agreement_choosing_instalment_registers_plan_and_links_first_payment(_crm_double):
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)

    m1 = await _add_message(conversation_id, "How much for an essay?")
    conversation = await Conversation.get(conversation_id)
    await support_pipeline.route_message(
        conversation=conversation, message=m1, customer_config=product, ai_config=None
    )
    await conversation.save()

    m2 = await _add_message(conversation_id, "Ok let's proceed with stripe")
    conversation = await Conversation.get(conversation_id)
    await support_pipeline.route_message(
        conversation=conversation, message=m2, customer_config=product, ai_config=None
    )
    await conversation.save()

    m3 = await _add_message(conversation_id, "I'd like an instalment plan please")
    conversation = await Conversation.get(conversation_id)
    proposal = await support_pipeline.route_message(
        conversation=conversation, message=m3, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert proposal is not None and proposal.extra_data.get("instalment_proposed")

    # S11: nothing is registered until the client confirms the dates.
    m3b = await _add_message(conversation_id, "yes that works")
    conversation = await Conversation.get(conversation_id)
    r3 = await support_pipeline.route_message(
        conversation=conversation, message=m3b, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert r3 is not None
    assert "instalments" in r3.verbatim_reply.lower()
    assert "https://pay.example.com/stripe/" in r3.verbatim_reply
    assert len(r3.extra_data["instalment_schedule"]) == 2
    total = sum(item["amount"] for item in r3.extra_data["instalment_schedule"])
    assert total == pytest.approx(r3.extra_data["quoted_amount"])

    conversation = await Conversation.get(conversation_id)
    assert conversation.payment_plan == "instalment"


@pytest.mark.asyncio
async def test_instalment_link_carries_plan_id_and_instalment_number(monkeypatch, _crm_double):
    """Engine Room only marks an instalment paid when the settled Payment
    carries is_instalment + instalment_plan_id + instalment_number. The
    chat flow used to discard create_instalment_plan's response entirely and
    send none of the three, so chat-originated instalments stayed "pending"
    forever even after the payment succeeded."""
    captured: dict[str, object] = {}
    real_link = CrmClient.create_payment_link

    async def _fake_plan(self, **kwargs):
        return {"id": "plan_abc123", "status": "active"}

    async def _spy_link(self, **kwargs):
        captured.update(kwargs)
        return await real_link(self, **{
            k: v for k, v in kwargs.items()
            if k not in ("is_instalment", "instalment_plan_id", "instalment_number")
        })

    monkeypatch.setattr(CrmClient, "create_instalment_plan", _fake_plan)
    monkeypatch.setattr(CrmClient, "create_payment_link", _spy_link)

    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)
    # The last turn confirms the proposed schedule -- S11 writes nothing to
    # Engine Room before that, so without it no link is ever created.
    for text in (
        "How much for an essay?",
        "Ok let's proceed with stripe",
        "I'd like an instalment plan please",
        "yes that works",
    ):
        message = await _add_message(conversation_id, text)
        conversation = await Conversation.get(conversation_id)
        await support_pipeline.route_message(
            conversation=conversation, message=message, customer_config=product, ai_config=None
        )
        await conversation.save()

    assert captured["is_instalment"] is True
    assert captured["instalment_plan_id"] == "plan_abc123"
    assert captured["instalment_number"] == 1

    conversation = await Conversation.get(conversation_id)
    # Persisted so instalments 2..N can be linked to the SAME plan later.
    assert conversation.instalment_plan_id == "plan_abc123"


def test_instalment_link_fields_omitted_without_a_plan_id():
    """A payment flagged is_instalment=True with no plan id can't be matched
    to a schedule row -- it must fall back to an ordinary payment rather than
    look linked while being unmatchable."""
    assert support_pipeline._instalment_link_fields("plan_1", 2) == {
        "is_instalment": True,
        "instalment_plan_id": "plan_1",
        "instalment_number": 2,
    }
    assert support_pipeline._instalment_link_fields(None, 1) == {}


@pytest.mark.parametrize(
    "response, expected",
    [
        ({"id": "p1"}, "p1"),
        ({"plan_id": "p2"}, "p2"),
        ({"instalment_plan_id": "p3"}, "p3"),
        ({"id": 7}, "7"),
        ({"status": "active"}, None),
        ({}, None),
        (None, None),
    ],
)
def test_instalment_plan_id_extraction(response, expected):
    assert support_pipeline._instalment_plan_id_from(response) == expected


@pytest.mark.asyncio
async def test_price_query_then_objection_then_agreement_full_loop(_crm_double):
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)

    m1 = await _add_message(conversation_id, "What's the price for a report?")
    conversation = await Conversation.get(conversation_id)
    r1 = await support_pipeline.route_message(
        conversation=conversation, message=m1, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert r1 is not None and "$" in r1.verbatim_reply

    m2 = await _add_message(conversation_id, "That's too expensive, any discount?")
    conversation = await Conversation.get(conversation_id)
    r2 = await support_pipeline.route_message(
        conversation=conversation, message=m2, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert r2 is not None
    assert "Negotiation stage" in r2.verbatim_reply

    conversation = await Conversation.get(conversation_id)
    assert conversation.negotiation_stage == 2

    # Agreement after a real negotiation round -> link straight away, on the
    # gateway the client named (S5), for the full amount (S11).
    m3 = await _add_message(conversation_id, "Alright, deal, let's go with stripe")
    conversation = await Conversation.get(conversation_id)
    r3 = await support_pipeline.route_message(
        conversation=conversation, message=m3, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert r3 is not None
    assert "payment link" in r3.verbatim_reply.lower()
    assert "https://pay.example.com/stripe/" in r3.verbatim_reply

    conversation = await Conversation.get(conversation_id)
    assert conversation.payment_method == "stripe"
    assert conversation.payment_plan == "full"


@pytest.mark.asyncio
async def test_agreement_without_prior_quote_does_not_trigger_payment_link(_crm_double):
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)
    message = await _add_message(conversation_id, "Ok let's proceed")
    conversation = await Conversation.get(conversation_id)
    result = await support_pipeline.route_message(
        conversation=conversation, message=message, customer_config=product, ai_config=None
    )
    # No quote on the conversation yet -> falls through to general sales chat.
    assert result is None


@pytest.mark.asyncio
async def test_payment_link_creation_failure_says_so_and_escalates(monkeypatch, _crm_double):
    """DSS Script S10 "Payment Gateway Failure": the bot says *"I am
    experiencing a brief technical issue with the payment link. Please give
    me a moment and I will resend it."* and a human is notified with the
    agreed price.

    This used to return ``None`` -- degrading to a plain LLM reply, which is
    the worst outcome at this exact point: the client has just agreed a
    price, and the model has no idea a gateway call failed, so it improvises
    something reassuring and the sale silently dies."""
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)

    async def _raise(*args, **kwargs):
        raise CrmClientError("boom", error_code="network_error")

    monkeypatch.setattr(CrmClient, "create_payment_link", _raise)

    message = await _add_message(conversation_id, "How much for an essay?")
    conversation = await Conversation.get(conversation_id)
    await support_pipeline.route_message(
        conversation=conversation, message=message, customer_config=product, ai_config=None
    )
    await conversation.save()

    # Agreement issues the link immediately (no gateway/plan questions in
    # between), so the gateway failure surfaces on THIS turn.
    message2 = await _add_message(conversation_id, "Ok let's proceed with stripe")
    conversation = await Conversation.get(conversation_id)
    result2 = await support_pipeline.route_message(
        conversation=conversation, message=message2, customer_config=product, ai_config=None
    )
    await conversation.save()

    assert result2 is not None
    assert result2.verbatim_reply == support_pipeline.PAYMENT_LINK_FAILED_MESSAGE
    assert result2.extra_data["payment_link_failed"] is True
    assert result2.extra_data["escalation_reason"] == support_pipeline.REASON_PAYMENT_LINK_FAILED

    events = await EscalationEvent.find(
        EscalationEvent.conversation_id == conversation_id
    ).to_list()
    assert [e.reason for e in events] == [support_pipeline.REASON_PAYMENT_LINK_FAILED]

    # No link may be left stored -- nothing was issued.
    conversation = await Conversation.get(conversation_id)
    assert conversation.payment_link is None


@pytest.mark.asyncio
async def test_instalment_plan_creation_failure_says_so_and_escalates(monkeypatch, _crm_double):
    """Same S10 rule on the instalment path -- both generators funnel
    through the one failure handler."""
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)

    async def _raise(*args, **kwargs):
        raise CrmClientError("boom", error_code="network_error")

    monkeypatch.setattr(CrmClient, "create_instalment_plan", _raise)

    message = await _add_message(conversation_id, "How much for an essay?")
    conversation = await Conversation.get(conversation_id)
    await support_pipeline.route_message(
        conversation=conversation, message=message, customer_config=product, ai_config=None
    )
    await conversation.save()

    # The client ASKS for instalments inline with the agreement. Per S11 the
    # bot PROPOSES the schedule first and touches no backend, so the failure
    # only surfaces once they confirm.
    message2 = await _add_message(conversation_id, "Ok let's proceed with stripe, in instalments please")
    conversation = await Conversation.get(conversation_id)
    proposal = await support_pipeline.route_message(
        conversation=conversation, message=message2, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert proposal is not None and proposal.extra_data.get("instalment_proposed")

    message3 = await _add_message(conversation_id, "yes that works")
    conversation = await Conversation.get(conversation_id)
    result3 = await support_pipeline.route_message(
        conversation=conversation, message=message3, customer_config=product, ai_config=None
    )
    await conversation.save()

    assert result3 is not None
    assert result3.verbatim_reply == support_pipeline.PAYMENT_LINK_FAILED_MESSAGE
    assert result3.extra_data["payment_link_failed"] is True


# ─── POST /api/bot/payment/confirmed -> CRM order creation ───────────────

# Engine Room's webhooks are authenticated with the shared internal API key
# (engine_room_bridge.verify_engine_room_api_key) whenever ENGINE_ROOM_API_KEY
# is configured -- which it is in any environment that loads a real .env, so
# these tests 401'd there while passing on a bare dev config. Sending the key
# exercises the same path Engine Room itself uses.
_ER_AUTH = (
    {"Authorization": f"Bearer {settings.engine_room_api_key}"}
    if (settings.engine_room_api_key or "").strip()
    else {}
)


async def _quote_a_conversation(product: CustomerConfig, *, visitor_id: str | None = None) -> str:
    conversation_id = await _make_conversation(customer_id=product.id)
    if visitor_id:
        conversation = await Conversation.get(conversation_id)
        conversation.client_id = visitor_id
        await conversation.save()
    message = await _add_message(conversation_id, "How much for an essay?")
    conversation = await Conversation.get(conversation_id)
    await support_pipeline.route_message(
        conversation=conversation, message=message, customer_config=product, ai_config=None
    )
    await conversation.save()
    return conversation_id


@pytest.mark.asyncio
async def test_payment_confirmed_creates_order_for_known_crm_client(client, _crm_double):
    mock_engine_room.register_client(
        "15550009991", client_id="crm-client-known", is_recurring=True, active_orders=[]
    )
    product = await _seed_product()
    conversation_id = await _quote_a_conversation(product, visitor_id="15550009991")

    conversation = await Conversation.get(conversation_id)
    assert conversation.crm_client_id == "crm-client-known"
    order_ref = support_pipeline.payment_reference_for(conversation)

    resp = await client.post(
        "/api/bot/payment/confirmed",
        json={"order_id": order_ref, "status": "paid"},
        headers=_ER_AUTH,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["order_created"] is True
    assert body["order_id"]

    conversation = await Conversation.get(conversation_id)
    assert conversation.order_id == body["order_id"]
    assert conversation.confirmed_order_snapshot is not None


@pytest.mark.asyncio
async def test_payment_confirmed_registers_new_crm_client_when_unknown(client, _crm_double):
    product = await _seed_product()
    # No visitor_id -> mode detection never looks the client up -> crm_client_id stays unset.
    conversation_id = await _quote_a_conversation(product)

    conversation = await Conversation.get(conversation_id)
    assert conversation.crm_client_id is None
    order_ref = support_pipeline.payment_reference_for(conversation)

    resp = await client.post(
        "/api/bot/payment/confirmed", json={"order_id": order_ref}, headers=_ER_AUTH
    )
    assert resp.status_code == 200
    assert resp.json()["order_created"] is True

    conversation = await Conversation.get(conversation_id)
    assert conversation.crm_client_id is not None  # a new CRM client was registered
    assert conversation.order_id


@pytest.mark.asyncio
async def test_payment_confirmed_conversation_id_takes_precedence_over_order_id(client, _crm_double):
    product = await _seed_product()
    conversation_id = await _quote_a_conversation(product)

    resp = await client.post(
        "/api/bot/payment/confirmed",
        json={"conversation_id": conversation_id, "order_id": "QUOTE-not-a-real-conversation-id"},
        headers=_ER_AUTH,
    )
    assert resp.status_code == 200
    assert resp.json()["order_created"] is True


@pytest.mark.asyncio
async def test_payment_confirmed_no_quote_on_record_returns_400(client, _crm_double):
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)
    resp = await client.post(
        "/api/bot/payment/confirmed", json={"conversation_id": conversation_id}, headers=_ER_AUTH
    )
    assert resp.status_code == 400


@pytest.mark.asyncio
async def test_payment_confirmed_unknown_conversation_404(client):
    resp = await client.post(
        "/api/bot/payment/confirmed",
        json={"order_id": "QUOTE-00000000-0000-0000-0000-000000000000"},
        headers=_ER_AUTH,
    )
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_payment_confirmed_non_paid_status_does_not_create_order(client, _crm_double):
    product = await _seed_product()
    conversation_id = await _quote_a_conversation(product)
    resp = await client.post(
        "/api/bot/payment/confirmed",
        json={"conversation_id": conversation_id, "status": "failed"},
        headers=_ER_AUTH,
    )
    assert resp.status_code == 200
    assert resp.json() == {"ok": True, "order_created": False}

    conversation = await Conversation.get(conversation_id)
    assert conversation.order_id is None


@pytest.mark.asyncio
async def test_payment_confirmed_missing_both_ids_returns_400(client):
    resp = await client.post(
        "/api/bot/payment/confirmed", json={"status": "paid"}, headers=_ER_AUTH
    )
    assert resp.status_code == 400


@pytest.mark.asyncio
@pytest.mark.parametrize("status_value", ["paid", "succeeded", "SUCCEEDED", "success", "completed", "captured"])
async def test_payment_confirmed_accepts_engine_room_success_statuses(status_value, client, _crm_double):
    """Engine Room reports a settled payment as "succeeded", not "paid". This
    endpoint used to accept the literal "paid" ONLY and returned
    order_created=False for everything else -- silently, so a client who had
    really paid got no order and no confirmation message at all."""
    product = await _seed_product()
    conversation_id = await _quote_a_conversation(product)
    resp = await client.post(
        "/api/bot/payment/confirmed",
        json={"conversation_id": conversation_id, "status": status_value},
        headers=_ER_AUTH,
    )
    assert resp.status_code == 200
    assert resp.json()["order_created"] is True

    conversation = await Conversation.get(conversation_id)
    assert conversation.order_id
    confirmation = await Message.find(
        Message.conversation_id == conversation_id, Message.role == "ASSISTANT"
    ).sort("-created_at").first_or_none()
    assert confirmation is not None
    # DSS Script S6's wording, verbatim.
    assert "payment confirmed" in confirmation.content.lower()
    assert "our team will begin work and keep you updated" in confirmation.content.lower()


@pytest.mark.asyncio
async def test_duplicate_payment_webhook_sends_only_one_confirmation(client, _crm_double):
    """Engine Room's gateway webhook and its reconciliation loop can both fire
    for the same payment. Order creation was always idempotent, but the
    client-facing "Payment confirmed..." message was composed and persisted on
    EVERY call -- observed live as two identical confirmations 10s apart."""
    product = await _seed_product()
    conversation_id = await _quote_a_conversation(product)

    for i in (1, 2):
        resp = await client.post(
            "/api/bot/payment/confirmed",
            json={"conversation_id": conversation_id, "status": "paid"},
            headers=_ER_AUTH,
        )
        assert resp.status_code == 200
        body = resp.json()
        if i == 1:
            assert body["order_created"] is True
        else:
            assert body["order_created"] is False
            assert body["already_confirmed"] is True
            assert body["order_id"]

    confirmations = [
        m
        for m in await Message.find(
            Message.conversation_id == conversation_id, Message.role == "ASSISTANT"
        ).to_list()
        if "payment confirmed" in (m.content or "").lower()
    ]
    assert len(confirmations) == 1


@pytest.mark.asyncio
async def test_payment_confirmed_names_the_instalment_that_was_paid(client, _crm_double):
    """The confirmation used to hardcode "Instalment 1 of N" -- correct only
    while instalment #1 was the only one ever linked."""
    product = await _seed_product()
    conversation_id = await _quote_a_conversation(product)
    conversation = await Conversation.get(conversation_id)
    conversation.payment_plan = "instalment"
    conversation.payment_plan_instalment_count = 2
    conversation.payment_plan_schedule = [
        {"amount": 60.0, "due_date": "2026-07-01"},
        {"amount": 40.0, "due_date": "2026-08-01"},
    ]
    await conversation.save()

    resp = await client.post(
        "/api/bot/payment/confirmed",
        json={"conversation_id": conversation_id, "status": "succeeded", "instalment_number": 2},
        headers=_ER_AUTH,
    )
    assert resp.status_code == 200

    confirmation = await Message.find(
        Message.conversation_id == conversation_id, Message.role == "ASSISTANT"
    ).sort("-created_at").first_or_none()
    assert confirmation is not None
    assert "Instalment 2 of 2" in confirmation.content
    # Amount comes from the schedule as it was QUOTED, not a rebuilt one.
    assert "40" in confirmation.content


# ═══ S10 "CRM Unavailable — Order Cannot Be Created" ═════════════════════


@pytest.mark.asyncio
async def test_crm_failure_after_payment_still_acknowledges_the_client(
    monkeypatch, client, _crm_double
):
    """S10: "Bot completes the conversation and payment confirmation as
    normal ... Client is not informed — experience remains seamless."

    This used to raise a bare 502 and the client got NOTHING: no order, no
    acknowledgement that their money had been taken, no idea anything was
    wrong -- at the single worst moment in the funnel to go silent.

    The acknowledgement deliberately carries NO Order ID, because there
    genuinely isn't one yet; inventing one would break this module's standing
    rule against stating a fact the code hasn't stored. The 502 still goes
    back so Engine Room retries.
    """
    product = await _seed_product()
    conversation_id = await _quote_a_conversation(product)

    async def _raise(*args, **kwargs):
        raise CrmClientError("crm down", error_code="network_error")

    monkeypatch.setattr(CrmClient, "create_order", _raise)

    resp = await client.post(
        "/api/bot/payment/confirmed",
        json={"conversation_id": conversation_id, "status": "succeeded"},
        headers=_ER_AUTH,
    )
    assert resp.status_code == 502  # Engine Room must retry

    replies = [
        m.content
        for m in await Message.find(
            Message.conversation_id == conversation_id, Message.role == "ASSISTANT"
        ).to_list()
    ]
    acknowledgement = [r for r in replies if "Payment received" in r]
    assert acknowledgement, "the client must be told their payment landed"
    # No Order ID may be claimed, and the outage must not be mentioned.
    assert "Order ID is" not in acknowledgement[-1]
    for leak in ("error", "technical", "unavailable", "failed", "CRM"):
        assert leak.lower() not in acknowledgement[-1].lower()
