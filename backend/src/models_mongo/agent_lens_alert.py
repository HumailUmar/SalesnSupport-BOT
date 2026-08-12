"""AgentLensAlert Document model — threshold-based monitoring/alert configuration per agent metric."""

from datetime import datetime
from typing import Any

from beanie import Indexed
from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class AgentLensAlert(MongoBaseDocument):
    """Threshold-based monitoring/alert configuration per agent metric (e.g., failure rate, cost, latency)."""

    tenant_id: Indexed(str)
    agent_id: Indexed(str)
    name: str
    metric: str
    condition: str
    threshold: float
    window_minutes: int = 60
    notify_method: str = "email"
    notify_config: dict[str, Any] | None = None
    is_active: bool = True
    last_triggered_at: datetime | None = None

    class Settings:
        name = "agent_lens_alerts"
        indexes = [IndexModel([("tenant_id", 1), ("agent_id", 1)], name="ix_lens_alert_tenant_agent")]
