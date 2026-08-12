"""Agent Widget models for embedded HTML/JS widget integration."""

import secrets
from typing import Any

from beanie import Indexed
from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class AgentWidget(MongoBaseDocument):
    """Embedded HTML/JS widget configuration exposing an Agent to external websites."""

    tenant_id: str
    agent_id: str
    widget_name: str
    api_key: str
    key_prefix: Indexed(str) | None = None  # type: ignore[valid-type]
    allowed_domains: list[str] | None = None
    theme_config: dict[str, Any] | None = None
    rate_limit: int = 100
    is_active: bool = True
    identity_secret: str | None = None
    identity_verification_required: bool = False
    enable_agent_routing: bool = False
    mobile_allowed: bool = False
    fcm_server_key: str | None = None

    class Settings:
        name = "agent_widgets"
        indexes = [IndexModel(["is_active"], name="ix_agent_widgets_is_active")]

    @staticmethod
    def generate_api_key() -> tuple[str, str, str]:
        """Generate a secure random API key. Returns (plain_key, encrypted_key, key_prefix)."""
        from src.services.agents.security import encrypt_value

        plain_key = f"swk_{secrets.token_urlsafe(48)}"
        encrypted_key = encrypt_value(plain_key)
        key_prefix = plain_key[:20]

        return plain_key, encrypted_key, key_prefix

class WidgetAnalytics(MongoBaseDocument):
    """Usage analytics per widget session."""

    widget_id: Indexed(str)  # type: ignore[valid-type]
    session_id: Indexed(str)  # type: ignore[valid-type]
    messages_count: int = 0
    domain: Indexed(str) | None = None  # type: ignore[valid-type]
    user_agent: str | None = None

    class Settings:
        name = "widget_analytics"
