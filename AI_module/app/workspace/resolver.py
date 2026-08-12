"""Build the (unresolved) workspace execution descriptor for a tenant/channel."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from app.core.config import settings
from app.mongo.documents.customer import CustomerConfig
from app.workspace.paths import tenant_root_dir
from app.workspace.types import WorkspaceMode


@dataclass(frozen=True)
class WorkspaceContext:
    """Unresolved execution descriptor; resolved into a ReadyWorkspaceContext by
    ``app.workspace.context.workspace_execution_scope``."""

    user_id: str
    customer_id: str | None
    channel_id: str | None
    plan: str
    requested_mode: WorkspaceMode
    tenant_root: Path


def build_workspace_context(
    user_id: str,
    *,
    customer_config: CustomerConfig | None = None,
    channel_id: str | None = None,
    plan_override: str | None = None,
) -> WorkspaceContext:
    resolved_channel_id = channel_id or (
        customer_config.id if customer_config is not None else None
    )
    plan = (
        plan_override
        or (customer_config.plan if customer_config is not None else None)
        or "free"
    )
    mode_raw = (
        (customer_config.workspace_mode if customer_config is not None else None)
        or settings.workspace_default_mode
        or "local"
    )
    try:
        requested_mode = WorkspaceMode(str(mode_raw).strip().lower())
    except ValueError:
        requested_mode = WorkspaceMode.LOCAL

    legacy_channel_id = (
        resolved_channel_id if (settings.workspace_legacy_studio_dir or "").strip() else None
    )
    tenant_root = tenant_root_dir(user_id, legacy_channel_id)
    customer_id = customer_config.id if customer_config is not None else None

    return WorkspaceContext(
        user_id=user_id,
        customer_id=customer_id,
        channel_id=resolved_channel_id,
        plan=str(plan).strip().lower() or "free",
        requested_mode=requested_mode,
        tenant_root=tenant_root,
    )


def workspace_user_id_for_execution(
    *,
    customer_config: CustomerConfig | None,
    fallback_user_id: str,
) -> str:
    """The tenant owner whose workspace/skills should be used for this execution."""
    if customer_config is not None and customer_config.user_id:
        return customer_config.user_id
    return fallback_user_id
