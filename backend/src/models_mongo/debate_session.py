"""DebateSession model for AI War Room — multi-agent debate sessions."""

from datetime import datetime
from typing import Any

from pydantic import Field
from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class DebateSession(MongoBaseDocument):
    """Multi-agent debate session for "AI War Room" — participants, transcript, and synthesized verdict."""

    tenant_id: str
    topic: str
    debate_type: str = "structured"
    rounds: int = 3
    current_round: int = 0
    status: str = "pending"
    is_public: bool = False
    allow_external: bool = False
    share_token: str | None = None
    participants: list[Any] = Field(default_factory=list)
    messages: list[Any] = Field(default_factory=list)
    synthesizer_agent_id: str | None = None
    verdict: str | None = None
    completed_at: datetime | None = None
    created_by: str | None = None
    debate_metadata: dict[str, Any] | None = Field(default_factory=dict)

    class Settings:
        name = "debate_sessions"
        indexes = [
            IndexModel(["share_token"], name="ix_debate_sessions_share_token", unique=True, sparse=True),
        ]
