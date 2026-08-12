"""Agent Document model — core AI agent configuration."""

from typing import Any

from beanie import Indexed
from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class Agent(MongoBaseDocument):
    """Core AI agent config (LLM settings, tools, prompts, multi-agent hierarchy, monetization, voice/phone, workflow routing)."""

    status: Indexed(str) = "ACTIVE"
    tenant_id: Indexed(str)
    agent_name: Indexed(str)
    slug: str | None = None
    agent_type: str = "LLM"
    description: str | None = None
    system_prompt: str | None = None
    llm_config: dict[str, Any]
    tools_config: dict[str, Any] | None = None
    agent_metadata: dict[str, Any] | None = None
    observability_config: dict[str, Any] | None = None
    suggestion_prompts: list[Any] | None = None
    voice_enabled: bool = False
    voice_config: dict[str, Any] | None = None
    phone_config: dict[str, Any] | None = None
    is_public: bool = False
    portal_visibility: str = "hidden"
    allow_subscriptions: bool = False
    likes_count: int = 0
    dislikes_count: int = 0
    avatar: str | None = None
    usage_count: int = 0
    category: str | None = None
    tags: list[str] | None = None
    execution_count: int = 0
    success_count: int = 0
    created_by: Indexed(str) | None = None
    role_id: Indexed(str) | None = None
    human_contact_id: Indexed(str) | None = None
    parent_agent_id: Indexed(str) | None = None
    allow_transfer: bool = False
    transfer_scope: str = "sub_agents"
    output_key: str | None = None
    autonomous_enabled: bool = False
    routing_mode: str = "fixed"
    routing_config: dict[str, Any] | None = None
    execution_backend: str = "celery"
    email_template_id: Indexed(str) | None = None
    workflow_type: str | None = None
    workflow_config: dict[str, Any] | None = None

    @property
    def success_rate(self) -> float:
        """Calculate success rate as a percentage."""
        if self.execution_count == 0:
            return 0.0
        return (self.success_count / self.execution_count) * 100

    class Settings:
        name = "agents"
        indexes = [
            IndexModel([("agent_name", 1), ("tenant_id", 1)], unique=True, name="uq_agent_name_tenant"),
            IndexModel(["slug"], name="ix_agents_slug", unique=True, sparse=True),
        ]
