"""TRD compliance pass -- gaps identified auditing the codebase against
`Technical Requirement Document - Sales n Support AI Only.docx` (§4.2.4 DB
schema, §4.9 error handling, §4.1.2/§4.3.2 chunked responses, §7.1 Engine
Room contract, §5.1 API endpoints, Platform Standard #4 debounce default).

Covers only the pieces that changed in this pass; every pre-existing
service/endpoint this pass didn't touch is already covered by
`tests/test_phase1..9_*.py`.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest
import pytest_asyncio

from app.bot.engine import (
    AI_UNAVAILABLE_HOLDING_MESSAGE,
    REASON_AI_UNAVAILABLE,
    process_message,
)
from app.mongo.documents.ai_config import AIConfig
from app.mongo.documents.conversation import Conversation
from app.mongo.documents.customer import CustomerConfig
from app.mongo.documents.dedupe import ProcessedMessageId
from app.mongo.documents.escalation_event import EscalationEvent
from app.mongo.documents.message import Message
from app.services import (
    dedupe_service,
    escalation_service,
    llm_recovery_service,
    response_chunking,
    support_pipeline,
)
from app.services.crm_client import CrmClient
from tests.conftest import _make_user
from tests.mocks import engine_room as mock_engine_room

BOGUS_PROVIDER = "does-not-exist-provider"


@pytest.fixture(autouse=True)
def _reset_mock_crm():
    mock_engine_room.reset()
    yield
    mock_engine_room.reset()


async def _seed_product(**overrides) -> CustomerConfig:
    user = await _make_user(f"trd-user-{uuid.uuid4().hex[:8]}")
    product = CustomerConfig(
        name="TRD Compliance Product",
        user_id=user.id,
        enabled=True,
        debounce_window_seconds=0,
        **overrides,
    )
    await product.insert()
    return product


async def _make_conversation(*, customer_id: str | None = None, visitor_id: str | None = None) -> str:
    conversation = Conversation(
        id=str(uuid.uuid4()), product_id=customer_id, client_id=visitor_id, status="ACTIVE"
    )
    await conversation.insert()
    return conversation.id


async def _make_ai_config(user_id: str, *, provider: str = BOGUS_PROVIDER) -> AIConfig:
    ai_config = AIConfig(
        user_id=user_id,
        name="TRD Test Config",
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


# ─── TRD §4.2.4 literal field-name mirrors ───────────────────────────────


@pytest.mark.asyncio
async def test_conversation_trd_mirror_fields_sync_on_insert_and_update():
    """`client_id`/`product_id` are now the single canonical fields (no
    separate visitor_id/customer_id mirror pair to keep in sync), and
    `started_at`/`last_seen_at` were collapsed into `created_at`/
    `last_activity_at` during the unified-schema merge -- only `is_active`
    survives as a real derived mirror of `status`. See
    app/mongo/documents/conversation.py's own module docstring."""
    conversation = Conversation(
        id=str(uuid.uuid4()),
        client_id="15550001111",
        product_id="prod-1",
        status="ACTIVE",
    )
    await conversation.insert()

    assert conversation.client_id == "15550001111"
    assert conversation.product_id == "prod-1"
    assert conversation.is_active is True

    conversation.status = "CLOSED"
    conversation.client_id = "15550002222"
    await conversation.save()

    assert conversation.is_active is False
    assert conversation.client_id == "15550002222"


@pytest.mark.asyncio
async def test_conversation_session_timeout_snapshot_from_product_config():
    from app.services.channel_service import channel_get_or_create_conversation

    product = await _seed_product(session_timeout_hours=48)
    conversation = await channel_get_or_create_conversation(
        "15550003333", product, contact_info="whatsapp_channel:test", title="t"
    )
    assert conversation.session_timeout == 48


@pytest.mark.asyncio
async def test_message_trd_mirror_fields_sync_on_insert():
    conversation_id = await _make_conversation()
    user_msg = Message(conversation_id=conversation_id, role="USER", content="Hi there")
    assistant_msg = Message(
        conversation_id=conversation_id, role="ASSISTANT", content="Hello!"
    )
    await user_msg.insert()
    await assistant_msg.insert()

    assert user_msg.sender == "client"
    assert user_msg.content_english == "Hi there"
    assert assistant_msg.sender == "bot"
    assert assistant_msg.content_english == "Hello!"


