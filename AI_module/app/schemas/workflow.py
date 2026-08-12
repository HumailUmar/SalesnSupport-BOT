"""Workflow orchestration schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict


# ---------------------------------------------------------------------------
# Graph (DAG) schemas
# ---------------------------------------------------------------------------


class WorkflowGraphNode(BaseModel):
    """A single node in a workflow graph.

    ``config``/``position``/etc. vary a lot by node ``type`` (start, skill,
    condition, approval, merge, batch, group, end) and the graph editor
    attaches extra layout data (e.g. ``position``) that the execution engine
    never reads but must be round-tripped back to the frontend on save, so
    extra keys are preserved rather than dropped.
    """

    model_config = ConfigDict(extra="allow")

    id: str
    type: str
    name: str | None = None
    config: dict[str, Any] = {}
    parentId: str | None = None


class WorkflowGraphEdge(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    source: str
    target: str
    condition: str | None = None


class WorkflowGraph(BaseModel):
    model_config = ConfigDict(extra="allow")

    version: int = 1
    nodes: list[WorkflowGraphNode] = []
    edges: list[WorkflowGraphEdge] = []


# ---------------------------------------------------------------------------
# Workflow CRUD
# ---------------------------------------------------------------------------


class WorkflowCreate(BaseModel):
    name: str
    description: str | None = None
    enabled: bool = True


class WorkflowUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    enabled: bool | None = None
    graph_json: dict[str, Any] | None = None


class WorkflowResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    description: str | None = None
    enabled: bool
    graph_json: dict[str, Any] | None = None
    created_at: datetime
    updated_at: datetime


class WorkflowCreateFromTemplateRequest(BaseModel):
    name: str | None = None
    description: str | None = None
    enabled: bool = True


# ---------------------------------------------------------------------------
# Steps (legacy linear step model)
# ---------------------------------------------------------------------------


class WorkflowStepInput(BaseModel):
    step_key: str
    name: str
    order_index: int = 0
    skill_id: str
    payload_template: dict[str, Any] | None = None
    on_error: str = "stop"
    enabled: bool = True


class WorkflowStepsPutRequest(BaseModel):
    steps: list[WorkflowStepInput] = []


class WorkflowStepResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    step_key: str
    name: str
    order_index: int
    skill_id: str
    skill_name: str = ""
    payload_template: dict[str, Any] | None = None
    on_error: str
    enabled: bool
    created_at: datetime
    updated_at: datetime


class WorkflowStepRunResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    step_id: str
    step_key: str = ""
    step_name: str = ""
    skill_id: str
    skill_name: str = ""
    status: str
    payload: dict[str, Any] | None = None
    result: dict[str, Any] | None = None
    error: str | None = None
    started_at: datetime
    finished_at: datetime | None = None
    duration_ms: int | None = None


# ---------------------------------------------------------------------------
# Runs
# ---------------------------------------------------------------------------


class WorkflowRunOnceRequest(BaseModel):
    payload: dict[str, Any] | None = None


class WorkflowRunResumeRequest(BaseModel):
    payload: dict[str, Any] | None = None


class WorkflowRunRenameRequest(BaseModel):
    run_label: str


class WorkflowRunResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    workflow_id: str
    workflow_name: str = ""
    display_name: str = ""
    trigger_type: str
    status: str
    input_payload: dict[str, Any] | None = None
    output_payload: dict[str, Any] | None = None
    error: str | None = None
    started_at: datetime
    finished_at: datetime | None = None
    duration_ms: int | None = None


class WorkflowApprovalResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    workflow_run_id: str
    workflow_id: str
    workflow_name: str = ""
    node_id: str
    node_name: str | None = None
    status: str
    request_payload: dict[str, Any] | None = None
    decision_payload: dict[str, Any] | None = None
    comment: str | None = None
    created_at: datetime
    decided_at: datetime | None = None
    approved_by: str | None = None


class WorkflowRunDetailResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    workflow_id: str
    workflow_name: str = ""
    display_name: str = ""
    trigger_type: str
    status: str
    input_payload: dict[str, Any] | None = None
    output_payload: dict[str, Any] | None = None
    error: str | None = None
    started_at: datetime
    finished_at: datetime | None = None
    duration_ms: int | None = None
    step_runs: list[WorkflowStepRunResponse] = []
    node_runs: list[dict[str, Any]] | None = None
    pending_approvals: list[WorkflowApprovalResponse] = []
    can_resume: bool = False


class WorkflowApprovalDecisionRequest(BaseModel):
    comment: str | None = None
    decision_payload: dict[str, Any] | None = None
    auto_resume: bool = False


# ---------------------------------------------------------------------------
# Templates / marketplace
# ---------------------------------------------------------------------------


class WorkflowSaveAsTemplateRequest(BaseModel):
    name: str
    description: str | None = None
    category: str = "custom"
    locale: str | None = None
    visibility: str = "private"


class WorkflowTemplateVisibilityUpdate(BaseModel):
    visibility: str


class WorkflowTemplateSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    description: str = ""
    category: str = "custom"
    locale: str | None = None
    node_count: int = 0
    builtin: bool = False
    visibility: str = "private"
    author_id: str | None = None
    author_name: str | None = None
    use_count: int = 0
    is_mine: bool = False


class WorkflowMarketplaceResponse(BaseModel):
    system: list[WorkflowTemplateSummary] = []
    community: list[WorkflowTemplateSummary] = []
    mine: list[WorkflowTemplateSummary] = []


# ---------------------------------------------------------------------------
# Patent showcase config
# ---------------------------------------------------------------------------


class WorkflowPatentShowcaseConfig(BaseModel):
    enabled: bool
    search_skill: str
    report_skill: str
    skills_dir: str
    extra_skills_dirs: list[str] = []
    patent_skills_source: str = ""
    installed: dict[str, bool] = {}
    on_disk: dict[str, bool] = {}
    ready: bool
