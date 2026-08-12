"""Pydantic schemas for channels and channel-workflow bindings/templates."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


# ─── Channel ─────────────────────────────────────────────────────


class ChannelCreate(BaseModel):
    name: str
    channel_type: str
    config: dict[str, Any] | None = None
    enabled: bool = False


class ChannelUpdate(BaseModel):
    name: str | None = None
    channel_type: str | None = None
    config: dict[str, Any] | None = None
    enabled: bool | None = None


class ChannelResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    name: str
    channel_type: str
    config: dict[str, Any] | None = None
    enabled: bool
    is_connected: bool
    created_at: datetime
    updated_at: datetime


class ChannelTestRequest(BaseModel):
    channel_type: str
    config: dict[str, Any] | None = None


# ─── Channel <-> workflow bindings ─────────────────────────────────


class ChannelWorkflowBindingItem(BaseModel):
    """A single binding entry as submitted/exported by the client (no DB id)."""

    workflow_id: str
    enabled: bool = True
    priority: int = 100
    match_type: str = "all"
    match_expr: str | None = None


class ChannelWorkflowBindingResponse(BaseModel):
    id: str
    channel_id: str
    workflow_id: str
    workflow_name: str
    enabled: bool
    priority: int
    match_type: str
    match_expr: str | None = None
    created_at: datetime
    updated_at: datetime


class ChannelWorkflowBindingUpdate(BaseModel):
    bindings: list[ChannelWorkflowBindingItem] = Field(default_factory=list)


class ChannelWorkflowBindingBundle(BaseModel):
    dispatch_mode: str = "all"
    bindings: list[ChannelWorkflowBindingItem] = Field(default_factory=list)


# ─── Preview ────────────────────────────────────────────────────


class ChannelWorkflowPreviewRequest(BaseModel):
    content: str
    event_type: str = "message"
    dispatch_mode: str | None = None
    bindings: list[ChannelWorkflowBindingItem] | None = None


class ChannelWorkflowPreviewItem(BaseModel):
    workflow_id: str
    workflow_name: str
    priority: int
    match_type: str
    match_expr: str | None = None
    matched: bool
    selected: bool
    reason_code: str | None = None
    reason_detail: str | None = None
    error: str | None = None
    matched_text: str | None = None
    match_start: int | None = None
    match_end: int | None = None


class ChannelWorkflowPreviewResponse(BaseModel):
    event_type: str
    dispatch_mode: str
    matched_workflow_ids: list[str]
    evaluations: list[ChannelWorkflowPreviewItem]


# ─── Workflow templates (persisted as JSON in the Setting table) ──


class ChannelWorkflowTemplateCreate(BaseModel):
    name: str
    description: str | None = None
    dispatch_mode: str = "all"
    bindings: list[ChannelWorkflowBindingItem] = Field(default_factory=list)


class ChannelWorkflowTemplateResponse(BaseModel):
    id: str
    name: str
    description: str | None = None
    dispatch_mode: str
    bindings: list[ChannelWorkflowBindingItem] = Field(default_factory=list)
    usage_count: int = 0
    created_at: datetime
    updated_at: datetime


# ─── Stats ──────────────────────────────────────────────────────


class ChannelWorkflowStatsItem(BaseModel):
    workflow_id: str
    workflow_name: str
    total_runs: int
    success_runs: int
    failed_runs: int
    last_run_at: datetime | None = None


class ChannelWorkflowStatsResponse(BaseModel):
    channel_id: str
    days: int
    items: list[ChannelWorkflowStatsItem] = Field(default_factory=list)
