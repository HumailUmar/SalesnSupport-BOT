"""Beanie counterpart of app.models.dedupe.ProcessedMessageId
(MySQL `processed_message_ids` table).

Phase 2 dedupe ledger. Field-for-field port — see DATABASE_SCHEMA.md #20.
Multi-tenant isolation key: `product_id` (see
UNIFIED_DATABASE_SCHEMA.md's "Multi-tenant isolation key" section) —
every query against this collection must filter by it.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import Field
from pymongo import ASCENDING, IndexModel

from app.mongo.documents.base import UUIDDocument, utcnow


class ProcessedMessageId(UUIDDocument):
    product_id: str
    message_id: str
    processed_at: datetime = Field(default_factory=utcnow)
    expires_at: datetime | None = None

    class Settings:
        name = "processed_message_ids"
        indexes = [
            IndexModel([("product_id", ASCENDING)]),
            IndexModel([("message_id", ASCENDING)], unique=True),
        ]
