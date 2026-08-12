"""Document Document model — UNIFIED collection, jointly owned with the AI Engine module.

Schema source of truth: UNIFIED_DATABASE_SCHEMA.md ("Unified Collection: documents"), merging
Backend `documents` (models/document.py) + AI Engine `documents` (app/models/knowledge.py). See
knowledge_base.py's module docstring for why this Backend-defined Beanie class is safe
alongside the AI Engine's own model of the same collection.
"""

from datetime import datetime
from enum import StrEnum
from typing import Any

from beanie import Indexed
from pydantic import Field
from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class DocumentStatus(StrEnum):
    """Union of Backend's PENDING/PROCESSING/COMPLETED/ERROR/ARCHIVED and AI's pending/processing/indexed/failed."""

    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"  # AI `indexed` maps here
    ERROR = "ERROR"  # AI `failed` maps here
    ARCHIVED = "ARCHIVED"

class Document(MongoBaseDocument):
    """Unified knowledge document, shared by Backend and the AI Engine module."""

    tenant_id: Indexed(str) | None = None  # type: ignore[valid-type] — nullable until AI's tenant model is reconciled
    knowledge_base_id: Indexed(str)  # type: ignore[valid-type] — references unified knowledge_bases

    title: str
    content: str | None = None
    content_type: str = "text"  # text/html/markdown/pdf/csv
    source_type: str | None = None  # ingestion origin: slack, gmail, csv, manual, etc.
    external_url: str | None = None
    external_id: str | None = None
    data_source_id: str | None = None

    status: DocumentStatus = DocumentStatus.PENDING
    error: str | None = None
    chunk_count: int = 0  # denormalized count of this document's chunks in document_chunks

    word_count: int | None = None
    char_count: int | None = None

    s3_bucket: str | None = None
    s3_key: str | None = None
    s3_url: str | None = None
    file_size: int | None = None
    mime_type: str | None = None
    original_filename: str | None = None
    upload_source: str = "data_source"  # ui/api/data_source

    has_images: bool = False
    image_count: int = 0
    images: list[Any] | None = None

    doc_metadata: dict[str, Any] | None = None  # e.g. {channel, user, timestamp}

    source_created_at: datetime | None = None
    source_updated_at: datetime | None = None

    class Settings:
        name = "documents"
        # Names match MongoDB's auto-generated default (fieldname_direction) — the live
        # database already has these indexes under the default names.
        indexes = [
            IndexModel(["tenant_id"], name="tenant_id_1"),
            IndexModel(["knowledge_base_id"], name="knowledge_base_id_1"),
        ]
