"""Health check API router."""

from fastapi import APIRouter

from app.core.config import settings
from app.knowledge.milvus_client import milvus_client
from app.knowledge.milvus_runtime import get_milvus_runtime
from app.mongo.client import get_mongo_client

router = APIRouter()


def _milvus_health_status() -> str:
    """Reflect admin-persisted Milvus config and live connection, not .env defaults."""
    runtime = get_milvus_runtime()
    if not runtime.enabled:
        return "disabled"
    if milvus_client._connected:
        return "connected"
    return "disconnected"


@router.get("")
async def health_check():
    """Basic health check endpoint."""
    db_ok = False

    try:
        client = get_mongo_client()
        await client.admin.command("ping")
        db_ok = True
    except Exception:
        db_ok = False

    overall = "healthy" if db_ok else "degraded"
    if getattr(settings, "maintenance_mode", False):
        overall = "maintenance"

    return {
        "status": overall,
        "database": "connected" if db_ok else "disconnected",
        "milvus": _milvus_health_status(),
        "maintenance_mode": bool(getattr(settings, "maintenance_mode", False)),
        "server_ops_skills_enabled": bool(
            getattr(settings, "server_ops_skills_enabled", False)
        ),
    }


@router.get("/metrics")
async def metrics():
    """Basic metrics endpoint."""
    import sys
    import time

    return {
        "uptime": time.time(),
        "python_version": sys.version,
        "platform": sys.platform,
    }
