"""Voice Usage Model — tracks voice provider usage and costs."""

from enum import StrEnum

from src.models_mongo.base import MongoBaseDocument
from src.models_mongo.voice_api_key import VoiceProvider  # noqa: F401 — re-exported for backwards compatibility

class OperationType(StrEnum):
    """Voice operation types."""

    STT = "stt"
    TTS = "tts"

class VoiceUsage(MongoBaseDocument):
    """Tracks voice provider usage and costs (STT/TTS operations) per agent/conversation."""

    tenant_id: str
    agent_id: str
    conversation_id: str | None = None
    provider: str
    operation_type: str
    input_length: int | None = None
    output_length: int | None = None
    cost: float | None = None

    class Settings:
        name = "voice_usage"
