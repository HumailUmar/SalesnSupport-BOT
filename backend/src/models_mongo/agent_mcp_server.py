"""AgentMCPServer Document model — association between agents and MCP servers."""

from typing import Any

from beanie import Indexed
from pydantic import Field

from src.models_mongo.base import MongoBaseDocument

class AgentMCPServer(MongoBaseDocument):
    """Association (junction) between agents and MCP (Model Context Protocol) servers."""

    agent_id: Indexed(str)
    mcp_server_id: Indexed(str)
    mcp_config: dict[str, Any] | None = Field(default_factory=dict)
    is_active: bool = True

    class Settings:
        name = "agent_mcp_servers"
