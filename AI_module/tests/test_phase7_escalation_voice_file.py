"""Phase 7 — Escalation Handling + Voice/File Reading Wiring.

Covers `PROMPTS.md`'s Phase 7 Test Prompt:
1. A message containing a refund keyword triggers escalation and the bot
   goes silent afterward.
2. A simulated `/bot/mode/force-support` release call makes the bot resume.
3. A voice note to a product with the `voice` flag off is rejected
   gracefully; with the flag on, transcription runs and feeds into the
   bot's response.

Plus direct unit coverage of `escalation_service.py`'s pure trigger-detection
helpers and its `trigger_escalation`/`release_escalation`/
`is_conversation_escalated` functions against the mock Engine Room server
(same `httpx.ASGITransport` injection pattern as `test_phase6_...py`).
"""

from __future__ import annotations

import asyncio
import json
import uuid

import pytest
import pytest_asyncio

from app.channels.whatsapp_adapter import WhatsAppAdapter
from app.mongo.documents.channel import Channel
from app.mongo.documents.conversation import Conversation
from app.mongo.documents.customer import CustomerConfig
from app.mongo.documents.escalation_event import EscalationEvent
from app.mongo.documents.message import Message
from app.services import escalation_service, whatsapp_channel_service
from app.services.crm_client import CrmClient
from app.services.stt_service import STTService
from tests.conftest import _make_user, engine_room_headers
from tests.mocks import engine_room as mock_engine_room


# ─── Pure trigger-detection helpers ──────────────────────────────────────


def test_mentions_refund_or_cancellation():
    assert escalation_service.mentions_refund_or_cancellation(
        "I want a refund for my last order"
    ) == "refund"
    assert escalation_service.mentions_refund_or_cancellation("What's the weather?") is None


def test_mentions_human_request():
    assert escalation_service.mentions_human_request(
        "Can I talk to a human please?"
    ) == "talk to a human"
    assert escalation_service.mentions_human_request("How much does this cost?") is None


def test_mentions_aggression_keyword():
    assert escalation_service.mentions_aggression("This is a scam!") == "scam"


def test_mentions_aggression_shouting_heuristic():
    # No flagged keyword, but a long all-caps run plus repeated punctuation.
    assert escalation_service.mentions_aggression("WHY IS THIS TAKING SO LONG???") == "shouting"
    assert escalation_service.mentions_aggression("This is taking a while, any update?") is None


def test_detect_trigger_priority_order():
    # Contains refund + aggression + human-request signals; refund wins per
    # the build prompt's listed order (refund/cancellation, aggression,
    # explicit human request).
    text = "I'm furious and want a refund, and honestly I want to talk to a human."
    result = escalation_service.detect_trigger(text)
    assert result is not None
    reason, matched = result
    assert reason == escalation_service.REASON_REFUND_CANCELLATION
    assert matched == "refund"


def test_detect_trigger_extra_keyword():
    result = escalation_service.detect_trigger(
        "please escalate this to my account manager", extra_keywords=["account manager"]
    )
    assert result == (escalation_service.REASON_CUSTOM_KEYWORD, "account manager")


def test_detect_trigger_no_match():
    assert escalation_service.detect_trigger("What time do you open tomorrow?") is None


# ─── DSS Script S8: payment disputes + the scripted handover line ─────────


@pytest.mark.parametrize(
    "text",
    [
        "you charged me twice",
        "there is a duplicate charge on my card",
        "I want to dispute this payment",
        "this is an unauthorised charge",
        "you took my money and I never got anything",
        "I was charged the wrong amount",
    ],
)
def test_payment_dispute_is_detected(text):
    """S8/BRD Function 10: "Payment dispute raised -> Immediate escalation --
    never attempts to resolve disputes."."""
    assert escalation_service.mentions_payment_dispute(text) is not None
    result = escalation_service.detect_trigger(text)
    assert result is not None
    assert result[0] == escalation_service.REASON_PAYMENT_DISPUTE


