"""Maps permissions to roles, optionally scoped to a tenant."""

from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class RolePermission(MongoBaseDocument):
    """Maps a permission to a role, optionally scoped to a tenant."""

    role_id: str
    permission_id: str
    tenant_id: str | None = None

    class Settings:
        name = "role_permissions"
        indexes = [
            IndexModel(["role_id", "permission_id"], name="uq_role_id_permission", unique=True),
        ]
