"""WhatsApp Bot models for agent integration with WhatsApp Business API."""

from datetime import datetime

from src.models_mongo.base import MongoBaseDocument
from src.services.agents.security import decrypt_value, encrypt_value

class WhatsAppBot(MongoBaseDocument):
    """WhatsApp Bot configuration for agent integration — Meta Cloud API and QR-scan device-link connections."""

    agent_id: str
    tenant_id: str
    connection_type: str = "cloud_api"
    bot_name: str
    phone_number_id: str | None = None
    whatsapp_business_account_id: str | None = None
    # Encrypted at rest — always access via the access_token / session_data properties.
    access_token_enc: str | None = None
    verify_token: str | None = None
    session_data_enc: str | None = None
    linked_phone_number: str | None = None
    webhook_url: str | None = None
    created_by: str | None = None
    is_active: bool = True
    connection_status: str = "disconnected"
    last_message_at: datetime | None = None
    deleted_at: datetime | None = None

    class Settings:
        name = "whatsapp_bots"

    @property
    def access_token(self) -> str | None:
        """Decrypted WhatsApp Business API access token (cloud_api only)."""
        return decrypt_value(self.access_token_enc) if self.access_token_enc else None

    @access_token.setter
    def access_token(self, value: str | None) -> None:
        self.access_token_enc = encrypt_value(value) if value else None

    @property
    def session_data(self) -> str | None:
        """Decrypted neonize session data (device_link only)."""
        return decrypt_value(self.session_data_enc) if self.session_data_enc else None

    @session_data.setter
    def session_data(self, value: str | None) -> None:
        self.session_data_enc = encrypt_value(value) if value else None

class WhatsAppConversation(MongoBaseDocument):
    """Mapping between WhatsApp conversations and agent conversations."""

    whatsapp_bot_id: str
    conversation_id: str
    whatsapp_user_id: str
    whatsapp_user_name: str | None = None

    class Settings:
        name = "whatsapp_conversations"
