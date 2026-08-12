"""Wiki Article and Compilation Job models for Knowledge Autopilot.

WikiArticle stores auto-generated wiki pages from knowledge base documents.
WikiCompilationJob tracks compilation runs.
"""

from datetime import datetime
from typing import Any

from pydantic import Field
from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class WikiArticle(MongoBaseDocument):
    """An auto-generated wiki article from knowledge base documents."""

    tenant_id: str
    knowledge_base_id: str
    title: str
    slug: str
    content: str = ""
    category: str = "general"
    summary: str | None = None
    source_documents: list[Any] = Field(default_factory=list)
    backlinks: list[Any] = Field(default_factory=list)
    forward_links: list[Any] = Field(default_factory=list)
    auto_generated: bool = True
    last_compiled_at: datetime | None = None
    staleness_score: float = 0.0
    status: str = "published"

    class Settings:
        name = "wiki_articles"
        indexes = [
            IndexModel(["knowledge_base_id"], name="ix_wiki_articles_knowledge_base_id"),
            IndexModel(["slug"], name="ix_wiki_articles_slug"),
        ]

class WikiCompilationJob(MongoBaseDocument):
    """Tracks a wiki compilation run (batch generation/update of wiki articles from a knowledge base)."""

    tenant_id: str
    knowledge_base_id: str
    status: str = "running"
    started_at: datetime | None = None
    completed_at: datetime | None = None
    articles_created: int = 0
    articles_updated: int = 0
    errors: list[Any] = Field(default_factory=list)
    compilation_metadata: dict[str, Any] | None = Field(default_factory=dict)

    class Settings:
        name = "wiki_compilation_jobs"
        indexes = [
            IndexModel(["knowledge_base_id"], name="ix_wiki_compilation_jobs_knowledge_base_id"),
        ]