# ─── response_chunking.chunk_reply (pure) ────────────────────────────────


def test_chunk_reply_short_text_returned_whole():
    assert response_chunking.chunk_reply("Hello there", 1000) == ["Hello there"]


def test_chunk_reply_disabled_when_chunk_size_non_positive():
    long_text = "x" * 5000
    assert response_chunking.chunk_reply(long_text, 0) == [long_text]


def test_chunk_reply_splits_on_paragraphs_within_limit():
    text = "Paragraph one.\n\nParagraph two.\n\nParagraph three."
    chunks = response_chunking.chunk_reply(text, 20)
    assert len(chunks) > 1
    for chunk in chunks:
        assert len(chunk) <= 20 or " " not in chunk  # only a single unsplittable token may exceed
    assert "".join(chunks).replace(" ", "") != ""


def test_chunk_reply_reassembles_to_same_words():
    text = "One two three four five six seven eight nine ten eleven twelve."
    chunks = response_chunking.chunk_reply(text, 15)
    assert len(chunks) > 1
    rejoined_words = " ".join(chunks).split()
    assert rejoined_words == text.split()


def test_chunk_reply_empty_text():
    assert response_chunking.chunk_reply("", 1000) == []
    assert response_chunking.chunk_reply("   ", 1000) == []


# ─── Platform Standard #4 debounce default + chunk_size default ─────────


@pytest.mark.asyncio
async def test_customer_config_defaults_match_trd():
    await _seed_product()
    # _seed_product overrides debounce to 0 for test speed -- check the
    # schema/model default directly instead via a config without overrides.
    user = await _make_user(f"trd-defaults-{uuid.uuid4().hex[:8]}")
    fresh = CustomerConfig(name="Defaults Check", user_id=user.id)
    await fresh.insert()
    assert fresh.debounce_window_seconds == 2  # TRD Platform Standard #4
    assert fresh.chunk_size == 1000  # TRD §4.3.2


# ─── CrmClient §7.1 contract parity: negotiation state / payment ────────


@pytest.mark.asyncio
async def test_negotiation_state_round_trips_through_advance():
    async with mock_engine_room.build_async_client() as http_client:
        client = CrmClient(http_client=http_client)
        with pytest.raises(Exception):
            await client.get_negotiation_state("conv-unknown")

        result = await client.advance_negotiation(conversation_id="conv-1", current_stage=1)
        assert result["next_stage"] == 2

        state = await client.get_negotiation_state("conv-1")
        assert state["current_stage"] == 2
        assert state["script_text"]


@pytest.mark.asyncio
async def test_payment_link_and_status_round_trip():
    async with mock_engine_room.build_async_client() as http_client:
        client = CrmClient(http_client=http_client)
        link = await client.create_payment_link(order_id="ORD-1", amount=99.5, payment_method="stripe")
        assert link["payment_link"].startswith("https://")
        assert link["payment_method"] == "stripe"

        status = await client.get_payment_status("ORD-1")
        assert status["status"] == "pending"

        mock_engine_room.mark_payment_paid("ORD-1")
        status = await client.get_payment_status("ORD-1")
        assert status["status"] == "paid"


# ─── ProcessedMessageId.expires_at populated (TRD §4.2.4) ────────────────


@pytest.mark.asyncio
async def test_dedupe_ledger_populates_expires_at():
    product = await _seed_product()
    duplicate = await dedupe_service.is_duplicate_message(product.id, "wamid.test-1")
    assert duplicate is False

    row = await ProcessedMessageId.find_one(ProcessedMessageId.message_id == "wamid.test-1")
    assert row is not None
    assert row.expires_at is not None
    assert row.expires_at > row.processed_at


# ─── message_type/language + mode (TRD §4.2.4) ──────────────────────────


