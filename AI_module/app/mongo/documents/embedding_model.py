"""Beanie counterpart of app.models.embedding_model.EmbeddingModel
(MySQL `embedding_models` table).

User-uploaded local embedding models. Field-for-field port — see
DATABASE_SCHEMA.md #6.
"""

from __future__ import annotations

from pymongo import ASCENDING, IndexModel

from app.mongo.documents.base import TimestampedDocument


class EmbeddingModel(TimestampedDocument):
    user_id: str
    name: str
    status: str = "processing"  # processing, ready, failed
    dimension: int = 0
    file_size: int = 0
    error_message: str | None = None

    class Settings:
        name = "embedding_models"
        indexes = [IndexModel([("user_id", ASCENDING)])]
