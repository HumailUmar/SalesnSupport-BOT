"""Plan/feature-flag gating for container workspace mode.

Security-sensitive: unknown/missing plan or a disabled feature flag always
blocks container mode (default deny). Never widen access on ambiguous input.
"""

from __future__ import annotations

from app.core.config import settings
from app.workspace.types import WorkspaceMode

_CONTAINER_ALLOWED_PLANS = {"pro", "enterprise"}


def container_block_reason(
    *,
    plan: str,
    subscription_active: bool,
    workspace_mode_override: str | None,
    requested_mode: WorkspaceMode,
) -> str | None:
    """Return a reason string if container mode is not allowed, else None."""
    if requested_mode != WorkspaceMode.CONTAINER:
        return None
    if not settings.workspace_container_enabled:
        return "container_mode_disabled"
    normalized_plan = (plan or "").strip().lower()
    if normalized_plan not in _CONTAINER_ALLOWED_PLANS:
        return "container_mode_requires_pro_or_enterprise_plan"
    if not subscription_active:
        return "container_mode_requires_active_subscription"
    return None
