"""Resolve tenant workspace directories on disk.

Mirrors the resolution convention in ``app.core.skills_paths``:
relative paths resolve from the process cwd, absolute paths are used as-is.

Layout:
- Unified (default, ``workspace_legacy_studio_dir`` empty): ``{workspace_root_dir}/{user_id}/...``
- Legacy Cloud studio (``workspace_legacy_studio_dir`` set): ``{workspace_legacy_studio_dir}/{user_id}/{channel_id}/...``
"""

from __future__ import annotations

from pathlib import Path

from app.core.config import settings


def _resolve_root(value: str) -> Path:
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = (Path.cwd() / path).resolve()
    else:
        path = path.resolve()
    return path


def resolve_workspace_root() -> Path:
    """Absolute unified tenant workspace root ({root}/{user_id})."""
    value = (settings.workspace_root_dir or "").strip() or "../../data/tenants"
    return _resolve_root(value)


def resolve_legacy_studio_root() -> Path | None:
    """Absolute legacy Cloud studio root, or None when unified layout is in effect."""
    value = (settings.workspace_legacy_studio_dir or "").strip()
    if not value:
        return None
    return _resolve_root(value)


def tenant_root_dir(user_id: str, channel_id: str | None = None) -> Path:
    """Tenant execution root: legacy {root}/{user_id}/{channel_id} when configured
    and a channel_id is given, else the unified {root}/{user_id}."""
    legacy_root = resolve_legacy_studio_root()
    if legacy_root is not None and channel_id:
        return legacy_root / user_id / channel_id
    return resolve_workspace_root() / user_id


def tenant_skills_dir(user_id: str) -> Path:
    """Tenant-authored skills always live under the unified root (not channel-scoped)."""
    return resolve_workspace_root() / user_id / "skills"


def ensure_execution_layout(tenant_root: Path) -> None:
    """Create the standard tenant execution subdirectories (idempotent)."""
    root = Path(tenant_root)
    root.mkdir(parents=True, exist_ok=True)
    for sub in ("uploads", "skills", "data"):
        (root / sub).mkdir(parents=True, exist_ok=True)
