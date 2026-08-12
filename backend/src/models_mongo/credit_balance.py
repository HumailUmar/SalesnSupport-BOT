"""CreditBalance model — current credit balance per tenant."""

from datetime import datetime

from beanie import Indexed

from src.models_mongo.base import MongoBaseDocument

class CreditBalance(MongoBaseDocument):
    """Current credit balance per tenant."""

    tenant_id: Indexed(str, unique=True)  # type: ignore[valid-type]
    total_credits: int = 0
    used_credits: int = 0
    available_credits: int = 0
    last_reset_at: datetime | None = None

    class Settings:
        name = "credit_balances"

    @property
    def has_credits(self) -> bool:
        """Check if tenant has available credits."""
        return self.available_credits > 0

    def can_deduct(self, amount: int) -> bool:
        """Check if tenant has enough credits for a transaction."""
        return self.available_credits >= amount
