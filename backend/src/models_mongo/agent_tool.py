"""AgentTool Document model — agent-specific tool configurations."""

from typing import Any

from beanie import Indexed
from pydantic import Field
from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class AgentTool(MongoBaseDocument):
    """Agent-specific tool configurations (encrypted API keys/settings per tool per agent)."""

    agent_id: Indexed(str)
    tool_name: Indexed(str)
    config: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True
    oauth_app_id: str | None = None
    custom_tool_id: Indexed(str) | None = None
    operation_id: str | None = None
    slack_bot_id: str | None = None

    class Settings:
        name = "agent_tools"
        indexes = [
            IndexModel([("agent_id", 1), ("tool_name", 1)], unique=True, name="uq_agent_tool"),
            IndexModel([("enabled", 1)]),
        ]

    def to_dict(self, include_config: bool = False) -> dict:
        """Serialize, optionally excluding `config` (may contain sensitive data)."""
        data = super().to_dict()
        if not include_config:
            data.pop("config", None)
        return data
