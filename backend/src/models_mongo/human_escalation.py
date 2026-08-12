"""Tracks escalations from agents to humans across Slack/WhatsApp/Email with full lifecycle tracking."""

from datetime import datetime
from enum import Enum
from typing import Any

from beanie import Indexed
from pydantic import Field

from src.models_mongo.base import MongoBaseDocument

class EscalationReason(str, Enum):
    """Reasons for escalating to a human."""

    UNCERTAINTY = "uncertainty"
    APPROVAL_NEEDED = "approval_needed"
    COMPLEX_DECISION = "complex_decision"
    BLOCKER = "blocker"
    REVIEW_REQUIRED = "review_required"
    CUSTOMER_REQUEST = "customer_request"
    SECURITY_CONCERN = "security_concern"
    BUDGET_APPROVAL = "budget_approval"

class EscalationStatus(str, Enum):
    """Status of an escalation."""

    PENDING = "pending"
    NOTIFIED = "notified"
    IN_PROGRESS = "in_progress"
    RESOLVED = "resolved"
    EXPIRED = "expired"
    CANCELLED = "cancelled"

class EscalationPriority(str, Enum):
    """Priority level of an escalation."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    URGENT = "urgent"

class HumanEscalation(MongoBaseDocument):
    """Tracks an escalation from an agent to a human, across Slack/WhatsApp/Email, through resolution."""

    tenant_id: str
    project_id: Indexed(str)  # type: ignore[valid-type]
    conversation_id: str | None = None
    from_agent_id: str | None = None
    to_human_id: str | None = None
    reason: str
    priority: str = EscalationPriority.MEDIUM.value
    subject: str
    message: str
    context_summary: str | None = None
    status: str = EscalationStatus.PENDING.value
    notification_channels: dict[str, Any] | None = Field(default_factory=dict)
    notification_sent_at: datetime | None = None
    notification_metadata: dict[str, Any] | None = Field(default_factory=dict)
    human_response: str | None = None
    resolved_at: datetime | None = None
    resolution_notes: str | None = None
    expires_at: datetime | None = None

    class Settings:
        name = "human_escalations"

    @property
    def is_pending(self) -> bool:
        """Check if escalation is pending."""
        return self.status in [
            EscalationStatus.PENDING.value,
            EscalationStatus.NOTIFIED.value,
            EscalationStatus.IN_PROGRESS.value,
        ]

    @property
    def is_resolved(self) -> bool:
        """Check if escalation is resolved."""
        return self.status == EscalationStatus.RESOLVED.value
