"""Dataset model for knowledge base management."""

from typing import Any

from src.models_mongo.base import MongoBaseDocument

class Dataset(MongoBaseDocument):
    """Collection of documents forming a searchable knowledge base, with its own embedding configuration."""

    tenant_id: str
    name: str
    description: str | None = None
    embedding_model: str = "text-embedding-3-small"
    embedding_dimension: int = 1536
    retrieval_model_config: dict[str, Any] | None = None
    created_by: str | None = None

    class Settings:
        name = "datasets"
