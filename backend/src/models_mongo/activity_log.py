"""ActivityLog Document model — audit trail of user/tenant actions."""

from enum import Enum
from typing import Any

from beanie import Indexed
from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class ActivityType(str, Enum):
    """Activity type categories."""

    AUTH = "AUTH"
    ACCOUNT = "ACCOUNT"
    TENANT = "TENANT"
    TEAM = "TEAM"
    AGENT = "AGENT"
    CONVERSATION = "CONVERSATION"
    RESOURCE = "RESOURCE"
    SECURITY = "SECURITY"
    SYSTEM = "SYSTEM"

class ActivityLog(MongoBaseDocument):
    """Comprehensive audit trail of user/tenant actions for security, compliance, and debugging."""

    tenant_id: Indexed(str) | None = None
    account_id: Indexed(str) | None = None
    activity_type: ActivityType
    action: Indexed(str)
    resource_type: Indexed(str) | None = None
    resource_id: Indexed(str) | None = None
    description: str | None = None
    activity_metadata: dict[str, Any] | None = None
    ip_address: str | None = None
    user_agent: str | None = None
    status: str = "success"
    error_message: str | None = None
    entry_hash: Indexed(str) | None = None

    class Settings:
        name = "activity_logs"
        indexes = [IndexModel([("activity_type", 1)])]

    @staticmethod
    def compute_hash(
        entry_id: str,
        action: str,
        account_id: str | None,
        tenant_id: str | None,
        activity_type: str,
        created_at: str,
        prev_hash: str,
        secret_key: str,
    ) -> str:
        """
        Compute HMAC-SHA256 for this log entry chained with the previous entry.

        The chain ensures any tampering (modification or deletion of entries)
        is detectable by re-computing and comparing hashes.
        """
        import hashlib
        import hmac as _hmac

        payload = "|".join(
            [
                str(entry_id),
                str(action),
                str(account_id or ""),
                str(tenant_id or ""),
                str(activity_type),
                str(created_at),
                str(prev_hash),
            ]
        )
        return _hmac.new(secret_key.encode(), payload.encode(), hashlib.sha256).hexdigest()
