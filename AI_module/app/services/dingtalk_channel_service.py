"""DingTalk robot webhook — receive message, run AI, reply via webhook URL."""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime, timezone
from typing import Any

from loguru import logger

from app.bot.engine import process_message
from app.channels.dingtalk_adapter import DingTalkAdapter
from app.mongo.documents.channel import Channel
from app.mongo.documents.customer import CustomerConfig
from app.mongo.documents.message import Message
from app.services.channel_service import (
    channel_get_or_create_conversation,
    channel_resolve_ai_config,
    channel_trigger_bound_workflows,
)

DINGTALK_CONTACT_PREFIX = "dingtalk_channel:"


def dingtalk_contact_info(channel_id: str) -> str:
    return f"{DINGTALK_CONTACT_PREFIX}{channel_id}"


async def handle_dingtalk_webhook(
    channel: Channel,
    *,
    body: bytes,
    client_ip: str | None,
) -> dict[str, Any]:
    """Process DingTalk outgoing message and reply via session webhook URL."""
    adapter = DingTalkAdapter()
    config = channel.config or {}

    try:
        msg = await adapter.parse_message(body, {})
    except Exception as e:
        logger.error(f"DingTalk parse failed: {e}", exc_info=True)
        return {"ok": True}

    content = msg.content.strip()
    if not content:
        return {"ok": True}

    customer_id = str(config.get("customer_id") or "").strip()
    if not customer_id:
        await adapter.send_reply(config, msg.sender_id,
                                "This bot is not yet linked to a customer agent.")
        return {"ok": True}

    customer = await CustomerConfig.find_one(
        CustomerConfig.id == customer_id, CustomerConfig.enabled == True  # noqa: E712
    )
    if customer is None:
        await adapter.send_reply(config, msg.sender_id, "Linked customer config not found.")
        return {"ok": True}

    try:
        ids = json.loads(msg.sender_id)
        sender_user = ids.get("sender", msg.sender_id)
    except (json.JSONDecodeError, TypeError):
        sender_user = msg.sender_id

    conversation = await channel_get_or_create_conversation(
        sender_user, customer,
        contact_info=dingtalk_contact_info(channel.id),
        title=f"DingTalk: {customer.name}",
        client_ip=client_ip,
    )

    user_message = Message(
        id=str(uuid.uuid4()), conversation_id=conversation.id, role="USER", content=content,
    )
    await user_message.insert()
    conversation.last_activity_at = datetime.now(timezone.utc)
    await conversation.save()
    try:
        await channel_trigger_bound_workflows(
            channel,
            event_type="message",
            event_payload={
                "sender_id": sender_user,
                "conversation_id": conversation.id,
                "content": content,
            },
        )
    except Exception as e:
        logger.warning(f"DingTalk channel workflow trigger failed: {e}")

    ai_config = await channel_resolve_ai_config(customer)

    async def _generate_reply() -> str:
        full = ""
        async for token in process_message(
            conversation, user_message, ai_config, customer_config=customer
        ):
            full += token
        return full

    try:
        full_response = await asyncio.wait_for(_generate_reply(), timeout=10.0)
    except asyncio.TimeoutError:
        await adapter.send_reply(config, msg.sender_id, "Message received. Processing...")
        return {"ok": True}
    except Exception as e:
        logger.error(f"DingTalk AI reply failed: {e}", exc_info=True)
        return {"ok": True}

    reply = (full_response or "").strip() or "Sorry, I cannot reply right now."
    try:
        await adapter.send_reply(config, msg.sender_id, reply)
    except Exception as e:
        logger.error(f"DingTalk send failed: {e}", exc_info=True)

    return {"ok": True}
