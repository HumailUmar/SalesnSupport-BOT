"""Beanie counterpart of app.models.escalation_event.EscalationEvent
(MySQL `escalation_events` table).

Bot-side mirror of an escalation's lifecycle (Engine Room/CRM owns source of
truth). Field-for-field port — see DATABASE_SCHEMA.md #24. `released_at is
None` means "currently escalated/silenced" — queried directly, not a status
enum, same as the original MySQL model.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import Field
from pymongo import ASCENDING, IndexModel

from app.mongo.documents.base import UUIDDocument, utcnow


class EscalationEvent(UUIDDocument):
    product_id: str | None = None
    conversation_id: str
    escalation_id: str | None = None
    reason: str
    trigger_text: str | None = None
    escalated_at: datetime = Field(default_factory=utcnow)
    released_at: datetime | None = None
    # A NOTIFICATION to the team, not a hand-over of the conversation.
    #
    # Several scripted flows tell the team something while the bot keeps
    # talking: §9 priority marking, §7.6's "our team will confirm the revised
    # delivery date", §8 file sharing, §6's undeliverable milestone. All of
    # them reuse `trigger_escalation` because it is the notification channel —
    # but an unreleased row is exactly what `is_conversation_escalated` reads
    # to decide the bot must go silent (S8), so each one silently gagged the
    # conversation it was only meant to annotate. Observed live: a client asked
    # about their deadline, got the §7.6 line, and every later message returned
    # nothing at all.
    #
    # Notification rows are excluded from that gate and from the auto-release
    # and overdue-follow-up jobs, which exist to manage real hand-overs.
    notification_only: bool = False
    # Support Bot Script §11.7 "Follow-Up Timing": when the overdue-follow-up
    # nudge was last raised for this event. Stamped so the job re-raises at
    # most once per configured window instead of every time it runs — an
    # escalation nobody has touched for a week must not generate a fresh
    # notification every few minutes.
    followup_notified_at: datetime | None = None

    class Settings:
        name = "escalation_events"
        indexes = [
            IndexModel([("product_id", ASCENDING)]),
            IndexModel([("conversation_id", ASCENDING)]),
        ]
