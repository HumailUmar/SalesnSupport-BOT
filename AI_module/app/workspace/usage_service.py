"""Sync on-disk tenant execution usage into customer_configs.usage_storage_bytes."""

from __future__ import annotations

from app.mongo.documents.customer import CustomerConfig
from app.workspace.disk_usage import tenant_execution_usage_bytes
from app.workspace.paths import resolve_workspace_root


async def refresh_customer_storage_usage(user_id: str) -> int:
    """Recompute the tenant's unified workspace disk usage and stamp it onto
    every channel (CustomerConfig) owned by this user. Returns the byte count."""
    tenant_root = resolve_workspace_root() / user_id
    usage = tenant_execution_usage_bytes(tenant_root) if tenant_root.exists() else 0

    rows = await CustomerConfig.find(CustomerConfig.user_id == user_id).to_list()
    for row in rows:
        row.usage_storage_bytes = usage
        await row.save()
    return usage
