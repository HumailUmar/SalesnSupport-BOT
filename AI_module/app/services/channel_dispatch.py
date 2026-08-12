"""Resolve a conversation's channel adapter + config for outbound sends.

Every existing channel service (``whatsapp_channel_service.py`` etc.)
instantiates its own adapter and calls ``send_reply`` inline from within
its own webhook handler -- there is no generic "send to this conversation"
helper anywhere in the repo (confirmed while planning this phase). That's
fine for webhook replies, which always know their own channel already, but
``POST /api/bot/message/send`` (Engine Room pushing a proactive message,
ARCHITECTURE.md §3.2) only has a ``conversation_id``/``phone_number`` and
needs to work it out generically. This module is that resolver -- used only
by the new proactive-send endpoint; every existing per-channel webhook
handler is untouched.

Each channel's ``<channel>_contact_info(channel_id)`` builder (in its own
``*_channel_service.py``) stores ``"{prefix}{channel_id}"`` on
``Conversation.contact_info``; the matching ``sender_id`` to reply to is
always ``Conversation.client_id`` (confirmed via
``channel_service.channel_get_or_create_conversation``, which keys
conversation lookup on ``client_id == sender_id``).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.channels.base_adapter import BaseChannelAdapter
from app.channels.whatsapp_adapter import WhatsAppAdapter
from app.mongo.documents.channel import Channel
from app.mongo.documents.conversation import Conversation

# prefix -> adapter class. Only WhatsApp has a real adapter with a live send
# path wired into this repo's Phase 9 work; the other five prefixes are
# listed for completeness (their own webhook services already define these
# constants) but intentionally left unmapped here since building/testing a
# WeChat/Telegram/Slack/LINE/DingTalk template-send path isn't part of this
# phase's scope -- resolve_send_target returns None for them rather than
# guessing at behavior.
_PREFIX_ADAPTERS: dict[str, type[BaseChannelAdapter]] = {
    "whatsapp_channel:": WhatsAppAdapter,
}


@dataclass
class SendTarget:
    adapter: BaseChannelAdapter
    channel_config: dict[str, Any]
    sender_id: str


async def resolve_send_target(*, conversation: Conversation) -> SendTarget | None:
    """Resolve the adapter/config/sender_id to reply to this conversation with.

    Returns ``None`` if the conversation isn't on a channel this resolver
    supports (widget/web-chat conversations, or a channel type not yet
    mapped above) -- callers should fall back to whatever they can (e.g. the
    proactive-send endpoint just persists the message without sending).
    """
    contact_info = (conversation.contact_info or "").strip()
    sender_id = (conversation.client_id or "").strip()
    if not contact_info or not sender_id:
        return None

    for prefix, adapter_cls in _PREFIX_ADAPTERS.items():
        if not contact_info.startswith(prefix):
            continue
        channel_id = contact_info[len(prefix):]
        channel = await Channel.get(channel_id)
        if channel is None or not channel.enabled:
            return None
        return SendTarget(
            adapter=adapter_cls(), channel_config=channel.config or {}, sender_id=sender_id
        )

    return None


async def find_conversation_by_phone_number(phone_number: str) -> Conversation | None:
    """Most recent active conversation whose client_id matches a phone number.

    Used by ``POST /api/bot/message/send`` when Engine Room supplies
    ``phone_number`` instead of ``conversation_id`` (ARCHITECTURE.md §3.2
    documents both as acceptable).
    """
    return (
        await Conversation.find(
            Conversation.client_id == phone_number, Conversation.status == "ACTIVE"
        )
        .sort(-Conversation.updated_at)
        .first_or_none()
    )
