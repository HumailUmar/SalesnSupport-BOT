"""AgentApprovalRequest Document model — Human-in-the-Loop (HITL) approval gate for autonomous agent actions."""

from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import Field
from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class ApprovalStatus(str, Enum):
    """Lifecycle status of an approval request."""

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"
    EXECUTED = "executed"

class AgentApprovalRequest(MongoBaseDocument):
    """Pending human approval gate (Human-in-the-Loop) for an autonomous agent tool-call action."""

    task_id: str | None = None
    conversation_id: str | None = None
    tenant_id: str
    agent_id: str
    agent_name: str
    tool_name: str
    tool_args: dict[str, Any] = Field(default_factory=dict)
    tool_args_hash: str
    status: ApprovalStatus = ApprovalStatus.PENDING
    notification_channel: str
    notification_ref: dict[str, Any] = Field(default_factory=dict)
    expires_at: datetime
    responded_at: datetime | None = None
    execution_result: dict[str, Any] | None = None

    class Settings:
        name = "agent_approval_requests"
        indexes = [
            IndexModel([("task_id", 1), ("status", 1)], name="ix_approval_task_status"),
            IndexModel([("tenant_id", 1), ("status", 1)], name="ix_approval_tenant_status"),
            IndexModel([("agent_id", 1), ("status", 1)], name="ix_approval_agent_status"),
            IndexModel([("conversation_id", 1), ("status", 1)], name="ix_approval_conversation_status"),
        ]
