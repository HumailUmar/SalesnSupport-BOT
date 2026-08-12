"""Escalation Event Document model — UNIFIED collection, jointly owned with AI_module.

AI_module owns writes to this collection (`app/mongo/documents/escalation_event.py`
is the source of truth: it inserts a row when its own escalation triggers fire, and
sets `released_at` when the conversation is handed back to the bot). This Backend-side
class is read-mostly — used to list conversations currently awaiting a human — mirroring
the "Backend-defined Beanie class safe alongside AI_module's own model of the same
collection" pattern already established for `conversation.py`/`message.py`.

`released_at is None` means "currently escalated, no human has taken it back yet" —
queried directly, not a status enum, matching AI_module's own model exactly.
"""

from datetime import datetime

from beanie import Indexed
from pymongo import ASCENDING, IndexModel

from src.models_mongo.base import MongoBaseDocument


class EscalationEvent(MongoBaseDocument):
    """A single escalation lifecycle event: bot handed a conversation to a human."""

    product_id: str | None = None
    conversation_id: Indexed(str)  # type: ignore[valid-type]
    escalation_id: str | None = None
    reason: str
    trigger_text: str | None = None
    escalated_at: datetime
    released_at: datetime | None = None

    class Settings:
        name = "escalation_events"
        indexes = [
            IndexModel([("product_id", ASCENDING)]),
            IndexModel([("conversation_id", ASCENDING)]),
        ]
