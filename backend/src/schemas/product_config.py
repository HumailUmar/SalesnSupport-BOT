"""Schemas for Engine Room's own per-product configuration (VAT/fee rates,
negotiation, instalment maxima, escalation timers, automation/outreach
timing, payment provider order). Admin-Panel-facing CRUD surface — see
SALES_BOT_IMPLEMENTATION.md N6.
"""

from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, Field


class ProductConfigCreateRequest(BaseModel):
    """Create a new product configuration. Unset fields fall back to the
    model's own defaults (5% VAT, 4% fee, 13 negotiation stages, etc.)."""

    product_id: str = Field(..., description="Product/bot identifier this config applies to")
    product_name: Optional[str] = None
    currency_code: Optional[str] = None
    vat_rate: Optional[float] = None
    transaction_fee_rate: Optional[float] = None
    negotiation_max_stages: Optional[int] = None
    negotiation_discount_validity_hours: Optional[int] = None
    negotiation_enabled: Optional[bool] = Field(
        None,
        description=(
            "Whether this bot negotiates at all. False = quote the configured price and hold it, "
            "for businesses with fixed list pricing."
        ),
    )
    break_even_enforcement: Optional[bool] = None
    fifty_fifty_enabled: Optional[bool] = None
    urgent_deadline_days: Optional[int] = None
    automation_check_interval_minutes: Optional[int] = None
    proactive_outreach_weeks_before: Optional[int] = None
    automation_rate_limit_per_hour: Optional[int] = None
    automation_opt_out_footer: Optional[str] = None
    automation_whatsapp_window_hours: Optional[int] = None
    negotiation_stage_templates: Optional[dict[str, str]] = None
    escalation_trigger_keywords: Optional[list[Any]] = None
    escalation_sales_contact: Optional[str] = None
    escalation_support_contact: Optional[str] = None
    auto_release_minutes: Optional[int] = None
    payment_provider_order: Optional[list[str]] = None
    stripe_enabled: Optional[bool] = None
    meezan_enabled: Optional[bool] = None
    pricing_validity_hours: Optional[int] = None
    session_timeout_hours: Optional[int] = None
    followup_first_delay_hours: Optional[int] = None
    followup_second_delay_hours: Optional[int] = None
    followup_final_delay_hours: Optional[int] = None
    custom_settings: Optional[dict[str, Any]] = Field(
        None,
        description=(
            "Free-form, tenant-defined settings. Anything this bot's business "
            "needs that isn't a universal field above."
        ),
    )


class ProductConfigUpdateRequest(BaseModel):
    """Partial update — only fields explicitly set are applied (exclude_unset)."""

    product_name: Optional[str] = None
    currency_code: Optional[str] = None
    vat_rate: Optional[float] = None
    transaction_fee_rate: Optional[float] = None
    negotiation_max_stages: Optional[int] = None
    negotiation_discount_validity_hours: Optional[int] = None
    negotiation_enabled: Optional[bool] = Field(
        None,
        description=(
            "Whether this bot negotiates at all. False = quote the configured price and hold it, "
            "for businesses with fixed list pricing."
        ),
    )
    break_even_enforcement: Optional[bool] = None
    fifty_fifty_enabled: Optional[bool] = None
    urgent_deadline_days: Optional[int] = None
    automation_check_interval_minutes: Optional[int] = None
    proactive_outreach_weeks_before: Optional[int] = None
    automation_rate_limit_per_hour: Optional[int] = None
    automation_opt_out_footer: Optional[str] = None
    automation_whatsapp_window_hours: Optional[int] = None
    negotiation_stage_templates: Optional[dict[str, str]] = None
    escalation_trigger_keywords: Optional[list[Any]] = None
    escalation_sales_contact: Optional[str] = None
    escalation_support_contact: Optional[str] = None
    auto_release_minutes: Optional[int] = None
    payment_provider_order: Optional[list[str]] = None
    stripe_enabled: Optional[bool] = None
    meezan_enabled: Optional[bool] = None
    pricing_validity_hours: Optional[int] = None
    session_timeout_hours: Optional[int] = None
    followup_first_delay_hours: Optional[int] = None
    followup_second_delay_hours: Optional[int] = None
    followup_final_delay_hours: Optional[int] = None
    custom_settings: Optional[dict[str, Any]] = Field(
        None,
        description=(
            "Replaces the whole dict when set. Send the full map, not a patch — "
            "omit the field entirely to leave existing custom settings untouched."
        ),
    )


