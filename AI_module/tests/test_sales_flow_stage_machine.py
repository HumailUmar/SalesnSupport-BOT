"""Sales conversation flow logic fix -- the S0-S9 stage machine
(``support_pipeline._route_sales``) built to close a real live-issue
transcript with three failures in five turns:

1. The bot quoted a price without ever asking for the deadline.
2. A delivery question ("when did you deliver this to me") was read as
   agreement -- ``detect_delivery_question``'s modal-verb list was missing
   the past-tense "did".
3. An unambiguous early instalment-plan answer, given while the bot was
   still asking "Stripe or Meezan?", was discarded and the SAME gateway
   question was re-asked ("Sorry, I didn't quite catch that").

Root cause: a chain of narrow detectors terminating in an optimistic
"any reply after a proceed offer counts as agreement" catch-all, and
single-question states that only recognised one expected reply shape.
Fixed with an explicit deadline gate (S2), unpriceable-task escalation
(S3), payment gateway/plan states that store early/combined answers
instead of discarding them (S6-S8), and an LLM-classified last-resort
fallback (never a silent assumption) replacing the deleted catch-all.

Pure-function tests need no DB; full-flow tests reuse
``test_sales_payment_flow.py``'s own fixtures/mock-CRM setup.
"""

from __future__ import annotations

import uuid

import pytest
import pytest_asyncio

from app.mongo.documents.conversation import Conversation
from app.mongo.documents.customer import CustomerConfig
from app.mongo.documents.escalation_event import EscalationEvent
from app.mongo.documents.message import Message
from app.services import escalation_service, negotiation_service, order_fulfillment_service, support_pipeline
from app.services.crm_client import CrmClient, CrmClientError
from tests.conftest import _make_user, satisfied_intake_fields
from tests.mocks import engine_room as mock_engine_room


# ─── Pure-function coverage for the new detectors ──────────────────────────


@pytest.mark.parametrize(
    "text,expected",
    [
        # Accepted: every written form that carries a YEAR, all normalised to
        # this project's DD/MM/YYYY display format.
        ("essay on pollution, due 24/07/2026", "24/07/2026"),
        ("deadline is 20 August 2026", "20/08/2026"),
        ("deadline is 20th Aug 2026", "20/08/2026"),
        ("deadline is aug 20 2026", "20/08/2026"),
        ("deadline is 2026-08-20", "20/08/2026"),
        ("deadline is 20-08-2026", "20/08/2026"),
        # Rejected: nothing here identifies ONE specific day, and a deadline
        # is a pricing input -- turnaround drives the price and the instalment
        # schedule must complete before it, so a guess is not acceptable.
        ("deadline is 20th July", None),   # no year -- which year?
        ("deadline is July 20", None),     # no year
        ("deadline is 24 july", None),     # no year
        ("deadline is Friday", None),      # this week's or next week's?
        ("deadline is Monday", None),
        ("deadline is 24", None),          # bare number
        ("deadline is next week", None),   # a span, not a day
        ("deadline is end of july", None),
        ("no deadline mentioned here", None),
    ],
)
def test_detect_explicit_deadline(text, expected):
    """A deadline is only accepted when it pins a single date.

    "deadline is 20 August" used to be stored verbatim with no ISO form at
    all, so every downstream date comparison (urgency, instalment validation)
    silently skipped it -- and the client was never told the year was
    missing.
    """
    assert negotiation_service.detect_explicit_deadline(text) == expected


@pytest.mark.parametrize(
    "text,expected",
    [
        ("tomorrow", "24/07/2026"),
        ("due tomorrow morning", "24/07/2026"),
        ("today", "23/07/2026"),
        # A QUALIFIED weekday names one specific day.
        ("upcoming friday", "24/07/2026"),
        ("this monday", "27/07/2026"),
        ("next friday", "31/07/2026"),
        # A BARE weekday does not -- this week's or next week's?
        ("friday", None),
        ("monday", None),
        ("next week", None),
    ],
)
def test_relative_deadlines_resolve_only_when_unambiguous(text, expected):
    from datetime import date

    assert negotiation_service.detect_explicit_deadline(
        text, today=date(2026, 7, 23)  # a Thursday
    ) == expected


@pytest.mark.parametrize(
    "text,expected",
    [
        # A duration is exact once anchored to today, same as "tomorrow".
        ("10 days", "02/08/2026"),
        ("in 2 weeks", "06/08/2026"),
        ("within 3 months", "23/10/2026"),
        ("a week", "30/07/2026"),
        ("an hour", "23/07/2026"),
        ("24 hours", "24/07/2026"),
        # A duration mentioned alongside an already-complete written date
        # defers to the explicit date rather than reinterpreting it.
        ("deadline is 20/08/2026, roughly 10 days of work", "20/08/2026"),
    ],
)
def test_duration_deadlines_resolve_relative_to_today(text, expected):
    from datetime import date

    assert negotiation_service.detect_explicit_deadline(
        text, today=date(2026, 7, 23)  # a Thursday
    ) == expected


@pytest.mark.parametrize(
    "text",
    [
        "can you change the deadline",
        "actually can we push the deadline back",
        "I need to extend the deadline",
        "can we get a different deadline",
        "please move the deadline",
    ],
)
def test_detect_deadline_change_request_positive(text):
    assert negotiation_service.detect_deadline_change_request(text) is True


@pytest.mark.parametrize("text", ["my deadline is friday", "essay on pollution", "this is too much"])
def test_detect_deadline_change_request_negative(text):
    assert negotiation_service.detect_deadline_change_request(text) is False


@pytest.mark.parametrize(
    "text",
    ["what was the price again?", "how much was it?", "remind me the price", "price again?"],
)
def test_detect_price_recap_question_positive(text):
    assert negotiation_service.detect_price_recap_question(text) is True


# A bare, whole-message "what's the price" IS a recap by design (scenario-
# matrix "client asks the same price question repeatedly" -- the detector is
# only ever consulted once a quote already exists, see _PRICE_RECAP_RE's own
# comment); a price question that names NEW content is not.
@pytest.mark.parametrize(
    "text", ["what's the price for an essay on marketing", "stripe", "yes"]
)
def test_detect_price_recap_question_negative(text):
    assert negotiation_service.detect_price_recap_question(text) is False


@pytest.mark.parametrize(
    "text",
    [
        "when did you deliver this to me",  # the exact live-issue transcript
        "when will you deliver this",
        "when do you deliver",
    ],
)
def test_delivery_question_covers_did_and_other_modals(text):
    assert negotiation_service.detect_delivery_question(text) is True


def test_quote_is_unpriceable():
    assert negotiation_service.quote_is_unpriceable({"fallback": True}) is True
    assert negotiation_service.quote_is_unpriceable({"fallback": False}) is False
    assert negotiation_service.quote_is_unpriceable({}) is False
    assert negotiation_service.quote_is_unpriceable(None) is False


def test_effective_total_prefers_negotiated_price():
    conversation = Conversation(id=str(uuid.uuid4()), status="ACTIVE")
    conversation.last_quoted_price = {"extra1": 100.0, "break_even": 60.0}
    assert negotiation_service.effective_total(conversation) == 100.0
    conversation.negotiated_price = 72.5
    assert negotiation_service.effective_total(conversation) == 72.5


@pytest.mark.parametrize(
    "text, lacks_topic",
    [
        ("i have a task", True),
        ("i need help with an assignment", True),
        ("my deadline is next week", True),
        ("deadline is friday and that all", True),
        ("just make it 20 pages", True),
        ("business management", False),
        ("business management, deadline tomorrow", False),
        ("Marketing Assignment", False),
    ],
)
def test_task_text_lacks_topic(text, lacks_topic):
    assert support_pipeline._task_text_lacks_topic(text) is lacks_topic


def test_topic_only_message_merges_into_placeholder_task():
    """Live issue: an opening "i have a task" occupied ``pending_order_task``,
    and the next message carrying the real subject ("business management,
    deadline tomorrow") names no task-type NOUN -- so it was discarded, the
    quote ran on "i have a task", matched no pricing rule and escalated as
    unpriceable instead of quoting."""
    conversation = Conversation(id=str(uuid.uuid4()), status="ACTIVE")
    conversation.pending_order_task = "i have a task"
    support_pipeline._capture_task_from_deadline_message(
        conversation, "business management, deadline tomorrow"
    )
    assert "business management" in conversation.pending_order_task
    assert support_pipeline._task_text_is_quotable(conversation.pending_order_task)