def test_payment_dispute_outranks_a_plain_refund_request():
    """The two lists overlap conversationally. S8 routes a dispute to the
    sales team with the Order ID, while a refund is a support workflow --
    and the reason string is the only thing telling the human which one this
    is, so the more specific trigger must win."""
    result = escalation_service.detect_trigger(
        "I want my money back, you charged me twice"
    )
    assert result is not None
    assert result[0] == escalation_service.REASON_PAYMENT_DISPUTE


def test_ordinary_payment_talk_is_not_a_dispute():
    """A false positive here silently hands a paying client to a human."""
    for text in (
        "how do I pay?",
        "I have paid, what next?",
        "can I pay in instalments?",
        "send me the payment link please",
    ):
        assert escalation_service.mentions_payment_dispute(text) is None


def test_handover_message_is_the_scripted_line():
    """S8 step 2, verbatim. §1 bans "I'll notify my team" and "Let me
    escalate" as bot-revealing; this is the alternative the script itself
    supplies, so it must be what ships as the default."""
    assert escalation_service.DEFAULT_HOLDING_MESSAGE == (
        "Let me connect you with a senior team member who can assist you further."
    )
    # And it must survive the §1 outbound guard rather than being rewritten.
    from types import SimpleNamespace

    from app.services import outbound_guard

    config = SimpleNamespace(emoji_enabled=False)
    assert (
        outbound_guard.scrub(escalation_service.DEFAULT_HOLDING_MESSAGE, config)
        == escalation_service.DEFAULT_HOLDING_MESSAGE
    )


def test_product_can_still_override_the_handover_message():
    from types import SimpleNamespace

    config = SimpleNamespace(escalation_handover_message="One moment please.")
    assert escalation_service.holding_message(config) == "One moment please."


# ─── trigger_escalation / release_escalation / is_conversation_escalated ──


@pytest.fixture(autouse=True)
def _reset_mock_crm():
    mock_engine_room.reset()
    yield
    mock_engine_room.reset()


async def _make_conversation() -> str:
    conversation = Conversation(id=str(uuid.uuid4()))
    await conversation.insert()
    return conversation.id


@pytest.mark.asyncio
async def test_trigger_then_release_lifecycle():
    conversation_id = await _make_conversation()

    async with mock_engine_room.build_async_client() as http_client:
        crm = CrmClient(http_client=http_client)
        conversation = await Conversation.get(conversation_id)
        event = await escalation_service.trigger_escalation(
            conversation=conversation,
            product_id=None,
            reason=escalation_service.REASON_REFUND_CANCELLATION,
            trigger_text="I want a refund",
            crm_client=crm,
        )

    assert event.escalation_id is not None

    active = await escalation_service.is_conversation_escalated(conversation_id)
    assert active is not None
    assert active.reason == escalation_service.REASON_REFUND_CANCELLATION

    released = await escalation_service.release_escalation(conversation_id=conversation_id)
    assert len(released) == 1

    active_after = await escalation_service.is_conversation_escalated(conversation_id)
    assert active_after is None


@pytest.mark.asyncio
async def test_trigger_escalation_raises_when_crm_unreachable():
    from app.services.crm_client import CrmClientError

    conversation_id = await _make_conversation()
    # Point at a base_url nothing is listening on.
    crm = CrmClient(base_url="http://127.0.0.1:1", timeout=0.2)
    conversation = await Conversation.get(conversation_id)
    with pytest.raises(CrmClientError):
        await escalation_service.trigger_escalation(
            conversation=conversation,
            product_id=None,
            reason=escalation_service.REASON_HUMAN_REQUEST,
            crm_client=crm,
        )


# ─── WhatsApp pipeline integration ───────────────────────────────────────


def _whatsapp_payload(message_id: str, sender: str, msg_type: str = "text", **fields) -> bytes:
    message = {"id": message_id, "from": sender, "type": msg_type, **fields}
    payload = {"entry": [{"changes": [{"value": {"messages": [message]}}]}]}
    return json.dumps(payload).encode()


