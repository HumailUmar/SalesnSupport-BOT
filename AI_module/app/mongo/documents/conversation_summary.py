"""Beanie counterpart of app.models.conversation_summary.ConversationSummary
(MySQL `conversation_summaries` table).

Phase 3 rolling summary — one row per conversation. Field-for-field port — see
DATABASE_SCHEMA.md #22. `conversation_id`/`covers_up_to_message_id` reference
the still-MySQL-only `conversations`/`messages` tables as plain unenforced
strings (no Beanie `Link`) — this collection is AI-owned and safe to port now
even though those two jointly-owned collections wait for the Backend team;
nothing here requires them to already exist in Mongo.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import Field
from pymongo import ASCENDING, IndexModel

from beanie import Insert, Replace, Save, before_event

from app.mongo.documents.base import UUIDDocument, utcnow


class ConversationSummary(UUIDDocument):
    conversation_id: str
    product_id: str | None = None
    summary: str
    covers_up_to_message_id: str | None = None
    covers_message_count: int = 0
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
    generated_at: datetime = Field(default_factory=utcnow)

    @before_event(Insert, Replace, Save)
    def _touch_updated_at(self) -> None:
        self.updated_at = utcnow()

    class Settings:
        name = "conversation_summaries"
        indexes = [
            IndexModel([("conversation_id", ASCENDING)], unique=True),
            IndexModel([("product_id", ASCENDING)]),
        ]