def test_deadline_only_message_does_not_overwrite_real_task():
    """The guard the merge above must not weaken: a deadline-only reply is
    topicless too, so it stays out of the pricing text."""
    conversation = Conversation(id=str(uuid.uuid4()), status="ACTIVE")
    conversation.pending_order_task = "Business Management Assignment"
    support_pipeline._capture_task_from_deadline_message(
        conversation, "deadline is friday and that all"
    )
    assert conversation.pending_order_task == "Business Management Assignment"


@pytest.mark.parametrize(
    "text, is_answer",
    [
        # Real answers, in every shape clients actually use.
        ("24/07/2026", True),
        ("tomorrow", True),
        ("next friday", True),
        ("in 2 weeks", True),
        ("end of july", True),
        ("asap", True),
        ("24", True),  # bare number -> the "what does this refer to?" branch
        # Not about time at all -- these used to be STORED as the deadline and
        # the whole job priced against them.
        ("no that enough", False),
        ("show price", False),
        ("yes", False),
        ("business management report", False),
    ],
)
def test_looks_like_deadline_answer(text, is_answer):
    assert support_pipeline._looks_like_deadline_answer(text) is is_answer


@pytest.mark.asyncio
async def test_non_date_reply_to_deadline_question_is_never_stored_as_the_deadline(_crm_double):
    """Turnaround time is a real pricing input, so accepting "no that enough"
    as the deadline doesn't just look wrong -- it quotes the wrong number."""
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)
    conversation = await Conversation.get(conversation_id)
    conversation.pending_order_task = "business management assignment"
    await conversation.save()

    m1 = await _add_message(conversation_id, "show price")
    conversation = await Conversation.get(conversation_id)
    r1 = await support_pipeline.route_message(
        conversation=conversation, message=m1, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert "deadline" in r1.verbatim_reply.lower()

    m2 = await _add_message(conversation_id, "no that enough")
    conversation = await Conversation.get(conversation_id)
    r2 = await support_pipeline.route_message(
        conversation=conversation, message=m2, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert r2.extra_data.get("deadline_not_a_date") is True
    assert conversation.confirmed_deadline is None  # never stored
    assert conversation.last_quoted_price is None  # and never priced off it

    m3 = await _add_message(conversation_id, "24/07/2026")
    conversation = await Conversation.get(conversation_id)
    r3 = await support_pipeline.route_message(
        conversation=conversation, message=m3, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert conversation.confirmed_deadline == "24/07/2026"
    assert conversation.last_quoted_price is not None  # quotes once it's real


@pytest.mark.asyncio
async def test_classify_sales_reply_intent_degrades_to_unclear_without_ai_config():
    # No usable AI config -> never silently assumes agreement.
    intent = await negotiation_service.classify_sales_reply_intent("hmm not sure", ai_config=None)
    assert intent == negotiation_service.INTENT_UNCLEAR


def test_intent_enum_and_prompt_include_budget():
    """Budget is a first-class business event in the classifier -- semantic
    detection of a stated amount, not another phrase list."""
    assert negotiation_service.INTENT_BUDGET in negotiation_service._VALID_SALES_INTENTS
    prompt = negotiation_service._build_sales_intent_prompt("i pay 1000")
    assert '"budget"' in prompt


def _funnel_conversation(*, negotiated: float | None = None, stage: int = 1) -> Conversation:
    conversation = Conversation(id=str(uuid.uuid4()), status="ACTIVE")
    conversation.last_quoted_price = {"extra1": 100.0, "break_even": 60.0}
    conversation.negotiated_price = negotiated
    conversation.negotiation_stage = stage
    return conversation


def test_stated_budget_never_confirms_above_standing_offer():
    """The live transcript's endgame: the ladder already came down to 900 and
    the client said "i pay 1000" -- confirming 1000 would charge MORE than
    the bot's own standing offer. Accept the lower of the two."""
    conversation = _funnel_conversation(negotiated=70.0, stage=8)
    result = support_pipeline._handle_stated_budget(conversation, "i pay whatever", budget=90.0)
    assert result is not None
    assert result.extra_data["budget_accepted"] == 70.0
    assert conversation.negotiated_price == 70.0


def test_stated_budget_below_already_offered_floor_holds_at_break_even():
    """The floor was already offered and the number is still below it. The
    negotiation never transfers and never prices below break_even -- it holds
    firmly at break_even and asks the client to proceed there."""
    conversation = _funnel_conversation(negotiated=60.0, stage=12)
    result = support_pipeline._handle_stated_budget(conversation, "only have this", budget=40.0)
    assert result is not None
    assert result.extra_data.get("held_at_break_even") == 60.0
    assert conversation.negotiated_price == 60.0  # never below the floor
    assert "60" in result.verbatim_reply
    assert "consultant" not in result.verbatim_reply.lower()  # no human transfer


def test_stated_budget_first_lowball_still_counters_at_floor():
    conversation = _funnel_conversation()
    result = support_pipeline._handle_stated_budget(conversation, "my budget is 40")
    assert result is not None
    assert result.extra_data.get("budget_countered") == 40.0
    assert result.extra_data.get("counter_price") == 60.0
    assert conversation.negotiated_price == 60.0


@pytest.mark.asyncio
async def test_exhaustion_yields_to_candidate_budget_at_or_above_floor():
    """A number at/above the floor inside an objection-worded message is a
    candidate budget EVENT -- the keyword detectors can't tell "i pay 70"
    from "i can't pay this", so the exhaustion transfer must stand aside and
    let the budget path/classifier evaluate the amount."""
    conversation = _funnel_conversation(negotiated=60.0, stage=10)
    product = CustomerConfig(name="x", user_id="u", enabled=True)
    result = await support_pipeline._handle_negotiation_exhaustion(
        conversation,
        "that is too expensive, i will pay 70",
        customer_config=product,
        crm_client=None,
    )
    assert result is None


def test_intent_prompt_embeds_negotiation_context():
    """The classifier reasons WITH the negotiation state -- a reply is never
    classified in isolation (the whole point of the intent layer)."""
    prompt = negotiation_service._build_sales_intent_prompt(
        "hmm", context="- Negotiation stage: 3 of 13\n- Price currently on the table: AED 900"
    )
    assert "Negotiation stage: 3 of 13" in prompt
    assert "AED 900" in prompt
    # And degrades cleanly with no context at all.
    assert "hmm" in negotiation_service._build_sales_intent_prompt("hmm")


@pytest.mark.parametrize(
    "text, expected",
    [
        ("Thanks", "gratitude"),
        ("thank you!", "gratitude"),
        ("ok thanks", "gratitude"),
        ("no thanks", "closing"),
        ("that's all", "closing"),
        ("nothing else", "closing"),
        ("ok", None),  # a plain ack is NOT gratitude/closing
        ("thanks, but the deadline is wrong", None),  # real content wins
        ("no", None),  # bare "no" can answer anything -- leave it alone
    ],
)
def test_detect_gratitude_or_closing(text, expected):
    assert support_pipeline._detect_gratitude_or_closing(text) == expected


# ─── Full-flow integration tests ────────────────────────────────────────────


@pytest.fixture(autouse=True)
def _reset_mock_crm():
    mock_engine_room.reset()
    yield
    mock_engine_room.reset()


async def _seed_product(**overrides) -> CustomerConfig:
    user = await _make_user(f"stage-machine-user-{uuid.uuid4().hex[:8]}")
    product = CustomerConfig(name="Stage Machine Product", user_id=user.id, enabled=True, **overrides)
    await product.insert()
    return product


async def _make_conversation(*, customer_id: str | None = None, intake_done: bool = True) -> str:
    """``intake_done`` pre-satisfies the DSS Script S1/S2 gates (client type +
    information gathering), which now run ahead of every quote. Most tests in
    this file are about the stages AFTER intake -- the deadline gate, the
    negotiation ladder, payment -- so they establish that precondition rather
    than walking five intake questions before every assertion. Pass
    ``intake_done=False`` for a test whose subject IS the intake gate."""
    fields = dict(satisfied_intake_fields()) if intake_done else {}
    conversation = Conversation(
        id=str(uuid.uuid4()), product_id=customer_id, status="ACTIVE", **fields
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

    for mod in (escalation_service, support_pipeline, order_fulfillment_service):
        monkeypatch.setattr(mod, "CrmClient", _fake_crm_client)

    yield crm_http_client

    await crm_http_client.__aexit__(None, None, None)


class _UnpriceableQuoteCrmClient(CrmClient):
    """Duck-typed CrmClient whose /pricing/quote returns a fallback band --
    every other call still goes through the real mock ASGI transport."""

    async def get_pricing_quote(self, **kwargs):
        return {
            "extra1": 650.0, "extra2": 560.0, "fixed_cost": 480.0,
            "discount1": 420.0, "discount2": 390.0, "break_even": 340.0,
            "fallback": True,
        }


class _QuoteErrorCrmClient(CrmClient):
    """No pricing rule matches this task -- the genuinely unpriceable case."""

    async def get_pricing_quote(self, **kwargs):
        raise CrmClientError(
            "No pricing rule matches task", error_code="pricing_not_found", status_code=404
        )


class _QuoteUnreachableCrmClient(CrmClient):
    """Engine Room itself is down/timing out -- NOT an unpriceable task."""

    async def get_pricing_quote(self, **kwargs):
        raise CrmClientError("ReadTimeout", error_code="network_error")


# ─── S2: deadline hard gate ─────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_deadline_gate_blocks_quote_until_deadline_given(_crm_double):
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)

    m1 = await _add_message(conversation_id, "i have assignment on pollution in pakistan")
    conversation = await Conversation.get(conversation_id)
    r1 = await support_pipeline.route_message(
        conversation=conversation, message=m1, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert r1 is not None
    assert "deadline" in r1.verbatim_reply.lower()
    assert "$" not in r1.verbatim_reply  # never quotes a number before the deadline gate clears
    conversation = await Conversation.get(conversation_id)
    assert conversation.last_quoted_price is None
    assert conversation.confirmed_deadline is None
    assert conversation.pending_order_task is not None
    await _add_assistant_reply(conversation_id, r1.verbatim_reply)

    m2 = await _add_message(conversation_id, "24/07/2026")
    conversation = await Conversation.get(conversation_id)
    r2 = await support_pipeline.route_message(
        conversation=conversation, message=m2, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert r2 is not None
    assert "go ahead with this" in r2.verbatim_reply.lower()
    assert "$" in r2.verbatim_reply
    conversation = await Conversation.get(conversation_id)
    assert conversation.confirmed_deadline == "24/07/2026"
    assert conversation.last_quoted_price is not None


@pytest.mark.asyncio
async def test_task_and_explicit_deadline_in_one_message_quotes_immediately(_crm_double):
    """§4.1: task + explicit deadline in the SAME message -> no re-ask."""
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)

    message = await _add_message(conversation_id, "essay on climate change, due 24/07/2026")
    conversation = await Conversation.get(conversation_id)
    result = await support_pipeline.route_message(
        conversation=conversation, message=message, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert result is not None
    assert "go ahead with this" in result.verbatim_reply.lower()
    assert "$" in result.verbatim_reply
    conversation = await Conversation.get(conversation_id)
    assert conversation.confirmed_deadline is not None and "24/07/2026" in conversation.confirmed_deadline


@pytest.mark.asyncio
async def test_explicit_price_question_before_deadline_acknowledges_then_asks(_crm_double):
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)

    message = await _add_message(conversation_id, "how much for an essay?")
    conversation = await Conversation.get(conversation_id)
    result = await support_pipeline.route_message(
        conversation=conversation, message=message, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert result is not None
    assert "$" not in result.verbatim_reply
    assert "deadline" in result.verbatim_reply.lower()
    assert "help with pricing" in result.verbatim_reply.lower()


@pytest.mark.asyncio
async def test_deadline_dodge_twice_then_why_then_escalate(_crm_double):
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)

    m1 = await _add_message(conversation_id, "essay on pollution")
    conversation = await Conversation.get(conversation_id)
    r1 = await support_pipeline.route_message(
        conversation=conversation, message=m1, customer_config=product, ai_config=None
    )
    await conversation.save()
    await _add_assistant_reply(conversation_id, r1.verbatim_reply)

    # 1st dodge -- a question, not an answer.
    m2 = await _add_message(conversation_id, "why do you need that?")
    conversation = await Conversation.get(conversation_id)
    r2 = await support_pipeline.route_message(
        conversation=conversation, message=m2, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert r2 is not None and "deadline" in r2.verbatim_reply.lower()
    assert "accurately" not in r2.verbatim_reply.lower()
    await _add_assistant_reply(conversation_id, r2.verbatim_reply)

    # 2nd dodge -- the "why" reask.
    m3 = await _add_message(conversation_id, "not sure yet?")
    conversation = await Conversation.get(conversation_id)
    r3 = await support_pipeline.route_message(
        conversation=conversation, message=m3, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert r3 is not None and "accurately" in r3.verbatim_reply.lower()
    await _add_assistant_reply(conversation_id, r3.verbatim_reply)

    # 3rd dodge -- escalate.
    m4 = await _add_message(conversation_id, "still not sure?")
    conversation = await Conversation.get(conversation_id)
    r4 = await support_pipeline.route_message(
        conversation=conversation, message=m4, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert r4 is not None
    events = await EscalationEvent.find(EscalationEvent.conversation_id == conversation_id).to_list()
    assert len(events) == 1
    assert events[0].reason == support_pipeline.REASON_DEADLINE_NOT_PROVIDED

    # Conversation now stays silent.
    m5 = await _add_message(conversation_id, "hello?")
    conversation = await Conversation.get(conversation_id)
    r5 = await support_pipeline.route_message(
        conversation=conversation, message=m5, customer_config=product, ai_config=None
    )
    assert r5 is not None and r5.silent is True


# ─── S3: unpriceable task escalation ────────────────────────────────────────


@pytest.mark.asyncio
async def test_unpriceable_fallback_quote_escalates_not_quotes(_crm_double, monkeypatch):
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)
    conversation = await Conversation.get(conversation_id)
    conversation.confirmed_deadline = "24/07/2026"  # past the deadline gate already
    await conversation.save()

    monkeypatch.setattr(support_pipeline, "CrmClient", lambda *a, **kw: _UnpriceableQuoteCrmClient(http_client=_crm_double))

    message = await _add_message(conversation_id, "how much for a very obscure task nobody prices")
    conversation = await Conversation.get(conversation_id)
    result = await support_pipeline.route_message(
        conversation=conversation, message=message, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert result is not None
    assert "$" not in result.verbatim_reply
    conversation = await Conversation.get(conversation_id)
    assert conversation.last_quoted_price is None or conversation.payment_method is None
    events = await EscalationEvent.find(EscalationEvent.conversation_id == conversation_id).to_list()
    assert len(events) == 1
    assert events[0].reason == support_pipeline.REASON_TASK_NOT_PRICEABLE

    # Human releases -> resumes without inventing a price, task/deadline intact.
    await escalation_service.release_escalation(conversation_id=conversation_id)
    conversation = await Conversation.get(conversation_id)
    assert conversation.confirmed_deadline == "24/07/2026"


@pytest.mark.asyncio
async def test_unpriceable_quote_opt_out_flag_quotes_the_fallback_band(_crm_double, monkeypatch):
    """A product that explicitly opts out (demo mode) still quotes the
    fallback band instead of escalating."""
    product = await _seed_product(escalate_on_unpriceable_quote=False)
    conversation_id = await _make_conversation(customer_id=product.id)
    conversation = await Conversation.get(conversation_id)
    conversation.confirmed_deadline = "24/07/2026"
    await conversation.save()

    monkeypatch.setattr(support_pipeline, "CrmClient", lambda *a, **kw: _UnpriceableQuoteCrmClient(http_client=_crm_double))

    message = await _add_message(conversation_id, "how much for a very obscure task nobody prices")
    conversation = await Conversation.get(conversation_id)
    result = await support_pipeline.route_message(
        conversation=conversation, message=message, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert result is not None
    assert "$" in result.verbatim_reply
    events = await EscalationEvent.find(EscalationEvent.conversation_id == conversation_id).to_list()
    assert len(events) == 0


@pytest.mark.asyncio
async def test_quote_fetch_crm_error_escalates_not_llm(_crm_double, monkeypatch):
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)
    conversation = await Conversation.get(conversation_id)
    conversation.confirmed_deadline = "24/07/2026"
    await conversation.save()

    monkeypatch.setattr(support_pipeline, "CrmClient", lambda *a, **kw: _QuoteErrorCrmClient(http_client=_crm_double))

    message = await _add_message(conversation_id, "essay on pollution")
    conversation = await Conversation.get(conversation_id)
    result = await support_pipeline.route_message(
        conversation=conversation, message=message, customer_config=product, ai_config=None
    )
    assert result is not None  # never None -> never silently falls to the LLM
    assert "$" not in result.verbatim_reply
    events = await EscalationEvent.find(EscalationEvent.conversation_id == conversation_id).to_list()
    assert len(events) == 1
    assert events[0].reason == support_pipeline.REASON_TASK_NOT_PRICEABLE


@pytest.mark.asyncio
async def test_llm_classified_objection_advances_negotiation_ladder(_crm_double, monkeypatch):
    """§4.2: an objection in ANY wording advances one stage. A pushback the
    keyword detector misses is classified by the LLM; the label (never the
    script) comes from the model, the stage script comes from Engine Room."""
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)
    conversation = await Conversation.get(conversation_id)
    conversation.confirmed_deadline = "24/07/2026"
    await conversation.save()

    # Quote first.
    m1 = await _add_message(conversation_id, "essay on pollution")
    conversation = await Conversation.get(conversation_id)
    r1 = await support_pipeline.route_message(
        conversation=conversation, message=m1, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert "price" in r1.verbatim_reply.lower()
    # route_message never persists the assistant reply itself (that's
    # bot/engine.py's job) -- but the classifier fallback only runs when the
    # last persisted bot message asked to proceed, so simulate it.
    await Message(
        conversation_id=conversation_id, role="ASSISTANT", content=r1.verbatim_reply
    ).insert()

    captured_context: dict[str, str | None] = {}

    async def _fake_classify(message_text, *, ai_config, context=None):
        captured_context["context"] = context
        return negotiation_service.INTENT_OBJECTION

    monkeypatch.setattr(negotiation_service, "classify_sales_reply_intent", _fake_classify)

    # A pushback no keyword catches -> classified objection -> next stage script.
    m2 = await _add_message(conversation_id, "my parents will never agree to this")
    conversation = await Conversation.get(conversation_id)
    r2 = await support_pipeline.route_message(
        conversation=conversation, message=m2, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert r2 is not None
    assert r2.extra_data.get("objection_signal") == "llm-classified-objection"
    assert r2.extra_data.get("negotiation_stage") == 2
    conversation = await Conversation.get(conversation_id)
    assert conversation.negotiation_stage == 2
    # The classifier was given the negotiation context, not the bare message.
    assert captured_context["context"] is not None
    assert "Negotiation stage" in captured_context["context"]


@pytest.mark.asyncio
async def test_hardship_objection_mid_ladder_advances_instead_of_transferring(_crm_double):
    """The live transcript: "i am student i cannot afford this" at stage 2
    triggered an UNCONDITIONAL phrase-list transfer to a human. §4.2: an
    objection at any stage advances the ladder; a human is the fallback only
    once the ladder is out of room. ("cannot afford" is a keyword objection,
    so this exercises the fast path deterministically -- no LLM needed.)"""
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)
    conversation = await Conversation.get(conversation_id)
    conversation.confirmed_deadline = "24/07/2026"
    await conversation.save()

    m1 = await _add_message(conversation_id, "essay on pollution")
    conversation = await Conversation.get(conversation_id)
    r1 = await support_pipeline.route_message(
        conversation=conversation, message=m1, customer_config=product, ai_config=None
    )
    await conversation.save()
    await Message(conversation_id=conversation_id, role="ASSISTANT", content=r1.verbatim_reply).insert()

    m2 = await _add_message(conversation_id, "too expensive")
    conversation = await Conversation.get(conversation_id)
    r2 = await support_pipeline.route_message(
        conversation=conversation, message=m2, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert r2.extra_data.get("negotiation_stage") == 2
    await Message(conversation_id=conversation_id, role="ASSISTANT", content=r2.verbatim_reply).insert()

    m3 = await _add_message(conversation_id, "i am a student i cannot afford this")
    conversation = await Conversation.get(conversation_id)
    r3 = await support_pipeline.route_message(
        conversation=conversation, message=m3, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert r3 is not None
    assert "consultant" not in r3.verbatim_reply.lower()  # NOT transferred
    assert r3.extra_data.get("negotiation_stage") == 3  # ladder advanced
    events = await EscalationEvent.find(EscalationEvent.conversation_id == conversation_id).to_list()
    assert events == []


@pytest.mark.asyncio
async def test_objection_with_no_negotiation_room_left_holds_at_break_even(_crm_double, monkeypatch):
    """Business policy: negotiation NEVER transfers to a human. When the
    ladder is out of room (floor reached / terminal stage) and the client
    still objects, the bot holds firmly at break_even -- reinforce value,
    ask to proceed at the floor, never price lower, never escalate."""
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)
    conversation = await Conversation.get(conversation_id)
    conversation.confirmed_deadline = "24/07/2026"
    await conversation.save()

    m1 = await _add_message(conversation_id, "essay on pollution")
    conversation = await Conversation.get(conversation_id)
    r1 = await support_pipeline.route_message(
        conversation=conversation, message=m1, customer_config=product, ai_config=None
    )
    await conversation.save()
    await Message(conversation_id=conversation_id, role="ASSISTANT", content=r1.verbatim_reply).insert()

    # Mock quote: break_even=60. Put the negotiation at the floor and the
    # terminal stage -- the ladder has nothing left.
    conversation = await Conversation.get(conversation_id)
    conversation.negotiated_price = 60.0
    conversation.negotiation_stage = 13
    await conversation.save()

    async def _fake_classify(message_text, *, ai_config, context=None):
        return negotiation_service.INTENT_OBJECTION

    monkeypatch.setattr(negotiation_service, "classify_sales_reply_intent", _fake_classify)

    m2 = await _add_message(conversation_id, "that is still more than i can manage honestly")
    conversation = await Conversation.get(conversation_id)
    r2 = await support_pipeline.route_message(
        conversation=conversation, message=m2, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert r2 is not None
    assert r2.extra_data.get("held_at_break_even") == 60.0
    assert "consultant" not in r2.verbatim_reply.lower()  # never transferred
    conversation = await Conversation.get(conversation_id)
    assert conversation.negotiated_price == 60.0  # never priced below the floor
    assert conversation.payment_method is None  # stays in negotiation
    events = await EscalationEvent.find(EscalationEvent.conversation_id == conversation_id).to_list()
    assert events == []  # no human escalation


@pytest.mark.asyncio
async def test_pause_intent_acknowledges_without_burning_a_stage(_crm_double, monkeypatch):
    """"Let me ask my father" is neither an objection (don't spend a ladder
    stage on it) nor unclear (don't nag) -- acknowledge, keep the offer open,
    stay at the current stage."""
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)
    conversation = await Conversation.get(conversation_id)
    conversation.confirmed_deadline = "24/07/2026"
    await conversation.save()

    m1 = await _add_message(conversation_id, "essay on pollution")
    conversation = await Conversation.get(conversation_id)
    r1 = await support_pipeline.route_message(
        conversation=conversation, message=m1, customer_config=product, ai_config=None
    )
    await conversation.save()
    await Message(conversation_id=conversation_id, role="ASSISTANT", content=r1.verbatim_reply).insert()

    async def _fake_classify(message_text, *, ai_config, context=None):
        return negotiation_service.INTENT_PAUSE

    monkeypatch.setattr(negotiation_service, "classify_sales_reply_intent", _fake_classify)

    stage_before = (await Conversation.get(conversation_id)).negotiation_stage
    m2 = await _add_message(conversation_id, "i will speak with my family first")
    conversation = await Conversation.get(conversation_id)
    r2 = await support_pipeline.route_message(
        conversation=conversation, message=m2, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert r2 is not None
    assert r2.defer_to_llm is True
    assert r2.extra_data.get("negotiation_paused") is True
    conversation = await Conversation.get(conversation_id)
    assert conversation.negotiation_stage == stage_before  # no stage burned
    events = await EscalationEvent.find(EscalationEvent.conversation_id == conversation_id).to_list()
    assert events == []


@pytest.mark.asyncio
async def test_deadline_and_task_in_same_message_both_captured(_crm_double):
    """Live transcript: "can you help me with one of assignment" then
    "business management, words 2500, deadline is 28 july 2026" -- the
    opportunistic deadline capture stored the deadline but DISCARDED the task
    in the same message, so the eventual quote ran on the topicless
    placeholder and escalated as unpriceable."""
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)
    conversation = await Conversation.get(conversation_id)
    conversation.pending_order_task = "can you help me with one of assignment"
    await conversation.save()

    message = await _add_message(
        conversation_id, "business management, words 2500, deadline is 28 july 2026"
    )
    conversation = await Conversation.get(conversation_id)
    await support_pipeline.route_message(
        conversation=conversation, message=message, customer_config=product, ai_config=None
    )
    await conversation.save()

    conversation = await Conversation.get(conversation_id)
    assert conversation.confirmed_deadline is not None
    assert "business management" in (conversation.pending_order_task or "").lower()
    assert support_pipeline._task_text_is_quotable(conversation.pending_order_task)


@pytest.mark.asyncio
async def test_unmatched_topicless_task_with_type_word_asks_instead_of_escalating(
    _crm_double, monkeypatch
):
    """The clarify-once guard must key on a missing SUBJECT, not on task-type
    words: "can you help me with one of assignment" names a type but no
    subject, and used to bypass the guard straight into the pricing-team
    escalation -- three turns in a row."""
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)
    conversation = await Conversation.get(conversation_id)
    conversation.confirmed_deadline = "24/07/2026"
    conversation.pending_order_task = "can you help me with one of assignment"
    await conversation.save()

    monkeypatch.setattr(
        support_pipeline, "CrmClient", lambda *a, **kw: _QuoteErrorCrmClient(http_client=_crm_double)
    )

    message = await _add_message(conversation_id, "show me the price")
    conversation = await Conversation.get(conversation_id)
    result = await support_pipeline.route_message(
        conversation=conversation, message=message, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert result is not None
    assert result.extra_data.get("awaiting_task_description") is True
    assert "pricing team" not in result.verbatim_reply.lower()
    events = await EscalationEvent.find(EscalationEvent.conversation_id == conversation_id).to_list()
    assert events == []


@pytest.mark.asyncio
async def test_quote_fetch_transport_error_replies_unavailable_without_escalating(
    _crm_double, monkeypatch
):
    """Engine Room being down is not an unpriceable task. Telling a client
    with a perfectly ordinary assignment that "our pricing team will follow up
    shortly" is a promise nobody made, and it burned a human escalation on
    every backend hiccup. Still never falls through to the LLM."""
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)
    conversation = await Conversation.get(conversation_id)
    conversation.confirmed_deadline = "24/07/2026"
    await conversation.save()

    monkeypatch.setattr(
        support_pipeline, "CrmClient", lambda *a, **kw: _QuoteUnreachableCrmClient(http_client=_crm_double)
    )

    message = await _add_message(conversation_id, "essay on pollution")
    conversation = await Conversation.get(conversation_id)
    result = await support_pipeline.route_message(
        conversation=conversation, message=message, customer_config=product, ai_config=None
    )
    assert result is not None
    assert result.extra_data.get("pricing_unavailable") is True
    assert "pricing team" not in result.verbatim_reply.lower()
    events = await EscalationEvent.find(EscalationEvent.conversation_id == conversation_id).to_list()
    assert events == []


# ─── S4-S9: agreement, payment ordering, backward nav ──────────────────────


async def _quote_with_deadline(conversation_id: str, product: CustomerConfig, task_text: str) -> None:
    """Get a conversation straight to "quote given, awaiting agreement"."""
    m1 = await _add_message(conversation_id, f"{task_text}, due 24/07/2026")
    conversation = await Conversation.get(conversation_id)
    r1 = await support_pipeline.route_message(
        conversation=conversation, message=m1, customer_config=product, ai_config=None
    )
    await conversation.save()
    await _add_assistant_reply(conversation_id, r1.verbatim_reply)


@pytest.mark.asyncio
async def test_agree_without_objection_skips_negotiation(_crm_double):
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)
    await _quote_with_deadline(conversation_id, product, "essay on climate change")

    conversation = await Conversation.get(conversation_id)
    assert conversation.negotiation_stage == 1  # never negotiated

    message = await _add_message(conversation_id, "yes let's proceed")
    conversation = await Conversation.get(conversation_id)
    result = await support_pipeline.route_message(
        conversation=conversation, message=message, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert result is not None
    # S5/S11: agreement issues the default gateway's full-payment link
    # immediately -- no gateway question, no full-vs-instalment question.
    assert "payment link" in result.verbatim_reply.lower()
    assert negotiation_service.PAYMENT_METHOD_CHOICE_TEXT.lower() not in result.verbatim_reply.lower()
    conversation = await Conversation.get(conversation_id)
    assert conversation.negotiation_stage == 1  # S4 skipped entirely, S3 -> S5 -> S6
    assert conversation.payment_method == "stripe"  # the configured default
    assert conversation.payment_plan == "full"


@pytest.mark.asyncio
async def test_instalment_request_after_link_switches_to_a_schedule(_crm_double):
    """The reported transcript, updated for DSS Script S5/S11: quote ->
    delivery question (with "did", the regex gap) answered correctly ->
    agree -> the default gateway's FULL-payment link straight away (the bot
    no longer asks which gateway, nor full-vs-instalment) -> the client then
    ASKS for instalments, which is the only way an instalment plan is ever
    offered, and that request is honoured deterministically with a real
    schedule rather than falling through to the LLM."""
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)
    await _quote_with_deadline(conversation_id, product, "assignment on pollution in pakistan")

    conversation = await Conversation.get(conversation_id)
    q1 = await support_pipeline.route_message(
        conversation=conversation,
        message=await _add_message(conversation_id, "when did you deliver this to me"),
        customer_config=product,
        ai_config=None,
    )
    await conversation.save()
    assert q1 is not None
    assert "stripe" not in q1.verbatim_reply.lower()
    assert "24/07/2026" in q1.verbatim_reply
    conversation = await Conversation.get(conversation_id)
    assert conversation.payment_method is None  # never misread as agreement
    await _add_assistant_reply(conversation_id, q1.verbatim_reply)

    conversation = await Conversation.get(conversation_id)
    agree = await support_pipeline.route_message(
        conversation=conversation,
        message=await _add_message(conversation_id, "ok let's proceed"),
        customer_config=product,
        ai_config=None,
    )
    await conversation.save()
    assert agree is not None
    assert "payment link" in agree.verbatim_reply.lower()
    conversation = await Conversation.get(conversation_id)
    assert conversation.payment_method == "stripe"  # S5 default, never asked
    assert conversation.payment_plan == "full"  # S11 default, never asked
    await _add_assistant_reply(conversation_id, agree.verbatim_reply)

    conversation = await Conversation.get(conversation_id)
    plan_early = await support_pipeline.route_message(
        conversation=conversation,
        message=await _add_message(conversation_id, "i want to pay in installment"),
        customer_config=product,
        ai_config=None,
    )
    await conversation.save()
    assert plan_early is not None
    # S11: the request PROPOSES a schedule -- no clarifying question, and no
    # "full or instalment?" prompt (that question no longer exists).
    assert "didn't quite catch" not in plan_early.verbatim_reply.lower()
    assert "instalment" in plan_early.verbatim_reply.lower()
    assert plan_early.extra_data["instalment_proposed"]
    await _add_assistant_reply(conversation_id, plan_early.verbatim_reply)

    # Nothing reaches the CRM until the client confirms the dates.
    conversation = await Conversation.get(conversation_id)
    confirmed = await support_pipeline.route_message(
        conversation=conversation,
        message=await _add_message(conversation_id, "yes that works"),
        customer_config=product,
        ai_config=None,
    )
    await conversation.save()
    assert confirmed is not None
    assert "payment link" in confirmed.verbatim_reply.lower()
    conversation = await Conversation.get(conversation_id)
    assert conversation.payment_plan == "instalment"
    assert conversation.payment_method == "stripe"  # the configured default
    await _add_assistant_reply(conversation_id, confirmed.verbatim_reply)

    # Naming a DIFFERENT gateway afterwards regenerates on that gateway and
    # KEEPS the instalment plan (existing S8 business rule, unchanged).
    # "meezan" is the other one now that stripe is the configured default.
    conversation = await Conversation.get(conversation_id)
    gateway = await support_pipeline.route_message(
        conversation=conversation,
        message=await _add_message(conversation_id, "meezan"),
        customer_config=product,
        ai_config=None,
    )
    await conversation.save()
    assert gateway is not None
    assert "instalment" in gateway.verbatim_reply.lower()
    assert "payment link" in gateway.verbatim_reply.lower() or "http" in gateway.verbatim_reply.lower()
    conversation = await Conversation.get(conversation_id)
    assert conversation.payment_method == "meezan"
    assert conversation.payment_plan == "instalment"


@pytest.mark.asyncio
async def test_gateway_and_plan_named_together(_crm_double):
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)
    await _quote_with_deadline(conversation_id, product, "essay on climate change")

    conversation = await Conversation.get(conversation_id)
    await support_pipeline.route_message(
        conversation=conversation,
        message=await _add_message(conversation_id, "yes let's proceed"),
        customer_config=product,
        ai_config=None,
    )
    await conversation.save()

    conversation = await Conversation.get(conversation_id)
    proposal = await support_pipeline.route_message(
        conversation=conversation,
        message=await _add_message(conversation_id, "can I pay by stripe in instalments?"),
        customer_config=product,
        ai_config=None,
    )
    await conversation.save()
    assert proposal is not None
    # S11 proposes the dates first; the gateway named in the same message is
    # still honoured, it just isn't committed yet.
    assert proposal.extra_data.get("instalment_proposed")
    assert "full or" not in proposal.verbatim_reply.lower()

    conversation = await Conversation.get(conversation_id)
    result = await support_pipeline.route_message(
        conversation=conversation,
        message=await _add_message(conversation_id, "yes that works"),
        customer_config=product,
        ai_config=None,
    )
    await conversation.save()
    assert result is not None
    assert "payment link" in result.verbatim_reply.lower() or "http" in result.verbatim_reply.lower()
    conversation = await Conversation.get(conversation_id)
    assert conversation.payment_method == "stripe"
    assert conversation.payment_plan == "instalment"


@pytest.mark.asyncio
async def test_unparseable_replies_before_agreement_escalate(_crm_double):
    """§4.4 "never re-ask the same question more than twice -- escalate
    instead", at the state where a question is actually still open.

    This test used to exercise the GATEWAY re-ask ladder. That ladder is
    gone: DSS Script S5 sends the default gateway's link rather than asking
    which one, so there is no gateway question left to re-ask. The rule it
    protects still applies at the one place a question is genuinely
    outstanding after a quote -- "would you like to go ahead with this?" --
    so the test now covers that ladder instead of a removed one.
    """
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)
    await _quote_with_deadline(conversation_id, product, "essay on climate change")

    for _ in range(2):
        conversation = await Conversation.get(conversation_id)
        r = await support_pipeline.route_message(
            conversation=conversation,
            message=await _add_message(conversation_id, "asdkjashd"),
            customer_config=product,
            ai_config=None,
        )
        await conversation.save()
        assert r is not None
        assert "could you clarify" in r.verbatim_reply.lower()

    conversation = await Conversation.get(conversation_id)
    await support_pipeline.route_message(
        conversation=conversation,
        message=await _add_message(conversation_id, "asdkjashd"),
        customer_config=product,
        ai_config=None,
    )
    await conversation.save()
    events = await EscalationEvent.find(EscalationEvent.conversation_id == conversation_id).to_list()
    assert len(events) == 1
    assert events[0].reason == support_pipeline.REASON_UNCLASSIFIABLE_REPLY


@pytest.mark.asyncio
async def test_duplicate_plan_choice_is_idempotent_not_a_reask(_crm_double):
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)
    await _quote_with_deadline(conversation_id, product, "essay on climate change")

    conversation = await Conversation.get(conversation_id)
    await support_pipeline.route_message(
        conversation=conversation,
        message=await _add_message(conversation_id, "yes let's proceed"),
        customer_config=product,
        ai_config=None,
    )
    await conversation.save()

    conversation = await Conversation.get(conversation_id)
    await support_pipeline.route_message(
        conversation=conversation,
        message=await _add_message(conversation_id, "stripe, full payment"),
        customer_config=product,
        ai_config=None,
    )
    await conversation.save()

    conversation = await Conversation.get(conversation_id)
    result = await support_pipeline.route_message(
        conversation=conversation,
        message=await _add_message(conversation_id, "full payment please"),
        customer_config=product,
        ai_config=None,
    )
    await conversation.save()
    assert result is not None
    assert "didn't quite catch" not in result.verbatim_reply.lower()
    assert result.extra_data.get("duplicate_plan_choice") is True


@pytest.mark.asyncio
async def test_price_recap_question_answers_without_disturbing_state(_crm_double):
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)
    await _quote_with_deadline(conversation_id, product, "essay on climate change")

    conversation = await Conversation.get(conversation_id)
    before_payment_method = conversation.payment_method
    result = await support_pipeline.route_message(
        conversation=conversation,
        message=await _add_message(conversation_id, "what was the price again?"),
        customer_config=product,
        ai_config=None,
    )
    await conversation.save()
    assert result is not None
    assert "$" in result.verbatim_reply
    conversation = await Conversation.get(conversation_id)
    assert conversation.payment_method == before_payment_method  # untouched


@pytest.mark.asyncio
async def test_deadline_change_after_quote_invalidates_and_requotes(_crm_double):
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)
    await _quote_with_deadline(conversation_id, product, "essay on climate change")

    conversation = await Conversation.get(conversation_id)
    original_quote = conversation.last_quoted_price
    assert original_quote is not None

    result = await support_pipeline.route_message(
        conversation=conversation,
        message=await _add_message(conversation_id, "actually can you change the deadline to 30/08/2026"),
        customer_config=product,
        ai_config=None,
    )
    await conversation.save()
    assert result is not None
    assert "$" in result.verbatim_reply
    conversation = await Conversation.get(conversation_id)
    assert conversation.confirmed_deadline is not None and "30/08/2026" in conversation.confirmed_deadline
    assert conversation.payment_method is None
    assert conversation.negotiation_stage == 1


async def _drive_to_full_payment_link(conversation_id: str, product: CustomerConfig) -> None:
    """Quote -> agree -> gateway+plan in one message -> full-amount link
    issued (S8 terminal state)."""
    await _quote_with_deadline(conversation_id, product, "essay on climate change")
    for text in ("yes let's proceed", "stripe, full payment"):
        conversation = await Conversation.get(conversation_id)
        r = await support_pipeline.route_message(
            conversation=conversation,
            message=await _add_message(conversation_id, text),
            customer_config=product,
            ai_config=None,
        )
        await conversation.save()
        await _add_assistant_reply(conversation_id, r.verbatim_reply)


@pytest.mark.asyncio
async def test_plan_switch_after_link_regenerates_never_reuses_old_link(_crm_double):
    """The live transcript: full-amount link issued, client says "no i go
    with installment plan". The old link (and everything else built on the
    full-payment decision) must be invalidated and a genuinely NEW link
    issued for the FIRST INSTALMENT amount -- previously the switch text was
    misread as a negated mention, fell through to the LLM state-note path,
    and the client was re-served (and paid) the stale full-amount link."""
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)
    await _drive_to_full_payment_link(conversation_id, product)

    conversation = await Conversation.get(conversation_id)
    assert conversation.payment_plan == "full"
    old_link = conversation.payment_link
    full_amount = conversation.payment_link_amount
    assert old_link and full_amount

    result = await support_pipeline.route_message(
        conversation=conversation,
        message=await _add_message(conversation_id, "no i go with installment plan"),
        customer_config=product,
        ai_config=None,
    )
    await conversation.save()
    assert result is not None
    # Deterministic stage-machine reply, not an LLM defer that could re-serve
    # the stale link.
    assert result.defer_to_llm is False
    assert old_link not in result.verbatim_reply

    # S11: the switch PROPOSES the schedule; nothing is committed until the
    # client confirms the dates.
    assert result.extra_data.get("instalment_proposed")
    conversation = await Conversation.get(conversation_id)
    result = await support_pipeline.route_message(
        conversation=conversation,
        message=await _add_message(conversation_id, "yes that works"),
        customer_config=product,
        ai_config=None,
    )
    await conversation.save()
    assert result is not None
    assert old_link not in result.verbatim_reply
    assert result.extra_data.get("instalment_schedule")

    conversation = await Conversation.get(conversation_id)
    assert conversation.payment_plan == "instalment"
    assert conversation.payment_link is not None and conversation.payment_link != old_link
    # The new link is for the first instalment, not the old full total.
    assert conversation.payment_link_amount == pytest.approx(full_amount / 2)
    assert conversation.payment_plan_instalment_count == 2
    assert conversation.payment_plan_schedule is not None


