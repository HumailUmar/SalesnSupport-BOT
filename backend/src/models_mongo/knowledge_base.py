"""KnowledgeBase Document model — UNIFIED collection, jointly owned with the AI Engine module.

Schema source of truth: UNIFIED_DATABASE_SCHEMA.md ("Unified Collection: knowledge_bases"),
merging Backend `knowledge_bases` (models/knowledge_base.py) + AI Engine `knowledge_bases`
(app/models/knowledge.py). MongoDB is schemaless, so both services independently defining a
typed Beanie view over this collection is safe; this class carries the full merged field set
so either service's writes/reads round-trip cleanly.
"""

import logging
from enum import StrEnum
from typing import Any

from beanie import Indexed
from pydantic import Field
from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

logger = logging.getLogger(__name__)

class VectorDBProvider(StrEnum):
    """Supported vector database providers (Backend enum)."""

    QDRANT = "QDRANT"
    PINECONE = "PINECONE"
    WEAVIATE = "WEAVIATE"
    CHROMA = "CHROMA"
    MILVUS = "MILVUS"

class EmbeddingProvider(StrEnum):
    """Supported embedding providers (Backend enum)."""

    SENTENCE_TRANSFORMERS = "SENTENCE_TRANSFORMERS"
    OPENAI = "OPENAI"
    COHERE = "COHERE"
    HUGGINGFACE = "HUGGINGFACE"
    LITELLM = "LITELLM"

class KnowledgeBaseStatus(StrEnum):
    """Knowledge base status (Backend enum; canonical — `enabled` below mirrors this)."""

    ACTIVE = "ACTIVE"
    INACTIVE = "INACTIVE"
    ERROR = "ERROR"
    INITIALIZING = "INITIALIZING"

class ChunkingStrategy(StrEnum):
    """Chunking strategies for different content types (Backend's richer value set)."""

    FIXED = "FIXED"
    SEMANTIC = "SEMANTIC"
    EMAIL = "EMAIL"
    SLACK = "SLACK"
    DOCUMENT = "DOCUMENT"
    CODE = "CODE"

class KnowledgeBase(MongoBaseDocument):
    """Unified knowledge base configuration, shared by Backend and the AI Engine module."""

    tenant_id: Indexed(str)  # type: ignore[valid-type]
    owner_user_id: str | None = None  # AI `user_id` — kept parallel to tenant_id, not merged

    name: str
    description: str | None = None

    status: KnowledgeBaseStatus = KnowledgeBaseStatus.INACTIVE
    enabled: bool = False  # AI mirror field: must be kept == (status == ACTIVE) by writers

    is_global: bool = False  # Backend: available to all agents in tenant

    # Vector DB configuration (Backend)
    vector_db_provider: VectorDBProvider | None = None
    vector_db_config: dict[str, Any] | None = Field(default_factory=dict)

    # Embedding configuration (both — loosened to free string per unified schema)
    embedding_provider: str | None = None
    embedding_model: str | None = None
    embedding_api_base: str | None = None  # AI: custom endpoint override
    embedding_dimension: int | None = 768  # AI, default 768
    embedding_config: dict[str, Any] | None = Field(default_factory=dict)  # may contain encrypted api_key

    # Chunking configuration
    chunking_strategy: ChunkingStrategy = ChunkingStrategy.FIXED
    chunk_size: int = 1500
    chunk_overlap: int = 150
    min_chunk_size: int | None = 500
    max_chunk_size: int | None = 3000
    chunk_semantic_threshold: float | None = None  # AI
    chunk_parent_enabled: bool | None = None  # AI: parent/child chunk hierarchy
    chunking_config: dict[str, Any] | None = Field(default_factory=dict)

    # Retrieval configuration (AI)
    retrieval_mode: str | None = "hybrid"
    retrieval_top_k: int | None = None
    retrieval_candidate_k: int | None = None
    rerank_enabled: bool | None = None
    rerank_top_n: int | None = None
    rerank_provider: str | None = None
    rerank_model: str | None = None
    retrieval_bm25_enabled: bool | None = None
    retrieval_bm25_k1: float | None = None
    retrieval_bm25_b: float | None = None
    retrieval_query_rewrite_enabled: bool | None = None
    retrieval_query_rewrite_count: int | None = None
    indexed_embedding_key: str | None = None  # AI: "provider|model|dim|base" of last successful full index
    reindex_status: str = "idle"  # AI

    # Denormalized counters (Backend) — recompute against documents/document_chunks
    total_documents: int = 0
    total_chunks: int = 0

    class Settings:
        name = "knowledge_bases"
        # Name matches MongoDB's auto-generated default — the live database already has
        # this index under the default name.
        indexes = [IndexModel(["tenant_id"], name="tenant_id_1")]

    def set_status(self, status: KnowledgeBaseStatus) -> None:
        """Set status and keep the `enabled` mirror field in sync (Mongo has no triggers)."""
        self.status = status
        self.enabled = status == KnowledgeBaseStatus.ACTIVE

    def get_embedding_config_decrypted(self) -> dict:
        """Get embedding config with decrypted API key."""
        if not self.embedding_config:
            return {}
        config = self.embedding_config.copy()
        if "api_key" in config and config["api_key"]:
            from src.services.agents.security import decrypt_value

            try:
                config["api_key"] = decrypt_value(config["api_key"])
                logger.debug(f"Decrypted API key for knowledge base: {self.name}")
            except Exception as e:
                logger.error(f"Failed to decrypt API key for knowledge base {self.name}: {e}")
        return config

    def set_embedding_config_encrypted(self, config: dict) -> None:
        """Set embedding config with encrypted API key."""
        if not config:
            self.embedding_config = {}
            return
        config_copy = config.copy()
        if "api_key" in config_copy and config_copy["api_key"]:
            if not config_copy["api_key"].startswith("gAAAAA"):
                from src.services.agents.security import encrypt_value

                try:
                    config_copy["api_key"] = encrypt_value(config_copy["api_key"])
                    logger.info(f"Encrypted API key for knowledge base: {getattr(self, 'name', 'new')}")
                except Exception as e:
                    logger.error(f"Failed to encrypt API key: {e}")
                    raise
        self.embedding_config = config_copy

    def get_vector_db_config_decrypted(self) -> dict:
        """Get vector DB config with decrypted API key."""
        if not self.vector_db_config:
            return {}
        config = self.vector_db_config.copy()
        if "api_key" in config and config["api_key"]:
            from src.services.agents.security import decrypt_value

            try:
                config["api_key"] = decrypt_value(config["api_key"])
                logger.debug(f"Decrypted vector DB API key for knowledge base: {self.name}")
            except Exception as e:
                logger.error(f"Failed to decrypt vector DB API key for knowledge base {self.name}: {e}")
        return config

    def set_vector_db_config_encrypted(self, config: dict) -> None:
        """Set vector DB config with encrypted API key."""
        if not config:
            self.vector_db_config = {}
            return
        config_copy = config.copy()
        if "api_key" in config_copy and config_copy["api_key"]:
            if not config_copy["api_key"].startswith("gAAAAA"):
                from src.services.agents.security import encrypt_value

                try:
                    config_copy["api_key"] = encrypt_value(config_copy["api_key"])
                    logger.info(f"Encrypted vector DB API key for knowledge base: {getattr(self, 'name', 'new')}")
                except Exception as e:
                    logger.error(f"Failed to encrypt vector DB API key: {e}")
                    raise
        self.vector_db_config = config_copy

    def __repr__(self) -> str:
        return f"<KnowledgeBase(id={self.id}, name={self.name}, provider={self.vector_db_provider})>"
