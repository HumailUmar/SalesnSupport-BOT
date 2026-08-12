"""Tenant execution directory disk usage + soft quota enforcement."""

from __future__ import annotations

import os
from pathlib import Path

from app.workspace.resolver import WorkspaceContext

_MB = 1024 * 1024
_GB = 1024 * _MB

_PLAN_QUOTA_BYTES = {
    "free": 100 * _MB,
    "free_trial": 500 * _MB,
    "pro": 5 * _GB,
    "enterprise": 50 * _GB,
}
_DEFAULT_QUOTA_BYTES = _PLAN_QUOTA_BYTES["free"]


def plan_quota_bytes(plan: str) -> int:
    """Unknown/missing plans get the smallest (free) quota — default restrictive."""
    return _PLAN_QUOTA_BYTES.get((plan or "").strip().lower(), _DEFAULT_QUOTA_BYTES)


def tenant_execution_usage_bytes(tenant_root: Path) -> int:
    root = Path(tenant_root)
    if not root.exists():
        return 0
    total = 0
    for dirpath, _dirnames, filenames in os.walk(root, followlinks=False):
        for fname in filenames:
            fpath = Path(dirpath) / fname
            try:
                total += fpath.stat(follow_symlinks=False).st_size
            except OSError:
                continue
    return total


def check_soft_quota(ctx: WorkspaceContext, *, additional_bytes: int = 0) -> str | None:
    """Return a human-readable message if writing additional_bytes would exceed
    the tenant's plan quota, else None."""
    quota = plan_quota_bytes(ctx.plan)
    current = tenant_execution_usage_bytes(ctx.tenant_root)
    projected = current + max(0, additional_bytes)
    if projected > quota:
        return (
            f"Storage quota exceeded for plan '{ctx.plan}': "
            f"{projected / _MB:.1f}MB used, limit {quota / _MB:.1f}MB"
        )
    return None
