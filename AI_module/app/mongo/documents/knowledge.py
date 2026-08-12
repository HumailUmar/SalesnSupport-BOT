"""Beanie documents for the unified `knowledge_bases`, `documents`, and
`document_chunks` collections.

Merged shapes from UNIFIED_DATABASE_SCHEMA.md's corresponding "Unified
Collection" sections — Backend's Postgres tables + this module's MySQL
`knowledge_bases`/`documents`/`document_chunks` (itself folded together with
Backend's `document_segments`), reconciled field-by-field. Replaces
`app.models.knowledge.KnowledgeBase/Document/DocumentChunk` entirely.

`KnowledgeBase.enabled` is a derived mirror of `status == "ACTIVE"`, kept for
this module's existing call sites — synced by the `@before_event` hook below,
same mechanism as `Conversation.is_active`.

`chunk_size`/`chunk_overlap` differing defaults between the two source
schemas (Backend: 1500/150, AI: 500/50) is not a functional conflict per the
unified doc — it's a per-knowledge-base configured value either way. This
module's default (500/50) is kept since it owns knowledge-base creation calls
today; a differing default in a new Backend-created KB is not a bug.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import Field
from pymongo import ASCENDING, IndexModel

from beanie import Insert, Replace, Save, before_event

from app.mongo.documents.base import UUIDDocument, utcnow

KB_STATUS_VALUES = {"ACTIVE", "INACTIVE", "ERROR", "INITIALIZING"}
DOCUMENT_STATUS_VALUES = {"PENDING", "PROCESSING", "COMPLETED", "ERROR", "ARCHIVED"}
# TRD §4.5 file reading: how the sales-field extraction pass went, tracked
# separately from `Document.status` (which is about the text/chunk pipeline).
# A document can be read perfectly and still yield no usable fields.
DOCUMENT_EXTRACTION_STATUS_VALUES = {"PENDING", "COMPLETED", "UNSUPPORTED", "ERROR"}


class KnowledgeBase(UUIDDocument):
    tenant_id: str | None = None
    owner_user_id: str | None = None  # was AI's user_id
    name: str
    description: str | None = None
    status: str = "ACTIVE"
    enabled: bool = True  # derived mirror of status == "ACTIVE"; see hook below
    is_global: bool = False
    vector_db_provider: str | None = None
    vector_db_config: dict | None = None
    embedding_provider: str | None = None
    embedding_model: str | None = None
    embedding_api_base: str | None = None
    embedding_dimension: int | None = 768
    embedding_config: dict | None = None
    chunking_strategy: str = "fixed"
    chunk_size: int = 500
    chunk_overlap: int = 50
    min_chunk_size: int | None = 80
    max_chunk_size: int | None = None
    chunk_semantic_threshold: float | None = 0.7
    chunk_parent_enabled: bool | None = True
    chunking_config: dict | None = None
    retrieval_mode: str | None = "hybrid"
    retrieval_top_k: int | None = 5
    retrieval_candidate_k: int | None = 20
    rerank_enabled: bool | None = True
    rerank_top_n: int | None = 5
    rerank_provider: str | None = "lexical"
    rerank_model: str | None = None
    retrieval_bm25_enabled: bool | None = True
    retrieval_bm25_k1: float | None = 1.5
    retrieval_bm25_b: float | None = 0.75
    retrieval_query_rewrite_enabled: bool | None = False
    retrieval_query_rewrite_count: int | None = 3
    indexed_embedding_key: str | None = None
    reindex_status: str = "idle"
    total_documents: int = 0
    total_chunks: int = 0
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)

    @before_event(Insert, Replace, Save)
    def _sync_derived_fields(self) -> None:
        self.enabled = self.status == "ACTIVE"
        self.updated_at = utcnow()

    class Settings:
        name = "knowledge_bases"
        indexes = [IndexModel([("tenant_id", ASCENDING)])]


class Document(UUIDDocument):
    tenant_id: str | None = None
    # Optional since TRD §4.5: a file a CLIENT shares mid-conversation is not
    # knowledge-base content and must never be retrievable as if it were --
    # it belongs to one conversation, not to a product's knowledge. Every
    # knowledge-base import still sets it.
    knowledge_base_id: str | None = None
    title: str
    content: str | None = None
    content_type: str = "text"
    source_type: str | None = None
    external_url: str | None = None
    external_id: str | None = None
    data_source_id: str | None = None
    status: str = "PENDING"
    error: str | None = None
    chunk_count: int = 0
    word_count: int | None = None
    char_count: int | None = None
    s3_bucket: str | None = None
    s3_key: str | None = None
    s3_url: str | None = None
    file_size: int | None = None
    mime_type: str | None = None
    original_filename: str | None = None
    upload_source: str = "data_source"
    has_images: bool | None = None
    image_count: int | None = None
    images: list | None = None
    doc_metadata: dict | None = None
    source_created_at: datetime | None = None
    source_updated_at: datetime | None = None

    # ── TRD §4.5 File & Image Reading — client uploads ──────────────────
    # A file shared by a client inside a conversation, as opposed to a
    # knowledge-base import. `conversation_id` is the link the client asked
    # for ("the relevant data ... linked to conversation id"); `product_id`
    # keeps this row inside the multi-product isolation rule
    # (ARCHITECTURE.md §5) like every other per-conversation collection.
    #
    # `extracted_fields` holds the structured sales-intake result -- name,
    # referral source, university, degree, task, deadline, length, budget --
    # each with the verbatim snippet it came from, so a wrong capture can be
    # traced back to the sentence that produced it. Absent/unknown values are
    # omitted rather than guessed.
    conversation_id: str | None = None
    product_id: str | None = None
    extracted_fields: dict | None = None
    extraction_status: str = "PENDING"
    extraction_error: str | None = None

    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)

    @before_event(Insert, Replace, Save)
    def _touch_updated_at(self) -> None:
        self.updated_at = utcnow()

    class Settings:
        name = "documents"
        indexes = [
            IndexModel([("tenant_id", ASCENDING)]),
            IndexModel([("knowledge_base_id", ASCENDING)]),
            IndexModel([("conversation_id", ASCENDING)]),
            IndexModel([("product_id", ASCENDING)]),
        ]


class DocumentChunk(UUIDDocument):
    document_id: str
    knowledge_base_id: str | None = None
    tenant_id: str | None = None
    chunk_index: int = 0
    content: str
    answer: str | None = None
    parent_content: str | None = None
    chunk_type: str = "child"  # child or parent
    word_count: int | None = None
    tokens: int | None = None
    keywords: list | None = None
    # Pointer into the external vector DB (Qdrant/Pinecone/etc.) -- the actual
    # embedding vectors are not stored in Mongo, consistent with both source designs.
    index_node_id: str | None = None
    index_node_hash: str | None = None

    # ── TRD §4.5 file reading — vectors DO live in Mongo for these ──────
    # Deliberate deviation from the line directly above, which describes the
    # knowledge-base path: that one indexes into Milvus, and Milvus is
    # DISABLED in this deployment (`/api/health` reports `"milvus":
    # "disabled"`), so a chat upload had nowhere to put its vectors at all.
    # A client's uploaded brief is a handful of chunks scoped to one
    # conversation, so storing the vector alongside the text and searching it
    # in Mongo needs no extra infrastructure. `embedding_model` is recorded
    # because vectors from different models are not comparable -- a search
    # must never mix dimensions or embedding spaces.
    conversation_id: str | None = None
    embedding: list[float] | None = None
    embedding_model: str | None = None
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
    dataset_id: str | None = None
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)

    @before_event(Insert, Replace, Save)
    def _touch_updated_at(self) -> None:
        self.updated_at = utcnow()

    class Settings:
        name = "document_chunks"
        indexes = [
            IndexModel([("document_id", ASCENDING)]),
            IndexModel([("knowledge_base_id", ASCENDING)]),
            IndexModel([("tenant_id", ASCENDING)]),
            IndexModel([("conversation_id", ASCENDING)]),
        ]
