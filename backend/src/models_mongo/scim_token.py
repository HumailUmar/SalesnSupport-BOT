"""SCIM Bearer Token for IdP authentication (Okta/Azure AD provisioning)."""

from datetime import UTC, datetime

from src.models_mongo.base import MongoBaseDocument

class SCIMToken(MongoBaseDocument):
    """SCIM Bearer Token for IdP authentication; tokens stored as SHA-256 hashes only."""

    tenant_id: str
    token_hash: str
    description: str | None = None
    is_active: bool = True
    last_used_at: datetime | None = None

    class Settings:
        name = "scim_tokens"

    def touch(self) -> None:
        """Update last_used_at to now."""
        self.last_used_at = datetime.now(UTC)
