"""Pydantic schemas for workspace status and admin APIs."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict


class WorkspaceModeUpdate(BaseModel):
    workspace_mode: str | None = None


class SidecarStatusResponse(BaseModel):
    """Shape of sidecar_inspect(container_name)'s return dict.

    That helper lives in the not-yet-written app.workspace package, so the
    exact key set is unconfirmed; extra keys are tolerated defensively.
    """

    model_config = ConfigDict(extra="allow")

    running: bool = False
    container_id: str | None = None
    container_name: str | None = None
    status: str | None = None
    image: str | None = None
    created_at: str | None = None
    started_at: str | None = None


class WorkspaceStatusResponse(BaseModel):
    user_id: str
    customer_id: str | None = None
    channel_id: str | None = None
    mode: str
    effective_mode: str
    fallback_reason: str | None = None
    tenant_root: str
    uploads_dir: str
    skills_dir: str
    data_dir: str
    container_name: str | None = None
    sidecar: SidecarStatusResponse
    disk_usage_bytes: int
    usage_storage_bytes: int | None = None
    limits: dict[str, Any]
    execution_env: dict[str, Any]


class ChannelWorkspaceSummary(BaseModel):
    """Per-customer-agent workspace execution summary.

    Built by app.workspace.admin_service.list_channel_summaries /
    update_channel_workspace_mode (not yet written); fields are inferred from
    CustomerConfig (id, name, user_id, plan, workspace_mode) plus the
    mode/container concepts used elsewhere in this router. Extra keys are
    tolerated defensively since there is no confirmed construction site.
    """

    model_config = ConfigDict(extra="allow")

    customer_id: str
    name: str
    user_id: str
    plan: str | None = None
    workspace_mode: str | None = None
    effective_mode: str | None = None
    container_name: str | None = None


class SidecarListItem(BaseModel):
    """One row of the admin sidecar list (filtered by `.user_id`).

    Built by app.workspace.admin_service.list_sidecar_items (not yet
    written); only `user_id` is confirmed by a read site in app/api/workspace.py.
    Extra keys are tolerated defensively.
    """

    model_config = ConfigDict(extra="allow")

    user_id: str
    container_name: str | None = None
    running: bool = False
    status: str | None = None
    image: str | None = None
    created_at: str | None = None
    idle_minutes: float | None = None


class SidecarRecycleResponse(BaseModel):
    ok: bool
    removed: int
    message: str
