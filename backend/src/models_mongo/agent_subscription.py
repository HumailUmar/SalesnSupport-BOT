"""AgentSubscription Document model — free email subscription to an agent's scheduled task output."""

import uuid

from beanie import Indexed
from pydantic import Field
from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class AgentSubscription(MongoBaseDocument):
    """Email subscription to an agent's scheduled task output/report (distinct from paid AgentUserSubscription)."""

    agent_id: Indexed(str)
    email: str
    unsubscribe_token: str = Field(default_factory=lambda: str(uuid.uuid4()))
    is_active: bool = True
    paid_subscription_id: str | None = None

    class Settings:
        name = "agent_subscriptions"
        indexes = [
            IndexModel([("agent_id", 1), ("email", 1)], unique=True, name="uq_agent_subscription_agent_email"),
            IndexModel([("unsubscribe_token", 1)], unique=True),
        ]
