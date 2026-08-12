"""AgentApiKey Document model — API keys for programmatic agent access."""

from datetime import datetime
from typing import Any

from beanie import Indexed
from pydantic import Field
from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class AgentApiKey(MongoBaseDocument):
    """API keys enabling external applications to interact with agents programmatically via REST API."""

    tenant_id: Indexed(str)
    agent_id: Indexed(str)
    key_name: str
    api_key: Indexed(str, unique=True)
    key_prefix: Indexed(str)
    permissions: list[str] = Field(default_factory=lambda: ["chat"])
    rate_limit_per_minute: int = 60
    rate_limit_per_hour: int = 1000
    rate_limit_per_day: int = 10000
    allowed_ips: list[str] | None = None
    allowed_origins: list[str] | None = None
    expires_at: Indexed(datetime) | None = None
    last_used_at: datetime | None = None
    is_active: bool = True
    key_metadata: dict[str, Any] | None = None

    class Settings:
        name = "agent_api_keys"
        indexes = [IndexModel([("is_active", 1)])]
