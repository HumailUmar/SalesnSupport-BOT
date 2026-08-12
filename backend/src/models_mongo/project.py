"""Lightweight project context grouping agents and sharing state; task management delegated to external PM tools."""

from enum import Enum
from typing import Any

from pydantic import Field

from src.models_mongo.base import MongoBaseDocument

class ProjectStatus(str, Enum):
    """Project status options."""

    ACTIVE = "active"
    ON_HOLD = "on_hold"
    COMPLETED = "completed"
    ARCHIVED = "archived"

class Project(MongoBaseDocument):
    """Lightweight project context grouping agents and sharing state (task management is delegated externally)."""

    tenant_id: str
    name: str
    description: str | None = None
    status: str = ProjectStatus.ACTIVE.value
    knowledge_base_id: str | None = None
    external_project_ref: dict[str, Any] | None = Field(default_factory=dict)
    shared_context: dict[str, Any] | None = Field(default_factory=dict)
    project_settings: dict[str, Any] | None = Field(default_factory=dict)

    class Settings:
        name = "projects"

    def get_context_value(self, key: str, default: Any = None) -> Any:
        """Get a value from shared context."""
        if not self.shared_context:
            return default
        return self.shared_context.get(key, default)

    def set_context_value(self, key: str, value: Any) -> None:
        """Set a value in shared context."""
        if self.shared_context is None:
            self.shared_context = {}
        self.shared_context[key] = value

    def get_external_ref(self, provider: str) -> str | None:
        """Get external project reference for a provider (jira, clickup, github)."""
        if not self.external_project_ref:
            return None
        return self.external_project_ref.get(provider)

    @property
    def is_active(self) -> bool:
        """Check if project is active."""
        return self.status == ProjectStatus.ACTIVE.value
