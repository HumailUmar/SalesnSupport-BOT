"""TenantComputeConfig — per-tenant S3 workspace overrides for the shared compute container."""

from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class TenantComputeConfig(MongoBaseDocument):
    """Per-tenant S3 workspace override; falls back to platform defaults if unset."""

    tenant_id: str
    s3_bucket: str | None = None
    s3_region: str | None = None

    class Settings:
        name = "tenant_compute_configs"
        indexes = [
            IndexModel(["tenant_id"], name="uq_tenant_compute_configs_tenant_id", unique=True),
        ]