@pytest.mark.asyncio
async def test_renewed_objection_after_link_clears_stale_payment_artifacts(_crm_double):
    """Reopening negotiation at S8 invalidates every payment artifact --
    previously only payment_method/payment_plan were cleared, so the old
    link stayed stored while the price was being renegotiated."""
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)
    await _drive_to_full_payment_link(conversation_id, product)

    conversation = await Conversation.get(conversation_id)
    assert conversation.payment_link is not None

    result = await support_pipeline.route_message(
        conversation=conversation,
        message=await _add_message(conversation_id, "wait, this is too expensive — any discount?"),
        customer_config=product,
        ai_config=None,
    )
    await conversation.save()
    assert result is not None

    conversation = await Conversation.get(conversation_id)
    assert conversation.payment_method is None
    assert conversation.payment_plan is None
    assert conversation.payment_link is None
    assert conversation.payment_link_amount is None
    assert conversation.payment_plan_schedule is None
    assert conversation.instalment_plan_id is None


@pytest.mark.asyncio
async def test_deadline_change_after_link_clears_stale_payment_artifacts(_crm_double):
    """A changed deadline invalidates everything priced on it, including an
    already-issued link/schedule -- the hand-maintained reset list here used
    to miss the payment link and the instalment plan id entirely."""
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)
    await _drive_to_full_payment_link(conversation_id, product)

    conversation = await Conversation.get(conversation_id)
    assert conversation.payment_link is not None

    result = await support_pipeline.route_message(
        conversation=conversation,
        message=await _add_message(conversation_id, "actually can you change the deadline to 30/08/2026"),
        customer_config=product,
        ai_config=None,
    )
    await conversation.save()
    assert result is not None

    conversation = await Conversation.get(conversation_id)
    assert conversation.confirmed_deadline is not None and "30/08/2026" in conversation.confirmed_deadline
    assert conversation.payment_link is None
    assert conversation.payment_link_amount is None
    assert conversation.payment_plan_schedule is None
    assert conversation.instalment_plan_id is None
    assert conversation.payment_method is None
    assert conversation.payment_plan is None
    # Re-quoted fresh for the new deadline.
    assert conversation.last_quoted_price is not None