def _text_payload(message_id: str, sender: str, text: str) -> bytes:
    return _whatsapp_payload(message_id, sender, "text", text={"body": text})


def _audio_payload(message_id: str, sender: str) -> bytes:
    return _whatsapp_payload(
        message_id, sender, "audio", audio={"id": "media-audio-1", "mime_type": "audio/ogg; codecs=opus"}
    )


async def _setup_product_and_channel(**product_overrides) -> tuple[CustomerConfig, Channel]:
    user = await _make_user(f"phase7-user-{uuid.uuid4().hex[:8]}")
    product = CustomerConfig(
        name="WhatsApp Test Product",
        user_id=user.id,
        enabled=True,
        debounce_window_seconds=0,
        **product_overrides,
    )
    await product.insert()

    channel = Channel(
        user_id=user.id,
        name="WhatsApp Test Channel",
        channel_type="whatsapp",
        enabled=True,
        config={
            "customer_id": product.id,
            "phone_number_id": "1234567890",
            "access_token": "test-access-token",
        },
    )
    await channel.insert()
    return product, channel


@pytest_asyncio.fixture
async def _pipeline_doubles(monkeypatch):
    """Route outbound sends, AI calls, and Engine Room calls to test doubles --
    mirrors test_phase2's fixture, plus a CrmClient wired to the in-process
    mock Engine Room server. Mongo cutover note: whatsapp_channel_service no
    longer has its own async_session_factory to patch (Beanie documents talk
    to the database directly), so that patch from the pre-cutover version of
    this fixture is gone."""
    sent_replies: list[tuple[str, str]] = []

    async def fake_send_reply(self, channel_config, sender_id, text):
        sent_replies.append((sender_id, text))

    monkeypatch.setattr(WhatsAppAdapter, "send_reply", fake_send_reply)

    process_calls = {"n": 0}

    async def fake_process_message(
        conversation, message, ai_config, customer_config=None, skill_ids_override=None,
        effective_text=None, folded_message_ids=None,
    ):
        process_calls["n"] += 1
        yield "Mocked bot reply."

    monkeypatch.setattr(whatsapp_channel_service, "process_message", fake_process_message)

    mock_engine_room.reset()
    crm_http_client = mock_engine_room.build_async_client()
    await crm_http_client.__aenter__()

    def _fake_crm_client(*args, **kwargs):
        return CrmClient(http_client=crm_http_client)

    monkeypatch.setattr(escalation_service, "CrmClient", _fake_crm_client)

    yield {"sent_replies": sent_replies, "process_calls": process_calls}

    await crm_http_client.__aexit__(None, None, None)
    mock_engine_room.reset()


async def _await_background_tasks() -> None:
    pending = list(whatsapp_channel_service._background_tasks)
    if pending:
        await asyncio.gather(*pending)


@pytest.mark.asyncio
async def test_refund_keyword_triggers_escalation_and_goes_silent(_pipeline_doubles):
    doubles = _pipeline_doubles
    product, channel = await _setup_product_and_channel()
    sender = "15550001111"

    await whatsapp_channel_service.handle_whatsapp_webhook(
        channel,
        body=_text_payload(f"wamid.{uuid.uuid4().hex}", sender, "I want a refund for order 42"),
        client_ip="127.0.0.1",
    )
    await _await_background_tasks()

    assert doubles["process_calls"]["n"] == 0
    assert len(doubles["sent_replies"]) == 1
    assert doubles["sent_replies"][0][0] == sender
    assert doubles["sent_replies"][0][1] == escalation_service.DEFAULT_HOLDING_MESSAGE

    conv = await Conversation.find_one(Conversation.product_id == product.id)
    assert conv is not None
    events = await EscalationEvent.find(EscalationEvent.conversation_id == conv.id).to_list()
    assert len(events) == 1
    assert events[0].released_at is None
    assert events[0].reason == escalation_service.REASON_REFUND_CANCELLATION

    # A follow-up message while still escalated gets no reply at all.
    await whatsapp_channel_service.handle_whatsapp_webhook(
        channel,
        body=_text_payload(f"wamid.{uuid.uuid4().hex}", sender, "hello? anyone there?"),
        client_ip="127.0.0.1",
    )
    await _await_background_tasks()

    assert doubles["process_calls"]["n"] == 0
    assert len(doubles["sent_replies"]) == 1  # still just the holding message


