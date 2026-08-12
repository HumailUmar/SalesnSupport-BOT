"""Unsupported inbound message type handling (Phase 2 — Message Ingestion Pipeline).

WhatsApp message types the bot cannot act on: stickers (this is also how
GIFs sent from a WhatsApp client arrive at the Cloud API — as an animated
sticker, not a distinct "gif" type), location pins, and contact cards. These
must never reach `bot/engine.py` — instead we reply with a per-product
configurable fallback message and log the event for later review, without
raising.
"""

from __future__ import annotations

from typing import Any

from app.mongo.documents.customer import CustomerConfig
from app.mongo.documents.unsupported_message import UnsupportedMessageLog

UNSUPPORTED_MESSAGE_TYPES = {"sticker", "location", "contacts", "unsupported"}

DEFAULT_FALLBACK_MESSAGE = (
    "Sorry, I can't process that type of message (stickers, GIFs, location "
    "pins, and contact cards aren't supported yet). Please send text."
)


def is_unsupported_type(msg_type: str) -> bool:
    return msg_type in UNSUPPORTED_MESSAGE_TYPES


def resolve_fallback_message(customer: CustomerConfig) -> str:
    text = (customer.unsupported_message_fallback or "").strip()
    return text or DEFAULT_FALLBACK_MESSAGE


async def log_unsupported_message(
    *,
    product_id: str,
    conversation_id: str | None,
    message_type: str,
    raw_payload: dict[str, Any] | None,
) -> UnsupportedMessageLog:
    row = UnsupportedMessageLog(
        product_id=product_id,
        conversation_id=conversation_id,
        message_type=message_type,
        raw_payload=raw_payload,
    )
    await row.insert()
    return row
