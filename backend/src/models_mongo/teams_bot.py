"""Teams Bot models for agent integration with Microsoft Teams."""

from datetime import datetime

from src.models_mongo.base import MongoBaseDocument
from src.services.agents.security import decrypt_value, encrypt_value

class TeamsBot(MongoBaseDocument):
    """Microsoft Teams Bot configuration for agent integration."""

    agent_id: str
    tenant_id: str
    bot_name: str
    app_id: str
    # Encrypted at rest — always access via the app_password property, never read directly.
    app_password_enc: str
    teams_tenant_id: str | None = None
    webhook_url: str | None = None
    is_active: bool = True
    connection_status: str = "disconnected"
    last_message_at: datetime | None = None
    deleted_at: datetime | None = None

    class Settings:
        name = "teams_bots"

    @property
    def app_password(self) -> str | None:
        """Decrypted Microsoft App Password."""
        return decrypt_value(self.app_password_enc) if self.app_password_enc else None

    @app_password.setter
    def app_password(self, value: str | None) -> None:
        self.app_password_enc = encrypt_value(value) if value else None

class TeamsConversation(MongoBaseDocument):
    """Mapping between Teams conversations and agent conversations."""

    teams_bot_id: str
    conversation_id: str
    teams_conversation_id: str
    teams_user_id: str
    teams_user_name: str | None = None
    teams_channel_id: str | None = None
    teams_team_id: str | None = None

    class Settings:
        name = "teams_conversations"
