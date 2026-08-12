"""Automation Sequence models — automated follow-up sequences for client-interaction events."""

from datetime import datetime
from typing import Any

from pydantic import Field
from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class AutomationSequence(MongoBaseDocument):
    """Defines a series of automated follow-up steps triggered by client-interaction events."""

    tenant_id: str
    # Which bot this sequence belongs to. Nullable for rows created before
    # the multi-bot migration backfilled it -- treat null as "Bot #1".
    bot_id: str | None = None
    name: str
    trigger_event: str
    client_type: str | None = "all"
    is_active: bool = True
    priority: int = 10
    description: str | None = None
    extra_metadata: dict[str, Any] | None = None

    class Settings:
        name = "automation_sequences"
        indexes = [
            IndexModel(["tenant_id", "bot_id"], name="automation_sequences_by_tenant_bot"),
        ]

class AutomationStep(MongoBaseDocument):
    """Individual timed step (message + CRM action) within an automation sequence."""

    sequence_id: str
    step_number: int
    delay_hours: int
    message_template: str
    crm_action: str | None = None
    crm_action_data: dict[str, Any] | None = None
    additional_action: str | None = None
    additional_action_data: dict[str, Any] | None = None
    is_final_step: bool = False
    escalate_if_no_response: bool = False
    notes: str | None = None

    class Settings:
        name = "automation_steps"

class AutomationExecution(MongoBaseDocument):
    """Tracks a running instance of an automation sequence for a specific client/conversation."""

    tenant_id: str
    # Which bot this execution belongs to. Nullable for rows created before
    # the multi-bot migration backfilled it -- treat null as "Bot #1".
    bot_id: str | None = None
    sequence_id: str
    conversation_id: str
    client_id: str
    order_id: str | None = None
    trigger_event: str
    status: str = "active"
    current_step_number: int = 1
    next_run_at: datetime
    completed_steps: list[Any] = Field(default_factory=list)
    failed_steps: list[Any] = Field(default_factory=list)
    client_responded_at: datetime | None = None
    escalated_at: datetime | None = None
    escalated_to: str | None = None
    stopped_at: datetime | None = None
    stop_reason: str | None = None
    context_data: dict[str, Any] | None = None
    notes: str | None = None
    error_message: str | None = None
    completed_at: datetime | None = None

    class Settings:
        name = "automation_executions"
        indexes = [
            IndexModel(["tenant_id", "bot_id"], name="automation_executions_by_tenant_bot"),
        ]

    # Backwards-compatible aliases (some legacy callers use short names).
    @property
    def current_step(self) -> int:
        return self.current_step_number

    @current_step.setter
    def current_step(self, value: int) -> None:
        self.current_step_number = value

    @property
    def next_step_at(self) -> datetime:
        return self.next_run_at

    @next_step_at.setter
    def next_step_at(self, value: datetime) -> None:
        self.next_run_at = value

    @property
    def steps_completed(self) -> list[Any]:
        return self.completed_steps

    @steps_completed.setter
    def steps_completed(self, value: list[Any]) -> None:
        self.completed_steps = value

    def stop_execution(self, reason: str) -> None:
        """Mark this execution as stopped. Caller must persist via `.save()`."""
        self.status = "stopped"
        self.stop_reason = reason
        self.stopped_at = datetime.utcnow()

    def complete_execution(self) -> None:
        """Mark this execution as fully completed. Caller must persist via `.save()`."""
        self.status = "completed"
        self.completed_at = datetime.utcnow()

    def complete_step(self, step_number: int, message_sent: bool, crm_updated: bool) -> None:
        """Record a step as completed. Caller must persist via `.save()`."""
        self.completed_steps.append(
            {
                "step_number": step_number,
                "message_sent": message_sent,
                "crm_updated": crm_updated,
                "completed_at": datetime.utcnow().isoformat(),
            }
        )

    def advance_step(self, next_step_number: int, delay_hours: int) -> None:
        """Advance to the next step, scheduling its run time. Caller must persist via `.save()`."""
        from datetime import timedelta

        self.current_step_number = next_step_number
        self.next_run_at = datetime.utcnow() + timedelta(hours=delay_hours)

    def escalate(self, escalated_to: str) -> None:
        """Record escalation to a senior team. Caller must persist via `.save()`."""
        self.escalated_at = datetime.utcnow()
        self.escalated_to = escalated_to
        self.status = "escalated"
