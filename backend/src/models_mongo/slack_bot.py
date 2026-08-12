"""Slack Bot models for agent integration with Socket Mode support."""

from datetime import datetime

from src.models_mongo.base import MongoBaseDocument
from src.services.agents.security import decrypt_value, encrypt_value

class SlackBot(MongoBaseDocument):
    """Slack Bot configuration with Socket Mode / Event Mode support for agent integration."""

    agent_id: str
    tenant_id: str
    bot_name: str
    slack_app_id: str
    # Encrypted at rest — always access via the slack_bot_token / slack_app_token /
    # signing_secret properties below, never read these columns directly.
    slack_bot_token_enc: str
    slack_app_token_enc: str | None = None
    connection_mode: str = "socket"
    signing_secret_enc: str | None = None
    webhook_url: str | None = None
    slack_workspace_id: str | None = None
    slack_workspace_name: str | None = None
    created_by: str | None = None
    is_active: bool = True
    connection_status: str = "disconnected"
    last_connected_at: datetime | None = None
    assigned_worker_id: str | None = None
    worker_connected_at: datetime | None = None
    deleted_at: datetime | None = None

    class Settings:
        name = "slack_bots"

    @property
    def slack_bot_token(self) -> str | None:
        """Decrypted bot token (xoxb-*)."""
        return decrypt_value(self.slack_bot_token_enc) if self.slack_bot_token_enc else None

    @slack_bot_token.setter
    def slack_bot_token(self, value: str | None) -> None:
        self.slack_bot_token_enc = encrypt_value(value) if value else None

    @property
    def slack_app_token(self) -> str | None:
        """Decrypted app-level token for Socket Mode (xapp-*)."""
        return decrypt_value(self.slack_app_token_enc) if self.slack_app_token_enc else None

    @slack_app_token.setter
    def slack_app_token(self, value: str | None) -> None:
        self.slack_app_token_enc = encrypt_value(value) if value else None

    @property
    def signing_secret(self) -> str | None:
        """Decrypted signing secret for Event Mode."""
        return decrypt_value(self.signing_secret_enc) if self.signing_secret_enc else None

    @signing_secret.setter
    def signing_secret(self, value: str | None) -> None:
        self.signing_secret_enc = encrypt_value(value) if value else None

    @property
    def is_socket_mode(self) -> bool:
        """Check if the bot uses Socket Mode."""
        return self.connection_mode == "socket"

    @property
    def is_event_mode(self) -> bool:
        """Check if the bot uses Event Mode (HTTP webhooks)."""
        return self.connection_mode == "event"

class SlackConversation(MongoBaseDocument):
    """Mapping between Slack threads and agent conversations."""

    slack_bot_id: str
    conversation_id: str
    slack_channel_id: str
    slack_user_id: str
    slack_thread_ts: str | None = None

    class Settings:
        name = "slack_conversations"
