"""Beanie counterpart of app.models.portal_order.PortalOrder
(MySQL `portal_orders` table).

Portal checkout orders (channel template purchase — subscription billing,
distinct from Sales/Support CRM orders in ARCHITECTURE.md). Field-for-field
port — see DATABASE_SCHEMA.md #15. `user_id`/`template_id`/`channel_id` were
already FK-free in MySQL (by design, per the model's own comment) — kept as
plain unenforced string references here too, matching
UNIFIED_DATABASE_SCHEMA.md's referential-integrity note that this table was
already built this way.
"""

from __future__ import annotations

from datetime import datetime

from pymongo import ASCENDING, IndexModel

from app.mongo.documents.base import TimestampedDocument


class PortalOrder(TimestampedDocument):
    order_no: str
    user_id: str
    template_id: str
    channel_name: str | None = None
    billing_period: str = "monthly"  # monthly, yearly
    amount_cents: int
    subject: str
    status: str = "pending"  # pending, paid, failed, cancelled
    payment_method: str | None = None
    provider_trade_no: str | None = None
    channel_id: str | None = None
    subscription_ends_at: datetime | None = None
    extra: str | None = None
    paid_at: datetime | None = None

    class Settings:
        name = "portal_orders"
        indexes = [
            IndexModel([("order_no", ASCENDING)], unique=True),
            IndexModel([("user_id", ASCENDING)]),
            IndexModel([("template_id", ASCENDING)]),
            IndexModel([("status", ASCENDING)]),
        ]
