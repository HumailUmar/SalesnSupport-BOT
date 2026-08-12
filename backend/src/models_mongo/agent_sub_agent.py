"""AgentSubAgent Document model — junction for parent-child agent relationships (multi-agent/workflow systems)."""

from typing import Any

from beanie import Indexed

from src.models_mongo.base import MongoBaseDocument

class AgentSubAgent(MongoBaseDocument):
    """Junction table for parent-child agent relationships enabling multi-agent/workflow systems."""

    parent_agent_id: Indexed(str)
    sub_agent_id: Indexed(str)
    execution_order: int = 0
    is_active: bool = True
    execution_config: dict[str, Any] | None = None
    config: dict[str, Any] | None = None

    class Settings:
        name = "agent_sub_agents"
