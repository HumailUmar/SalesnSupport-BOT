"""Agent webhook configuration and event-log Document models."""

from datetime import datetime
from typing import Any

from beanie import Indexed
from pydantic import Field
from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class AgentWebhook(MongoBaseDocument):
    """Webhook configuration for triggering agents from external events (GitHub, ClickUp, Jira, Slack, custom)."""

    agent_id: Indexed(str)
    name: str
    provider: Indexed(str)
    event_types: list[Any] | None = None
    webhook_url: Indexed(str, unique=True)
    secret: str | None = None
    is_active: bool = True
    config: dict[str, Any] | None = None
    retry_config: dict[str, Any] | None = Field(default_factory=lambda: {"max_retries": 3, "retry_delay": 60})
    success_count: int = 0
    failure_count: int = 0
    last_triggered_at: datetime | None = None

    class Settings:
        name = "agent_webhooks"
        indexes = [IndexModel([("is_active", 1), ("provider", 1)], name="idx_webhook_active_provider")]

class AgentWebhookEvent(MongoBaseDocument):
    """Individual webhook event deliveries and their processing status/results."""

    webhook_id: Indexed(str)
    event_id: str | None = None
    event_type: Indexed(str)
    payload: dict[str, Any]
    parsed_data: dict[str, Any] | None = None
    status: str = "pending"
    error_message: str | None = None
    retry_count: int = 0
    agent_execution_id: str | None = None
    processing_started_at: datetime | None = None
    processing_completed_at: datetime | None = None

    class Settings:
        name = "agent_webhook_events"
        indexes = [
            IndexModel([("webhook_id", 1), ("status", 1)], name="idx_webhook_event_status"),
            IndexModel([("webhook_id", 1), ("created_at", 1)], name="idx_webhook_event_created"),
            IndexModel([("event_type", 1), ("status", 1)], name="idx_event_type_status"),
            IndexModel([("webhook_id", 1), ("event_id", 1)], name="idx_webhook_event_delivery_id"),
        ]
