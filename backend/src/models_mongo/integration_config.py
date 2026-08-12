"""Flexible JSON-based configuration store for integrations; supports super-admin defaults and per-tenant overrides."""

from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class IntegrationConfig(MongoBaseDocument):
    """Flexible JSON-based configuration for an integration (email, payment, storage, analytics, monitoring)."""

    tenant_id: str | None = None
    integration_type: str
    provider: str
    config_data: str
    is_active: bool = False
    is_default: bool = False
    is_platform_config: bool = False
    created_by: str | None = None

    class Settings:
        name = "integration_configs"
        indexes = [
            IndexModel(
                ["tenant_id", "integration_type", "provider", "is_default"],
                name="uq_integration_config_tenant_type_provider_default"),
        ]
