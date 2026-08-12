"""CustomTool model — custom tool imported from an OpenAPI spec, made available to agents."""

from enum import Enum
from typing import Any

from pydantic import Field
from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class AuthType(str, Enum):
    """Authentication types for custom tools."""

    NONE = "none"
    BASIC = "basic"
    BEARER = "bearer"
    API_KEY = "api_key"
    CUSTOM = "custom"

class CustomTool(MongoBaseDocument):
    """Custom tool imported from an OpenAPI spec, made available to agents."""

    tenant_id: str
    name: str
    description: str | None = None
    openapi_schema: dict[str, Any]
    server_url: str
    auth_type: str = AuthType.NONE.value
    auth_config: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True
    icon: str | None = None
    tags: list[Any] = Field(default_factory=list)

    class Settings:
        name = "custom_tools"
        indexes = [
            IndexModel(["tenant_id", "name"], unique=True, name="uq_custom_tool_name"),
        ]

    def get_operations(self) -> list[dict[str, Any]]:
        """Extract available operations from OpenAPI schema."""
        operations = []

        if not self.openapi_schema or "paths" not in self.openapi_schema:
            return operations

        for path, path_item in self.openapi_schema.get("paths", {}).items():
            for method, operation in path_item.items():
                if method.lower() in ["get", "post", "put", "patch", "delete"]:
                    operations.append(
                        {
                            "path": path,
                            "method": method.upper(),
                            "operation_id": operation.get("operationId", f"{method}_{path}"),
                            "summary": operation.get("summary", ""),
                            "description": operation.get("description", ""),
                            "parameters": operation.get("parameters", []),
                            "request_body": operation.get("requestBody", {}),
                            "responses": operation.get("responses", {}),
                        }
                    )

        return operations
