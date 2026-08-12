"""Beanie counterpart of app.models.ai_config.AIConfig (MySQL `ai_configs` table).

LLM provider configuration (OpenAI/Anthropic/Google/etc. credentials + model
params). Field-for-field port — see DATABASE_SCHEMA.md #2.
"""

from __future__ import annotations

from pymongo import ASCENDING, IndexModel

from app.mongo.documents.base import TimestampedDocument


class AIConfig(TimestampedDocument):
    user_id: str
    name: str
    provider: str  # openai, anthropic, google, etc.
    model: str
    api_key: str
    api_base: str | None = None
    system_prompt: str | None = None
    temperature: float = 0.7
    max_tokens: int = 2048
    is_default: bool = False

    class Settings:
        name = "ai_configs"
        indexes = [IndexModel([("user_id", ASCENDING)])]
