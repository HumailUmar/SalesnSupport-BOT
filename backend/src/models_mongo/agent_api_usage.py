"""AgentApiUsage Document model — usage statistics for agent API keys."""

from typing import Any

from beanie import Indexed

from src.models_mongo.base import MongoBaseDocument

class AgentApiUsage(MongoBaseDocument):
    """Tracks usage statistics of agent API keys for analytics, billing, and rate limiting."""

    api_key_id: Indexed(str)
    endpoint: Indexed(str)
    method: str
    status_code: Indexed(int)
    response_time_ms: int | None = None
    tokens_used: int | None = None
    ip_address: Indexed(str) | None = None
    user_agent: str | None = None
    request_metadata: dict[str, Any] | None = None
    error_message: str | None = None

    class Settings:
        name = "agent_api_usages"
