"""AgentUser Document model — links accounts to agents they interact with."""

from typing import Any

from beanie import Indexed

from src.models_mongo.base import MongoBaseDocument

class AgentUser(MongoBaseDocument):
    """Links accounts to agents they interact with, tracking usage/engagement metrics.

    Actual user profile data lives in the `accounts` collection.
    """

    agent_id: Indexed(str)
    account_id: Indexed(str)
    tenant_id: Indexed(str)
    source: Indexed(str)
    source_details: dict[str, Any] | None = None
    session_count: int = 0
    message_count: int = 0
    user_metadata: dict[str, Any] | None = None
    notes: str | None = None

    def increment_session(self) -> None:
        """Increment session count."""
        self.session_count += 1

    def increment_messages(self, count: int = 1) -> None:
        """Increment message count."""
        self.message_count += count

    class Settings:
        name = "agent_users"
