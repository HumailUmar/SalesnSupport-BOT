"""Role for RBAC; assignable to users within a tenant (or NULL tenant for system roles)."""

from beanie import Indexed

from src.models_mongo.base import MongoBaseDocument

class Role(MongoBaseDocument):
    """Role for role-based access control, assignable within a tenant (or NULL tenant for system roles)."""

    tenant_id: str | None = None
    name: Indexed(str)  # type: ignore[valid-type]
    description: str | None = None
    is_system: bool = False
    is_default: bool = False

    class Settings:
        name = "roles"
