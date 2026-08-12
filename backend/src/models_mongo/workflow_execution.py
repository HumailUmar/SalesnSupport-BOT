"""Workflow Execution Models — persistent tracking of ADK workflow executions.

These models provide persistence for the BaseWorkflowExecutor system, enabling
workflow resume after interruption and providing audit trails.
"""

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import Field
from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class WorkflowExecutionStatus(StrEnum):
    """Status of a workflow execution."""

    PENDING = "pending"
    RUNNING = "running"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"

class WorkflowStepStatus(StrEnum):
    """Status of a workflow step execution."""

    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"

class WorkflowExecution(MongoBaseDocument):
    """Persistent record of an ADK multi-agent workflow execution; tracks state and enables resume."""

    tenant_id: str
    parent_agent_id: str
    conversation_id: str | None = None
    user_id: str
    workflow_type: str
    initial_input: str
    workflow_state: dict[str, Any] = Field(default_factory=dict)
    status: WorkflowExecutionStatus = WorkflowExecutionStatus.PENDING
    current_step_index: int = 0
    total_steps: int = 0
    started_at: str | None = None
    completed_at: str | None = None
    execution_log: list[Any] = Field(default_factory=list)
    final_result: dict[str, Any] | None = None
    error: str | None = None

    class Settings:
        name = "workflow_executions"
        indexes = [
            IndexModel(["status", "tenant_id"], name="ix_workflow_executions_status_tenant"),
            IndexModel(["parent_agent_id", "status"], name="ix_workflow_executions_agent_status"),
        ]

    def mark_started(self) -> None:
        """Mark workflow as started."""
        self.status = WorkflowExecutionStatus.RUNNING
        self.started_at = datetime.now(UTC).isoformat()

    def mark_completed(self, final_result: dict[str, Any] | None = None) -> None:
        """Mark workflow as completed."""
        self.status = WorkflowExecutionStatus.COMPLETED
        self.completed_at = datetime.now(UTC).isoformat()
        if final_result:
            self.final_result = final_result

    def mark_failed(self, error: str) -> None:
        """Mark workflow as failed."""
        self.status = WorkflowExecutionStatus.FAILED
        self.completed_at = datetime.now(UTC).isoformat()
        self.error = error

    def mark_paused(self) -> None:
        """Mark workflow as paused (can be resumed)."""
        self.status = WorkflowExecutionStatus.PAUSED

    def mark_cancelled(self) -> None:
        """Mark workflow as cancelled."""
        self.status = WorkflowExecutionStatus.CANCELLED
        self.completed_at = datetime.now(UTC).isoformat()

    @property
    def is_resumable(self) -> bool:
        """Check if workflow can be resumed."""
        return self.status in (
            WorkflowExecutionStatus.PAUSED,
            WorkflowExecutionStatus.RUNNING)

    @property
    def is_terminal(self) -> bool:
        """Check if workflow is in a terminal state."""
        return self.status in (
            WorkflowExecutionStatus.COMPLETED,
            WorkflowExecutionStatus.FAILED,
            WorkflowExecutionStatus.CANCELLED)

class WorkflowStepExecution(MongoBaseDocument):
    """Individual sub-agent execution within a workflow — step-level audit trail and potential resume point."""

    workflow_execution_id: str
    sub_agent_id: str
    step_index: int
    agent_name: str
    input_data: str | None = None
    output_data: str | None = None
    output_key: str | None = None
    status: WorkflowStepStatus = WorkflowStepStatus.PENDING
    error: str | None = None
    skip_reason: str | None = None
    started_at: str | None = None
    completed_at: str | None = None
    execution_metadata: dict[str, Any] | None = None

    class Settings:
        name = "workflow_step_executions"
        indexes = [
            IndexModel(["workflow_execution_id", "step_index"], name="ix_workflow_step_workflow_index"),
        ]

    def mark_started(self) -> None:
        """Mark step as started."""
        self.status = WorkflowStepStatus.RUNNING
        self.started_at = datetime.now(UTC).isoformat()

    def mark_completed(self, output: str | None = None, output_key: str | None = None) -> None:
        """Mark step as completed."""
        self.status = WorkflowStepStatus.COMPLETED
        self.completed_at = datetime.now(UTC).isoformat()
        if output:
            self.output_data = output
        if output_key:
            self.output_key = output_key

    def mark_failed(self, error: str) -> None:
        """Mark step as failed."""
        self.status = WorkflowStepStatus.FAILED
        self.completed_at = datetime.now(UTC).isoformat()
        self.error = error

    def mark_skipped(self, reason: str | None = None) -> None:
        """Mark step as skipped."""
        self.status = WorkflowStepStatus.SKIPPED
        self.completed_at = datetime.now(UTC).isoformat()
        self.skip_reason = reason

    @property
    def duration_seconds(self) -> float | None:
        """Calculate step duration in seconds."""
        if not self.started_at or not self.completed_at:
            return None
        try:
            start = datetime.fromisoformat(self.started_at)
            end = datetime.fromisoformat(self.completed_at)
            return (end - start).total_seconds()
        except (ValueError, TypeError):
            return None
