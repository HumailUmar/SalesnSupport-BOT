"""Shared Beanie document base classes for the MySQL -> MongoDB migration.

Every AI Engine-owned collection uses a **UUID string** as its `_id` (matching
the existing SQLAlchemy `String(36)` primary keys byte-for-byte) instead of
Beanie's default `ObjectId` — per `UNIFIED_DATABASE_SCHEMA.md`'s "ID and
reference strategy", this is what lets every existing MySQL foreign-key value
keep working unchanged as a plain, unenforced string reference field after
migration, with no remapping. The one documented exception is
`sms_send_logs` (Integer autoincrement in MySQL) — see
`app/mongo/documents/sms_send_log.py` and `scripts/migrate_mysql_to_mongo.py`
for how a real UUID is generated for it during migration.

`TimestampedDocument` replaces the `onupdate=lambda: datetime.now(timezone.utc)`
behavior SQLAlchemy gave most `updated_at` columns for free. Beanie has no
column-level equivalent, so a `@before_event(Insert, Replace, Save)` hook
refreshes `updated_at` here instead. This is the same mechanism
(`before_event`) that will later carry the TRD mirror-field sync logic
(`conversations.client_id`/`product_id`/`started_at`/`last_activity_at`/
`is_active`, `messages.sender`/`content_english`) once the jointly-owned
`conversations`/`messages` collections are ported — deliberately not done in
this pass (see CLAUDE.md's migration notes on why those 5 collections wait for
the Backend team).

**Caveat every caller must know**: `before_event` fires on `Document.save()`/
`.replace()`/`.insert()` calls against an actual loaded instance. It does
**not** fire on collection-level bulk operations (`Model.find(...).update(...)`
/ `.update_many(...)`) — the same limitation SQLAlchemy's ORM-level
`before_insert`/`before_update` listeners already have against Core-level bulk
`update()` statements, so this isn't a new risk the port introduces, but any
future bulk-update call site must set `updated_at` (and, later, mirror fields)
explicitly itself rather than relying on this hook.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from beanie import Document, Insert, Replace, Save, before_event
from pydantic import Field


def new_uuid() -> str:
    return str(uuid.uuid4())


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class UUIDDocument(Document):
    """Base for every AI Engine collection: string UUID `_id`, not ObjectId."""

    id: str = Field(default_factory=new_uuid)


class TimestampedDocument(UUIDDocument):
    """Adds created_at/updated_at with the same semantics as the SQLAlchemy
    `default=utcnow`/`onupdate=utcnow` pair most migrated models used."""

    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)

    @before_event(Insert, Replace, Save)
    def _touch_updated_at(self) -> None:
        self.updated_at = utcnow()
