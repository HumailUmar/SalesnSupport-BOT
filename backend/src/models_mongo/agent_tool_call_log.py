"""AgentToolCallLog Document model — persisted tool-call telemetry beyond the 24h Redis TTL."""

from typing import Any

from beanie import Indexed
from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class AgentToolCallLog(MongoBaseDocument):
    """Persisted tool-call telemetry; deliberately has no FK constraints so rows survive agent/conversation deletion."""

    tenant_id: str
    agent_id: str | None = None
    conversation_id: Indexed(str) | None = None
    message_id: str | None = None
    tool_name: str
    tool_args: dict[str, Any] | None = None
    tool_result: dict[str, Any] | None = None
    success: bool = True
    duration_ms: int | None = None
    retry_count: int = 0
    error_message: str | None = None

    class Settings:
        name = "agent_tool_call_logs"
        indexes = [
            IndexModel(
                [("tenant_id", 1), ("agent_id", 1), ("created_at", 1)], name="ix_tool_call_tenant_agent_created"
            ),
            IndexModel([("conversation_id", 1), ("created_at", 1)], name="ix_tool_call_conversation_created"),
            IndexModel([("tenant_id", 1), ("success", 1)], name="ix_tool_call_tenant_success"),
        ]
