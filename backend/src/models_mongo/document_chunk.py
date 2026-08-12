"""DocumentChunk Document model — UNIFIED collection, jointly owned with the AI Engine module.

Schema source of truth: UNIFIED_DATABASE_SCHEMA.md ("Unified Collection: document_chunks"),
merging Backend `document_segments` (models/document_segment.py) + AI Engine `document_chunks`
(app/models/knowledge.py). See knowledge_base.py's module docstring for why this
Backend-defined Beanie class is safe alongside the AI Engine's own model of the same collection.

Note: the actual embedding vectors are not stored in Mongo by either source system — only
pointers into the external vector DB (Qdrant/Pinecone/etc.) via index_node_id/index_node_hash.
"""

from datetime import datetime

from beanie import Indexed
from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class DocumentChunk(MongoBaseDocument):
    """Unified document chunk/segment, shared by Backend and the AI Engine module."""

    document_id: Indexed(str)  # type: ignore[valid-type] — references unified documents
    knowledge_base_id: Indexed(str) | None = None  # type: ignore[valid-type] — denormalized
    tenant_id: Indexed(str) | None = None  # type: ignore[valid-type] — denormalized

    chunk_index: int = 0
    content: str
    answer: str | None = None  # Backend: Q&A-paired answer text
    parent_content: str | None = None  # AI: small-to-big hierarchical retrieval parent chunk
    chunk_type: str = "child"  # child or parent

    word_count: int | None = None
    tokens: int | None = None
    keywords: list[str] | None = None

    index_node_id: str | None = None  # pointer into the external vector DB
    index_node_hash: str | None = None

    hit_count: int = 0
    enabled: bool = True
    disabled_at: datetime | None = None
    disabled_by: str | None = None

    status: str = "waiting"
    error: str | None = None

    created_by: str | None = None
    updated_by: str | None = None

    indexing_at: datetime | None = None
    completed_at: datetime | None = None
    stopped_at: datetime | None = None

    dataset_id: str | None = None  # optional link to Backend's separate datasets collection

    class Settings:
        name = "document_chunks"
        # Names match MongoDB's auto-generated default (fieldname_direction) — the live
        # database already has these indexes under the default names.
        indexes = [
            IndexModel(["document_id"], name="document_id_1"),
            IndexModel(["knowledge_base_id"], name="knowledge_base_id_1"),
            IndexModel(["tenant_id"], name="tenant_id_1"),
        ]
