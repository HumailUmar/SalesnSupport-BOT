"""Beanie counterpart of app.models.workflow (MySQL `skill_workflows` +
5 sub-tables + `channel_workflow_bindings`).

Workflow orchestration — chains multiple skills into a graph, with run history
and human-in-the-loop approval gates. Field-for-field port — see
DATABASE_SCHEMA.md #25 (a-g).
"""

from __future__ import annotations

from datetime import datetime

from pydantic import Field
from pymongo import ASCENDING, IndexModel

from app.mongo.documents.base import TimestampedDocument, UUIDDocument, utcnow


class SkillWorkflow(TimestampedDocument):
    user_id: str
    name: str
    description: str | None = None
    enabled: bool = True
    graph_json: dict | None = None

    class Settings:
        name = "skill_workflows"
        indexes = [IndexModel([("user_id", ASCENDING)])]


class SkillWorkflowStep(TimestampedDocument):
    workflow_id: str
    step_key: str
    name: str
    order_index: int = 0
    skill_id: str
    payload_template: dict | None = None
    on_error: str = "stop"
    enabled: bool = True

    class Settings:
        name = "skill_workflow_steps"
        indexes = [
            IndexModel([("workflow_id", ASCENDING)]),
            IndexModel([("skill_id", ASCENDING)]),
        ]


class SkillWorkflowRun(UUIDDocument):
    workflow_id: str
    user_id: str
    trigger_type: str = "manual"
    status: str = "running"
    input_payload: dict | None = None
    output_payload: dict | None = None
    error: str | None = None
    started_at: datetime = Field(default_factory=utcnow)
    finished_at: datetime | None = None
    duration_ms: int | None = None

    class Settings:
        name = "skill_workflow_runs"
        indexes = [
            IndexModel([("workflow_id", ASCENDING)]),
            IndexModel([("user_id", ASCENDING)]),
            IndexModel([("started_at", ASCENDING)]),
        ]


class SkillWorkflowStepRun(UUIDDocument):
    workflow_run_id: str
    step_id: str
    skill_id: str
    status: str = "running"
    payload: dict | None = None
    result: dict | None = None
    error: str | None = None
    started_at: datetime = Field(default_factory=utcnow)
    finished_at: datetime | None = None
    duration_ms: int | None = None

    class Settings:
        name = "skill_workflow_step_runs"
        indexes = [
            IndexModel([("workflow_run_id", ASCENDING)]),
            IndexModel([("step_id", ASCENDING)]),
            IndexModel([("skill_id", ASCENDING)]),
        ]


class ChannelWorkflowBinding(TimestampedDocument):
    user_id: str
    channel_id: str
    workflow_id: str
    enabled: bool = True
    priority: int = 100
    match_type: str = "all"  # all, contains, regex
    match_expr: str | None = None

    class Settings:
        name = "channel_workflow_bindings"
        indexes = [
            IndexModel([("user_id", ASCENDING)]),
            IndexModel([("channel_id", ASCENDING)]),
            IndexModel([("workflow_id", ASCENDING)]),
        ]


class SkillWorkflowTemplate(TimestampedDocument):
    user_id: str
    name: str
    description: str | None = None
    category: str = "custom"
    locale: str | None = None
    graph_json: dict
    source_workflow_id: str | None = None

    class Settings:
        name = "skill_workflow_templates"
        indexes = [
            IndexModel([("user_id", ASCENDING)]),
            IndexModel([("source_workflow_id", ASCENDING)]),
        ]


class SkillWorkflowApproval(UUIDDocument):
    workflow_run_id: str
    workflow_id: str
    user_id: str
    node_id: str
    node_name: str | None = None
    status: str = "pending"  # pending, approved, rejected
    request_payload: dict | None = None
    decision_payload: dict | None = None
    comment: str | None = None
    created_at: datetime = Field(default_factory=utcnow)
    decided_at: datetime | None = None
    approved_by: str | None = None

    class Settings:
        name = "skill_workflow_approvals"
        indexes = [
            IndexModel([("workflow_run_id", ASCENDING)]),
            IndexModel([("workflow_id", ASCENDING)]),
            IndexModel([("user_id", ASCENDING)]),
            IndexModel([("node_id", ASCENDING)]),
            IndexModel([("created_at", ASCENDING)]),
            IndexModel([("approved_by", ASCENDING)]),
        ]
