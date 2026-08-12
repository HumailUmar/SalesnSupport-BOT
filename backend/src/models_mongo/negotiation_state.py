"""Tracks price-negotiation state per conversation through a 13-stage negotiation flow."""

from datetime import datetime, timedelta
from typing import Any

from beanie import Indexed
from pydantic import Field

from src.models_mongo.base import MongoBaseDocument

class NegotiationState(MongoBaseDocument):
    """Price-negotiation state for a client conversation, tracked through a 13-stage flow."""

    tenant_id: Indexed(str)  # type: ignore[valid-type]
    # Which bot this negotiation belongs to. Nullable for rows created before
    # the multi-bot migration backfilled it -- treat null as "Bot #1".
    bot_id: Indexed(str) | None = None  # type: ignore[valid-type]
    conversation_id: Indexed(str, unique=True)  # type: ignore[valid-type]
    client_id: Indexed(str)  # type: ignore[valid-type]
    current_stage: int = 1
    max_stage: int = 13
    order_id: str | None = None
    pricing_rule_id: str | None = None
    # The generic `PricingItem` this negotiation quotes from (Phase B/C).
    # `pricing_rule_id` above is its pre-refactor equivalent and is kept so
    # in-flight negotiations started on the old engine still resolve.
    pricing_item_id: str | None = None
    task_name: str
    client_region: str
    university: str | None = None
    degree: str | None = None
    initial_price: float
    current_price: float
    break_even_price: float
    agreed_price: float | None = None
    price_history: list[Any] | None = Field(default_factory=list)
    last_discount_offered: float | None = None
    discount_valid_until: datetime | None = None
    discount_validity_hours: int | None = 24
    client_stated_budget: float | None = None
    is_urgent: bool | None = False
    is_recurring_client: bool | None = False
    instalment_offered: bool | None = False
    instalment_stage: int | None = None
    status: str | None = "active"
    negotiation_result: str | None = None
    has_university_exception: bool | None = False
    university_exception_notes: str | None = None
    is_module_bundle: bool = False
    is_module_pricing: bool | None = False
    module_tasks: list[Any] | None = None
    # M4/M5 -- module-bundle ladder runs from Σ Fixed Cost -> Σ Discount 1 ->
    # Σ Discount 2 -> Σ Break-Even, summed across every task in the module,
    # computed once at negotiation start so later stages don't need to
    # re-derive them from a single (arbitrary) matched PricingRule.
    module_discount1_price: float | None = None
    module_discount2_price: float | None = None
    notes: str | None = None
    escalation_reason: str | None = None
    completed_at: datetime | None = None

    class Settings:
        name = "negotiation_states"

    def can_advance_stage(self) -> bool:
        """Check if negotiation can advance to next stage."""
        return self.current_stage < self.max_stage and self.status == "active"

    def advance_stage(self) -> int:
        """Advance to next negotiation stage (one stage per objection)."""
        if self.can_advance_stage():
            self.current_stage += 1
        return self.current_stage

    def add_price_to_history(self, price: float, stage: int | None = None) -> None:
        """Add a price offer to the history."""
        if self.price_history is None:
            self.price_history = []

        self.price_history.append(
            {
                "stage": stage or self.current_stage,
                "price": price,
                "timestamp": datetime.utcnow().isoformat(),
            }
        )

    def is_at_break_even(self) -> bool:
        """Check if current price is at or below break-even."""
        return self.current_price <= self.break_even_price

    def is_discount_valid(self) -> bool:
        """Check if the last offered discount is still valid."""
        if not self.discount_valid_until:
            return False
        return datetime.utcnow() < self.discount_valid_until

    def set_discount_validity(self, hours: int | None = None) -> None:
        """Set discount expiry time."""
        validity_hours = hours or self.discount_validity_hours
        self.discount_valid_until = datetime.utcnow() + timedelta(hours=validity_hours)

    def complete_negotiation(self, result: str, agreed_price: float | None = None) -> None:
        """Mark negotiation as completed."""
        self.status = "completed"
        self.negotiation_result = result
        self.completed_at = datetime.utcnow()
        if agreed_price:
            self.agreed_price = agreed_price

    def reset_negotiation(self) -> None:
        """Reset negotiation to initial state."""
        self.current_stage = 1
        self.current_price = self.initial_price
        self.agreed_price = None
        self.price_history = []
        self.last_discount_offered = None
        self.discount_valid_until = None
        self.status = "active"
        self.negotiation_result = None
        self.completed_at = None
