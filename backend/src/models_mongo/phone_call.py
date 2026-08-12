"""Record of a single inbound phone call, linked to a Conversation for transcript storage (Agent Lens)."""

from datetime import datetime
from enum import Enum
from typing import Any

from src.models_mongo.base import MongoBaseDocument

class PhoneCallStatus(str, Enum):
    """Lifecycle status of an inbound phone call."""

    RINGING = "ringing"
    ACTIVE = "active"
    COMPLETED = "completed"
    FAILED = "failed"
    NO_ANSWER = "no_answer"

class PhoneCall(MongoBaseDocument):
    """Record of a single inbound phone call, linked to a Conversation for transcript storage."""

    tenant_id: str
    agent_id: str
    phone_number_id: str | None = None
    conversation_id: str | None = None
    provider: str = "vapi"
    provider_call_id: str
    caller_number: str | None = None
    status: str = PhoneCallStatus.RINGING.value
    started_at: datetime | None = None
    answered_at: datetime | None = None
    ended_at: datetime | None = None
    duration_seconds: int | None = None
    recording_url: str | None = None
    cost_cents: int | None = None
    call_metadata: dict[str, Any] | None = None

    class Settings:
        name = "phone_calls"
