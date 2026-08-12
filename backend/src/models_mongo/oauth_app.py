"""OAuth application credentials per provider/tenant; supports multi-account and platform-level (Synkora-provided) apps."""

from datetime import datetime
from typing import Any

from beanie import Indexed
from pydantic import Field

from src.models_mongo.base import MongoBaseDocument

class OAuthApp(MongoBaseDocument):
    """OAuth application configuration; supports multi-account and platform-level (Synkora-provided) apps."""

    tenant_id: str | None = None
    provider: Indexed(str)  # type: ignore[valid-type]
    app_name: str
    is_platform_app: bool = False
    auth_method: str = "oauth"
    client_id: str | None = None
    client_secret: str | None = None
    redirect_uri: str | None = None
    scopes: list[Any] | None = None
    api_token: str | None = None
    access_token: str | None = None
    refresh_token: str | None = None
    token_expires_at: datetime | None = None
    is_active: bool | None = True
    is_default: bool | None = False
    tags: list[Any] | None = Field(default_factory=list)
    is_internal_tool: bool | None = False
    description: str | None = None
    config: dict[str, Any] | None = None

    class Settings:
        name = "oauth_apps"

    def to_dict(self, include_tokens: bool = False, exclude: set[str] | None = None) -> dict:
        """Convert to dictionary (excluding sensitive data by default)."""
        exclude = exclude or set()
        exclude.update({"client_secret", "api_token", "access_token", "refresh_token"})
        data = super().to_dict(exclude=exclude)

        if include_tokens:
            if self.auth_method == "oauth":
                data["has_access_token"] = bool(self.access_token)
                data["has_refresh_token"] = bool(self.refresh_token)
                data["token_expires_at"] = self.token_expires_at.isoformat() if self.token_expires_at else None
            elif self.auth_method in ("api_token", "basic_auth"):
                data["has_api_token"] = bool(self.api_token)

        return data
