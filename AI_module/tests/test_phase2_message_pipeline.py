"""Phase 2 — Message Ingestion Pipeline: Dedupe, Debounce, Unsupported Types.

Covers PROMPTS.md's Phase 2 Test Prompt:
1. The same WhatsApp message id sent twice produces only one reply.
2. Ten messages sent within the debounce window are batched into one
   response cycle, not ten.
3. A sticker payload gets the configured fallback message and is logged,
   with no exception raised.

Exercises `services/whatsapp_channel_service.py::handle_whatsapp_webhook`
directly against the disposable Mongo database from `tests/conftest.py`.
`app.bot.engine.process_message` is monkeypatched (no real LLM calls) and
`WhatsAppAdapter.send_reply` is monkeypatched (no real Graph API calls).
No session factory to monkeypatch anymore -- the Mongo cutover removed
`async_session_factory` from this module entirely; Beanie documents talk
to the database directly regardless of which task/coroutine touches them.
"""

from __future__ import annotations

import asyncio
import json
import uuid

import pytest

from app.channels.whatsapp_adapter import WhatsAppAdapter
from app.mongo.documents.channel import Channel
from app.mongo.documents.customer import CustomerConfig
from app.mongo.documents.message import Message
from app.mongo.documents.unsupported_message import UnsupportedMessageLog
from app.services import whatsapp_channel_service
from tests.conftest import _make_user


def _whatsapp_payload(message_id: str, sender: str, msg_type: str = "text", **fields) -> bytes:
    message = {"id": message_id, "from": sender, "type": msg_type, **fields}
    payload = {
        "entry": [{"changes": [{"value": {"messages": [message]}}]}]
    }
    return json.dumps(payload).encode()


def _text_payload(message_id: str, sender: str, text: str) -> bytes:
    return _whatsapp_payload(message_id, sender, "text", text={"body": text})


def _sticker_payload(message_id: str, sender: str) -> bytes:
    return _whatsapp_payload(
        message_id, sender, "sticker", sticker={"id": "sticker-abc", "mime_type": "image/webp"}
    )


async def _setup_product_and_channel(*, debounce_window_seconds: int = 0, **product_overrides) -> tuple[CustomerConfig, Channel]:
    user = await _make_user(f"phase2-user-{uuid.uuid4().hex[:8]}")
    product = CustomerConfig(
        name="WhatsApp Test Product",
        user_id=user.id,
        enabled=True,
        debounce_window_seconds=debounce_window_seconds,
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


@pytest.fixture(autouse=True)
def _patch_network(monkeypatch):
    """Route outbound sends + AI reply generation to test doubles."""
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

    return {"sent_replies": sent_replies, "process_calls": process_calls}


async def _await_background_tasks() -> None:
    pending = list(whatsapp_channel_service._background_tasks)
    if pending:
        await asyncio.gather(*pending)


@pytest.mark.asyncio
async def test_duplicate_whatsapp_message_id_only_replies_once(_patch_network):
    doubles = _patch_network
    product, channel = await _setup_product_and_channel(debounce_window_seconds=0)
    message_id = f"wamid.{uuid.uuid4().hex}"
    sender = "15551234567"

    result = await whatsapp_channel_service.handle_whatsapp_webhook(
        channel, body=_text_payload(message_id, sender, "Hello"), client_ip="127.0.0.1",
    )
    assert result == {"ok": True}

    result = await whatsapp_channel_service.handle_whatsapp_webhook(
        channel, body=_text_payload(message_id, sender, "Hello"), client_ip="127.0.0.1",
    )
    assert result == {"ok": True}

    await _await_background_tasks()

    assert doubles["process_calls"]["n"] == 1
    assert len(doubles["sent_replies"]) == 1

    rows = await Message.find(Message.role == "USER").to_list()
    assert len(rows) == 1


@pytest.mark.asyncio
async def test_ten_rapid_messages_batched_into_one_response_cycle(_patch_network):
    doubles = _patch_network
    product, channel = await _setup_product_and_channel(debounce_window_seconds=1)
    sender = "15559876543"

    for i in range(10):
        await whatsapp_channel_service.handle_whatsapp_webhook(
            channel,
            body=_text_payload(f"wamid.{uuid.uuid4().hex}", sender, f"message {i}"),
            client_ip="127.0.0.1",
        )
        await asyncio.sleep(0.05)

    await _await_background_tasks()

    assert doubles["process_calls"]["n"] == 1
    assert len(doubles["sent_replies"]) == 1

    rows = await Message.find(Message.role == "USER").to_list()
    assert len(rows) == 10


@pytest.mark.asyncio
async def test_sticker_payload_returns_fallback_and_logs_without_raising(_patch_network):
    doubles = _patch_network
    product, channel = await _setup_product_and_channel(
        debounce_window_seconds=0,
        unsupported_message_fallback="We can't read stickers or GIFs yet — please type your question.",
    )
    message_id = f"wamid.{uuid.uuid4().hex}"
    sender = "15551112222"

    result = await whatsapp_channel_service.handle_whatsapp_webhook(
        channel, body=_sticker_payload(message_id, sender), client_ip="127.0.0.1",
    )
    assert result == {"ok": True}

    await _await_background_tasks()

    assert doubles["process_calls"]["n"] == 0
    assert len(doubles["sent_replies"]) == 1
    assert doubles["sent_replies"][0] == (
        sender, "We can't read stickers or GIFs yet — please type your question.",
    )

    rows = await UnsupportedMessageLog.find(
        UnsupportedMessageLog.product_id == product.id
    ).to_list()
    assert len(rows) == 1
    assert rows[0].message_type == "sticker"
    assert rows[0].raw_payload is not None
