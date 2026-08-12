"""Resolve a WorkspaceContext into a ready execution context for the duration
of a skill run, and expose it to the currently running task via a ContextVar
(async-task-safe, unlike mutating os.environ/cwd which would race under
concurrent workflow batch execution)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path

from app.core.config import settings
from app.workspace.disk_usage import plan_quota_bytes
from app.workspace.paths import ensure_execution_layout
from app.workspace.policy import container_block_reason
from app.workspace.resolver import WorkspaceContext
from app.workspace.types import WorkspaceMode

_CONTAINER_STUDIO_PLANS = {"pro", "enterprise"}


@dataclass(frozen=True)
class WorkspaceLimits:
    shell_enabled: bool
    studio_enabled: bool
    max_disk_bytes: int


@dataclass(frozen=True)
class ReadyWorkspaceContext:
    user_id: str
    customer_id: str | None
    channel_id: str | None
    mode: WorkspaceMode
    effective_mode: WorkspaceMode
    fallback_reason: str | None
    tenant_root: Path
    container_name: str | None
    limits: WorkspaceLimits

    def uploads_dir(self) -> Path:
        return self.tenant_root / "uploads"

    def skills_dir(self) -> Path:
        return self.tenant_root / "skills"

    def data_dir(self) -> Path:
        return self.tenant_root / "data"


_current_context: ContextVar[ReadyWorkspaceContext | None] = ContextVar(
    "mchat_workspace_ready_context", default=None
)


def current_workspace_context() -> ReadyWorkspaceContext | None:
    """The ReadyWorkspaceContext for the currently running skill execution, if any."""
    return _current_context.get()


def _resolve_effective_mode(ctx: WorkspaceContext) -> tuple[WorkspaceMode, str | None]:
    if ctx.requested_mode != WorkspaceMode.CONTAINER:
        return WorkspaceMode.LOCAL, None
    reason = container_block_reason(
        plan=ctx.plan,
        subscription_active=True,
        workspace_mode_override=ctx.requested_mode.value,
        requested_mode=ctx.requested_mode,
    )
    if reason:
        return WorkspaceMode.LOCAL, reason
    if not settings.workspace_container_enabled:
        return WorkspaceMode.LOCAL, "container_mode_disabled"
    return WorkspaceMode.CONTAINER, None


def _build_limits(plan: str, effective_mode: WorkspaceMode) -> WorkspaceLimits:
    normalized_plan = (plan or "free").strip().lower()
    is_container = effective_mode == WorkspaceMode.CONTAINER
    return WorkspaceLimits(
        shell_enabled=is_container,
        studio_enabled=is_container or normalized_plan in _CONTAINER_STUDIO_PLANS,
        max_disk_bytes=plan_quota_bytes(normalized_plan),
    )


@asynccontextmanager
async def workspace_execution_scope(
    ctx: WorkspaceContext | None,
) -> AsyncIterator[ReadyWorkspaceContext | None]:
    if ctx is None:
        yield None
        return

    ensure_execution_layout(ctx.tenant_root)
    effective_mode, fallback_reason = _resolve_effective_mode(ctx)

    container_name = None
    if effective_mode == WorkspaceMode.CONTAINER:
        prefix = (settings.workspace_container_name_prefix or "mchat-ws").strip()
        container_name = f"{prefix}-{ctx.user_id}"

    ready = ReadyWorkspaceContext(
        user_id=ctx.user_id,
        customer_id=ctx.customer_id,
        channel_id=ctx.channel_id,
        mode=ctx.requested_mode,
        effective_mode=effective_mode,
        fallback_reason=fallback_reason,
        tenant_root=ctx.tenant_root,
        container_name=container_name,
        limits=_build_limits(ctx.plan, effective_mode),
    )
    token = _current_context.set(ready)
    try:
        yield ready
    finally:
        _current_context.reset(token)
