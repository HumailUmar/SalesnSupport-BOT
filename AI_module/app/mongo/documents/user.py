"""Beanie counterpart of app.models.user.User (MySQL `users` table).

Core account row for every human operator of this platform (agents/admins), not
a customer/visitor. Field-for-field port — see DATABASE_SCHEMA.md #1.

Relationships (`ai_configs`, `conversations`, `messages`, `skills`, etc. in the
SQLAlchemy model) are intentionally not modeled as Beanie `Link[...]` fields:
per UNIFIED_DATABASE_SCHEMA.md's "ID and reference strategy", Mongo does not
enforce referential integrity, and every reference in this schema is already a
plain, unenforced string id — the same shape `portal_orders`/`retrieval_logs`/
`sms_send_logs` already used with no FK constraint in MySQL. Callers query the
referencing collection by `user_id` directly rather than traversing a `Link`.
"""

from __future__ import annotations

from datetime import datetime

from pymongo import ASCENDING, IndexModel

from app.mongo.documents.base import TimestampedDocument


class User(TimestampedDocument):
    username: str
    password_hash: str
    role: str = "agent"  # admin, agent, or custom roles (open-ended, not an enum)
    email: str | None = None
    account_status: str = "active"  # active, suspended
    avatar_url: str | None = None
    display_name: str | None = None
    phone: str | None = None
    phone_verified_at: datetime | None = None
    external_provider: str | None = None
    external_id: str | None = None

    class Settings:
        name = "users"
        indexes = [
            IndexModel([("username", ASCENDING)], unique=True),
            # MySQL's UNIQUE constraint allows multiple NULLs. `sparse=True`
            # does NOT reproduce that here -- sparse only excludes documents
            # where the field is *absent*, and Beanie/Pydantic always writes
            # the key (as `null`) since these are typed Optional fields, not
            # omitted ones. A partial index that only enforces uniqueness
            # where the field is actually a non-null string is what actually
            # reproduces MySQL's "multiple NULLs allowed" semantics (verified
            # against a real local Mongo instance -- sparse alone raised a
            # DuplicateKeyError on a second null-valued insert).
            IndexModel(
                [("email", ASCENDING)],
                unique=True,
                partialFilterExpression={"email": {"$type": "string"}},
            ),
            IndexModel(
                [("phone", ASCENDING)],
                unique=True,
                partialFilterExpression={"phone": {"$type": "string"}},
            ),
            IndexModel([("external_provider", ASCENDING)]),
            IndexModel([("external_id", ASCENDING)]),
        ]
