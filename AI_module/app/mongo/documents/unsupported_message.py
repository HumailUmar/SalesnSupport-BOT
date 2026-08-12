"""Beanie counterpart of app.models.unsupported_message.UnsupportedMessageLog
(MySQL `unsupported_message_log` table).

Phase 2 audit trail for inbound types the bot can't act on. Field-for-field
port — see DATABASE_SCHEMA.md #21. Multi-tenant isolation key: `product_id`.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import Field
from pymongo import ASCENDING, IndexModel

from app.mongo.documents.base import UUIDDocument, utcnow


class UnsupportedMessageLog(UUIDDocument):
    product_id: str
    conversation_id: str | None = None
    message_type: str
    raw_payload: dict | None = None
    created_at: datetime = Field(default_factory=utcnow)

    class Settings:
        name = "unsupported_message_log"
        indexes = [
            IndexModel([("product_id", ASCENDING)]),
            IndexModel([("conversation_id", ASCENDING)]),
        ]
