"""AgentKnowledgeBase Document model — association between agents and knowledge bases."""

from typing import Any

from beanie import Indexed
from pydantic import Field

from src.models_mongo.base import MongoBaseDocument

class AgentKnowledgeBase(MongoBaseDocument):
    """Association (junction) between agents and knowledge bases, with per-pair retrieval configuration."""

    agent_id: Indexed(str)
    knowledge_base_id: Indexed(str)
    retrieval_config: dict[str, Any] | None = Field(default_factory=dict)
    is_active: bool = True

    class Settings:
        name = "agent_knowledge_bases"
