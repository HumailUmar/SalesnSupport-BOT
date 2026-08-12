"""AgentTemplate Document model — pre-built role-based agent configurations available to clone."""

from typing import Any

from beanie import Indexed
from pydantic import Field

from src.models_mongo.base import MongoBaseDocument

class AgentTemplate(MongoBaseDocument):
    """Pre-built role-based agent configurations that users can clone to quickly create new agents."""

    name: Indexed(str)
    slug: Indexed(str, unique=True)
    description: str | None = None
    category: Indexed(str)
    system_prompt: str
    tags: list[Any] | None = Field(default_factory=list)
    suggested_tools: list[Any] | None = Field(default_factory=list)
    icon: str | None = None
    color: str | None = None
    is_active: bool = True
    usage_count: int = 0

    class Settings:
        name = "agent_templates"
