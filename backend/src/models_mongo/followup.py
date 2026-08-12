"""Followup models — tracking followup items and their history."""

from datetime import datetime
from enum import Enum
from typing import Any

from beanie import Indexed

from src.models_mongo.base import MongoBaseDocument

class FollowupStatus(str, Enum):
    """Followup status enum."""

    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    ESCALATED = "escalated"

class FollowupPriority(str, Enum):
    """Followup priority enum."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    URGENT = "urgent"

class FollowupSourceType(str, Enum):
    """Followup source type enum."""

    SLACK_MESSAGE = "slack_message"
    SLACK_THREAD = "slack_thread"
    EMAIL = "email"
    MANUAL = "manual"

class FollowupItem(MongoBaseDocument):
    """Item requiring proactive follow-up, with scheduling/escalation state."""

    tenant_id: str
    agent_id: str
    title: str
    description: str | None = None
    initial_message: str
    source_type: Indexed(str)  # type: ignore[valid-type]
    source_id: str
    source_url: str | None = None
    channel_id: str | None = None
    channel_name: str | None = None
    assignee: Indexed(str) | None = None  # type: ignore[valid-type]
    mentioned_users: dict[str, Any] | list[Any] | None = None
    mentioned_user_names: dict[str, Any] | list[Any] | None = None
    status: str = "pending"
    priority: str = "medium"
    followup_frequency_hours: int = 24
    max_followup_attempts: int = 3
    current_attempt_count: int = 0
    last_followup_at: datetime | None = None
    next_followup_at: Indexed(datetime) | None = None  # type: ignore[valid-type]
    completed_at: datetime | None = None
    completion_reason: str | None = None
    response_text: str | None = None
    escalated: bool = False
    escalated_at: datetime | None = None
    escalation_targets: dict[str, Any] | list[Any] | None = None
    context: dict[str, Any] | None = None

    class Settings:
        name = "followup_items"

class FollowupHistory(MongoBaseDocument):
    """Each individual follow-up attempt/message sent for a FollowupItem."""

    followup_item_id: Indexed(str)  # type: ignore[valid-type]
    attempt_number: int
    message_sent: str
    message_channel: str
    ai_reasoning: str | None = None
    ai_tone: str | None = None
    sent_at: datetime
    response_received: bool = False
    response_at: datetime | None = None
    response_text: str | None = None

    class Settings:
        name = "followup_history"

class FollowupConfig(MongoBaseDocument):
    """Agent-specific default settings for follow-up scheduling and monitoring."""

    tenant_id: str
    agent_id: Indexed(str, unique=True)  # type: ignore[valid-type]
    default_followup_frequency_hours: int = 24
    default_max_attempts: int = 3
    monitoring_keywords: dict[str, Any] | list[Any] | None = None
    monitored_channels: dict[str, Any] | list[Any] | None = None
    escalation_targets: dict[str, Any] | list[Any] | None = None
    working_hours_only: bool = True
    timezone: str = "UTC"
    quiet_hours_start: str | None = None
    quiet_hours_end: str | None = None

    class Settings:
        name = "followup_configs"
