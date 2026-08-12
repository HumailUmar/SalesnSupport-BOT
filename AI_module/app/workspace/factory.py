"""Local-dir vs. container-sidecar workspace provider selection."""

from __future__ import annotations

from typing import Any

from app.core.config import settings
from app.workspace.context import ReadyWorkspaceContext
from app.workspace.types import WorkspaceMode


class LocalWorkspaceProvider:
    def __init__(self, ctx: ReadyWorkspaceContext) -> None:
        self.ctx = ctx

    def execution_env(self) -> dict[str, Any]:
        return {
            "mode": WorkspaceMode.LOCAL.value,
            "cwd": str(self.ctx.tenant_root),
            "container_name": None,
        }


class ContainerWorkspaceProvider:
    def __init__(self, ctx: ReadyWorkspaceContext) -> None:
        self.ctx = ctx

    def execution_env(self) -> dict[str, Any]:
        return {
            "mode": WorkspaceMode.CONTAINER.value,
            "cwd": str(self.ctx.tenant_root),
            "container_name": self.ctx.container_name,
            "image": settings.workspace_container_image,
            "network": settings.workspace_container_network or None,
        }


def get_workspace_provider(
    ctx: ReadyWorkspaceContext,
) -> LocalWorkspaceProvider | ContainerWorkspaceProvider:
    if ctx.effective_mode == WorkspaceMode.CONTAINER and settings.workspace_container_enabled:
        return ContainerWorkspaceProvider(ctx)
    return LocalWorkspaceProvider(ctx)
