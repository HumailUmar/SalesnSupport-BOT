"""Dynamic pricing rules parsed from Excel (UAE/International, semester-based, module/bundle pricing)."""

from beanie import Indexed

from src.models_mongo.base import MongoBaseDocument

class PricingRule(MongoBaseDocument):
    """Dynamic pricing rule for a task/service (UAE/International, semester-based, module/bundle pricing)."""

    tenant_id: Indexed(str)  # type: ignore[valid-type]
    # Which bot this pricing rule belongs to. Nullable for rows created before
    # the multi-bot migration backfilled it -- treat null as "Bot #1" (the
    # tenant's original/default bot) rather than "visible to every bot".
    bot_id: Indexed(str) | None = None  # type: ignore[valid-type]
    client_region: Indexed(str)  # type: ignore[valid-type]
    university: Indexed(str) | None = None  # type: ignore[valid-type]
    degree: str | None = None
    task_name: Indexed(str)  # type: ignore[valid-type]
    opening_price: float
    second_offer: float
    third_offer: float
    first_discount: float
    second_discount: float
    break_even_cost: float
    currency: str = "AED"
    vat_rate: float = 0.05
    transaction_fee_rate: float = 0.04
    is_assignment: bool | None = True
    is_semester_based: bool | None = False
    is_module: bool | None = False
    service_category: str | None = None
    is_active: bool | None = True

    class Settings:
        name = "pricing_rules"

    def calculate_vat(self, amount: float) -> float:
        """Calculate VAT on the given amount, at this row's own `vat_rate`
        (default 5% -- was hardcoded to 0.05 regardless of `self.vat_rate`
        until 2026-07-23, silently ignoring the field's own value)."""
        return round(amount * self.vat_rate, 2)

    def calculate_transaction_fee(self, amount: float) -> float:
        """Calculate the transaction fee on the given amount, at this row's
        own `transaction_fee_rate` (default 4% -- same hardcoding bug as
        `calculate_vat`, fixed 2026-07-23)."""
        return round(amount * self.transaction_fee_rate, 2)

    def calculate_total_with_fees(self, base_amount: float) -> dict:
        """Calculate total amount including VAT and transaction fee."""
        vat = self.calculate_vat(base_amount)
        transaction_fee = self.calculate_transaction_fee(base_amount)
        total = round(base_amount + vat + transaction_fee, 2)

        return {
            "base_amount": base_amount,
            "vat": vat,
            "vat_percentage": round(self.vat_rate * 100, 2),
            "transaction_fee": transaction_fee,
            "transaction_fee_percentage": round(self.transaction_fee_rate * 100, 2),
            "total": total,
        }
