"""Per-tenant, per-product configuration driving Engine Room behavior without hardcoded values."""

from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, ClassVar

from bson import Decimal128
from pydantic import Field, field_validator
from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class ProductConfig(MongoBaseDocument):
    """Per-tenant, per-product configuration (pricing, negotiation, instalments, automation, escalation, feature flags)."""

    tenant_id: str
    product_id: str
    product_name: str | None = None
    currency_code: str | None = "AED"
    vat_rate: Decimal | None = Decimal("0.0500")
    transaction_fee_rate: Decimal | None = Decimal("0.0400")
    negotiation_max_stages: int | None = 13
    negotiation_discount_validity_hours: int | None = 24
    # Per-stage script-text overrides, keyed by stage number as a string
    # ("1".."13"). A stage missing from this dict falls back to
    # NegotiationService.DEFAULT_STAGE_TEMPLATES (the TRD §4.2.1 wording).
    # Pricing/logic per stage stays code-defined -- only the client-facing
    # text is admin-editable.
    negotiation_stage_templates: dict[str, str] | None = None
    # Extra, admin-defined negotiation stages appended AFTER the fixed 13
    # (never inserted between/before them, and never price-moving -- they're
    # additional objection-handling/value-reinforcement rounds, "kind: usp"
    # equivalent). Each: {id, name, template}. List order = stage order
    # (stage 14, 15, ...) -- no soft-disable, a stage is either present or
    # deleted, so this order always matches what a live negotiation assigns.
    # The fixed 13 stay structurally fixed because they ARE the
    # six-price-point pricing ladder (D3); these are the only stages an
    # admin can add or delete.
    custom_negotiation_stages: list[dict[str, Any]] | None = None
    # Unified, fully admin-managed negotiation ladder -- supersedes the
    # fixed-13 + custom-appended split above once migrated (see
    # NegotiationStageConfigService.get_stages). List order IS the stage
    # number: position 0 = Stage 1, etc. Each entry: {id, name, template,
    # kind: "usp"|"price", price_source, discount_percentage,
    # can_offer_discount, can_offer_instalment, skip_if_urgent}. None means
    # "not migrated yet for this tenant/bot" -- the legacy fields above stay
    # in place as migration source data and are never deleted.
    negotiation_stages: list[dict[str, Any]] | None = None
    # Whether this bot negotiates at all.
    #
    # The whole stage ladder, floor enforcement, discount rounds and instalment
    # offers assume a haggling sales motion. That is one business model, not a
    # universal one: a clinic booking appointments or a SaaS reseller on fixed
    # list pricing has nothing to negotiate, and until this flag existed they
    # still carried the entire subsystem. When false, NegotiationService quotes
    # the configured price and stops.
    negotiation_enabled: bool | None = True
    break_even_enforcement: bool | None = True
    fifty_fifty_enabled: bool | None = True
    # An admin-edited replacement for the compiled Full Script.
    #
    # The Full Script is normally *derived* — persona + negotiation stages +
    # pricing/escalation config, assembled by ScriptCompilerService. Setting
    # this pins a hand-written document instead, which is what the bot then
    # actually runs on (it is what gets sent to AI_module, not just what the
    # page displays — an edit that only changed the preview would be a lie).
    #
    # The trade-off is real and deliberate: while this is set, the script stops
    # tracking the pages it was generated from. Editing a negotiation stage will
    # no longer change what the bot says. `full_script_override_at` records when
    # the snapshot was taken so the UI can warn that config has moved on since,
    # and clearing this field returns the bot to the generated script.
    full_script_override: str | None = None
    full_script_override_at: datetime | None = None
    # How this bot's uploaded pricing spreadsheet maps onto PricingItem.
    # Saved once per bot when the admin confirms the mapping after an upload,
    # and reused for subsequent uploads so the same file shape doesn't have to
    # be re-mapped every time. Replaces the old fixed column-alias guessing,
    # which assumed one tenant's column names ("Extra Amount 1", "Fixed Cost").
    # Shape: {"name_column": str, "attribute_columns": [str],
    #         "price_point_columns": {excel_column: price_point_key},
    #         "floor_price_point": str | None}
    pricing_column_mapping: dict[str, Any] | None = None
    # Orders whose deadline is fewer than this many days out are "urgent" --
    # full payment only, no instalment plan of any kind (DBA/MBA/single/module
    # bundle). Enforced server-side in InstalmentService regardless of what
    # the caller (Bot Engine) believes, since Bot Engine has no way to see
    # this admin-configured threshold on its own. Null = feature off.
    urgent_deadline_days: int | None = 3
    automation_check_interval_minutes: int | None = 5
    proactive_outreach_weeks_before: int | None = 4
    # BRD §09 / SALES_BOT_IMPLEMENTATION.md H9 — Meta spam-ban risk mitigation.
    automation_rate_limit_per_hour: int | None = 20
    automation_opt_out_footer: str | None = "Reply STOP to opt out of these updates."
    automation_whatsapp_window_hours: int | None = 24
    escalation_trigger_keywords: list[Any] | None = Field(default_factory=list)
    escalation_sales_contact: str | None = None
    escalation_support_contact: str | None = None
    auto_release_minutes: int | None = 15
    payment_provider_order: list[Any] | None = Field(default_factory=lambda: ["meezan", "stripe"])
    stripe_enabled: bool | None = True
    meezan_enabled: bool | None = True
    pricing_validity_hours: int | None = 24
    session_timeout_hours: int | None = 24
    followup_first_delay_hours: int | None = 2
    followup_second_delay_hours: int | None = 24
    followup_final_delay_hours: int | None = 72
    plan_tier: str | None = None
    billing_enabled: bool | None = False
    white_label_enabled: bool | None = False
    multi_agent_enabled: bool | None = False
    max_concurrent_agents: int | None = 1
    # Free-form, admin-defined settings. Anything a specific tenant needs that
    # isn't universal enough to be a first-class field above lives here, so a
    # bespoke knob never requires a schema change. The academic-writing
    # tenant's own settings (writer meeting fees, DBA/MBA instalment maxima,
    # failure/low-marks thresholds) were moved here -- see MIGRATED_TO_CUSTOM.
    custom_settings: dict[str, Any] | None = Field(default_factory=dict)

    # Fields that used to be fixed columns on this model but encoded one
    # tenant's business rather than a universal concept. They now live in
    # `custom_settings` under these same key names, so the backfill is 1:1 and
    # nothing reading them has to change beyond going through `custom_setting`.
    # Kept as a named constant so the backfill script and the Settings UI can
    # both point at one list. See scripts/backfill_custom_settings.py.
    MIGRATED_TO_CUSTOM: ClassVar[tuple[str, ...]] = (
        "writer_meeting_base_fee",
        "writer_meeting_min_fee",
        "instalment_dba_max_monthly",
        "instalment_dba_chapter_wise",
        "instalment_mba_max_monthly",
        "instalment_single_assignment",
        "failure_percentage",
        "low_marks_percentage",
    )

    @field_validator("vat_rate", "transaction_fee_rate", mode="before")
    @classmethod
    def _decode_decimal128(cls, v: Any) -> Any:
        """Pymongo round-trips Decimal as BSON Decimal128, which Pydantic's Decimal
        validator doesn't accept directly — convert it back on read."""
        return v.to_decimal() if isinstance(v, Decimal128) else v

    def custom_setting(self, key: str, default: Any = None) -> Any:
        """Read one `custom_settings` entry, falling back to `default` when the
        key is absent or explicitly null."""
        value = (self.custom_settings or {}).get(key)
        return default if value is None else value

    def custom_int(self, key: str, default: int) -> int:
        """`custom_setting` coerced to int. Values arrive from a free-form JSON
        dict and an admin-edited key/value UI, so a numeric setting can legally
        show up as a string -- fall back rather than raising on junk."""
        try:
            return int(self.custom_setting(key, default))
        except (TypeError, ValueError):
            return default

    def custom_decimal(self, key: str, default: Decimal) -> Decimal:
        """`custom_setting` coerced to Decimal, with the same tolerance for
        string/Decimal128 values as `custom_int`."""
        value = self.custom_setting(key, default)
        if isinstance(value, Decimal128):
            return value.to_decimal()
        try:
            return Decimal(str(value))
        except (TypeError, ValueError, InvalidOperation):
            return default

    class Settings:
        name = "product_configs"
        indexes = [
            IndexModel(["tenant_id", "product_id"], name="unique_tenant_product", unique=True),
        ]
