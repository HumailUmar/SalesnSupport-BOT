"""LLM proxy gateway configuration for mock responses during load testing (avoids real API costs)."""

import hashlib
import secrets
from enum import Enum
from typing import Any

from pydantic import Field
from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class ProxyProvider(str, Enum):
    """Supported LLM providers for proxy."""

    OPENAI = "openai"
    ANTHROPIC = "anthropic"
    GOOGLE = "google"
    AZURE_OPENAI = "azure_openai"
    CUSTOM = "custom"

class ProxyConfig(MongoBaseDocument):
    """LLM proxy gateway configuration for mock responses during load testing."""

    tenant_id: str
    name: str
    provider: ProxyProvider = ProxyProvider.OPENAI
    api_key_hash: str
    api_key_prefix: str
    mock_config: dict[str, Any] = Field(default_factory=dict)
    rate_limit: int = 100
    is_active: bool = True
    usage_count: int = 0
    total_tokens_generated: int = 0

    class Settings:
        name = "proxy_configs"
        indexes = [
            IndexModel(["tenant_id", "is_active"], name="ix_proxy_configs_tenant_active"),
            IndexModel(["tenant_id", "name"], name="ix_proxy_configs_tenant_name"),
        ]

    @staticmethod
    def generate_api_key() -> tuple[str, str, str]:
        """Generate a new API key with prefix and hash. Returns (full_key, prefix, hash)."""
        random_part = secrets.token_urlsafe(32)
        prefix = "sk-proxy-"
        full_key = f"{prefix}{random_part}"
        key_hash = hashlib.sha256(full_key.encode()).hexdigest()

        return full_key, prefix, key_hash

    @staticmethod
    def hash_api_key(api_key: str) -> str:
        """Hash an API key for comparison."""
        return hashlib.sha256(api_key.encode()).hexdigest()

    def verify_api_key(self, api_key: str) -> bool:
        """Verify an API key matches this configuration."""
        return self.api_key_hash == self.hash_api_key(api_key)

    def increment_usage(self, tokens: int = 0) -> None:
        """Increment usage counters."""
        self.usage_count += 1
        self.total_tokens_generated += tokens

    @property
    def default_mock_config(self) -> dict:
        """Get default mock configuration."""
        return {
            "latency": {
                "ttft_min_ms": 100,
                "ttft_max_ms": 500,
                "inter_token_min_ms": 10,
                "inter_token_max_ms": 50,
            },
            "response": {
                "min_tokens": 50,
                "max_tokens": 500,
                "templates": [],
                "use_lorem": True,
            },
            "errors": {
                "rate": 0.01,
                "types": ["rate_limit", "timeout"],
            },
            "models": {
                "allowed": ["gpt-4", "gpt-4-turbo", "gpt-3.5-turbo", "claude-3-opus", "claude-3-sonnet"],
                "default": "gpt-4-turbo",
            },
        }