@pytest_asyncio.fixture
async def _crm_double(monkeypatch):
    crm_http_client = mock_engine_room.build_async_client()
    await crm_http_client.__aenter__()

    def _fake_crm_client(*args, **kwargs):
        return CrmClient(http_client=crm_http_client)

    for mod in (escalation_service, support_pipeline):
        monkeypatch.setattr(mod, "CrmClient", _fake_crm_client)

    yield

    await crm_http_client.__aexit__(None, None, None)


@pytest.mark.asyncio
async def test_process_message_sets_mode_and_message_language(_crm_double):
    product = await _seed_product(language_default="en", language_auto_detect=True)
    ai_config = await _make_ai_config(product.user_id)
    conversation_id = await _make_conversation(customer_id=product.id, visitor_id="15550000111")
    message = await _add_message(conversation_id, "Hello, tell me about your services")

    conversation = await Conversation.get(conversation_id)
    chunks = []
    async for token in process_message(conversation, message, ai_config, customer_config=product):
        chunks.append(token)

    conversation = await Conversation.get(conversation_id)
    assert conversation.mode == "sales"

    refreshed_message = await Message.get(message.id)
    assert refreshed_message.language == "en"


# ─── TRD §4.9 error handling: silent retry + never leak raw errors ──────


class _AlwaysFailsProvider:
    async def stream_chat(self, **kwargs):
        raise RuntimeError("simulated provider outage")
        yield  # pragma: no cover - makes this an async generator


