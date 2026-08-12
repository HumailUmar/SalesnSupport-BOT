"""Phone number (BYOP or platform-provisioned) linked to an agent."""

from src.models_mongo.base import MongoBaseDocument

class PhoneNumber(MongoBaseDocument):
    """Phone number (BYOP or platform-provisioned) linked to an agent."""

    tenant_id: str
    agent_id: str
    provider: str = "vapi"
    phone_number: str
    is_provisioned: bool = False
    provider_number_id: str | None = None
    is_active: bool = True

    class Settings:
        name = "phone_numbers"
