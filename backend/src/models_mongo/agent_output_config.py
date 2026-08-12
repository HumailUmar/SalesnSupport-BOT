"""Agent output routing configuration and delivery-tracking Document models."""

from datetime import datetime
from enum import Enum
from typing import Any

from beanie import Indexed
from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class OutputProvider(str, Enum):
    """Output provider types for agent response routing."""

    SLACK = "slack"
    EMAIL = "email"
    WEBHOOK = "webhook"
    MS_TEAMS = "ms_teams"
    DISCORD = "discord"

class DeliveryStatus(str, Enum):
    """Delivery status for an agent output attempt."""

    PENDING = "pending"
    SENDING = "sending"
    DELIVERED = "delivered"
    FAILED = "failed"
    RETRYING = "retrying"

class AgentOutputConfig(MongoBaseDocument):
    """Configuration for where/how agent responses are routed (Slack, Email, Webhook, MS Teams, Discord)."""

    tenant_id: Indexed(str)
    agent_id: Indexed(str)
    oauth_app_id: Indexed(str) | None = None
    slack_bot_id: Indexed(str) | None = None
    provider: OutputProvider
    name: str
    description: str | None = None
    config: dict[str, Any]
    conditions: dict[str, Any] | None = None
    output_template: str | None = None
    is_enabled: bool = True
    send_on_webhook_trigger: bool = True
    send_on_chat_completion: bool = False
    retry_on_failure: bool = True
    max_retries: int = 3

    class Settings:
        name = "agent_output_configs"
        indexes = [IndexModel([("provider", 1)])]

class AgentOutputDelivery(MongoBaseDocument):
    """Tracks individual delivery attempts (status, retries, errors) for each agent output send."""

    tenant_id: Indexed(str)
    output_config_id: Indexed(str)
    agent_id: Indexed(str)
    webhook_event_id: Indexed(str) | None = None
    status: DeliveryStatus = DeliveryStatus.PENDING
    provider: OutputProvider
    formatted_output: str | None = None
    raw_response: str | None = None
    attempt_count: int = 0
    last_attempt_at: datetime | None = None
    delivered_at: datetime | None = None
    error_message: str | None = None
    error_details: dict[str, Any] | None = None
    provider_response: dict[str, Any] | None = None
    provider_message_id: str | None = None

    class Settings:
        name = "agent_output_deliveries"
        indexes = [IndexModel([("status", 1)])]
