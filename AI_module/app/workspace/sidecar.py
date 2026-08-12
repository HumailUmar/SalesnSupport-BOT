"""Container sidecar status inspection via the Docker SDK (docker-py).

Conservative by design: when workspace_container_enabled is False, or the
docker package / daemon isn't available, we report a clean disabled/unavailable
status rather than faking a running sidecar.
"""

from __future__ import annotations

from typing import Any

from loguru import logger

from app.core.config import settings

try:
    import docker
    from docker.errors import NotFound

    _DOCKER_AVAILABLE = True
except ImportError:  # pragma: no cover - optional dependency
    docker = None  # type: ignore[assignment]
    NotFound = Exception  # type: ignore[assignment,misc]
    _DOCKER_AVAILABLE = False

_client_cache: Any = None
_client_checked = False


def get_docker_client() -> Any | None:
    """Cached docker client, or None if unavailable/disabled. Never raises."""
    global _client_cache, _client_checked
    if not _DOCKER_AVAILABLE or not settings.workspace_container_enabled:
        return None
    if _client_checked:
        return _client_cache
    _client_checked = True
    try:
        client = docker.from_env()
        client.ping()
        _client_cache = client
    except Exception as e:
        logger.warning("workspace docker client unavailable: {}", e)
        _client_cache = None
    return _client_cache


def reset_docker_client_cache() -> None:
    global _client_cache, _client_checked
    _client_cache = None
    _client_checked = False


def iter_workspace_containers() -> list[Any]:
    client = get_docker_client()
    if client is None:
        return []
    label = (settings.workspace_container_label or "mchat.workspace").strip()
    try:
        return client.containers.list(all=True, filters={"label": label})
    except Exception as e:
        logger.warning("workspace docker container list failed: {}", e)
        return []


def sidecar_inspect(container_name: str | None) -> dict[str, Any]:
    if not container_name:
        return {
            "enabled": bool(settings.workspace_container_enabled),
            "running": False,
            "container_name": None,
            "status": "not_applicable",
            "image": None,
            "created_at": None,
        }

    if not settings.workspace_container_enabled:
        return {
            "enabled": False,
            "running": False,
            "container_name": container_name,
            "status": "disabled",
            "image": None,
            "created_at": None,
        }

    client = get_docker_client()
    if client is None:
        return {
            "enabled": True,
            "running": False,
            "container_name": container_name,
            "status": "docker_unavailable",
            "image": None,
            "created_at": None,
        }

    try:
        container = client.containers.get(container_name)
    except NotFound:
        return {
            "enabled": True,
            "running": False,
            "container_name": container_name,
            "status": "not_found",
            "image": None,
            "created_at": None,
        }
    except Exception as e:
        return {
            "enabled": True,
            "running": False,
            "container_name": container_name,
            "status": f"error:{e}",
            "image": None,
            "created_at": None,
        }

    attrs = container.attrs or {}
    state = attrs.get("State") or {}
    config = attrs.get("Config") or {}
    return {
        "enabled": True,
        "running": bool(state.get("Running")),
        "container_name": container_name,
        "status": str(state.get("Status") or "unknown"),
        "image": config.get("Image"),
        "created_at": attrs.get("Created"),
    }
