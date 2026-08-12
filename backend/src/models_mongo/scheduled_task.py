"""Scheduled Task Models."""

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import Field

from src.models_mongo.base import MongoBaseDocument

class TaskStatus(StrEnum):
    """Task execution status enum."""

    PENDING = "pending"
    RUNNING = "running"
    SUCCESS = "success"
    FAILED = "failed"
    AWAITING_APPROVAL = "awaiting_approval"
    CANCELLED = "cancelled"

class ScheduledTask(MongoBaseDocument):
    """Scheduled Task Model — cron/interval jobs (database_query, chart_generation, report, etc.) per tenant."""

    tenant_id: str
    name: str
    description: str | None = None
    task_type: str
    schedule_type: str
    cron_expression: str | None = None
    interval_seconds: int | None = None
    config: dict[str, Any] = Field(default_factory=dict)
    is_active: bool = True
    last_run_at: datetime | None = None
    next_run_at: datetime | None = None
    created_by: str

    class Settings:
        name = "scheduled_tasks"

    @property
    def database_connection_id(self) -> str | None:
        """Get database connection ID from config."""
        return self.config.get("database_connection_id")

    @property
    def query(self) -> str | None:
        """Get query from config."""
        return self.config.get("query")

class TaskExecution(MongoBaseDocument):
    """Individual execution record of a scheduled task."""

    task_id: str
    status: str
    celery_task_id: str | None = None
    started_at: datetime
    completed_at: datetime | None = None
    result: dict[str, Any] | None = None
    error_message: str | None = None
    execution_time_seconds: float | None = None

    class Settings:
        name = "task_executions"

class TaskNotification(MongoBaseDocument):
    """Notification config (email/slack/webhook) attached to a scheduled task."""

    task_id: str
    notification_type: str
    config: dict[str, Any] = Field(default_factory=dict)
    is_active: bool = True

    class Settings:
        name = "task_notifications"