class _FailsThenSucceedsProvider:
    def __init__(self, fail_times: int):
        self.fail_times = fail_times
        self.calls = 0

    async def stream_chat(self, **kwargs):
        self.calls += 1
        if self.calls <= self.fail_times:
            raise RuntimeError("transient outage")
        yield {"type": "content", "content": "Recovered reply."}
        yield {"type": "usage", "prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}


@pytest.mark.asyncio
async def test_llm_retry_recovers_transparently(monkeypatch):
    import app.bot.engine as engine_mod

    monkeypatch.setattr(engine_mod, "LLM_RETRY_BACKOFF_SECONDS", (0.0, 0.0, 0.0, 0.0))
    fake_provider = _FailsThenSucceedsProvider(fail_times=2)
    monkeypatch.setattr(engine_mod, "create_provider", lambda ai_config: fake_provider)

    product = await _seed_product()
    ai_config = await _make_ai_config(product.user_id, provider="openai")
    conversation_id = await _make_conversation(customer_id=product.id)
    message = await _add_message(conversation_id, "Hi, tell me more")

    conversation = await Conversation.get(conversation_id)
    chunks = []
    async for token in process_message(conversation, message, ai_config, customer_config=product):
        chunks.append(token)

    full_reply = "".join(chunks)
    assert "Recovered reply." in full_reply
    assert fake_provider.calls == 3  # 2 failures + 1 success


@pytest.mark.asyncio
async def test_llm_persistent_failure_never_leaks_raw_error_and_defers_to_background_retry(
    monkeypatch, _crm_double
):
    """TRD §4.9.2: a literal 3-minute *synchronous* wait before escalating
    would itself violate the NFRs (<2s response time), so persistent
    LLM-only failure defers to services/llm_recovery_service.py's background
    retry loop instead of escalating in this same request/response turn --
    see test_llm_recovery_retry_loop_escalates_after_max_retries below for
    that loop's own eventual-escalation behavior."""
    import app.bot.engine as engine_mod

    monkeypatch.setattr(engine_mod, "LLM_RETRY_BACKOFF_SECONDS", (0.0, 0.0))
    monkeypatch.setattr(engine_mod, "create_provider", lambda ai_config: _AlwaysFailsProvider())
    spawn_calls: list[dict] = []
    monkeypatch.setattr(
        llm_recovery_service,
        "spawn_retry",
        lambda conversation_id, **kwargs: spawn_calls.append({"conversation_id": conversation_id, **kwargs}),
    )

    product = await _seed_product()
    ai_config = await _make_ai_config(product.user_id, provider="openai")
    conversation_id = await _make_conversation(customer_id=product.id)
    message = await _add_message(conversation_id, "Hi, tell me more")

    conversation = await Conversation.get(conversation_id)
    chunks = []
    async for token in process_message(conversation, message, ai_config, customer_config=product):
        chunks.append(token)

    full_reply = "".join(chunks)
    assert full_reply == AI_UNAVAILABLE_HOLDING_MESSAGE
    assert "simulated provider outage" not in full_reply
    assert "Error" not in full_reply

    # Background retry was spawned instead of escalating immediately.
    assert len(spawn_calls) == 1
    assert spawn_calls[0]["conversation_id"] == conversation_id
    assert spawn_calls[0]["messages_list"]

    events = await EscalationEvent.find(
        EscalationEvent.conversation_id == conversation_id
    ).to_list()
    assert events == []


@pytest.mark.asyncio
async def test_llm_recovery_retry_loop_escalates_after_max_retries(monkeypatch, _crm_double):
    monkeypatch.setattr(
        "app.bot.provider.create_provider", lambda ai_config: _AlwaysFailsProvider()
    )

    product = await _seed_product()
    ai_config = await _make_ai_config(product.user_id, provider="openai")
    conversation_id = await _make_conversation(customer_id=product.id)

    llm_recovery_service.spawn_retry(
        conversation_id,
        ai_config=ai_config,
        messages_list=[{"role": "user", "content": "hi"}],
        tools=None,
        product_id=product.id,
        retry_delay_seconds=0.01,
        max_retries=2,
    )
    pending = list(llm_recovery_service._background_tasks)
    await asyncio.gather(*pending)

    events = await EscalationEvent.find(
        EscalationEvent.conversation_id == conversation_id
    ).to_list()
    assert any(
        e.reason == llm_recovery_service.REASON_AI_MODEL_UNAVAILABLE for e in events
    )


@pytest.mark.asyncio
async def test_llm_recovery_retry_loop_delivers_recovered_reply(monkeypatch, _crm_double):
    fake_provider = _FailsThenSucceedsProvider(fail_times=1)
    monkeypatch.setattr("app.bot.provider.create_provider", lambda ai_config: fake_provider)

    product = await _seed_product()
    ai_config = await _make_ai_config(product.user_id, provider="openai")
    conversation_id = await _make_conversation(customer_id=product.id)

    llm_recovery_service.spawn_retry(
        conversation_id,
        ai_config=ai_config,
        messages_list=[{"role": "user", "content": "hi"}],
        tools=None,
        product_id=product.id,
        retry_delay_seconds=0.01,
        max_retries=3,
    )
    pending = list(llm_recovery_service._background_tasks)
    await asyncio.gather(*pending)

    rows = await Message.find(
        Message.conversation_id == conversation_id, Message.role == "ASSISTANT"
    ).to_list()
    assert any("Recovered reply." in (r.content or "") for r in rows)

    events = await EscalationEvent.find(
        EscalationEvent.conversation_id == conversation_id
    ).to_list()
    assert events == []


# ─── GET conversation summary / memory endpoints (TRD §5.1) ─────────────


@pytest.mark.asyncio
async def test_conversation_summary_and_memory_endpoints(client):
    resp = await client.post("/api/chat/conversations", json={"title": "TRD endpoint test"})
    assert resp.status_code == 201
    conversation_id = resp.json()["id"]

    summary_resp = await client.get(f"/api/chat/conversations/{conversation_id}/summary")
    assert summary_resp.status_code == 200
    body = summary_resp.json()
    assert body["conversation_id"] == conversation_id
    assert body["summary"] is None

    memory_resp = await client.get(f"/api/chat/conversations/{conversation_id}/memory")
    assert memory_resp.status_code == 200
    memory_body = memory_resp.json()
    assert memory_body["conversation_id"] == conversation_id
    assert memory_body["memory_window_n"] == 20
    assert memory_body["session_expired"] is False


@pytest.mark.asyncio
async def test_conversation_summary_endpoint_404_for_unknown_conversation(client):
    resp = await client.get("/api/chat/conversations/does-not-exist/summary")
    assert resp.status_code == 404
