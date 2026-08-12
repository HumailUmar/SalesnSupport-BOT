"""Pydantic schemas for knowledge base, document, and RAG search endpoints."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict


class KnowledgeBaseCreate(BaseModel):
    name: str
    description: str | None = None
    enabled: bool = True
    chunk_strategy: str | None = None
    chunk_size: int | None = None
    chunk_overlap: int | None = None
    chunk_min_size: int | None = None
    chunk_semantic_threshold: float | None = None
    chunk_parent_enabled: bool | None = None
    embedding_provider: str | None = None
    embedding_model: str | None = None
    embedding_api_base: str | None = None
    embedding_dimension: int | None = None
    retrieval_mode: str | None = None
    retrieval_top_k: int | None = None
    retrieval_candidate_k: int | None = None
    rerank_enabled: bool | None = None
    rerank_top_n: int | None = None
    retrieval_bm25_enabled: bool | None = None
    retrieval_bm25_k1: float | None = None
    retrieval_bm25_b: float | None = None
    rerank_provider: str | None = None
    rerank_model: str | None = None
    retrieval_query_rewrite_enabled: bool | None = None
    retrieval_query_rewrite_count: int | None = None


class KnowledgeBaseUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    enabled: bool | None = None
    chunk_strategy: str | None = None
    chunk_size: int | None = None
    chunk_overlap: int | None = None
    chunk_min_size: int | None = None
    chunk_semantic_threshold: float | None = None
    chunk_parent_enabled: bool | None = None
    embedding_provider: str | None = None
    embedding_model: str | None = None
    embedding_api_base: str | None = None
    embedding_dimension: int | None = None
    retrieval_mode: str | None = None
    retrieval_top_k: int | None = None
    retrieval_candidate_k: int | None = None
    rerank_enabled: bool | None = None
    rerank_top_n: int | None = None
    retrieval_bm25_enabled: bool | None = None
    retrieval_bm25_k1: float | None = None
    retrieval_bm25_b: float | None = None
    rerank_provider: str | None = None
    rerank_model: str | None = None
    retrieval_query_rewrite_enabled: bool | None = None
    retrieval_query_rewrite_count: int | None = None


class KnowledgeBaseResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    name: str
    description: str | None = None
    enabled: bool
    document_count: int
    chunk_strategy: str
    chunk_size: int
    chunk_overlap: int
    chunk_min_size: int
    chunk_semantic_threshold: float
    chunk_parent_enabled: bool
    embedding_provider: str | None = None
    embedding_model: str | None = None
    embedding_api_base: str | None = None
    embedding_dimension: int
    retrieval_mode: str
    retrieval_top_k: int
    retrieval_candidate_k: int
    rerank_enabled: bool
    rerank_top_n: int
    retrieval_bm25_enabled: bool
    retrieval_bm25_k1: float
    retrieval_bm25_b: float
    rerank_provider: str
    rerank_model: str | None = None
    retrieval_query_rewrite_enabled: bool
    retrieval_query_rewrite_count: int
    indexed_embedding_key: str | None = None
    needs_reindex: bool
    reindex_status: str
    created_at: datetime
    updated_at: datetime


class DocumentCreate(BaseModel):
    title: str
    content: str
    source: str | None = None
    source_url: str | None = None


class DocumentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    knowledge_base_id: str
    title: str
    content: str
    source: str | None = None
    source_url: str | None = None
    status: str
    chunk_count: int
    created_at: datetime
    updated_at: datetime


class DocumentListItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    knowledge_base_id: str
    title: str
    source: str | None = None
    status: str
    chunk_count: int
    file_size: int
    created_at: datetime
    updated_at: datetime


class ReindexRequest(BaseModel):
    rechunk: bool = False


class DocumentReindexResult(BaseModel):
    document_id: str
    title: str
    status: str
    chunk_count: int | None = None
    error: str | None = None


class ReindexResponse(BaseModel):
    knowledge_base_id: str
    total: int
    succeeded: int
    failed: int
    rechunk: bool
    milvus_enabled: bool
    indexed_embedding_key: str | None = None
    documents: list[DocumentReindexResult]


class SearchRequest(BaseModel):
    query: str
    knowledge_base_id: str | None = None
    top_k: int = 5


class SearchResult(BaseModel):
    document_id: str
    title: str
    content: str
    score: float
    knowledge_base_id: str
    chunk_index: int
    retrieval_mode: str


class SearchResponse(BaseModel):
    results: list[SearchResult]
    total: int
