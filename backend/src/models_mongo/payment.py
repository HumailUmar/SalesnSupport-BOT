"""Payment transaction record for Stripe/Meezan Bank, including payment link generation and webhook confirmation tracking."""

from datetime import datetime
from enum import Enum
from typing import Any

from beanie import Indexed
from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class PaymentStatus(str, Enum):
    """Payment lifecycle statuses."""

    PENDING = "pending"
    LINK_GENERATED = "link_generated"
    LINK_OPENED = "link_opened"
    PAYMENT_STARTED = "payment_started"
    PAYMENT_PENDING = "payment_pending"
    PAYMENT_SUCCEEDED = "payment_succeeded"
    PAYMENT_FAILED = "payment_failed"
    ABANDONED = "abandoned"
    EXPIRED = "expired"

    @classmethod
    def is_terminal(cls, value: str) -> bool:
        """Check whether a status value represents a terminal payment state."""
        return value in {
            cls.PAYMENT_SUCCEEDED.value,
            cls.PAYMENT_FAILED.value,
            cls.ABANDONED.value,
            cls.EXPIRED.value,
        }

class Payment(MongoBaseDocument):
    """Payment transaction record for Stripe/Meezan Bank."""

    tenant_id: Indexed(str)  # type: ignore[valid-type]
    # Which bot this payment belongs to. Nullable for rows created before the
    # multi-bot migration backfilled it -- treat null as "Bot #1".
    bot_id: Indexed(str) | None = None  # type: ignore[valid-type]
    conversation_id: Indexed(str)  # type: ignore[valid-type]
    client_id: Indexed(str)  # type: ignore[valid-type]
    order_id: Indexed(str) | None = None  # type: ignore[valid-type]
    negotiation_state_id: str | None = None
    provider: str
    payment_id: str | None = None
    amount: float
    currency: str = "AED"
    vat_amount: float
    transaction_fee_amount: float
    total_amount: float
    payment_link: str | None = None
    payment_link_id: str | None = None
    status: str = "pending"
    webhook_received: bool = False
    webhook_payload: dict[str, Any] | None = None
    error_message: str | None = None
    retry_count: int = 0
    is_instalment: bool | None = False
    instalment_plan_id: str | None = None
    instalment_number: int | None = None
    payment_started_at: datetime | None = None
    completed_at: datetime | None = None
    payment_failed_at: datetime | None = None

    class Settings:
        name = "payments"
        # `sparse=True` alone isn't enough here: Pydantic always serializes payment_id/
        # payment_link_id as an explicit `null` (not an absent key) when unset, and a sparse
        # index only excludes documents where the field is genuinely *missing* — not ones
        # where it's present-but-null. Multiple pending payments (payment_id still null)
        # then collide on the unique constraint. A partial index scoped to string values
        # only is the correct way to express "unique once assigned, unconstrained until then".
        indexes = [
            IndexModel(
                ["payment_id"],
                name="ix_payments_payment_id",
                unique=True,
                partialFilterExpression={"payment_id": {"$type": "string"}},
            ),
            IndexModel(
                ["payment_link_id"],
                name="ix_payments_payment_link_id",
                unique=True,
                partialFilterExpression={"payment_link_id": {"$type": "string"}},
            ),
        ]

    def mark_link_generated(self, link: str, link_id: str) -> None:
        """Mark payment link as generated."""
        self.payment_link = link
        self.payment_link_id = link_id
        self.status = PaymentStatus.LINK_GENERATED.value

    def mark_link_opened(self) -> None:
        """Client opened the payment link. Does not regress from a further-along status."""
        if self.status in (PaymentStatus.PENDING.value, PaymentStatus.LINK_GENERATED.value):
            self.status = PaymentStatus.LINK_OPENED.value

    def mark_payment_started(self) -> None:
        """Client entered payment details."""
        if self.status in (
            PaymentStatus.PENDING.value,
            PaymentStatus.LINK_GENERATED.value,
            PaymentStatus.LINK_OPENED.value):
            self.status = PaymentStatus.PAYMENT_STARTED.value

    def mark_payment_pending(self) -> None:
        """Awaiting confirmation."""
        if not PaymentStatus.is_terminal(self.status):
            self.status = PaymentStatus.PAYMENT_PENDING.value

    def mark_succeeded(self) -> None:
        """Mark payment as successful."""
        self.status = PaymentStatus.PAYMENT_SUCCEEDED.value
        self.completed_at = datetime.utcnow()

    def mark_failed(self, reason: str) -> None:
        """Mark payment as failed."""
        self.status = PaymentStatus.PAYMENT_FAILED.value
        self.error_message = reason
        self.payment_failed_at = datetime.utcnow()

    def mark_abandoned(self) -> None:
        """Checkout session expired without completing. Only applies once the
        client actually engaged (opened the link or started entering payment
        details) — a link that expired without ever being opened stays as-is,
        it was simply never used."""
        if self.status in (PaymentStatus.LINK_OPENED.value, PaymentStatus.PAYMENT_STARTED.value):
            self.status = PaymentStatus.ABANDONED.value
        self.payment_failed_at = datetime.utcnow()
