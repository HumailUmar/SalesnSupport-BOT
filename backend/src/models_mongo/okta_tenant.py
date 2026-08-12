"""Okta OIDC/SAML SSO configuration per tenant."""

from beanie import Indexed

from src.models_mongo.base import MongoBaseDocument

class OktaTenant(MongoBaseDocument):
    """Okta OIDC/SAML SSO configuration for a tenant."""

    tenant_id: Indexed(str)  # type: ignore[valid-type]
    domain: str
    client_id: str
    client_secret: str
    issuer_url: str
    authorization_server_id: str | None = None
    saml_metadata_url: str | None = None
    saml_entity_id: str | None = None
    jit_provisioning_enabled: str = "true"
    role_mapping: str | None = None
    enabled: str = "true"

    class Settings:
        name = "okta_tenants"
