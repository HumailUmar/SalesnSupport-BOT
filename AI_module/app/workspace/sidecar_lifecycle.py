"""Idle sidecar container recycling (worker job + manual admin trigger)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from loguru import logger

from app.core.config import settings
from app.workspace.sidecar import iter_workspace_containers


def _parse_docker_timestamp(raw: str | None) -> datetime | None:
    if not raw:
        return None
    text = raw.strip()
    if not text or text.startswith("0001-01-01"):
        return None
    if "." in text:
        head, _, tail = text.partition(".")
        frac = tail.rstrip("Z")[:6]
        text = f"{head}.{frac}Z" if frac else f"{head}Z"
    text = text.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def recycle_idle_sidecars() -> int:
    """Remove execution sidecars idle longer than workspace_sidecar_idle_minutes."""
    if not settings.workspace_container_enabled:
        return 0
    idle_minutes = max(0, int(settings.workspace_sidecar_idle_minutes or 0))
    if idle_minutes <= 0:
        return 0

    cutoff = datetime.now(timezone.utc) - timedelta(minutes=idle_minutes)
    removed = 0
    for container in iter_workspace_containers():
        try:
            attrs = container.attrs or {}
            state = attrs.get("State") or {}
            if state.get("Running"):
                started_at = _parse_docker_timestamp(state.get("StartedAt"))
                if started_at is not None and started_at > cutoff:
                    continue
            else:
                finished_at = _parse_docker_timestamp(state.get("FinishedAt"))
                reference = finished_at or _parse_docker_timestamp(attrs.get("Created"))
                if reference is not None and reference > cutoff:
                    continue
            container.remove(force=True)
            removed += 1
        except Exception as e:
            logger.warning("recycle_idle_sidecars failed for a container: {}", e)
            continue
    return removed
