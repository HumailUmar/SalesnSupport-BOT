"""Tenant Subscription model — tracks active subscriptions for tenants with billing info."""

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import Field
from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class BillingCycle(StrEnum):
    """Billing cycle options."""

    MONTHLY = "MONTHLY"
    YEARLY = "YEARLY"

class SubscriptionStatus(StrEnum):
    """Subscription status values."""

    ACTIVE = "ACTIVE"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"
    SUSPENDED = "SUSPENDED"
    TRIAL = "TRIAL"

class TenantSubscription(MongoBaseDocument):
    """Tracks active subscriptions for tenants with billing and renewal information."""

    tenant_id: str
    plan_id: str
    status: SubscriptionStatus = SubscriptionStatus.TRIAL
    billing_cycle: BillingCycle = BillingCycle.MONTHLY
    current_period_start: datetime = Field(default_factory=lambda: datetime.now(UTC))
    current_period_end: datetime
    trial_end: datetime | None = None
    cancelled_at: datetime | None = None
    payment_provider: str = "stripe"
    stripe_subscription_id: str | None = None
    stripe_customer_id: str | None = None
    paddle_subscription_id: str | None = None
    paddle_customer_id: str | None = None
    auto_renew: str = "true"

    class Settings:
        name = "tenant_subscriptions"
        indexes = [
            IndexModel(["tenant_id"], name="ix_tenant_subscriptions_tenant_id"),
            IndexModel(["plan_id"], name="ix_tenant_subscriptions_plan_id"),
            IndexModel(["status"], name="ix_tenant_subscriptions_status"),
            # `sparse=True` doesn't work for "unique once set" here — see Tenant.domain's
            # comment for why. Every free-plan subscription created without a payment
            # provider yet (e.g. at signup) has these fields explicitly null, so a second
            # one would collide under sparse=True. Partial index scopes uniqueness to
            # documents that actually hold a value.
            IndexModel(
                ["stripe_subscription_id"],
                name="ix_tenant_subscriptions_stripe_sub_id",
                unique=True,
                partialFilterExpression={"stripe_subscription_id": {"$type": "string"}},
            ),
            IndexModel(["stripe_customer_id"], name="ix_tenant_subscriptions_stripe_customer_id"),
            IndexModel(
                ["paddle_subscription_id"],
                name="ix_tenant_subscriptions_paddle_sub_id",
                unique=True,
                partialFilterExpression={"paddle_subscription_id": {"$type": "string"}},
            ),
            IndexModel(["paddle_customer_id"], name="ix_tenant_subscriptions_paddle_customer_id"),
        ]

    @property
    def is_active(self) -> bool:
        """Check if subscription is currently active."""
        return self.status in (SubscriptionStatus.ACTIVE, SubscriptionStatus.TRIAL)

    @property
    def is_trial(self) -> bool:
        """Check if subscription is in trial period."""
        return self.status == SubscriptionStatus.TRIAL

    @property
    def days_until_renewal(self) -> int | None:
        """Calculate days until next renewal."""
        if not self.current_period_end:
            return None
        delta = self.current_period_end - datetime.now(UTC)
        return max(0, delta.days)
