"""Admin-facing workspace status/listing operations."""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException, status
from loguru import logger

from app.core.config import settings
from app.mongo.documents.customer import CustomerConfig
from app.workspace.paths import tenant_root_dir
from app.workspace.policy import container_block_reason
from app.workspace.sidecar import get_docker_client, iter_workspace_containers
from app.workspace.types import WorkspaceMode


def _channel_summary_dict(config: CustomerConfig) -> dict[str, Any]:
    raw_mode = (config.workspace_mode or settings.workspace_default_mode or "local").strip().lower()
    try:
        requested_mode = WorkspaceMode(raw_mode)
    except ValueError:
        requested_mode = WorkspaceMode.LOCAL

    effective_mode = requested_mode
    fallback_reason: str | None = None
    if requested_mode == WorkspaceMode.CONTAINER:
        fallback_reason = container_block_reason(
            plan=config.plan or "free",
            subscription_active=True,
            workspace_mode_override=raw_mode,
            requested_mode=requested_mode,
        )
        if fallback_reason or not settings.workspace_container_enabled:
            effective_mode = WorkspaceMode.LOCAL
            if fallback_reason is None:
                fallback_reason = "container_mode_disabled"

    legacy_channel_id = (
        config.id if (settings.workspace_legacy_studio_dir or "").strip() else None
    )
    tenant_root = tenant_root_dir(config.user_id, legacy_channel_id)

    return {
        "customer_id": config.id,
        "name": config.name,
        "user_id": config.user_id,
        "plan": config.plan,
        "workspace_mode": requested_mode.value,
        "effective_mode": effective_mode.value,
        "fallback_reason": fallback_reason,
        "tenant_root": str(tenant_root),
        "usage_storage_bytes": config.usage_storage_bytes,
    }


async def list_channel_summaries(
    *, user_id: str | None = None
) -> list[dict[str, Any]]:
    """No sidecar auto-start: pure DB/path computation, no docker calls."""
    criteria = [CustomerConfig.user_id == user_id] if user_id is not None else []
    rows = (
        await CustomerConfig.find(*criteria)
        .sort(-CustomerConfig.created_at)
        .to_list()
    )
    return [_channel_summary_dict(row) for row in rows]


async def update_channel_workspace_mode(
    *,
    customer_id: str,
    user_id: str,
    workspace_mode: str,
    is_admin: bool,
) -> dict[str, Any] | None:
    config = await CustomerConfig.get(customer_id)
    if config is None:
        return None
    if not is_admin and config.user_id != user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not allowed to modify this channel workspace",
        )

    mode = (workspace_mode or "").strip().lower()
    if mode not in ("local", "container"):
        raise ValueError(f"Invalid workspace_mode: {workspace_mode!r}")

    if mode == "container":
        block = container_block_reason(
            plan=config.plan or "free",
            subscription_active=True,
            workspace_mode_override=mode,
            requested_mode=WorkspaceMode.CONTAINER,
        )
        if block:
            raise ValueError(block)

    config.workspace_mode = mode
    await config.save()
    return _channel_summary_dict(config)


def list_sidecar_items() -> list[dict[str, Any]]:
    prefix = (settings.workspace_container_name_prefix or "mchat-ws").strip()
    items: list[dict[str, Any]] = []
    for container in iter_workspace_containers():
        name = getattr(container, "name", "") or ""
        user_id = name[len(prefix) + 1 :] if name.startswith(prefix + "-") else name
        attrs = container.attrs or {}
        state = attrs.get("State") or {}
        items.append(
            {
                "container_name": name,
                "user_id": user_id,
                "running": bool(state.get("Running")),
                "status": str(state.get("Status") or "unknown"),
                "created_at": attrs.get("Created"),
            }
        )
    return items


def recycle_user_sidecar(user_id: str) -> bool:
    client = get_docker_client()
    if client is None:
        return False
    prefix = (settings.workspace_container_name_prefix or "mchat-ws").strip()
    container_name = f"{prefix}-{user_id}"
    try:
        container = client.containers.get(container_name)
    except Exception:
        return False
    try:
        container.remove(force=True)
        return True
    except Exception as e:
        logger.warning("recycle_user_sidecar failed for {}: {}", user_id, e)
        return False
