"""Industry-neutral pricing row.

Replaces `PricingRule`, whose shape *was* the domain: `university`, `degree`,
and `task_name` as first-class fields, plus a fixed six-step ladder
(`opening_price`, `second_offer`, `third_offer`, two discount percentages,
`break_even_cost`) that only made sense for one academic-writing business.

Here both halves are open:

- **`attributes`** — whatever this tenant matches a price on. A dealership uses
  `{"make": "Toyota", "model": "Corolla"}`; a clinic `{"procedure": "cleaning"}`;
  the original tenant `{"university": "...", "degree": "...", "task_name": "..."}`.
- **`price_points`** — whatever price tiers this tenant negotiates through,
  named by them. `{"opening": 1000, "floor": 650}` is as valid as the original
  six-step ladder, and a business that never negotiates can ship a single
  `{"list": 499}`.

Runs alongside `PricingRule` rather than replacing it in place — see
`scripts/backfill_pricing_items.py`. The old collection is never written to or
deleted, so cutover is reversible.
"""

from typing import Any

from beanie import Indexed
from pydantic import Field

from src.models_mongo.base import MongoBaseDocument


class PricingItem(MongoBaseDocument):
    """One priced thing, described entirely by tenant-defined keys."""

    tenant_id: Indexed(str)  # type: ignore[valid-type]
    # Null means "the tenant's original/default bot", matching PricingRule's
    # own convention -- never "visible to every bot" (see commit 135e7de).
    bot_id: Indexed(str) | None = None  # type: ignore[valid-type]

    # Human label for the row, shown in the admin table and quoted to clients.
    name: Indexed(str)  # type: ignore[valid-type]

    # Optional grouping dimension -- generalizes `client_region`. The admin
    # decides what it means (region, market, plan tier, franchise) or leaves it
    # unset. On Excel upload a sheet's own name becomes this value.
    segment: Indexed(str) | None = None  # type: ignore[valid-type]

    # Arbitrary lookup keys. Values are strings because they are matched, not
    # computed -- anything numeric that participates in pricing belongs in
    # `price_points`.
    attributes: dict[str, str] = Field(default_factory=dict)

    # Admin-named price tiers. Order is not meaningful; a negotiation stage
    # points at one of these by key (see NegotiationStage.price_point).
    price_points: dict[str, float] = Field(default_factory=dict)

    # The price a negotiation must never go below, named as a key into
    # `price_points` rather than assumed to be called "break_even_cost".
    # None disables floor enforcement for this row entirely -- correct for a
    # business with fixed list pricing and nothing to protect.
    floor_price_point: str | None = None

    currency: str = "AED"
    vat_rate: float = 0.05
    transaction_fee_rate: float = 0.04
    is_active: bool | None = True

    # Set by scripts/backfill_pricing_items.py on rows projected from the legacy
    # `PricingRule` collection. Makes the backfill idempotent, and lets a
    # negotiation that still references a `pricing_rule_id` resolve to its
    # generic counterpart without being restarted.
    migrated_from_pricing_rule_id: Indexed(str) | None = None  # type: ignore[valid-type]

    class Settings:
        name = "pricing_items"

    # ------------------------------------------------------------------
    # Price point access
    # ------------------------------------------------------------------

    def price(self, key: str | None) -> float | None:
        """Look up one named price point. Returns None for an unset or unknown
        key rather than raising: a stage may legitimately point at a price point
        that this particular row doesn't define (different segments can carry
        different tiers), and the caller decides what to do about it."""
        if not key:
            return None
        value = self.price_points.get(key)
        return float(value) if value is not None else None

    def floor(self) -> float | None:
        """This row's floor price, or None when it has no floor configured."""
        return self.price(self.floor_price_point)

    def highest_price(self) -> float | None:
        """The largest configured price point — the natural opening quote when
        no stage ladder says otherwise."""
        return max(self.price_points.values()) if self.price_points else None

    # ------------------------------------------------------------------
    # VAT / fee math — carried over from PricingRule unchanged. This part was
    # always domain-neutral and is the reason PricingRule scored 65% and not
    # 100%.
    # ------------------------------------------------------------------

    def calculate_vat(self, amount: float) -> float:
        return round(amount * self.vat_rate, 2)

    def calculate_transaction_fee(self, amount: float) -> float:
        return round(amount * self.transaction_fee_rate, 2)

    def calculate_total_with_fees(self, base_amount: float) -> dict[str, Any]:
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
            "currency": self.currency,
        }
