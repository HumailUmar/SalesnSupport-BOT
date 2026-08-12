"""System settings and widget configuration API router."""

import json

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.middleware.auth import (
    DEFAULT_ROLE_PERMISSIONS,
    Permission,
    require_permission,
)
from app.mongo.documents.setting import Setting
from app.mongo.documents.user import User
from app.schemas.agent import (
    CustomerConfigCreate,
    CustomerConfigResponse,
)

from app.schemas.settings import AppLogResponse, AppSettingsResponse, AppSettingsUpdate
from app.services.settings_service import SettingsService
from app.services.agent_service import AgentService

router = APIRouter()

# ─── System Settings ───────────────────────────────────────────

@router.get("", response_model=AppSettingsResponse)
async def get_settings(
    _admin: User = Depends(require_permission(Permission.SETTINGS_WRITE)),
):
    """Get current system settings."""
    service = SettingsService()
    return await service.get_settings()


@router.put("", response_model=AppSettingsResponse)
async def update_settings(
    request: AppSettingsUpdate,
    _admin: User = Depends(require_permission(Permission.SETTINGS_WRITE)),
):
    """Update system settings."""
    service = SettingsService()
    return await service.update_settings(request)


class MilvusTestRequest(BaseModel):
    milvus_enabled: bool = False
    milvus_host: str = "localhost"
    milvus_port: int = Field(19530, ge=1, le=65535)


@router.post("/milvus/test")
async def test_milvus_settings(
    request: MilvusTestRequest,
    _admin: User = Depends(require_permission(Permission.SETTINGS_WRITE)),
):
    """Test Milvus connection with provided settings."""
    service = SettingsService()
    return await service.test_milvus_connection(
        enabled=request.milvus_enabled,
        host=request.milvus_host,
        port=request.milvus_port,
    )


@router.get("/logs", response_model=AppLogResponse)
async def get_backend_logs(
    source: str = "app",
    lines: int = 200,
    _admin: User = Depends(require_permission(Permission.SETTINGS_WRITE)),
):
    """Get backend log tail for admin troubleshooting."""
    source = source if source in ("app", "error") else "app"
    service = SettingsService()
    result = await service.get_log_tail(source=source, lines=lines)
    return AppLogResponse(**result)


# ─── Role Permissions ────────────────────────────────────────────


class RolePermissionsResponse(BaseModel):
    role_permissions: dict[str, list[str]]


@router.get("/role-permissions", response_model=RolePermissionsResponse)
async def get_role_permissions(
    _admin: User = Depends(require_permission(Permission.SETTINGS_WRITE)),
):
    """Get current role-to-permission mapping (from DB or defaults)."""
    row = await Setting.find_one(Setting.key == "role_permissions")
    if row:
        try:
            stored = json.loads(row.value)
            if isinstance(stored, dict):
                return RolePermissionsResponse(role_permissions=stored)
        except json.JSONDecodeError:
            pass
    return RolePermissionsResponse(
        role_permissions={k: list(v) for k, v in DEFAULT_ROLE_PERMISSIONS.items()}
    )


@router.put("/role-permissions", response_model=RolePermissionsResponse)
async def update_role_permissions(
    request: RolePermissionsResponse,
    _admin: User = Depends(require_permission(Permission.SETTINGS_WRITE)),
):
    """Update role-to-permission mapping. Only valid permissions are kept."""
    valid_perms = set(Permission.all())
    sanitised: dict[str, list[str]] = {}
    for role, perms in request.role_permissions.items():
        if not isinstance(perms, list):
            continue
        sanitised[role] = [p for p in perms if p in valid_perms]

    existing = await Setting.find_one(Setting.key == "role_permissions")
    value_str = json.dumps(sanitised, ensure_ascii=False)
    if existing:
        existing.value = value_str
        await existing.save()
    else:
        await Setting(key="role_permissions", value=value_str, category="general").insert()
    return RolePermissionsResponse(role_permissions=sanitised)


# ─── Widget / Customer Config ──────────────────────────────────

@router.get("/widget", response_model=CustomerConfigResponse)
async def get_widget_settings(
    admin: User = Depends(require_permission(Permission.SETTINGS_WRITE)),
):
    """Get the first customer (widget) config for the current user."""
    agent_service = AgentService()
    configs = await agent_service.list_customer_configs(user_id=admin.id)
    if not configs:
        # Return a default stub
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No widget config found. Please create one first.",
        )
    return configs[0]


@router.put("/widget", response_model=CustomerConfigResponse)
async def update_widget_settings(
    request: CustomerConfigCreate,
    admin: User = Depends(require_permission(Permission.SETTINGS_WRITE)),
):
    """Create or update the first widget config for the current user."""
    agent_service = AgentService()
    configs = await agent_service.list_customer_configs(user_id=admin.id)

    if configs:
        # Update existing
        updated = await agent_service.update_customer_config(
            config_id=configs[0].id,
            user_id=admin.id,
            data=request,
        )
        return updated or configs[0]
    else:
        # Create new
        return await agent_service.create_customer_config(
            user_id=admin.id, data=request
        )
