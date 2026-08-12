"""Encrypted API credentials for call platform providers (e.g. Vapi)."""

from src.models_mongo.base import MongoBaseDocument

class PhoneProviderCredential(MongoBaseDocument):
    """Fernet-encrypted API credentials for a phone call provider, e.g. `{"api_key": "..."}`."""

    tenant_id: str
    provider: str
    credentials_encrypted: str
    is_active: bool = True

    class Settings:
        name = "phone_provider_credentials"

    def to_dict(self, exclude: set[str] | None = None) -> dict:
        """Convert to dictionary, always excluding the encrypted credentials."""
        exclude = exclude or set()
        exclude.add("credentials_encrypted")
        return super().to_dict(exclude=exclude)
