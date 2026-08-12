"""Per-call LLM token/cost record for analytics and billing. No FK constraints — survives agent/conversation deletion."""

from decimal import Decimal
from typing import Any

from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class LLMTokenUsage(MongoBaseDocument):
    """Per-call LLM token and cost record; deliberately has no FK relationships."""

    tenant_id: str
    agent_id: str | None = None
    conversation_id: str | None = None
    provider: str
    model_name: str
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int | None = None
    cache_creation_tokens: int | None = None
    cached_input_tokens: int | None = None
    estimated_cost_usd: Decimal | None = None
    optimization_flags: dict[str, Any] | None = None

    class Settings:
        name = "llm_token_usages"
        indexes = [
            IndexModel(["tenant_id", "created_at"], name="ix_llm_usage_tenant_created"),
            IndexModel(["tenant_id", "agent_id", "created_at"], name="ix_llm_usage_tenant_agent_created"),
            IndexModel(["tenant_id", "model_name"], name="ix_llm_usage_tenant_model"),
        ]
