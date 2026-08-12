"""AgentVersion Document model — version snapshot of an agent's configuration for rollback and audit history."""

from typing import Any

from beanie import Indexed

from src.models_mongo.base import MongoBaseDocument

class AgentVersion(MongoBaseDocument):
    """Version snapshot of an agent's configuration for rollback and audit history."""

    agent_id: Indexed(str)
    tenant_id: Indexed(str)
    created_by: str | None = None
    version_number: int
    change_description: str | None = None
    snapshot: dict[str, Any]
    changed_fields: dict[str, Any] | None = None

    class Settings:
        name = "agent_versions"
