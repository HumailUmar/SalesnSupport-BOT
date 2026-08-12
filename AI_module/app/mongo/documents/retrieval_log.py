"""Beanie counterpart of app.models.retrieval_log.RetrievalLog
(MySQL `retrieval_logs` table).

RAG retrieval observability — one row per search, write-once (no `updated_at`
in the original model). Field-for-field port — see DATABASE_SCHEMA.md #16.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import Field
from pymongo import ASCENDING, IndexModel

from app.mongo.documents.base import UUIDDocument, utcnow


class RetrievalLog(UUIDDocument):
    user_id: str | None = None
    knowledge_base_id: str | None = None
    conversation_id: str | None = None
    source: str = "chat"
    query: str
    query_variant_count: int = 1
    retrieval_mode: str = "hybrid"
    hit_count: int = 0
    zero_result: bool = True
    duration_ms: int = 0
    hits_summary: list | None = None
    created_at: datetime = Field(default_factory=utcnow)

    class Settings:
        name = "retrieval_logs"
        indexes = [
            IndexModel([("user_id", ASCENDING)]),
            IndexModel([("knowledge_base_id", ASCENDING)]),
            IndexModel([("conversation_id", ASCENDING)]),
            IndexModel([("created_at", ASCENDING)]),
        ]
