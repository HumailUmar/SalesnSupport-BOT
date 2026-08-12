"""Beanie document for the unified `messages` collection.

Merged shape from UNIFIED_DATABASE_SCHEMA.md's "Unified Collection: messages"
section. Replaces `app.models.message.Message`; that SQLAlchemy model's
`_sync_trd_mirror_fields` event listener pair is retired in favor of the
`@before_event` hook below (see app/mongo/documents/base.py's docstring for
why Beanie needs this instead of SQLAlchemy's before_insert/before_update).

Two mirror fields survive the merge (kept for this module's external TRD-
facing API contract, per the unified doc's explicit note not to drop them
without confirming the API layer no longer needs them):
  - `sender`: "client" if role == "USER" else "bot". No inbound path writes
    "OPERATOR" today (human-agent chat is Module 3 / Admin Panel's
    responsibility), so `sender` is always client/bot in practice.
  - `content_english`: always equal to `content`, which is already the
    English-normalized backend record per this module's Phase 3 design —
    a literal duplicate, not a semantic inversion. Flagged as redundant by
    the unified doc; kept until the API layer is confirmed not to need it.

`token_count` is Backend's derived convenience field = prompt_tokens +
completion_tokens where both are known.

**Deviation from the unified doc**: the field is named `extra_data` here,
not the unified doc's suggested canonical `metadata` -- discovered live
while converting this codebase's own call sites (`bot/engine.py`,
`services/chat_service.py`, `services/llm_recovery_service.py`, and more not
yet converted) that construct/read `Message(extra_data=...)` throughout.
Pydantic v2 silently *drops* unrecognized constructor kwargs rather than
raising, so shipping the doc's suggested rename as-is would have silently
discarded every reply's `client_content`/`client_language`/`outbound_assets`
payload with no error anywhere -- verified by hitting exactly this failure
against a real local Mongo instance. `extra_data` has vastly more existing
call sites in this codebase than Backend's `message_metadata`, so this name
wins, same reasoning as this codebase's other documented deviations from the
unified doc's suggested canonical names.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import Field
from pymongo import ASCENDING, IndexModel

from beanie import Insert, Replace, Save, before_event

from app.mongo.documents.base import UUIDDocument, utcnow

ROLE_VALUES = {"USER", "ASSISTANT", "SYSTEM", "OPERATOR", "TOOL"}
STATUS_VALUES = {"PENDING", "PROCESSING", "COMPLETED", "FAILED"}


class Message(UUIDDocument):
    conversation_id: str
    role: str  # USER, ASSISTANT, SYSTEM, OPERATOR, TOOL
    sender: str | None = None  # derived mirror of role; see hook below
    content: str  # always the English-normalized text (Phase 3 invariant)
    content_english: str | None = None  # mirror of content; see hook below
    extra_data: dict | None = None  # was Backend's `message_metadata`; see module docstring
    status: str = "COMPLETED"
    error: str | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    token_count: int | None = None  # derived; see hook below
    message_type: str | None = None  # text, voice, file, image
    attachments: list | None = None
    language: str | None = None
    position: int | None = None
    external_message_id: str | None = None  # was AI's message_id
    user_id: str | None = None
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime | None = None

    @before_event(Insert)
    def _init_updated_at(self) -> None:
        if self.updated_at is None:
            self.updated_at = self.created_at

    @before_event(Replace, Save)
    def _touch_updated_at(self) -> None:
        self.updated_at = utcnow()

    @before_event(Insert, Replace, Save)
    def _sync_mirror_fields(self) -> None:
        self.sender = "client" if self.role == "USER" else "bot"
        self.content_english = self.content
        if self.prompt_tokens is not None and self.completion_tokens is not None:
            self.token_count = self.prompt_tokens + self.completion_tokens

    class Settings:
        name = "messages"
        indexes = [
            IndexModel([("conversation_id", ASCENDING), ("created_at", ASCENDING)]),
            IndexModel([("external_message_id", ASCENDING)]),
        ]
