"""Knowledge Base Brain models: per-DataSource sync cursors, canonical entities, and knowledge-graph relationships."""

from datetime import datetime
from typing import Any

from beanie import Indexed
from pydantic import Field
from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class KBSyncCursor(MongoBaseDocument):
    """Persistent incremental sync cursor per DataSource feeding a KnowledgeBase."""

    tenant_id: Indexed(str)  # type: ignore[valid-type]
    knowledge_base_id: Indexed(str)  # type: ignore[valid-type]
    data_source_id: Indexed(str)  # type: ignore[valid-type]
    cursor_type: str
    cursor_value: str
    docs_seen: int = 0

    class Settings:
        name = "kb_sync_cursors"
        indexes = [
            IndexModel(["data_source_id", "cursor_type"], name="uq_kb_cursor_source_type"),
        ]

class KBEntity(MongoBaseDocument):
    """Canonical entity resolved across multiple data sources within a KnowledgeBase."""

    tenant_id: Indexed(str)  # type: ignore[valid-type]
    knowledge_base_id: Indexed(str)  # type: ignore[valid-type]
    entity_type: Indexed(str)  # type: ignore[valid-type]
    canonical_name: str
    email: Indexed(str) | None = None  # type: ignore[valid-type]
    identifiers: dict[str, Any] = Field(default_factory=dict)
    display_names: list[Any] = Field(default_factory=list)

    class Settings:
        name = "kb_entities"
        indexes = [
            IndexModel(["knowledge_base_id", "email"], name="uq_kb_entity_kb_email"),
        ]

class KBRelationship(MongoBaseDocument):
    """Typed directional edge in the knowledge graph (entity->entity or entity->document)."""

    tenant_id: Indexed(str)  # type: ignore[valid-type]
    knowledge_base_id: Indexed(str)  # type: ignore[valid-type]
    source_entity_id: str | None = None
    target_entity_id: str | None = None
    source_doc_id: str | None = None
    relation_type: Indexed(str)  # type: ignore[valid-type]
    rel_metadata: dict[str, Any] = Field(default_factory=dict)
    occurred_at: datetime | None = None

    class Settings:
        name = "kb_relationships"
