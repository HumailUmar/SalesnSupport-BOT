"""GDPR erasure request audit trail."""

from datetime import datetime

from src.models_mongo.base import MongoBaseDocument

class ErasureRequest(MongoBaseDocument):
    """GDPR Article 17 right-to-erasure request audit trail; survives account anonymization."""

    account_id: str
    tenant_id: str
    requested_by: str
    status: str = "pending"
    completed_at: datetime | None = None
    error_message: str | None = None
    erased_summary: str | None = None

    class Settings:
        name = "erasure_requests"
