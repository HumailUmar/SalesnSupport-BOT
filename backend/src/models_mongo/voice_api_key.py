"""Voice API Key Model — stores encrypted voice provider API keys per tenant."""

from enum import StrEnum
from typing import Any

from src.models_mongo.base import MongoBaseDocument
from src.services.agents.security import decrypt_value, encrypt_value

class VoiceProvider(StrEnum):
    """Voice provider types."""

    OPENAI_WHISPER = "openai_whisper"
    OPENAI_TTS = "openai_tts"
    ELEVENLABS = "elevenlabs"

class VoiceApiKey(MongoBaseDocument):
    """Stores encrypted voice provider API keys per tenant."""

    tenant_id: str
    provider: str
    # Encrypted at rest — always access via the api_key property, never read directly.
    api_key_encrypted: str
    is_active: bool = True

    class Settings:
        name = "voice_api_keys"

    @property
    def api_key(self) -> str | None:
        """Decrypted API key."""
        return decrypt_value(self.api_key_encrypted) if self.api_key_encrypted else None

    @api_key.setter
    def api_key(self, value: str | None) -> None:
        self.api_key_encrypted = encrypt_value(value) if value else None

    def to_dict(self, exclude: set[str] | None = None) -> dict[str, Any]:
        """Convert to dict, always excluding api_key_encrypted."""
        exclude = set(exclude) if exclude else set()
        exclude.add("api_key_encrypted")
        return super().to_dict(exclude=exclude)
