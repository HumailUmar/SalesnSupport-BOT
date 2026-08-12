"""Telegram Bot models for agent integration with long polling support."""

from datetime import datetime

from src.models_mongo.base import MongoBaseDocument
from src.services.agents.security import decrypt_value, encrypt_value

class TelegramBot(MongoBaseDocument):
    """Telegram Bot configuration with long polling (default) or webhook support."""

    agent_id: str
    tenant_id: str
    bot_name: str
    bot_username: str | None = None
    # Encrypted at rest — always access via the bot_token / webhook_secret properties.
    bot_token_enc: str
    telegram_bot_id: int | None = None
    use_webhook: bool = False
    webhook_url: str | None = None
    webhook_secret_enc: str | None = None
    created_by: str | None = None
    is_active: bool = True
    connection_status: str = "disconnected"
    last_connected_at: datetime | None = None
    last_error: str | None = None
    assigned_worker_id: str | None = None
    worker_connected_at: datetime | None = None
    deleted_at: datetime | None = None

    class Settings:
        name = "telegram_bots"

    @property
    def bot_token(self) -> str | None:
        """Decrypted bot token from BotFather."""
        return decrypt_value(self.bot_token_enc) if self.bot_token_enc else None

    @bot_token.setter
    def bot_token(self, value: str | None) -> None:
        self.bot_token_enc = encrypt_value(value) if value else None

    @property
    def webhook_secret(self) -> str | None:
        """Decrypted webhook validation secret."""
        return decrypt_value(self.webhook_secret_enc) if self.webhook_secret_enc else None

    @webhook_secret.setter
    def webhook_secret(self, value: str | None) -> None:
        self.webhook_secret_enc = encrypt_value(value) if value else None

class TelegramConversation(MongoBaseDocument):
    """Mapping between Telegram chats/users and agent conversations."""

    telegram_bot_id: str
    conversation_id: str
    telegram_chat_id: int
    telegram_chat_type: str
    telegram_chat_title: str | None = None
    telegram_user_id: int
    telegram_user_name: str | None = None
    telegram_user_display: str | None = None
    last_bot_message_id: int | None = None

    class Settings:
        name = "telegram_conversations"
