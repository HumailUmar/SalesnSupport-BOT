"""Resolve and guard filesystem paths for the local upload storage backend."""

from __future__ import annotations

from pathlib import Path

from app.core.config import settings


def resolve_upload_root(upload_dir: str | None = None) -> Path:
    """Return absolute upload root (relative paths resolve from process cwd)."""
    value = (upload_dir if upload_dir is not None else settings.upload_dir or "").strip()
    if not value:
        value = "../../uploads"
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = (Path.cwd() / path).resolve()
    else:
        path = path.resolve()
    path.mkdir(parents=True, exist_ok=True)
    return path


def safe_upload_file_path(relative_path: str, upload_dir: str | None = None) -> Path | None:
    """Resolve a storage key under the upload root; None if it escapes the root."""
    candidate = (relative_path or "").strip().lstrip("/\\")
    if not candidate:
        return None

    root = resolve_upload_root(upload_dir)
    try:
        resolved = (root / candidate).resolve()
    except (OSError, ValueError):
        return None

    try:
        resolved.relative_to(root)
    except ValueError:
        return None

    return resolved
