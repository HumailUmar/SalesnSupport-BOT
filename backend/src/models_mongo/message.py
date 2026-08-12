"""Message Document model — UNIFIED collection, jointly owned with the AI Engine module.

Schema source of truth: UNIFIED_DATABASE_SCHEMA.md ("Unified Collection: messages"), merging
Backend `messages` (models/message.py) + AI Engine `messages` (app/models/message.py). See
knowledge_base.py's module docstring for why this Backend-defined Beanie class is safe
alongside the AI Engine's own model of the same collection.
"""

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from beanie import Indexed
from pydantic import Field
from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class MessageRole(StrEnum):
    """Union of Backend's USER/ASSISTANT/SYSTEM/OPERATOR and AI's user/assistant/system/tool (as TOOL)."""

    USER = "USER"
    ASSISTANT = "ASSISTANT"
    SYSTEM = "SYSTEM"
    OPERATOR = "OPERATOR"  # Backend: human handoff
    TOOL = "TOOL"  # AI: function/tool-call result

class MessageStatus(StrEnum):
    """Message processing status (Backend enum; AI-originated rows default to COMPLETED)."""

    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"

class Message(MongoBaseDocument):
    """Unified chat message, shared by Backend and the AI Engine module."""

    conversation_id: Indexed(str)  # type: ignore[valid-type]

    role: MessageRole
    sender: str | None = None  # AI mirror field: "client" if role==USER else "bot"

    content: str  # always the English-normalized text
    content_english: str | None = None  # AI TRD-facing mirror of `content`; not recommended for new code

    message_metadata: dict[str, Any] | None = None  # Backend message_metadata + AI extra_data (client_content, client_language nested)
    status: MessageStatus = MessageStatus.COMPLETED
    error: str | None = None

    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    token_count: int | None = None  # derived = prompt_tokens + completion_tokens where known

    message_type: str | None = None  # text, voice, file, image
    attachments: list[Any] | None = None
    language: str | None = None
    position: int | None = None  # ordinal position in conversation

    external_message_id: Indexed(str) | None = None  # type: ignore[valid-type]
    user_id: str | None = None  # AI: operator who sent an OPERATOR-role message

    class Settings:
        name = "messages"
        # Names match MongoDB's auto-generated default (fieldname_direction) — the live
        # database already has these indexes under the default names.
        indexes = [
            IndexModel([("conversation_id", 1), ("created_at", 1)], name="conversation_id_1_created_at_1"),
            IndexModel(["external_message_id"], name="external_message_id_1"),
        ]

    def set_role(self, role: MessageRole) -> None:
        """Set role and keep the `sender` mirror field in sync (Mongo has no triggers)."""
        self.role = role
        self.sender = "client" if role == MessageRole.USER else "bot"

    def to_dict(self, exclude: set[str] | None = None) -> dict:
        """Serialize matching the pre-migration Backend API shape (message_metadata -> metadata on the wire)."""
        return {
            "id": str(self.id),
            "conversation_id": str(self.conversation_id),
            "role": self.role.value if hasattr(self.role, "value") else self.role,
            "content": self.content,
            "metadata": self.message_metadata,
            "attachments": self.attachments,
            "status": self.status.value if hasattr(self.status, "value") else self.status,
            "error": self.error,
            "token_count": self.token_count,
            "position": self.position,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }

    async def save(self, *args: Any, **kwargs: Any) -> Any:
        """Touch updated_at like the base class, but default it to created_at on first save.

        AI-originated messages were historically immutable (no updated_at) — this keeps
        new writes consistent with the unified schema's "defaults to created_at" note.
        """
        if self.updated_at is None:
            self.updated_at = self.created_at or datetime.now(UTC)
        return await super().save(*args, **kwargs)
