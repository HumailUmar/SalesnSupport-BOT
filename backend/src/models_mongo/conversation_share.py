"""ConversationShare model — time-limited, publicly accessible share link to a conversation."""

from datetime import UTC, datetime

from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class ConversationShare(MongoBaseDocument):
    """Time-limited, publicly accessible share link to a conversation; only the SHA-256 hash of the token is stored."""

    conversation_id: str
    tenant_id: str
    created_by: str
    share_token_hash: str
    expires_at: datetime
    revoked_at: datetime | None = None

    class Settings:
        name = "conversation_shares"
        indexes = [
            IndexModel(["share_token_hash"], unique=True, name="ix_conversation_shares_token_hash"),
            IndexModel(["conversation_id", "revoked_at"], name="ix_conversation_shares_conversation_id"),
        ]

    @property
    def is_active(self) -> bool:
        """True when the link has not been revoked and has not expired."""
        return self.revoked_at is None and self.expires_at > datetime.now(UTC)
