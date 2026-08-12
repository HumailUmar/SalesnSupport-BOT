"""Social Auth Provider models — OAuth configuration for social login providers."""

from typing import Any

from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument
from src.services.agents.security import decrypt_value, encrypt_value

class SocialAuthProvider(MongoBaseDocument):
    """OAuth configuration for social login providers (Google, GitHub, Microsoft, Apple); per-tenant or global."""

    tenant_id: str | None = None
    provider_name: str
    client_id: str
    # Encrypted at rest — always access via the client_secret property, never read directly.
    client_secret_enc: str
    redirect_uri: str
    config: str | None = None
    enabled: str = "true"

    class Settings:
        name = "social_auth_providers"
        indexes = [
            IndexModel(["tenant_id", "provider_name"], name="uq_tenant_provider", unique=True),
        ]

    @property
    def client_secret(self) -> str | None:
        """Decrypted OAuth client secret."""
        return decrypt_value(self.client_secret_enc) if self.client_secret_enc else None

    @client_secret.setter
    def client_secret(self, value: str | None) -> None:
        self.client_secret_enc = encrypt_value(value) if value else None

class AccountProvider(MongoBaseDocument):
    """Links user accounts to multiple authentication providers (social login linking)."""

    account_id: str
    provider: str
    provider_user_id: str
    provider_email: str | None = None
    provider_metadata: dict[str, Any] | None = None
    connected_at: str
    last_used_at: str | None = None

    class Settings:
        name = "account_providers"
        indexes = [
            IndexModel(["account_id", "provider"], name="uq_account_provider", unique=True),
            IndexModel(["provider", "provider_user_id"], name="uq_provider_user", unique=True),
        ]
