"""AgentRevenue Document model — revenue distribution tracking for agent monetization transactions."""

from enum import Enum

from beanie import Indexed

from src.models_mongo.base import MongoBaseDocument

class RevenueStatus(str, Enum):
    """Payout status of an agent revenue record."""

    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    PAID = "PAID"
    FAILED = "FAILED"

class AgentRevenue(MongoBaseDocument):
    """Tracks revenue distribution (creator vs. platform share) for agent monetization transactions."""

    agent_pricing_id: Indexed(str)
    tenant_id: Indexed(str)
    transaction_id: Indexed(str) | None = None
    total_credits: int
    creator_credits: int
    platform_credits: int
    revenue_share_percentage: float
    status: RevenueStatus = RevenueStatus.PENDING
    payout_reference: str | None = None
    notes: str | None = None

    @property
    def is_paid(self) -> bool:
        """Check if revenue has been paid out."""
        return self.status == RevenueStatus.PAID

    @property
    def is_pending(self) -> bool:
        """Check if revenue is pending payout."""
        return self.status == RevenueStatus.PENDING

    def mark_as_paid(self, payout_reference: str) -> None:
        """Mark revenue as paid."""
        self.status = RevenueStatus.PAID
        self.payout_reference = payout_reference

    def mark_as_failed(self, notes: str) -> None:
        """Mark revenue payout as failed."""
        self.status = RevenueStatus.FAILED
        self.notes = notes

    class Settings:
        name = "agent_revenue"
