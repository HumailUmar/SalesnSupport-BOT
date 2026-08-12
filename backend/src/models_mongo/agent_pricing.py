"""AgentPricing Document model — monetization settings for an agent."""

from enum import Enum

from beanie import Indexed
from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class PricingModel(str, Enum):
    """Agent pricing model types."""

    FREE = "FREE"
    PER_USE = "PER_USE"
    SUBSCRIPTION = "SUBSCRIPTION"
    SESSION = "SESSION"
    DAILY = "DAILY"
    WEEKLY = "WEEKLY"
    MONTHLY = "MONTHLY"

class AgentPricing(MongoBaseDocument):
    """Monetization settings for an agent (pricing model, credit costs, revenue share)."""

    agent_id: Indexed(str, unique=True)
    tenant_id: Indexed(str)
    pricing_model: PricingModel = PricingModel.FREE
    credits_per_use: int | None = None
    monthly_subscription_credits: int | None = None
    revenue_share_percentage: float = 70.0
    is_active: bool = True
    total_uses: int = 0
    total_revenue_credits: int = 0
    session_credits: int | None = None
    daily_credits: int | None = None
    weekly_credits: int | None = None
    trial_messages: int | None = 0
    email_subscription_model: str = "FREE"
    email_subscription_price_cents: int | None = None
    email_subscription_trial_emails: int | None = 0

    @property
    def is_free(self) -> bool:
        """Check if agent is free to use."""
        return self.pricing_model == PricingModel.FREE

    @property
    def is_paid(self) -> bool:
        """Check if agent requires payment."""
        return self.pricing_model in (
            PricingModel.PER_USE,
            PricingModel.SUBSCRIPTION,
            PricingModel.SESSION,
            PricingModel.DAILY,
            PricingModel.WEEKLY,
            PricingModel.MONTHLY)

    def calculate_creator_revenue(self, amount: int) -> int:
        """Calculate creator's share of revenue."""
        return int(amount * self.revenue_share_percentage / 100)

    def calculate_platform_revenue(self, amount: int) -> int:
        """Calculate platform's share of revenue."""
        return amount - self.calculate_creator_revenue(amount)

    class Settings:
        name = "agent_pricing"
        indexes = [
            IndexModel([("pricing_model", 1)]),
            IndexModel([("is_active", 1)]),
        ]
