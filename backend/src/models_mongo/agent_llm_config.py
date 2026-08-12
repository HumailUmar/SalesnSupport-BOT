"""AgentLLMConfig Document model — multiple LLM configurations per agent."""

from typing import Any

from beanie import Indexed
from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class AgentLLMConfig(MongoBaseDocument):
    """Stores multiple LLM configurations per agent (provider, model, credentials, routing rules)."""

    tenant_id: Indexed(str)
    agent_id: Indexed(str)
    name: str
    provider: str
    model_name: str
    api_key: str
    api_base: str | None = None
    temperature: float | None = 0.7
    max_tokens: int | None = None
    top_p: float | None = None
    additional_params: dict[str, Any] | None = None
    is_default: bool = False
    display_order: int = 0
    enabled: bool = True
    routing_rules: dict[str, Any] | None = None
    routing_weight: float | None = None

    class Settings:
        name = "agent_llm_configs"
        indexes = [
            IndexModel([("is_default", 1)]),
            IndexModel([("enabled", 1)]),
        ]
