"""Conversation Document model — UNIFIED collection, jointly owned with the AI Engine module.

Schema source of truth: UNIFIED_DATABASE_SCHEMA.md ("Unified Collection: conversations"),
merging Backend `conversations` (models/conversation.py) + AI Engine `conversations`
(app/models/conversation.py). See knowledge_base.py's module docstring for why this
Backend-defined Beanie class is safe alongside the AI Engine's own model of the same
collection.
"""

from datetime import datetime
from enum import StrEnum
from typing import Any

from beanie import Indexed
from pydantic import Field
from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class ConversationStatus(StrEnum):
    """Union of Backend's ACTIVE/ARCHIVED/DELETED/ESCALATED and AI's active/closed (as CLOSED)."""

    ACTIVE = "ACTIVE"
    ARCHIVED = "ARCHIVED"
    DELETED = "DELETED"
    ESCALATED = "ESCALATED"
    CLOSED = "CLOSED"

class Conversation(MongoBaseDocument):
    """Unified chat session between an end-customer/visitor and a bot, shared by Backend and AI Engine."""

    # Optional (not required): AI_module's own Conversation model
    # (app/mongo/documents/conversation.py) writes to this same collection and
    # doesn't always set tenant_id -- a required field here would make Beanie
    # raise a validation error reading back any conversation AI_module created
    # without one, breaking every generic-agent-platform query that touches
    # this collection, not just Engine Room's own tenant-scoped ones.
    tenant_id: Indexed(str) | None = None  # type: ignore[valid-type]

    title: str = "New Conversation"
    status: ConversationStatus = ConversationStatus.ACTIVE
    is_active: bool = True  # AI mirror field: must be kept == (status == ACTIVE) by writers

    source: str = "web"  # web, widget, api, slack, whatsapp, telegram, teams, etc. — immutable after creation
    app_id: str | None = None
    agent_id: Indexed(str) | None = None  # type: ignore[valid-type]
    account_id: str | None = None
    ai_user_id: str | None = None  # AI `user_id` — parallel to account_id, not merged
    ai_config_id: str | None = None
    product_id: Indexed(str) | None = None  # type: ignore[valid-type]

    client_id: Indexed(str) | None = None  # type: ignore[valid-type]
    client_org_id: str | None = None
    client_name: str | None = None
    client_email: str | None = None
    client_phone: str | None = None
    client_ip: str | None = None
    contact_info: str | None = None

    session_id: str | None = None
    summary: str | None = None
    context_summary: str | None = None
    summary_updated_at: datetime | None = None
    summary_message_count: int = 0
    total_tokens_estimated: int = 0
    message_count: int = 0
    closed_at: datetime | None = None
    last_activity_at: datetime | None = None

    handoff_status: str = "none"
    handoff_at: datetime | None = None
    handoff_summary: str | None = None

    mode: str | None = None  # audit-only cache
    order_id: Indexed(str) | None = None  # type: ignore[valid-type]
    confirmed_order_snapshot: dict[str, Any] | None = None
    negotiation_stage: int = 1  # denormalized cache of negotiation_states.current_stage
    last_quoted_price: dict[str, Any] | None = None
    last_quoted_at: datetime | None = None
    payment_method: str | None = None
    payment_plan: str | None = None
    payment_confirmed_at: datetime | None = None
    crm_client_id: str | None = None
    pending_order_task: str | None = None
    pending_support_query: str | None = None
    pending_cancel_choice: str | None = None
    pending_new_task_text: str | None = None
    session_timeout: int | None = None  # snapshot of customer_configs.session_timeout_hours at creation

    deleted_at: datetime | None = None
    deleted_by: str | None = None

    class Settings:
        name = "conversations"
        # Names match MongoDB's auto-generated default (fieldname_direction) rather than
        # a custom name — the live database already has these indexes under the default
        # names, and Beanie/pymongo reject creating a same-key index under a different name.
        indexes = [
            IndexModel(["tenant_id"], name="tenant_id_1"),
            IndexModel([("agent_id", 1), ("client_id", 1)], name="agent_id_1_client_id_1"),
            IndexModel(["product_id"], name="product_id_1"),
            IndexModel(["client_id"], name="client_id_1"),
            IndexModel(["order_id"], name="order_id_1"),
            IndexModel(["status"], name="status_1"),
        ]

    def set_status(self, status: ConversationStatus) -> None:
        """Set status and keep the `is_active` mirror field in sync (Mongo has no triggers)."""
        self.status = status
        self.is_active = status == ConversationStatus.ACTIVE

    def to_dict(self, include_messages: bool = False, messages: list[Any] | None = None) -> dict:
        """Serialize matching the pre-migration Backend API shape (field renamed title->name on the wire).

        `messages` must be supplied by the caller when include_messages=True — Mongo has
        no relationship to eager-load, messages live in a separate collection.
        """
        data = {
            "id": str(self.id),
            "app_id": str(self.app_id) if self.app_id else None,
            "account_id": str(self.account_id) if self.account_id else None,
            "agent_id": str(self.agent_id) if self.agent_id else None,
            "session_id": self.session_id,
            "name": self.title,
            "summary": self.summary,
            "status": self.status.value if hasattr(self.status, "value") else self.status,
            "message_count": self.message_count,
            "context_summary": self.context_summary,
            "summary_updated_at": self.summary_updated_at.isoformat() if self.summary_updated_at else None,
            "summary_message_count": self.summary_message_count,
            "total_tokens_estimated": self.total_tokens_estimated,
            "source": self.source or "web",
            "closed_at": self.closed_at.isoformat() if self.closed_at else None,
            "last_activity_at": self.last_activity_at.isoformat() if self.last_activity_at else None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }

        if include_messages and messages:
            data["messages"] = [msg.to_dict() for msg in messages]

        return data