@pytest.mark.asyncio
async def test_unclear_reply_asks_clarifying_question_never_assumes_agreement(_crm_double):
    """No ai_config -> the LLM classifier degrades to UNCLEAR -- must ask,
    never silently assume agreement (the deleted optimistic catch-all)."""
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)
    await _quote_with_deadline(conversation_id, product, "essay on climate change")

    conversation = await Conversation.get(conversation_id)
    result = await support_pipeline.route_message(
        conversation=conversation,
        message=await _add_message(conversation_id, "hmm interesting weather today"),
        customer_config=product,
        ai_config=None,
    )
    await conversation.save()
    assert result is not None
    assert "stripe" not in result.verbatim_reply.lower()
    conversation = await Conversation.get(conversation_id)
    assert conversation.payment_method is None  # never assumed agreement


@pytest.mark.asyncio
async def test_effective_total_flows_into_order_price(_crm_double):
    """order_fulfillment_service must charge the negotiated/effective
    price, not the plain opening quote (the bug this fix closed)."""
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)
    await _quote_with_deadline(conversation_id, product, "essay on climate change")

    conversation = await Conversation.get(conversation_id)
    conversation.negotiated_price = 42.0  # simulate a negotiated discount
    conversation.payment_method = "stripe"
    conversation.payment_plan = "full"
    await conversation.save()

    order = await order_fulfillment_service.confirm_payment_and_create_order(
        conversation=conversation, product_id=product.id
    )
    assert order.get("order_id")
    conversation = await Conversation.get(conversation_id)
    assert conversation.confirmed_order_snapshot["price"] == 42.0
    assert conversation.payment_confirmed_at is not None


