"""Writing Style Profile model — stores analyzed writing style characteristics for individuals."""

from datetime import datetime
from typing import Any

from pydantic import Field
from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class WritingStyleProfile(MongoBaseDocument):
    """Analyzed writing style characteristics for a person; used by ghostwriter/drafting features.

    Note: embeddings for this profile are stored in the vector database (Qdrant/Pinecone/etc.), not here.
    """

    tenant_id: str
    person_identifier: str
    person_name: str | None = None
    person_role: str | None = None
    tone_characteristics: dict[str, Any] | None = Field(default_factory=dict)
    vocabulary_patterns: dict[str, Any] | None = Field(default_factory=dict)
    sentence_metrics: dict[str, Any] | None = Field(default_factory=dict)
    communication_patterns: dict[str, Any] | None = Field(default_factory=dict)
    sample_count: int | None = 0
    confidence_score: float | None = 0.0
    last_analyzed_at: datetime | None = None

    class Settings:
        name = "writing_style_profiles"
        indexes = [
            IndexModel(["tenant_id", "person_identifier"], name="idx_writing_style_tenant_person"),
            IndexModel(["tenant_id"], name="idx_writing_style_tenant"),
            IndexModel(["person_identifier"], name="idx_writing_style_person"),
        ]
