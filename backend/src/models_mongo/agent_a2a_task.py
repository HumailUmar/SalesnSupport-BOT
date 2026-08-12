"""AgentA2ATask Document model — Google A2A protocol task tracking for async agent execution."""

import uuid
from datetime import datetime
from enum import Enum
from typing import Any

from beanie import Indexed
from pydantic import Field
from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class A2ATaskStatus(str, Enum):
    """Lifecycle status of an A2A protocol task."""

    SUBMITTED = "submitted"
    WORKING = "working"
    INPUT_REQUIRED = "input-required"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELED = "canceled"

class AgentA2ATask(MongoBaseDocument):
    """Persists a Google A2A protocol task for async agent execution, tracking lifecycle to completion."""

    agent_id: str
    tenant_id: str
    task_id: Indexed(str, unique=True)
    context_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    status: A2ATaskStatus = A2ATaskStatus.SUBMITTED
    input_message: dict[str, Any] = Field(default_factory=dict)
    output_text: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    caller_info: dict[str, Any] | None = None
    expires_at: datetime | None = None

    class Settings:
        name = "agent_a2a_tasks"
        indexes = [
            IndexModel([("agent_id", 1), ("status", 1)], name="ix_a2a_task_agent_status"),
            IndexModel([("tenant_id", 1), ("status", 1)], name="ix_a2a_task_tenant_status"),
        ]
