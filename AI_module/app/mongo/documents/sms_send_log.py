"""Beanie counterpart of app.models.sms_send_log.SmsSendLog
(MySQL `sms_send_logs` table).

**ID exception**: the MySQL table used an Integer autoincrement PK, the only
one in the entire AI Engine schema (DATABASE_SCHEMA.md #19: "Only table with an
auto-increment integer PK, not a UUID"). Per the explicit migration
instruction, a real UUID string is generated for every row during migration
instead (see `scripts/migrate_mysql_to_mongo.py`'s `sms_send_logs` handling),
and this document uses the same `UUIDDocument` base as every other collection.
No other collection references `sms_send_logs.id` today — it's a leaf,
FK-free audit-log table by original design (same as `portal_orders`/
`retrieval_logs`) — so there is nothing else to remap; the migration script
still writes an old-id -> new-id audit mapping file for traceability.

**Gap closed going forward**: the MySQL column `created_at` had no default
("no default — caller must set explicitly", DATABASE_SCHEMA.md #19) — per the
explicit instruction to close that gap, this document gives it a real default.
Rows migrated from MySQL that already had `created_at` set keep their original
value; only rows found with the gap (if any exist) get a migration-time
timestamp, and the migration report flags how many that was so it's not a
silent fix.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import Field
from pymongo import ASCENDING, IndexModel

from app.mongo.documents.base import UUIDDocument, utcnow


class SmsSendLog(UUIDDocument):
    user_id: str | None = None
    phone: str
    provider: str
    source: str = "skill"
    template_code: str | None = None
    content_preview: str | None = None
    status: str = "success"
    provider_code: str | None = None
    error_message: str | None = None
    created_at: datetime = Field(default_factory=utcnow)

    class Settings:
        name = "sms_send_logs"
        indexes = [
            IndexModel([("user_id", ASCENDING)]),
            IndexModel([("phone", ASCENDING)]),
        ]
