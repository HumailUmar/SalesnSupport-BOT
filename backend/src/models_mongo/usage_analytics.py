"""Usage Analytics model — tracks daily usage metrics per tenant (and optionally per agent)."""

from datetime import date

from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class UsageAnalytics(MongoBaseDocument):
    """Tracks daily usage metrics per tenant (and optionally per agent) for analytics and reporting."""

    tenant_id: str
    agent_id: str | None = None
    date: date
    metric_type: str
    total_count: int = 0
    credits_consumed: int = 0

    class Settings:
        name = "usage_analytics"
        indexes = [
            IndexModel(["tenant_id"], name="ix_usage_analytics_tenant_id"),
            IndexModel(["agent_id"], name="ix_usage_analytics_agent_id"),
            IndexModel(["date"], name="ix_usage_analytics_date"),
            IndexModel(["metric_type"], name="ix_usage_analytics_metric_type"),
        ]

    def increment(self, count: int = 1, credits: int = 0) -> None:
        """Increment usage metrics."""
        self.total_count += count
        self.credits_consumed += credits
