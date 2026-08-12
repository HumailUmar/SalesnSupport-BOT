"""CreditTopup model — records a credit purchase/top-up (Stripe or Paddle)."""

from datetime import UTC, datetime
from decimal import Decimal
from enum import Enum

from beanie import Indexed
from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class TopupStatus(str, Enum):
    """Top-up payment status."""

    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    REFUNDED = "REFUNDED"

class CreditTopup(MongoBaseDocument):
    """Records a credit purchase/top-up (Stripe or Paddle)."""

    tenant_id: Indexed(str)  # type: ignore[valid-type]
    credits: int
    amount: float
    status: TopupStatus = TopupStatus.PENDING
    payment_method: str | None = None
    payment_provider: Indexed(str) = "stripe"  # type: ignore[valid-type]
    stripe_payment_intent_id: str | None = None
    paddle_transaction_id: str | None = None
    completed_at: datetime | None = None

    class Settings:
        name = "credit_topups"
        indexes = [
            IndexModel(["status"], name="ix_credit_topups_status"),
            IndexModel(
                ["stripe_payment_intent_id"],
                name="ix_credit_topups_stripe_payment_intent_id",
                unique=True,
                sparse=True),
            IndexModel(
                ["paddle_transaction_id"], name="ix_credit_topups_paddle_transaction_id", unique=True, sparse=True
            ),
        ]

    @property
    def is_completed(self) -> bool:
        """Check if top-up is completed."""
        return self.status == TopupStatus.COMPLETED

    @property
    def is_pending(self) -> bool:
        """Check if top-up is pending."""
        return self.status == TopupStatus.PENDING

    @property
    def is_failed(self) -> bool:
        """Check if top-up failed."""
        return self.status == TopupStatus.FAILED

    @property
    def price_per_credit(self) -> Decimal:
        """Calculate price per credit."""
        if self.credits > 0:
            return Decimal(str(self.amount)) / Decimal(str(self.credits))
        return Decimal("0")

    def mark_as_completed(
        self, stripe_payment_intent_id: str | None = None, paddle_transaction_id: str | None = None
    ) -> None:
        """Mark top-up as completed."""
        self.status = TopupStatus.COMPLETED
        if stripe_payment_intent_id:
            self.stripe_payment_intent_id = stripe_payment_intent_id
            self.payment_provider = "stripe"
        if paddle_transaction_id:
            self.paddle_transaction_id = paddle_transaction_id
            self.payment_provider = "paddle"
        self.completed_at = datetime.now(UTC)

    def mark_as_failed(self) -> None:
        """Mark top-up as failed."""
        self.status = TopupStatus.FAILED
