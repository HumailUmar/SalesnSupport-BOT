"""Granular permission for RBAC, format `{resource}.{action}` (e.g. `agents.create`)."""

from beanie import Indexed

from src.models_mongo.base import MongoBaseDocument

class Permission(MongoBaseDocument):
    """Granular permission for role-based access control, format `{resource}.{action}`."""

    name: Indexed(str, unique=True)  # type: ignore[valid-type]
    resource: Indexed(str)  # type: ignore[valid-type]
    action: str
    description: str | None = None
    is_system: bool = True

    class Settings:
        name = "permissions"
