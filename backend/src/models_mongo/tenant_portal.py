"""TenantPortal model — white-label portal configuration for a tenant."""

from typing import Any

from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class TenantPortal(MongoBaseDocument):
    """White-label portal configuration for a tenant; controls the public-facing branded portal. One per tenant."""

    tenant_id: str
    portal_enabled: bool = False
    subdomain: str | None = None
    portal_domain: str | None = None
    branding_config: dict[str, Any] | None = None
    featured_agent_slugs: list[Any] | None = None
    seo_config: dict[str, Any] | None = None

    class Settings:
        name = "tenant_portals"
        indexes = [
            IndexModel(["tenant_id"], name="uq_tenant_portal_tenant", unique=True),
            IndexModel(["subdomain"], name="ix_tenant_portals_subdomain", unique=True, sparse=True),
            IndexModel(["portal_domain"], name="ix_tenant_portals_portal_domain", unique=True, sparse=True),
        ]
