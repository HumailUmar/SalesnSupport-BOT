"""Shared widget chat preparation and streaming helpers."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from fastapi import HTTPException, Request

from app.mongo.documents.ai_config import AIConfig
from app.mongo.documents.customer import CustomerConfig
from app.mongo.documents.conversation import Conversation
from app.mongo.documents.message import Message
from app.services.crm_client import normalize_phone, same_phone
from app.services.maintenance_gate import ensure_public_api_available
from app.services.subscription_gate import ensure_channel_subscription_active
from app.utils.request import extract_client_ip
from app.utils.domain import is_domain_allowed

WIDGET_CUSTOMER_PREFIX = "widget_customer:"


def widget_contact_info(customer_id: str) -> str:
    return f"{WIDGET_CUSTOMER_PREFIX}{customer_id}"


def ensure_widget_domain_allowed(customer: CustomerConfig, request: Request) -> None:
    ensure_public_api_available()
    if not is_domain_allowed(
        customer.domains,
        request.headers.get("origin"),
        request.headers.get("referer"),
    ):
        raise HTTPException(
            status_code=403,
            detail="This domain is not allowed to use this widget",
        )


def _session_expired(conversation: Conversation, ttl_hours: int) -> bool:
    """True when widget conversation exceeded configured idle TTL."""
    if ttl_hours <= 0:
        return False
    last = conversation.last_activity_at or conversation.updated_at
    if last is None:
        return False
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    now = datetime.now(timezone.utc)
    return (now - last).total_seconds() > ttl_hours * 3600


def _visitor_matches(conversation: Conversation, visitor_token: str | None) -> bool:
    if not visitor_token:
        return False
    if not conversation.client_id:
        return True
    # Compare numbers, not punctuation: phone tokens are stored normalised
    # ("+971501234567") but a client may send "971501234567", and rows saved
    # before normalisation existed hold the raw form. Non-phone visitor tokens
    # fall back to an exact match inside same_phone().
    return same_phone(conversation.client_id, visitor_token)


def _can_resume_widget_conversation(
    conversation: Conversation | None,
    customer_id: str,
    customer: CustomerConfig,
    visitor_token: str | None,
) -> bool:
    if conversation is None:
        return False
    if conversation.status != "ACTIVE":
        return False
    if not _visitor_matches(conversation, visitor_token):
        return False
    ttl = getattr(customer, "widget_session_ttl_hours", 24) or 24
    if _session_expired(conversation, ttl):
        return False
    if conversation.product_id == customer_id:
        return True
    if conversation.contact_info == widget_contact_info(customer_id):
        return True
    return False


@dataclass
class WidgetChatContext:
    customer: CustomerConfig
    conversation: Conversation
    user_message: Message
    ai_config: AIConfig | None


async def prepare_widget_chat(
    customer_id: str,
    message_text: str,
    conversation_id: str | None,
    request: Request,
    visitor_token: str | None = None,
    extra_data: dict | None = None,
) -> WidgetChatContext:
    customer = await CustomerConfig.find_one(
        CustomerConfig.id == customer_id,
        CustomerConfig.enabled == True,  # noqa: E712
    )
    if customer is None:
        raise HTTPException(status_code=404, detail="Customer not found or disabled")

    ensure_channel_subscription_active(customer)
    ensure_widget_domain_allowed(customer, request)

    conversation: Conversation | None = None
    if conversation_id:
        conversation = await Conversation.get(conversation_id)
        if not _can_resume_widget_conversation(
            conversation, customer_id, customer, visitor_token
        ):
            conversation = None

    if conversation is None:
        raw_vid = (visitor_token or "").strip()
        # Store phone numbers canonically as "+<digits>" -- the "+" is optional
        # on input, so the same client typing "971501234567" one day and
        # "+971 50 123 4567" the next must not become two records. Non-phone
        # visitor tokens are kept verbatim.
        normalized_phone = normalize_phone(raw_vid)
        vid = normalized_phone or raw_vid or f"visitor_{uuid.uuid4().hex[:12]}"
        conversation = Conversation(
            id=str(uuid.uuid4()),
            client_id=vid,
            # Also populate the canonical phone field when the token really is
            # a number -- downstream (CRM order creation, region detection)
            # reads client_phone first.
            client_phone=normalized_phone,
            product_id=customer_id,
            client_ip=extract_client_ip(request),
            ai_config_id=customer.ai_config_id,
            title=f"Widget: {customer.name}",
            contact_info=widget_contact_info(customer_id),
            status="ACTIVE",
        )
        await conversation.insert()
    elif not conversation.contact_info:
        conversation.contact_info = widget_contact_info(customer_id)

    user_message = Message(
        id=str(uuid.uuid4()),
        conversation_id=conversation.id,
        role="USER",
        content=message_text,
        extra_data=extra_data,
    )
    await user_message.insert()

    now = datetime.now(timezone.utc)
    conversation.last_activity_at = now
    await conversation.save()

    ai_config = None
    if customer.ai_config_id:
        ai_config = await AIConfig.get(customer.ai_config_id)

    if ai_config is None:
        ai_config = await AIConfig.find_one(AIConfig.is_default == True)  # noqa: E712

    return WidgetChatContext(
        customer=customer,
        conversation=conversation,
        user_message=user_message,
        ai_config=ai_config,
    )


async def resolve_assistant_message(conversation_id: str) -> Message | None:
    return (
        await Message.find(
            Message.conversation_id == conversation_id,
            Message.role == "ASSISTANT",
        )
        .sort(-Message.created_at)
        .first_or_none()
    )


def sse_line(event_type: str, payload: dict) -> str:
    data = {"type": event_type, **payload}
    return f"data: {json.dumps(data, ensure_ascii=False)}\n\n"
