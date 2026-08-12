"""BrainDomain model — tenant-owned domain groupings for Company Brain."""

from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class BrainDomain(MongoBaseDocument):
    """Tenant-owned, named/weighted grouping of DataSource records defining a "Company Brain" knowledge silo."""

    tenant_id: str
    name: str
    slug: str
    description: str | None = None
    rerank_weight: float = 1.0
    is_active: bool = True
    knowledge_base_id: str | None = None

    class Settings:
        name = "brain_domains"
        indexes = [
            IndexModel(["tenant_id", "slug"], unique=True, name="uq_brain_domain_tenant_slug"),
        ]

    @property
    def query_permission(self) -> str:
        """Permission name for querying this domain."""
        return f"brain.{self.slug}.query"

    @property
    def admin_permission(self) -> str:
        """Permission name for administering this domain."""
        return f"brain.{self.slug}.admin"