class ProductConfigResponse(BaseModel):
    """Effective configuration for a tenant/product. `id`/`created_at` are
    ``None`` when this is an unsaved default (no row exists yet)."""

    id: Optional[str] = None
    tenant_id: str
    product_id: str
    product_name: Optional[str] = None
    currency_code: Optional[str] = None
    vat_rate: Optional[float] = None
    transaction_fee_rate: Optional[float] = None
    negotiation_max_stages: Optional[int] = None
    negotiation_discount_validity_hours: Optional[int] = None
    negotiation_enabled: Optional[bool] = Field(
        None,
        description=(
            "Whether this bot negotiates at all. False = quote the configured price and hold it, "
            "for businesses with fixed list pricing."
        ),
    )
    break_even_enforcement: Optional[bool] = None
    fifty_fifty_enabled: Optional[bool] = None
    urgent_deadline_days: Optional[int] = None
    automation_check_interval_minutes: Optional[int] = None
    proactive_outreach_weeks_before: Optional[int] = None
    automation_rate_limit_per_hour: Optional[int] = None
    automation_opt_out_footer: Optional[str] = None
    automation_whatsapp_window_hours: Optional[int] = None
    negotiation_stage_templates: Optional[dict[str, str]] = None
    escalation_trigger_keywords: Optional[list[Any]] = None
    escalation_sales_contact: Optional[str] = None
    escalation_support_contact: Optional[str] = None
    auto_release_minutes: Optional[int] = None
    payment_provider_order: Optional[list[str]] = None
    stripe_enabled: Optional[bool] = None
    meezan_enabled: Optional[bool] = None
    pricing_validity_hours: Optional[int] = None
    session_timeout_hours: Optional[int] = None
    followup_first_delay_hours: Optional[int] = None
    followup_second_delay_hours: Optional[int] = None
    followup_final_delay_hours: Optional[int] = None
    custom_settings: Optional[dict[str, Any]] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class ProductConfigListResponse(BaseModel):
    configs: list[ProductConfigResponse]
    total: int


class NegotiationStageResponse(BaseModel):
    """One fully admin-managed negotiation stage. Position in the list IS
    the stage number — nothing about a stage is hardcoded in code."""

    id: str
    stage: int = Field(..., description="1-based position in the ladder, derived purely from list order")
    name: str
    template: str
    kind: str = Field(..., description='"usp" (no price change) or "price" (may change price)')
    price_point: Optional[str] = Field(
        None,
        description=(
            "Key into this bot's own PricingItem.price_points — whatever the tenant named "
            "their tiers. Null means the stage quotes no new price."
        ),
    )
    use_client_budget: bool = Field(
        False, description="Quote the budget the client stated, rather than a price point"
    )
    allow_below_floor: bool = Field(
        False,
        description=(
            "This stage may go below the item's floor price. Replaces the old hardcoded "
            "'client_budget_below_break_even' guard."
        ),
    )
    discount_percentage: Optional[float] = Field(
        None, description="Applied to the resolved price point, when set"
    )
    price_source: Optional[str] = Field(
        None,
        description="LEGACY, pre-Phase-C. Present only on stages saved before price points existed.",
    )
    can_offer_discount: bool
    can_offer_instalment: bool
    skip_if_urgent: bool = Field(
        ..., description="Bypassed for urgent orders (e.g. a 50/50 payment-plan round)"
    )


class NegotiationStagesResponse(BaseModel):
    stages: list[NegotiationStageResponse]


class NegotiationStageCreateRequest(BaseModel):
    """Add a new stage, appended at the end of the ladder. Admin repositions
    it afterward via the reorder endpoint if it needs to fire earlier.

    `price_point` is deliberately unvalidated free text: a bot may author its
    ladder before uploading any pricing, and different segments legitimately
    carry different tiers. An unresolvable price point holds the current price
    at runtime rather than erroring.
    """

    name: str = Field(..., min_length=1, max_length=100)
    template: str = Field(..., min_length=1, description="Script text — supports {task_name}/{current_price}/{client_budget}")
    kind: str = Field("usp", pattern="^(usp|price)$")
    price_point: Optional[str] = Field(None, max_length=100)
    use_client_budget: bool = False
    allow_below_floor: bool = False
    discount_percentage: Optional[float] = Field(None, ge=0, le=100)
    can_offer_discount: bool = False
    can_offer_instalment: bool = False
    skip_if_urgent: bool = False


class NegotiationStageUpdateRequest(BaseModel):
    """Partial update — only fields explicitly set are changed. Does not
    change the stage's position; use the reorder endpoint for that."""

    name: Optional[str] = Field(None, min_length=1, max_length=100)
    template: Optional[str] = Field(None, min_length=1)
    kind: Optional[str] = Field(None, pattern="^(usp|price)$")
    price_point: Optional[str] = Field(None, max_length=100)
    use_client_budget: Optional[bool] = None
    allow_below_floor: Optional[bool] = None
    discount_percentage: Optional[float] = Field(None, ge=0, le=100)
    can_offer_discount: Optional[bool] = None
    can_offer_instalment: Optional[bool] = None
    skip_if_urgent: Optional[bool] = None


class NegotiationStageReorderRequest(BaseModel):
    """The full new stage order — must be a permutation of the current
    stage ids. This is how "priority follows stage number" is implemented:
    an id's position in this list is what stage number it becomes."""

    stage_ids: list[str] = Field(..., min_length=1)
