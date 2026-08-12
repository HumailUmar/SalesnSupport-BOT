"""AgentUserSubscription Document model — paid access subscription for a monetized agent."""

from datetime import UTC, datetime
from enum import Enum

from beanie import Indexed
from pydantic import Field
from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class SubscriptionAccessStatus(str, Enum):
    """Access status for a paid agent subscription."""

    ACTIVE = "ACTIVE"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"

class AgentUserSubscription(MongoBaseDocument):
    """Paid access subscription granting a user the right to chat with or receive emails from a monetized agent.

    Distinct from `AgentSubscription`, which is for free email notification subscribers.
    """

    agent_id: Indexed(str)
    agent_pricing_id: str
    subscriber_tenant_id: Indexed(str) | None = None
    guest_email: str | None = None
    guest_token_hash: str | None = None
    stripe_subscription_id: str | None = None
    stripe_customer_id: str | None = None
    pricing_tier: str
    amount_cents: int
    status: SubscriptionAccessStatus = SubscriptionAccessStatus.ACTIVE
    started_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    expires_at: datetime | None = None
    cancelled_at: datetime | None = None

    class Settings:
        name = "agent_user_subscriptions"
        indexes = [
            IndexModel([("agent_id", 1), ("subscriber_tenant_id", 1)], name="ix_agent_user_sub_agent_tenant"),
            IndexModel([("subscriber_tenant_id", 1), ("status", 1)], name="ix_agent_user_sub_tenant_status"),
            IndexModel(
                [("guest_token_hash", 1)], name="ix_agent_user_sub_guest_token_hash", unique=True, sparse=True
            ),
        ]
