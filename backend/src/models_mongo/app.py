"""App model — a configured AI application with prompts/model settings; container for Conversations."""

from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import Field

from src.models_mongo.base import MongoBaseDocument

class AppMode(str, Enum):
    """App execution modes."""

    COMPLETION = "COMPLETION"
    CHAT = "CHAT"
    AGENT = "AGENT"
    WORKFLOW = "WORKFLOW"

class AppStatus(str, Enum):
    """App status."""

    DRAFT = "DRAFT"
    ACTIVE = "ACTIVE"
    INACTIVE = "INACTIVE"
    ARCHIVED = "ARCHIVED"

class App(MongoBaseDocument):
    """A configured AI application with prompts/model settings; container for Conversations."""

    tenant_id: str
    created_by: str
    updated_by: str | None = None
    name: str
    description: str | None = None
    mode: AppMode = AppMode.CHAT
    icon: str = "🤖"
    icon_background: str = "#6366F1"
    # Named model_config_data (not model_config) because `model_config` is reserved by Pydantic v2.
    model_config_data: dict[str, Any] = Field(default_factory=dict)
    app_config: dict[str, Any] = Field(default_factory=dict)
    status: AppStatus = AppStatus.DRAFT
    deleted_at: datetime | None = None
    deleted_by: str | None = None

    class Settings:
        name = "apps"
