"""Configuration for AI agent load tests (target URLs, auth, load pattern, proxy config)."""

import json
from enum import Enum
from typing import Any

from pymongo import IndexModel
from pydantic import Field

from src.models_mongo.base import MongoBaseDocument

class LoadTestStatus(str, Enum):
    """Load test configuration status."""

    DRAFT = "draft"
    READY = "ready"
    RUNNING = "running"
    PAUSED = "paused"

class TargetType(str, Enum):
    """Target endpoint types for load testing."""

    HTTP = "http"
    SSE = "sse"
    WEBSOCKET = "websocket"
    OPENAI_COMPATIBLE = "openai_compatible"
    ANTHROPIC = "anthropic"
    GOOGLE = "google"
    CUSTOM = "custom"

class LoadTest(MongoBaseDocument):
    """AI agent load test configuration: target URLs, auth, load pattern, proxy config."""

    tenant_id: str
    name: str
    description: str | None = None
    target_url: str
    target_type: TargetType = TargetType.HTTP
    auth_config_encrypted: str | None = None
    request_config: dict[str, Any] = Field(default_factory=dict)
    load_config: dict[str, Any] = Field(default_factory=dict)
    proxy_config_id: str | None = None
    status: LoadTestStatus = LoadTestStatus.DRAFT
    schedule_config: dict[str, Any] | None = None

    class Settings:
        name = "load_tests"
        indexes = [
            IndexModel(["tenant_id", "status"], name="ix_load_tests_tenant_status"),
            IndexModel(["tenant_id", "name"], name="ix_load_tests_tenant_name"),
        ]

    def set_auth_config(self, config: dict) -> None:
        """Encrypt and store authentication configuration."""
        from src.services.agents.security import encrypt_value

        self.auth_config_encrypted = encrypt_value(json.dumps(config))

    def get_auth_config(self) -> dict:
        """Decrypt and return authentication configuration."""
        if not self.auth_config_encrypted:
            return {}

        from src.services.agents.security import decrypt_value

        return json.loads(decrypt_value(self.auth_config_encrypted))
