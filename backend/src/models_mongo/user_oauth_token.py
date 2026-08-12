"""User OAuth Token Model.

Stores per-user OAuth tokens for different OAuth apps. This allows each user to
connect their own account to an OAuth app, rather than sharing a single token
at the OAuthApp level.

SECURITY: access_token and refresh_token are stored encrypted at rest via
Fernet (from src.services.agents.security). They are exposed via Python
properties that transparently encrypt on write and decrypt on read. The raw
``access_token_enc`` / ``refresh_token_enc`` fields must never be read
directly — always go through the properties.
"""

from datetime import datetime
from typing import Any

from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class UserOAuthToken(MongoBaseDocument):
    """Per-user OAuth token storage; Fernet-encrypted at rest, exposed via Python properties."""

    account_id: str
    oauth_app_id: str
    access_token_enc: str
    refresh_token_enc: str | None = None
    token_expires_at: datetime | None = None
    provider_user_id: str | None = None
    provider_email: str | None = None
    provider_username: str | None = None
    provider_display_name: str | None = None
    scopes: str | None = None

    class Settings:
        name = "user_oauth_tokens"
        indexes = [
            IndexModel(["account_id", "oauth_app_id"], name="uq_user_oauth_app", unique=True),
        ]

    @property
    def access_token(self) -> str | None:
        """Return the decrypted access token."""
        if not self.access_token_enc:
            return None
        try:
            from src.services.agents.security import decrypt_value  # noqa: PLC0415

            return decrypt_value(self.access_token_enc)
        except Exception:
            return None

    @access_token.setter
    def access_token(self, value: str | None) -> None:
        """Encrypt and store the access token."""
        if value is None:
            self.access_token_enc = None  # type: ignore[assignment]
            return
        try:
            from src.services.agents.security import encrypt_value  # noqa: PLC0415

            self.access_token_enc = encrypt_value(value)
        except Exception as exc:
            raise RuntimeError("Failed to encrypt access_token — check ENCRYPTION_KEY configuration") from exc

    @property
    def refresh_token(self) -> str | None:
        """Return the decrypted refresh token."""
        if not self.refresh_token_enc:
            return None
        try:
            from src.services.agents.security import decrypt_value  # noqa: PLC0415

            return decrypt_value(self.refresh_token_enc)
        except Exception:
            return None

    @refresh_token.setter
    def refresh_token(self, value: str | None) -> None:
        """Encrypt and store the refresh token."""
        if value is None:
            self.refresh_token_enc = None
            return
        try:
            from src.services.agents.security import encrypt_value  # noqa: PLC0415

            self.refresh_token_enc = encrypt_value(value)
        except Exception as exc:
            raise RuntimeError("Failed to encrypt refresh_token — check ENCRYPTION_KEY configuration") from exc

    def to_dict(self, include_token_status: bool = True, exclude: set[str] | None = None) -> dict[str, Any]:
        """Convert to dictionary (excluding sensitive data)."""
        exclude = set(exclude) if exclude else set()
        exclude.update({"access_token_enc", "refresh_token_enc"})
        data = super().to_dict(exclude=exclude)

        if include_token_status:
            data["has_access_token"] = bool(self.access_token)
            data["has_refresh_token"] = bool(self.refresh_token)

        return data
