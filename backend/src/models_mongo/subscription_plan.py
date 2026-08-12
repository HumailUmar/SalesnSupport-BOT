"""Subscription Plan model for the credit-based pricing system."""

from decimal import Decimal
from enum import StrEnum
from typing import Any

from src.models_mongo.base import MongoBaseDocument

class PlanTier(StrEnum):
    """Subscription plan tiers."""

    FREE = "FREE"
    HOBBY = "HOBBY"
    STARTER = "STARTER"
    PROFESSIONAL = "PROFESSIONAL"
    ENTERPRISE = "ENTERPRISE"

class SubscriptionPlan(MongoBaseDocument):
    """Available subscription plans with pricing and credit allocations."""

    name: str
    tier: PlanTier = PlanTier.FREE
    description: str | None = None
    price_monthly: Decimal = Decimal("0.00")
    price_yearly: Decimal | None = None
    credits_monthly: int = 0
    credits_rollover: bool = False
    max_agents: int | None = None
    max_team_members: int | None = None
    max_api_calls_per_month: int | None = None
    max_knowledge_bases: int | None = None
    max_data_sources: int | None = None
    max_custom_tools: int | None = None
    max_database_connections: int | None = None
    max_mcp_servers: int | None = None
    max_scheduled_tasks: int | None = None
    max_widgets: int | None = None
    max_slack_bots: int | None = None
    max_api_keys: int | None = None
    features: dict[str, Any] | None = None
    is_active: bool = True
    stripe_product_id: str | None = None
    stripe_price_id: str | None = None
    paddle_product_id: str | None = None
    paddle_price_id: str | None = None

    class Settings:
        name = "subscription_plans"

    @property
    def yearly_discount_percentage(self) -> float | None:
        """Calculate yearly discount percentage."""
        if not self.price_yearly or self.price_monthly == 0:
            return None
        monthly_total = float(self.price_monthly) * 12
        yearly_price = float(self.price_yearly)
        return ((monthly_total - yearly_price) / monthly_total) * 100
