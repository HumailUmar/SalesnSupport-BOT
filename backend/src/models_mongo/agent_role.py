"""AgentRole Document model — role templates defining agent behavior and system-prompt templates."""

from enum import Enum
from typing import Any

from beanie import Indexed
from pydantic import Field

from src.models_mongo.base import MongoBaseDocument

class AgentRoleType(str, Enum):
    """Predefined role types for agents (role_type itself is stored as a plain string, not enforced by this enum)."""

    PROJECT_MANAGER = "project_manager"
    PRODUCT_OWNER = "product_owner"
    QA_ENGINEER = "qa_engineer"
    CODE_REVIEWER = "code_reviewer"
    BUSINESS_ANALYST = "business_analyst"
    SCRUM_MASTER = "scrum_master"
    TECH_LEAD = "tech_lead"
    CUSTOM = "custom"

class AgentRole(MongoBaseDocument):
    """Role templates (PM, QA, BA, etc.) defining behavior, system-prompt templates, and suggested tools for agents."""

    tenant_id: Indexed(str) | None = None
    role_type: Indexed(str)
    role_name: str
    description: str | None = None
    system_prompt_template: str
    suggested_tools: list[Any] | None = Field(default_factory=list)
    default_capabilities: dict[str, Any] | None = Field(default_factory=dict)
    is_system_template: bool = False

    def render_system_prompt(
        self,
        project_name: str | None = None,
        project_description: str | None = None,
        human_name: str | None = None,
        additional_context: dict[str, Any] | None = None) -> str:
        """Render the system prompt template, using safe {key} string replacement to avoid template injection."""
        context = {
            "project_name": project_name or "Unknown Project",
            "project_description": project_description or "No description provided",
            "human_name": human_name or "your human counterpart",
        }
        if additional_context:
            for key, value in additional_context.items():
                if isinstance(value, str):
                    context[key] = value
        result = self.system_prompt_template
        for key, value in context.items():
            result = result.replace("{" + key + "}", str(value))
        return result

    class Settings:
        name = "agent_roles"
