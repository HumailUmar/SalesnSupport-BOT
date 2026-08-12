"""SAML 2.0 configuration per tenant."""

from src.models_mongo.base import MongoBaseDocument

class SAMLConfig(MongoBaseDocument):
    """SAML 2.0 IdP configuration for a tenant; one record per tenant."""

    tenant_id: str
    idp_metadata_url: str | None = None
    idp_metadata_xml: str | None = None
    sp_entity_id: str
    acs_url: str
    email_attribute: str = "email"
    name_attribute: str | None = "displayName"
    jit_provisioning: bool = True
    force_saml: bool = False
    is_active: bool = True

    class Settings:
        name = "saml_configs"