# ─── Budget as a business event (event-driven negotiation) ──────────────────


@pytest.mark.asyncio
async def test_llm_classified_budget_mid_ladder_is_evaluated_not_objected(_crm_double, monkeypatch):
    """"i pay 75" matches no budget-phrase regex -- the classifier labels it
    a budget statement, code extracts the number deterministically, and the
    same break_even evaluation as the fast path accepts it. Previously the
    wording word-matched an objection and the ladder kept discounting."""
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)
    await _quote_with_deadline(conversation_id, product, "essay on climate change")
    conversation = await Conversation.get(conversation_id)
    r1_text = "For this, the price would be $100.00. Would you like to go ahead with this?"
    await Message(conversation_id=conversation_id, role="ASSISTANT", content=r1_text).insert()

    async def _fake_classify(message_text, *, ai_config, context=None):
        return negotiation_service.INTENT_BUDGET

    monkeypatch.setattr(negotiation_service, "classify_sales_reply_intent", _fake_classify)

    m = await _add_message(conversation_id, "i pay 75")
    conversation = await Conversation.get(conversation_id)
    result = await support_pipeline.route_message(
        conversation=conversation, message=m, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert result is not None
    assert result.extra_data.get("budget_accepted") == 75.0
    assert "work with that" in result.verbatim_reply.lower()
    conversation = await Conversation.get(conversation_id)
    assert conversation.negotiated_price == 75.0
    # S4 stage 12: "I can work with that. Let me confirm [client budget] and
    # proceed with the payment link." -- an accepted budget goes straight to a
    # link on the default gateway (S5), so payment_method is resolved rather
    # than parked on the old "pending" sentinel, and no question is asked.
    assert conversation.payment_method == "stripe"  # the configured default
    assert conversation.payment_plan == "full"
    assert "payment link" in result.verbatim_reply.lower()
    events = await EscalationEvent.find(EscalationEvent.conversation_id == conversation_id).to_list()
    assert events == []


@pytest.mark.asyncio
async def test_numbered_offer_at_floor_confirms_standing_offer_not_transfer(_crm_double, monkeypatch):
    """The live transcript endgame: ladder already at the floor (offer 60),
    client insists "no i say i pay 70". That is money the bot can accept --
    it must confirm the STANDING offer (60, never the client's higher 70)
    instead of transferring to a human as "still objecting"."""
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)
    await _quote_with_deadline(conversation_id, product, "essay on climate change")
    conversation = await Conversation.get(conversation_id)
    conversation.negotiated_price = 60.0  # == mock break_even -> out of room
    conversation.negotiation_stage = 10
    await conversation.save()

    async def _fake_classify(message_text, *, ai_config, context=None):
        return negotiation_service.INTENT_BUDGET

    monkeypatch.setattr(negotiation_service, "classify_sales_reply_intent", _fake_classify)

    m = await _add_message(conversation_id, "no i say i pay 70")
    conversation = await Conversation.get(conversation_id)
    result = await support_pipeline.route_message(
        conversation=conversation, message=m, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert result is not None
    assert result.extra_data.get("budget_accepted") == 60.0
    conversation = await Conversation.get(conversation_id)
    assert conversation.negotiated_price == 60.0
    # S4 stage 12: "I can work with that. Let me confirm [client budget] and
    # proceed with the payment link." -- an accepted budget goes straight to a
    # link on the default gateway (S5), so payment_method is resolved rather
    # than parked on the old "pending" sentinel, and no question is asked.
    assert conversation.payment_method == "stripe"  # the configured default
    assert conversation.payment_plan == "full"
    assert "payment link" in result.verbatim_reply.lower()
    events = await EscalationEvent.find(EscalationEvent.conversation_id == conversation_id).to_list()
    assert events == []  # never handed to a human


@pytest.mark.asyncio
async def test_llm_classified_budget_below_offered_floor_holds_never_transfers(_crm_double, monkeypatch):
    """Budget below a floor that was ALREADY offered: hold firmly at
    break_even and keep negotiating there -- never counter lower, never loop
    the ladder, and (business policy) never transfer to a human."""
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)
    await _quote_with_deadline(conversation_id, product, "essay on climate change")
    conversation = await Conversation.get(conversation_id)
    conversation.negotiated_price = 60.0  # floor already offered
    conversation.negotiation_stage = 12
    await conversation.save()

    async def _fake_classify(message_text, *, ai_config, context=None):
        return negotiation_service.INTENT_BUDGET

    monkeypatch.setattr(negotiation_service, "classify_sales_reply_intent", _fake_classify)

    m = await _add_message(conversation_id, "40 is everything i have")
    conversation = await Conversation.get(conversation_id)
    result = await support_pipeline.route_message(
        conversation=conversation, message=m, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert result is not None
    assert result.extra_data.get("held_at_break_even") == 60.0
    assert "consultant" not in result.verbatim_reply.lower()
    conversation = await Conversation.get(conversation_id)
    assert conversation.negotiated_price == 60.0  # never below the floor
    events = await EscalationEvent.find(EscalationEvent.conversation_id == conversation_id).to_list()
    assert events == []  # no human escalation


@pytest.mark.asyncio
async def test_hold_then_agree_proceeds_to_payment_at_break_even(_crm_double, monkeypatch):
    """The natural conclusion after a hold: the client accepts the floor, and
    the bot proceeds to payment at break_even (never a re-ask, never a lower
    price)."""
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)
    await _quote_with_deadline(conversation_id, product, "essay on climate change")
    conversation = await Conversation.get(conversation_id)
    conversation.negotiated_price = 60.0
    conversation.negotiation_stage = 12
    await conversation.save()

    async def _fake_classify(message_text, *, ai_config, context=None):
        return negotiation_service.INTENT_BUDGET

    monkeypatch.setattr(negotiation_service, "classify_sales_reply_intent", _fake_classify)

    conversation = await Conversation.get(conversation_id)
    hold = await support_pipeline.route_message(
        conversation=conversation,
        message=await _add_message(conversation_id, "come on can you do 40"),
        customer_config=product, ai_config=None,
    )
    await conversation.save()
    assert hold.extra_data.get("held_at_break_even") == 60.0
    await _add_assistant_reply(conversation_id, hold.verbatim_reply)

    conversation = await Conversation.get(conversation_id)
    agree = await support_pipeline.route_message(
        conversation=conversation,
        message=await _add_message(conversation_id, "ok fine let's do it"),
        customer_config=product, ai_config=None,
    )
    await conversation.save()
    assert agree is not None
    # Agreeing at the held break-even price issues the link directly (S5) --
    # the gateway question this used to assert no longer exists.
    assert "payment link" in agree.verbatim_reply.lower()
    assert "$60.00" in agree.verbatim_reply
    conversation = await Conversation.get(conversation_id)
    assert conversation.payment_method == "stripe"  # the configured default
    assert conversation.negotiated_price == 60.0  # proceeds at the floor