@pytest.mark.asyncio
async def test_force_support_release_resumes_the_bot(_pipeline_doubles, client):
    doubles = _pipeline_doubles
    product, channel = await _setup_product_and_channel()
    sender = "15550002222"

    await whatsapp_channel_service.handle_whatsapp_webhook(
        channel,
        body=_text_payload(f"wamid.{uuid.uuid4().hex}", sender, "please cancel my order, I want a refund"),
        client_ip="127.0.0.1",
    )
    await _await_background_tasks()
    assert doubles["process_calls"]["n"] == 0

    conv = await Conversation.find_one(Conversation.product_id == product.id)
    conversation_id = conv.id

    resp = await client.post(
        "/api/bot/mode/force-support", json={"conversation_id": conversation_id},
        headers=engine_room_headers(),
    )
    assert resp.status_code == 200
    assert resp.json()["released"] == 1

    active = await escalation_service.is_conversation_escalated(conversation_id)
    assert active is None

    await whatsapp_channel_service.handle_whatsapp_webhook(
        channel,
        body=_text_payload(f"wamid.{uuid.uuid4().hex}", sender, "still there? what's the status"),
        client_ip="127.0.0.1",
    )
    await _await_background_tasks()

    assert doubles["process_calls"]["n"] == 1
    assert len(doubles["sent_replies"]) == 2  # holding message + resumed AI reply
    assert doubles["sent_replies"][-1][1] == "Mocked bot reply."


# ─── Voice notes (feature_flags.voice) ───────────────────────────────────


@pytest.mark.asyncio
async def test_voice_note_rejected_gracefully_when_flag_off(_pipeline_doubles):
    doubles = _pipeline_doubles
    product, channel = await _setup_product_and_channel(feature_voice_enabled=False)
    sender = "15550003333"

    result = await whatsapp_channel_service.handle_whatsapp_webhook(
        channel,
        body=_audio_payload(f"wamid.{uuid.uuid4().hex}", sender),
        client_ip="127.0.0.1",
    )
    assert result == {"ok": True}
    await _await_background_tasks()

    assert doubles["process_calls"]["n"] == 0
    assert len(doubles["sent_replies"]) == 1
    assert doubles["sent_replies"][0] == (sender, whatsapp_channel_service.VOICE_NOT_ENABLED_MESSAGE)

    rows = await Message.find(Message.role == "USER").to_list()
    assert len(rows) == 0


@pytest.mark.asyncio
async def test_voice_note_transcribes_and_feeds_into_response_when_flag_on(_pipeline_doubles, monkeypatch):
    doubles = _pipeline_doubles
    product, channel = await _setup_product_and_channel(feature_voice_enabled=True)
    sender = "15550004444"

    async def fake_download_media(self, channel_config, media_id, *, http_client=None):
        return b"fake-audio-bytes", "audio/ogg; codecs=opus"

    async def fake_transcribe(self, data, *, filename="audio.webm", content_type=None):
        return "What's the status of my order?", "openai"

    monkeypatch.setattr(WhatsAppAdapter, "download_media", fake_download_media)
    monkeypatch.setattr(STTService, "transcribe", fake_transcribe)

    result = await whatsapp_channel_service.handle_whatsapp_webhook(
        channel,
        body=_audio_payload(f"wamid.{uuid.uuid4().hex}", sender),
        client_ip="127.0.0.1",
    )
    assert result == {"ok": True}
    await _await_background_tasks()

    assert doubles["process_calls"]["n"] == 1
    assert len(doubles["sent_replies"]) == 1
    assert doubles["sent_replies"][0] == (sender, "Mocked bot reply.")

    rows = await Message.find(Message.role == "USER").to_list()
    assert len(rows) == 1
    assert rows[0].content == "What's the status of my order?"


