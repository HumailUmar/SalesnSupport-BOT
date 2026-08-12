"""Phase 9 — Reply-Pipeline Assembly + Platform-Standards Completion.

Covers `PROMPTS.md`'s Phase 9 Test Prompt: wire mode detection, order
identification, the Question Bank, and escalation into a live
`bot/engine.py::process_message` call and assert the reply comes back
verbatim from the matched service (never LLM-composed); wire a sales-mode
price objection to Engine Room's negotiation endpoint and assert the
returned `script_text` is relayed verbatim and `negotiation_stage` persists;
exercise quote-validity caching, priority marking, grade classification,
placeholder resolution, app-credentials delivery (immediate/retry-then-
succeed/retry-then-escalate), the new `POST /api/bot/message/send`
endpoint, vision content-block building, and session-timeout reset
behavior. Also proves two-product isolation for the new pieces.

No live LLM call is made anywhere in this file -- every forced-reply path
short-circuits `bot/engine.py::process_message` before it ever reaches
`create_provider`/`provider.stream_chat` (confirmed by construction: the
routing call happens before the LLM branch, and `create_provider` raises
`ValueError` for the intentionally-bogus provider string used below, so any
regression that let the LLM path run would surface as an error string in
the yielded output rather than the expected verbatim text). Question Bank
matching uses the same paraphrase fixtures as Phase 5/8
(`tests.test_phase5_question_bank`) against the deterministic lexical
fallback matcher (`ai_config=None`), keeping this suite offline and fast
like every other phase's tests.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio

from app.bot.engine import process_message
from app.bot.vision_content import build_multimodal_content, extract_image_urls
from app.channels.whatsapp_adapter import WhatsAppAdapter
from app.mongo.documents.ai_config import AIConfig
from app.mongo.documents.channel import Channel
from app.mongo.documents.conversation import Conversation
from app.mongo.documents.customer import CustomerConfig
from app.mongo.documents.escalation_event import EscalationEvent
from app.mongo.documents.message import Message
from app.services import (
    app_credentials_service,
    channel_dispatch,
    escalation_service,
    grade_service,
    memory_service,
    negotiation_service,
    priority_marking,
    question_bank_service as qbs,
    support_pipeline,
)
from app.services.crm_client import CrmClient
from app.services.order_placeholders import resolve_placeholders
from tests.conftest import _make_user, engine_room_headers
from tests.mocks import engine_room as mock_engine_room
from tests.test_phase5_question_bank import PARAPHRASES, SCENARIOS_BY_NUMBER

BOGUS_PROVIDER = "does-not-exist-provider"


@pytest.fixture(autouse=True)
def _reset_mock_crm():
    mock_engine_room.reset()
    yield
    mock_engine_room.reset()


async def _seed_product(**overrides) -> CustomerConfig:
    user = await _make_user(f"phase9-user-{uuid.uuid4().hex[:8]}")
    product = CustomerConfig(
        name="Phase 9 Product",
        user_id=user.id,
        enabled=True,
        debounce_window_seconds=0,
        **overrides,
    )
    await product.insert()
    return product


async def _seed_question_bank(product_id: str) -> None:
    await qbs.seed_default_scenarios(product_id)


async def _make_conversation(*, customer_id: str | None = None, visitor_id: str | None = None) -> str:
    conversation = Conversation(
        id=str(uuid.uuid4()), product_id=customer_id, client_id=visitor_id, status="ACTIVE"
    )
    await conversation.insert()
    return conversation.id


async def _make_ai_config(user_id: str, *, provider: str = BOGUS_PROVIDER) -> AIConfig:
    ai_config = AIConfig(
        user_id=user_id,
        name="Phase 9 Test Config",
        provider=provider,
        model="test-model",
        api_key="sk-test-placeholder",
    )
    await ai_config.insert()
    return ai_config


async def _add_message(conversation_id: str, content: str, *, role: str = "USER") -> Message:
    message = Message(conversation_id=conversation_id, role=role, content=content)
    await message.insert()
    return message


# ─── grade_service.classify_grade (pure) ─────────────────────────────────


def test_classify_grade_failure_and_low_and_pass():
    assert grade_service.classify_grade(30, failure_threshold=40, low_threshold=60) == "failure"
    assert grade_service.classify_grade(50, failure_threshold=40, low_threshold=60) == "low"
    assert grade_service.classify_grade(80, failure_threshold=40, low_threshold=60) == "pass"


def test_classify_grade_no_thresholds_configured():
    assert grade_service.classify_grade(30, failure_threshold=None, low_threshold=None) is None


def test_classify_grade_no_grade():
    assert grade_service.classify_grade(None, failure_threshold=40, low_threshold=60) is None


# ─── order_placeholders.resolve_placeholders (pure) ──────────────────────


def test_resolve_placeholders_with_order_data():
    text = "Your file is due on [Order Deadline Date]; revised copy by [Revised Deadline Date]."
    order = {"deadline_date": "2026-08-01", "revised_deadline_date": "2026-08-10"}
    resolved = resolve_placeholders(text, order=order)
    assert resolved == "Your file is due on 2026-08-01; revised copy by 2026-08-10."


def test_resolve_placeholders_leaves_unknown_tokens_unresolved():
    text = "Status: [Order Status], grade: [Grade Status]."
    resolved = resolve_placeholders(text, order=None, grade_status=None)
    assert resolved == text  # nothing to resolve against -> untouched


def test_resolve_placeholders_grade_status_token():
    resolved = resolve_placeholders("Your result: [Grade Status].", order=None, grade_status="low")
    assert resolved == "Your result: low."


# ─── priority_marking.detect_priority_request (pure) ─────────────────────


def test_detect_priority_request_matches_keyword():
    assert priority_marking.detect_priority_request("Please treat this as urgent") == "urgent"
    assert priority_marking.detect_priority_request("Just checking in") is None


# ─── negotiation_service.detect_price_objection (pure) ───────────────────


def test_detect_price_objection():
    assert negotiation_service.detect_price_objection("This is too expensive for me") == "too expensive"
    assert negotiation_service.detect_price_objection("Sounds great, let's proceed") is None


# ─── vision_content (pure) ────────────────────────────────────────────────


def test_extract_image_urls_filters_to_images_only():
    extra_data = {
        "attachments": [
            {"mime": "image/png", "url": "https://x/1.png"},
            {"mime": "application/pdf", "url": "https://x/1.pdf"},
            {"mime": "image/jpeg", "url": "https://x/2.jpg"},
        ]
    }
    assert extract_image_urls(extra_data) == ["https://x/1.png", "https://x/2.jpg"]


def test_extract_image_urls_empty_when_no_attachments():
    assert extract_image_urls(None) == []
    assert extract_image_urls({"attachments": []}) == []


def test_build_multimodal_content_no_images_returns_plain_text():
    assert build_multimodal_content("openai", "hello", []) == "hello"


def test_build_multimodal_content_openai_shape():
    blocks = build_multimodal_content("openai", "describe this", ["https://x/1.png"])
    assert blocks == [
        {"type": "text", "text": "describe this"},
        {"type": "image_url", "image_url": {"url": "https://x/1.png"}},
    ]


def test_build_multimodal_content_anthropic_shape():
    blocks = build_multimodal_content("anthropic", "describe this", ["https://x/1.png"])
    assert blocks == [
        {"type": "text", "text": "describe this"},
        {"type": "image", "source": {"type": "url", "url": "https://x/1.png"}},
    ]


# ─── memory_service.is_session_expired (pure) ────────────────────────────


def test_is_session_expired_true_when_stale():
    conversation = Conversation(last_activity_at=datetime.now(timezone.utc) - timedelta(hours=48))
    assert memory_service.is_session_expired(conversation, session_timeout_hours=24) is True


def test_is_session_expired_false_when_recent():
    conversation = Conversation(last_activity_at=datetime.now(timezone.utc) - timedelta(hours=1))
    assert memory_service.is_session_expired(conversation, session_timeout_hours=24) is False


def test_is_session_expired_disabled_when_zero():
    conversation = Conversation(last_activity_at=datetime.now(timezone.utc) - timedelta(days=30))
    assert memory_service.is_session_expired(conversation, session_timeout_hours=0) is False


# ─── crm_client.get_app_credentials + mock endpoint ──────────────────────


@pytest.mark.asyncio
async def test_crm_client_get_app_credentials():
    mock_engine_room.register_app_credentials(
        "client-creds-1", username="stu123", password="pw123", app_link="https://app.example.com"
    )
    async with mock_engine_room.build_async_client() as http_client:
        crm = CrmClient(http_client=http_client)
        creds = await crm.get_app_credentials("client-creds-1")
    assert creds == {
        "username": "stu123",
        "password": "pw123",
        "app_link": "https://app.example.com",
    }


@pytest.mark.asyncio
async def test_crm_client_get_app_credentials_fails_open_when_missing():
    async with mock_engine_room.build_async_client() as http_client:
        crm = CrmClient(http_client=http_client)
        creds = await crm.get_app_credentials("no-such-client")
    assert creds == {}


# ─── app_credentials_service.deliver_app_credentials ─────────────────────


@pytest_asyncio.fixture
async def _crm_double(monkeypatch):
    """Wire every module that constructs a bare `CrmClient()` in Phase 9's
    services to the in-process mock server, mirroring Phase 7/8's own
    `_pipeline_doubles` fixture pattern."""
    crm_http_client = mock_engine_room.build_async_client()
    await crm_http_client.__aenter__()

    def _fake_crm_client(*args, **kwargs):
        return CrmClient(http_client=crm_http_client)

    for mod in (escalation_service, app_credentials_service, priority_marking, support_pipeline):
        monkeypatch.setattr(mod, "CrmClient", _fake_crm_client)

    yield crm_http_client

    await crm_http_client.__aexit__(None, None, None)


@pytest.mark.asyncio
async def test_deliver_app_credentials_succeeds_on_first_try(_crm_double, monkeypatch):
    sent: list[tuple] = []

    async def fake_send_reply(self, cfg, sid, text):
        sent.append((sid, text))

    monkeypatch.setattr(WhatsAppAdapter, "send_reply", fake_send_reply)

    product = await _seed_product()
    channel = await _make_whatsapp_channel(product)
    conversation_id = await _make_conversation(customer_id=product.id, visitor_id="15559990001")
    await _link_conversation_channel(conversation_id, channel.id)

    mock_engine_room.register_app_credentials(
        "client-immediate", username="u1", password="p1", app_link="https://app.example.com"
    )

    conversation = await Conversation.get(conversation_id)
    delivered = await app_credentials_service.deliver_app_credentials(
        conversation=conversation, client_id="client-immediate", order_id="ORD-1"
    )

    assert delivered is True
    # DSS Script S6's app-handover wording, verbatim, once the link and both
    # credentials are known (`G6`). The older line-per-field format survives
    # only as the degraded path for a partial credential response.
    assert sent == [(
        "15559990001",
        "Your Order ID is ORD-1. Your order is confirmed. Download our app here: "
        "https://app.example.com — Your login: Username: u1 | Password: p1. "
        "You can track your order status directly from the app.",
    )]


@pytest.mark.asyncio
async def test_deliver_app_credentials_retries_then_succeeds(_crm_double, monkeypatch):
    sent: list[tuple] = []

    async def fake_send_reply(self, cfg, sid, text):
        sent.append((sid, text))

    monkeypatch.setattr(WhatsAppAdapter, "send_reply", fake_send_reply)

    product = await _seed_product()
    channel = await _make_whatsapp_channel(product)
    conversation_id = await _make_conversation(customer_id=product.id, visitor_id="15559990002")
    await _link_conversation_channel(conversation_id, channel.id)

    mock_engine_room.register_app_credentials(
        "client-retry-succeed", username="u2", password="p2"
    )
    mock_engine_room.fail_next_credentials_lookup("client-retry-succeed", times=2)

    conversation = await Conversation.get(conversation_id)
    delivered = await app_credentials_service.deliver_app_credentials(
        conversation=conversation,
        client_id="client-retry-succeed",
        order_id="ORD-2",
        retry_delay_seconds=0.01,
        max_retries=5,
    )

    assert delivered is False  # not delivered on the synchronous first try
    pending = list(app_credentials_service._background_tasks)
    await asyncio.gather(*pending)

    assert len(sent) == 1
    assert sent[0][0] == "15559990002"
    assert "u2" in sent[0][1]


@pytest.mark.asyncio
async def test_deliver_app_credentials_retries_then_escalates(_crm_double, monkeypatch):
    async def fake_send_reply(self, cfg, sid, text):
        return None

    monkeypatch.setattr(WhatsAppAdapter, "send_reply", fake_send_reply)

    product = await _seed_product()
    channel = await _make_whatsapp_channel(product)
    conversation_id = await _make_conversation(customer_id=product.id, visitor_id="15559990003")
    await _link_conversation_channel(conversation_id, channel.id)

    # Never register credentials -> every lookup returns {}.

    conversation = await Conversation.get(conversation_id)
    delivered = await app_credentials_service.deliver_app_credentials(
        conversation=conversation,
        client_id="client-never-ready",
        order_id="ORD-3",
        product_id=product.id,
        retry_delay_seconds=0.01,
        max_retries=2,
    )

    assert delivered is False
    pending = list(app_credentials_service._background_tasks)
    await asyncio.gather(*pending)

    events = await EscalationEvent.find(EscalationEvent.conversation_id == conversation_id).to_list()
    assert len(events) == 1
    assert events[0].reason == app_credentials_service.REASON_CREDENTIALS_UNAVAILABLE


async def _make_whatsapp_channel(product: CustomerConfig) -> Channel:
    channel = Channel(
        user_id=product.user_id,
        name="Phase 9 WhatsApp Channel",
        channel_type="whatsapp",
        enabled=True,
        config={
            "customer_id": product.id,
            "phone_number_id": "1234567890",
            "access_token": "test-access-token",
        },
    )
    await channel.insert()
    return channel


async def _link_conversation_channel(conversation_id: str, channel_id: str) -> None:
    """Stamp `contact_info` the way whatsapp_channel_service does, so
    channel_dispatch can resolve this conversation back to the channel."""
    conversation = await Conversation.get(conversation_id)
    conversation.contact_info = f"whatsapp_channel:{channel_id}"
    await conversation.save()


# ─── channel_dispatch ─────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_resolve_send_target_for_whatsapp_conversation():
    product = await _seed_product()
    channel = await _make_whatsapp_channel(product)
    conversation_id = await _make_conversation(customer_id=product.id, visitor_id="15559990004")
    await _link_conversation_channel(conversation_id, channel.id)

    conversation = await Conversation.get(conversation_id)
    target = await channel_dispatch.resolve_send_target(conversation=conversation)

    assert target is not None
    assert isinstance(target.adapter, WhatsAppAdapter)
    assert target.sender_id == "15559990004"
    assert target.channel_config["phone_number_id"] == "1234567890"


@pytest.mark.asyncio
async def test_resolve_send_target_none_for_unsupported_channel():
    conversation_id = await _make_conversation(visitor_id="widget-visitor-1")
    conversation = await Conversation.get(conversation_id)
    conversation.contact_info = "widget:some-customer-id"
    await conversation.save()
    target = await channel_dispatch.resolve_send_target(conversation=conversation)
    assert target is None


@pytest.mark.asyncio
async def test_find_conversation_by_phone_number():
    conversation_id = await _make_conversation(visitor_id="15559990005")
    found = await channel_dispatch.find_conversation_by_phone_number("15559990005")
    assert found is not None
    assert found.id == conversation_id
    missing = await channel_dispatch.find_conversation_by_phone_number("00000000000")
    assert missing is None


# ─── negotiation_service: advance + quote caching ────────────────────────


@pytest.mark.asyncio
async def test_advance_negotiation_persists_next_stage():
    conversation_id = await _make_conversation()
    async with mock_engine_room.build_async_client() as http_client:
        crm = CrmClient(http_client=http_client)
        conversation = await Conversation.get(conversation_id)
        assert conversation.negotiation_stage == 1
        response = await negotiation_service.advance_negotiation_for_conversation(
            conversation, crm_client=crm
        )
        await conversation.save()
    assert response["next_stage"] == 2
    conversation = await Conversation.get(conversation_id)
    assert conversation.negotiation_stage == 2


@pytest.mark.asyncio
async def test_get_or_refresh_quote_reuses_within_validity_then_refreshes():
    conversation_id = await _make_conversation()
    async with mock_engine_room.build_async_client() as http_client:
        crm = CrmClient(http_client=http_client)
        conversation = await Conversation.get(conversation_id)
        quote1 = await negotiation_service.get_or_refresh_quote(
            conversation,
            product_id="prod-1",
            university="Test Uni",
            degree="BSc",
            task="Essay",
            nationality="AE",
            price_validity_hours=24,
            crm_client=crm,
        )
        await conversation.save()

        # Reused within validity -- same object, no second CRM call needed
        # (mock always returns the same fixed quote anyway, so assert via
        # last_quoted_at not changing instead).
        conversation = await Conversation.get(conversation_id)
        first_quoted_at = conversation.last_quoted_at
        quote2 = await negotiation_service.get_or_refresh_quote(
            conversation,
            product_id="prod-1",
            university="Test Uni",
            degree="BSc",
            task="Essay",
            nationality="AE",
            price_validity_hours=24,
            crm_client=crm,
        )
        await conversation.save()
        assert conversation.last_quoted_at == first_quoted_at
        assert quote2 == quote1

        # Force expiry -> refreshes (new last_quoted_at).
        conversation = await Conversation.get(conversation_id)
        conversation.last_quoted_at = datetime.now(timezone.utc) - timedelta(hours=25)
        await conversation.save()
        await negotiation_service.get_or_refresh_quote(
            conversation,
            product_id="prod-1",
            university="Test Uni",
            degree="BSc",
            task="Essay",
            nationality="AE",
            price_validity_hours=24,
            crm_client=crm,
        )
        await conversation.save()
        new_quoted_at = conversation.last_quoted_at
        if new_quoted_at.tzinfo is None:
            new_quoted_at = new_quoted_at.replace(tzinfo=timezone.utc)
        old_quoted_at = first_quoted_at if first_quoted_at.tzinfo else first_quoted_at.replace(tzinfo=timezone.utc)
        assert new_quoted_at > old_quoted_at


# ─── support_pipeline.route_message (direct) ─────────────────────────────


@pytest.mark.asyncio
async def test_route_message_support_mode_question_bank_verbatim():
    product = await _seed_product()
    await _seed_question_bank(product.id)
    mock_engine_room.register_client(
        "15551110001", client_id="client-qb-1",
        active_orders=[{"id": "ORD-QB1", "status": "in_progress", "task": "Essay"}],
    )
    conversation_id = await _make_conversation(customer_id=product.id, visitor_id="15551110001")

    scenario_number = 6  # crm_action_required, "files sent by email"
    message_text = PARAPHRASES[scenario_number]
    message = await _add_message(conversation_id, message_text)

    async with mock_engine_room.build_async_client() as http_client:
        crm = CrmClient(http_client=http_client)
        conversation = await Conversation.get(conversation_id)
        result = await support_pipeline.route_message(
            conversation=conversation,
            message=message,
            customer_config=product,
            ai_config=None,
            crm_client=crm,
        )
        await conversation.save()

    assert result is not None
    assert result.silent is False
    assert result.verbatim_reply == SCENARIOS_BY_NUMBER[scenario_number]["bot_response"]
    assert result.extra_data["question_bank_scenario_number"] == scenario_number

    # order auto-confirmed (single active order)
    conversation = await Conversation.get(conversation_id)
    assert conversation.order_id == "ORD-QB1"


@pytest.mark.asyncio
async def test_route_message_support_mode_asks_for_order_id_with_multiple_orders():
    product = await _seed_product()
    await _seed_question_bank(product.id)
    mock_engine_room.register_client(
        "15551110002", client_id="client-qb-2",
        active_orders=[
            {"id": "ORD-A", "status": "in_progress", "task": "Essay"},
            {"id": "ORD-B", "status": "in_progress", "task": "Report"},
        ],
    )
    conversation_id = await _make_conversation(customer_id=product.id, visitor_id="15551110002")
    message = await _add_message(conversation_id, "What's the status of my delivery?")

    async with mock_engine_room.build_async_client() as http_client:
        crm = CrmClient(http_client=http_client)
        conversation = await Conversation.get(conversation_id)
        result = await support_pipeline.route_message(
            conversation=conversation,
            message=message,
            customer_config=product,
            ai_config=None,
            crm_client=crm,
        )

    assert result is not None
    from app.services.order_identifier import ASK_ORDER_ID_MESSAGE

    assert result.verbatim_reply == ASK_ORDER_ID_MESSAGE


@pytest.mark.asyncio
async def test_route_message_support_mode_unanswered_escalates():
    product = await _seed_product()
    await _seed_question_bank(product.id)
    mock_engine_room.register_client(
        "15551110003", client_id="client-qb-3",
        active_orders=[{"id": "ORD-QB3", "status": "in_progress", "task": "Essay"}],
    )
    conversation_id = await _make_conversation(customer_id=product.id, visitor_id="15551110003")
    message = await _add_message(
        conversation_id, "Completely unrelated gibberish about quantum flux capacitors."
    )

    async with mock_engine_room.build_async_client() as http_client:
        crm = CrmClient(http_client=http_client)
        conversation = await Conversation.get(conversation_id)
        result = await support_pipeline.route_message(
            conversation=conversation,
            message=message,
            customer_config=product,
            ai_config=None,
            crm_client=crm,
        )
        await conversation.save()

    assert result is not None
    assert result.verbatim_reply == qbs.UNANSWERED_HOLDING_MESSAGE

    events = await EscalationEvent.find(EscalationEvent.conversation_id == conversation_id).to_list()
    assert len(events) == 1
    assert events[0].reason == escalation_service.REASON_UNRESOLVED_QUESTION


@pytest.mark.asyncio
async def test_route_message_already_escalated_is_silent():
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id, visitor_id="15551110004")
    message = await _add_message(conversation_id, "hello?")

    async with mock_engine_room.build_async_client() as http_client:
        crm = CrmClient(http_client=http_client)
        conversation = await Conversation.get(conversation_id)
        await escalation_service.trigger_escalation(
            conversation=conversation,
            product_id=product.id,
            reason=escalation_service.REASON_HUMAN_REQUEST,
            crm_client=crm,
        )

        conversation = await Conversation.get(conversation_id)
        result = await support_pipeline.route_message(
            conversation=conversation,
            message=message,
            customer_config=product,
            ai_config=None,
            crm_client=crm,
        )

    assert result is not None
    assert result.silent is True


@pytest.mark.asyncio
async def test_route_message_escalation_trigger_returns_holding_message():
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id, visitor_id="15551110005")
    message = await _add_message(conversation_id, "I want a refund for this order")

    async with mock_engine_room.build_async_client() as http_client:
        crm = CrmClient(http_client=http_client)
        conversation = await Conversation.get(conversation_id)
        result = await support_pipeline.route_message(
            conversation=conversation,
            message=message,
            customer_config=product,
            ai_config=None,
            crm_client=crm,
        )
        await conversation.save()

    assert result is not None
    assert result.verbatim_reply == escalation_service.holding_message(product)
    assert result.extra_data["escalation_reason"] == escalation_service.REASON_REFUND_CANCELLATION


@pytest.mark.asyncio
async def test_route_message_sales_mode_objection_relays_negotiation_script():
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id, visitor_id="15551110006")
    message = await _add_message(conversation_id, "That's too expensive for my budget")

    async with mock_engine_room.build_async_client() as http_client:
        crm = CrmClient(http_client=http_client)
        conversation = await Conversation.get(conversation_id)
        # An objection only negotiates once a quote actually exists -- the
        # sales-flow hardening deliberately gates /negotiation/advance on a
        # real quote (a discount request before any price was shown used to
        # call Engine Room with no quote/stage context at all). Establish
        # the S4 precondition this test's real subject (verbatim script
        # relay) runs behind.
        conversation.last_quoted_price = {"extra1": 100.0, "break_even": 60.0}
        conversation.confirmed_deadline = "24/07/2026"
        await conversation.save()
        result = await support_pipeline.route_message(
            conversation=conversation,
            message=message,
            customer_config=product,
            ai_config=None,
            crm_client=crm,
        )
        await conversation.save()

    assert result is not None
    assert result.verbatim_reply == "Negotiation stage 2 script."
    assert result.extra_data["negotiation_stage"] == 2


@pytest.mark.asyncio
async def test_route_message_sales_mode_general_chat_returns_none():
    """No objection keyword -> None, so the LLM handles it normally."""
    product = await _seed_product()
    conversation_id = await _make_conversation(customer_id=product.id, visitor_id="15551110007")
    message = await _add_message(conversation_id, "Hi, what services do you offer?")

    async with mock_engine_room.build_async_client() as http_client:
        crm = CrmClient(http_client=http_client)
        conversation = await Conversation.get(conversation_id)
        result = await support_pipeline.route_message(
            conversation=conversation,
            message=message,
            customer_config=product,
            ai_config=None,
            crm_client=crm,
        )

    assert result is None


@pytest.mark.asyncio
async def test_route_message_priority_keyword_marks_order_and_escalates():
    product = await _seed_product()
    await _seed_question_bank(product.id)
    mock_engine_room.register_client(
        "15551110008", client_id="client-priority-1",
        active_orders=[{"id": "ORD-PRIO", "status": "in_progress", "task": "Essay"}],
    )
    conversation_id = await _make_conversation(customer_id=product.id, visitor_id="15551110008")
    # A response_only-ish generic message plus a priority keyword.
    message = await _add_message(
        conversation_id, "This is urgent, " + PARAPHRASES[6]
    )

    async with mock_engine_room.build_async_client() as http_client:
        crm = CrmClient(http_client=http_client)
        conversation = await Conversation.get(conversation_id)
        await support_pipeline.route_message(
            conversation=conversation,
            message=message,
            customer_config=product,
            ai_config=None,
            crm_client=crm,
        )
        await conversation.save()

    events = await EscalationEvent.find(EscalationEvent.conversation_id == conversation_id).to_list()
    assert any(e.reason == priority_marking.REASON_PRIORITY_MARKING for e in events)


@pytest.mark.asyncio
async def test_route_message_no_customer_config_returns_none():
    conversation_id = await _make_conversation()
    message = await _add_message(conversation_id, "anything")
    conversation = await Conversation.get(conversation_id)
    result = await support_pipeline.route_message(
        conversation=conversation, message=message, customer_config=None, ai_config=None
    )
    assert result is None


# ─── Full live process_message() pipeline (support + sales short-circuit) ─


@pytest_asyncio.fixture
async def _process_message_crm_double(monkeypatch):
    crm_http_client = mock_engine_room.build_async_client()
    await crm_http_client.__aenter__()

    def _fake_crm_client(*args, **kwargs):
        return CrmClient(http_client=crm_http_client)

    for mod in (escalation_service, support_pipeline, priority_marking):
        monkeypatch.setattr(mod, "CrmClient", _fake_crm_client)

    yield

    await crm_http_client.__aexit__(None, None, None)


@pytest.mark.asyncio
async def test_process_message_support_mode_bypasses_llm_entirely(_process_message_crm_double):
    product = await _seed_product()
    await _seed_question_bank(product.id)
    mock_engine_room.register_client(
        "15551120001", client_id="client-live-1",
        active_orders=[{"id": "ORD-LIVE1", "status": "in_progress", "task": "Essay"}],
    )
    ai_config = await _make_ai_config(product.user_id)
    conversation_id = await _make_conversation(customer_id=product.id, visitor_id="15551120001")

    scenario_number = 8  # crm_action_required, "feedback"
    message_text = PARAPHRASES[scenario_number]
    message = await _add_message(conversation_id, message_text)

    conversation = await Conversation.get(conversation_id)
    chunks = []
    async for token in process_message(conversation, message, ai_config, customer_config=product):
        chunks.append(token)

    full_reply = "".join(chunks)
    assert full_reply == SCENARIOS_BY_NUMBER[scenario_number]["bot_response"]

    assistant_rows = await Message.find(
        Message.conversation_id == conversation_id, Message.role == "ASSISTANT"
    ).to_list()
    assert len(assistant_rows) == 1
    assert assistant_rows[0].content == SCENARIOS_BY_NUMBER[scenario_number]["bot_response"]
    assert assistant_rows[0].extra_data["support_pipeline"]["question_bank_scenario_number"] == scenario_number


@pytest.mark.asyncio
async def test_process_message_sales_objection_bypasses_llm_and_persists_stage(_process_message_crm_double):
    product = await _seed_product()
    ai_config = await _make_ai_config(product.user_id)
    conversation_id = await _make_conversation(customer_id=product.id, visitor_id="15551120002")
    message = await _add_message(conversation_id, "Can you offer a discount, it's too expensive")

    conversation = await Conversation.get(conversation_id)
    # Same S4 precondition as test_route_message_sales_mode_objection_relays_
    # negotiation_script above: no quote on file means no negotiation (the
    # deliberate pre-quote gate) -- this test's subject is the LLM bypass +
    # stage persistence, so give it the quote the objection negotiates against.
    conversation.last_quoted_price = {"extra1": 100.0, "break_even": 60.0}
    conversation.confirmed_deadline = "24/07/2026"
    await conversation.save()
    chunks = []
    async for token in process_message(conversation, message, ai_config, customer_config=product):
        chunks.append(token)

    assert "".join(chunks) == "Negotiation stage 2 script."

    conversation = await Conversation.get(conversation_id)
    assert conversation.negotiation_stage == 2


@pytest.mark.asyncio
async def test_process_message_already_escalated_stays_silent_and_persists_nothing(_process_message_crm_double):
    product = await _seed_product()
    ai_config = await _make_ai_config(product.user_id)
    conversation_id = await _make_conversation(customer_id=product.id, visitor_id="15551120003")

    async with mock_engine_room.build_async_client() as http_client:
        crm = CrmClient(http_client=http_client)
        conversation = await Conversation.get(conversation_id)
        await escalation_service.trigger_escalation(
            conversation=conversation, product_id=product.id,
            reason=escalation_service.REASON_HUMAN_REQUEST, crm_client=crm,
        )

    message = await _add_message(conversation_id, "hello are you there")

    conversation = await Conversation.get(conversation_id)
    chunks = []
    async for token in process_message(conversation, message, ai_config, customer_config=product):
        chunks.append(token)

    assert chunks == []
    assistant_rows = await Message.find(
        Message.conversation_id == conversation_id, Message.role == "ASSISTANT"
    ).to_list()
    assert assistant_rows == []


# ─── POST /api/bot/message/send ──────────────────────────────────────────


@pytest.mark.asyncio
async def test_send_proactive_message_happy_path(client, monkeypatch):
    product = await _seed_product()
    channel = await _make_whatsapp_channel(product)
    conversation_id = await _make_conversation(customer_id=product.id, visitor_id="15551130001")
    await _link_conversation_channel(conversation_id, channel.id)

    sent = []

    async def fake_send_template_message(self, cfg, sid, template_name, variables, **kwargs):
        sent.append((sid, template_name, variables))

    monkeypatch.setattr(WhatsAppAdapter, "send_template_message", fake_send_template_message)

    resp = await client.post(
        "/api/bot/message/send",
        json={
            "conversation_id": conversation_id,
            "template_name": "delivery_reminder",
            "variables": {"task": "Essay", "deadline": "2026-08-01"},
        },
        headers=engine_room_headers(),
    )
    assert resp.status_code == 200
    assert resp.json() == {"ok": True, "sent": True}
    assert sent == [("15551130001", "delivery_reminder", {"task": "Essay", "deadline": "2026-08-01"})]

    rows = await Message.find(
        Message.conversation_id == conversation_id, Message.role == "ASSISTANT"
    ).to_list()
    assert len(rows) == 1
    assert "delivery_reminder" in rows[0].content


@pytest.mark.asyncio
async def test_send_proactive_message_order_confirmation_fetches_credentials(client, monkeypatch):
    product = await _seed_product()
    channel = await _make_whatsapp_channel(product)
    conversation_id = await _make_conversation(customer_id=product.id, visitor_id="15551130002")
    await _link_conversation_channel(conversation_id, channel.id)

    mock_engine_room.register_app_credentials(
        "client-proactive-1", username="stu9", password="pw9"
    )

    crm_http_client = mock_engine_room.build_async_client()
    await crm_http_client.__aenter__()
    monkeypatch.setattr(
        app_credentials_service, "CrmClient", lambda *a, **kw: CrmClient(http_client=crm_http_client)
    )

    async def fake_send_reply(self, cfg, sid, text):
        return None

    monkeypatch.setattr(WhatsAppAdapter, "send_reply", fake_send_reply)

    resp = await client.post(
        "/api/bot/message/send",
        json={
            "conversation_id": conversation_id,
            "template_name": "order_confirmation",
            "variables": {"client_id": "client-proactive-1", "order_id": "ORD-9"},
        },
        headers=engine_room_headers(),
    )
    assert resp.status_code == 200
    assert resp.json() == {"ok": True, "delivered": True}
    await crm_http_client.__aexit__(None, None, None)


@pytest.mark.asyncio
async def test_send_proactive_message_unknown_conversation_404(client):
    resp = await client.post(
        "/api/bot/message/send",
        json={"conversation_id": "does-not-exist", "template_name": "delivery_reminder"},
        headers=engine_room_headers(),
    )
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_send_proactive_message_requires_configured_api_key(client, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "engine_room_api_key", "secret-key-9")

    resp = await client.post(
        "/api/bot/message/send",
        json={"conversation_id": "does-not-matter", "template_name": "x"},
        headers={"Authorization": "Bearer wrong-key"},
    )
    assert resp.status_code == 401


# ─── Two-product isolation ────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_two_product_isolation_for_negotiation_and_grade_thresholds():
    product_a = await _seed_product(grade_failure_threshold=40, grade_low_threshold=60)
    product_b = await _seed_product(grade_failure_threshold=None, grade_low_threshold=None)

    conv_a = await _make_conversation(customer_id=product_a.id, visitor_id="15551140001")
    conv_b = await _make_conversation(customer_id=product_b.id, visitor_id="15551140002")

    async with mock_engine_room.build_async_client() as http_client:
        crm = CrmClient(http_client=http_client)
        conversation_a = await Conversation.get(conv_a)
        await negotiation_service.advance_negotiation_for_conversation(conversation_a, crm_client=crm)
        await conversation_a.save()

    conversation_a = await Conversation.get(conv_a)
    conversation_b = await Conversation.get(conv_b)
    assert conversation_a.negotiation_stage == 2
    assert conversation_b.negotiation_stage == 1  # untouched by product A's negotiation

    assert grade_service.classify_grade(
        50, failure_threshold=product_a.grade_failure_threshold, low_threshold=product_a.grade_low_threshold
    ) == "low"
    assert grade_service.classify_grade(
        50, failure_threshold=product_b.grade_failure_threshold, low_threshold=product_b.grade_low_threshold
    ) is None