# ─── S3 resumption: the funnel must not stall with everything captured ─────


@pytest.mark.asyncio
async def test_front_loaded_opening_still_gets_a_quote_after_the_s1_question(_crm_double):
    """Live transcript. The client opened with EVERYTHING in one message --
    name, university, degree, nationality, referral, task and deadline --
    and the bot replied with the S1 question ("have you ordered before?").
    Every fact was captured correctly, but the quote block only fires on a
    message that itself carries a task/price signal, and S1 had consumed the
    only turn that did. The client's following replies carried no such signal
    of their own, so the funnel stalled: task on file, deadline on file,
    intake complete, and no price ever offered for the rest of the
    conversation.

    The client's second message here is deliberately an objection with no
    price on the table -- the exact shape that used to fall through to a
    generic LLM reply.
    """
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id, intake_done=False)

    m1 = await _add_message(
        conversation_id,
        "Hi, I'm Ahmed from the University of Leicester, doing a BSc, I'm "
        "Emirati. My friend referred me. I need a Business Management "
        "Assignment by 20 August 2026.",
    )
    conversation = await Conversation.get(conversation_id)
    r1 = await support_pipeline.route_message(
        conversation=conversation, message=m1, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert r1 is not None
    assert "order with us before" in r1.verbatim_reply.lower()  # S1
    await _add_assistant_reply(conversation_id, r1.verbatim_reply)

    # Everything in that one sentence was captured despite S1 returning early.
    conversation = await Conversation.get(conversation_id)
    assert conversation.client_name == "Ahmed"
    assert conversation.confirmed_deadline == "20/08/2026"  # normalised
    assert conversation.pending_order_task is not None
    assert conversation.last_quoted_price is None  # no price yet

    m2 = await _add_message(conversation_id, "no")
    conversation = await Conversation.get(conversation_id)
    r2 = await support_pipeline.route_message(
        conversation=conversation, message=m2, customer_config=product, ai_config=None
    )
    await conversation.save()
    assert r2 is not None
    await _add_assistant_reply(conversation_id, r2.verbatim_reply)

    # Whatever the remaining gates ask for, a quote must arrive without the
    # client having to re-state the task they already gave. Drive a couple of
    # neutral turns and require a price by the end of them.
    conversation = await Conversation.get(conversation_id)
    quoted = r2.extra_data.get("quoted_amount") is not None
    for filler in ("that's too expensive", "hmm"):
        if quoted:
            break
        r = await support_pipeline.route_message(
            conversation=conversation,
            message=await _add_message(conversation_id, filler),
            customer_config=product, ai_config=None,
        )
        await conversation.save()
        if r is not None:
            await _add_assistant_reply(conversation_id, r.verbatim_reply)
            quoted = r.extra_data.get("quoted_amount") is not None
        conversation = await Conversation.get(conversation_id)

    assert quoted, "the funnel stalled -- task and deadline on file, no price ever offered"
    assert conversation.last_quoted_price is not None


@pytest.mark.asyncio
async def test_resumption_never_prices_a_topicless_placeholder(_crm_double):
    """The guard on the resumption above. "I have another task" names no
    subject, so it must not be sent to the pricing lookup just because a
    deadline happens to be on file -- that would quote a client for a task
    nobody has described yet."""
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)
    conversation = await Conversation.get(conversation_id)
    conversation.confirmed_deadline = "24/07/2026"
    conversation.pending_order_task = "i have another task"
    await conversation.save()

    result = await support_pipeline.route_message(
        conversation=conversation,
        message=await _add_message(conversation_id, "hmm ok"),
        customer_config=product, ai_config=None,
    )
    await conversation.save()

    conversation = await Conversation.get(conversation_id)
    assert conversation.last_quoted_price is None
    if result is not None:
        assert result.extra_data.get("quoted_amount") is None


@pytest.mark.asyncio
async def test_topicless_placeholder_is_upgraded_by_the_real_description(_crm_double):
    """The other half of the guard above. "I have another task" is stored
    verbatim as a placeholder, and the last-resort capture only writes into an
    EMPTY field -- so the message that finally names the work used to be
    dropped and the pricing lookup ran on the placeholder forever. The
    placeholder is merged with the real description, and the quote follows."""
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id)
    conversation = await Conversation.get(conversation_id)
    conversation.confirmed_deadline = "24/07/2026"
    conversation.pending_order_task = "i have another task"
    await conversation.save()

    result = await support_pipeline.route_message(
        conversation=conversation,
        message=await _add_message(
            conversation_id, "it's a business management report on supply chains"
        ),
        customer_config=product, ai_config=None,
    )
    await conversation.save()

    conversation = await Conversation.get(conversation_id)
    assert "supply chains" in (conversation.pending_order_task or "")
    assert "another task" in (conversation.pending_order_task or "")  # merged, not replaced
    assert result is not None
    assert result.extra_data.get("quoted_amount") is not None