@pytest.mark.asyncio
async def test_voice_note_transcription_failure_is_graceful(_pipeline_doubles, monkeypatch):
    doubles = _pipeline_doubles
    product, channel = await _setup_product_and_channel(feature_voice_enabled=True)
    sender = "15550005555"

    async def fake_download_media(self, channel_config, media_id, *, http_client=None):
        raise ValueError("simulated Graph API failure")

    monkeypatch.setattr(WhatsAppAdapter, "download_media", fake_download_media)

    await whatsapp_channel_service.handle_whatsapp_webhook(
        channel,
        body=_audio_payload(f"wamid.{uuid.uuid4().hex}", sender),
        client_ip="127.0.0.1",
    )
    await _await_background_tasks()

    assert doubles["process_calls"]["n"] == 0
    assert doubles["sent_replies"] == [
        (sender, whatsapp_channel_service.VOICE_TRANSCRIPTION_FAILED_MESSAGE)
    ]


# ─── Shared files (feature_flags.file_reading) ───────────────────────────


@pytest.mark.asyncio
async def test_document_rejected_gracefully_when_file_reading_flag_off(_pipeline_doubles):
    doubles = _pipeline_doubles
    product, channel = await _setup_product_and_channel(feature_file_reading_enabled=False)
    sender = "15550006666"

    payload = _whatsapp_payload(
        f"wamid.{uuid.uuid4().hex}",
        sender,
        "document",
        document={"id": "media-doc-1", "mime_type": "application/pdf", "filename": "brief.pdf"},
    )

    await whatsapp_channel_service.handle_whatsapp_webhook(
        channel, body=payload, client_ip="127.0.0.1",
    )
    await _await_background_tasks()

    assert doubles["process_calls"]["n"] == 0
    assert doubles["sent_replies"] == [
        (sender, whatsapp_channel_service.FILE_READING_NOT_ENABLED_MESSAGE)
    ]


@pytest.mark.asyncio
async def test_document_text_extracted_and_feeds_into_response_when_flag_on(_pipeline_doubles, monkeypatch):
    doubles = _pipeline_doubles
    product, channel = await _setup_product_and_channel(feature_file_reading_enabled=True)
    sender = "15550007777"

    async def fake_download_media(self, channel_config, media_id, *, http_client=None):
        return b"Please check my delivery timeline.", "text/plain"

    monkeypatch.setattr(WhatsAppAdapter, "download_media", fake_download_media)

    payload = _whatsapp_payload(
        f"wamid.{uuid.uuid4().hex}",
        sender,
        "document",
        document={"id": "media-doc-2", "mime_type": "text/plain", "filename": "note.txt"},
    )

    await whatsapp_channel_service.handle_whatsapp_webhook(
        channel, body=payload, client_ip="127.0.0.1",
    )
    await _await_background_tasks()

    assert doubles["process_calls"]["n"] == 1
    rows = await Message.find(Message.role == "USER").to_list()
    assert len(rows) == 1
    assert "Please check my delivery timeline." in rows[0].content


# ─── verify_engine_room_api_key ──────────────────────────────────────────


@pytest.mark.asyncio
async def test_force_support_requires_configured_api_key(client, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "engine_room_api_key", "secret-key")

    resp = await client.post(
        "/api/bot/mode/force-support",
        json={"conversation_id": "does-not-matter"},
        headers={"Authorization": "Bearer wrong-key"},
    )
    assert resp.status_code == 401

    resp_ok = await client.post(
        "/api/bot/mode/force-support",
        json={"conversation_id": "does-not-matter"},
        headers={"Authorization": "Bearer secret-key"},
    )
    assert resp_ok.status_code == 200
