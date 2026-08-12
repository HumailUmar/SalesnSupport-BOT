"""Pydantic schemas for AI configs, customer (widget) configs, and related agent endpoints."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


# ─── AI Config ──────────────────────────────────────────────────


class AIConfigCreate(BaseModel):
    name: str
    provider: str
    model: str
    api_key: str
    api_base: str | None = None
    system_prompt: str | None = None
    temperature: float = 0.7
    max_tokens: int = 2048
    is_default: bool = False


class AIConfigUpdate(BaseModel):
    name: str | None = None
    provider: str | None = None
    model: str | None = None
    api_key: str | None = None
    api_base: str | None = None
    system_prompt: str | None = None
    temperature: float | None = None
    max_tokens: int | None = None
    is_default: bool | None = None


class AIConfigResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    name: str
    provider: str
    model: str
    api_key: str
    api_base: str | None = None
    system_prompt: str | None = None
    temperature: float
    max_tokens: int
    is_default: bool
    created_at: datetime
    updated_at: datetime


# ─── Connection test / model catalog ───────────────────────────


class ConnectionTestRequest(BaseModel):
    provider: str
    api_key: str = ""
    api_base: str | None = None
    model: str | None = None
    config_id: str | None = None


class ConnectionTestResponse(BaseModel):
    ok: bool
    message: str


class ModelCatalogRequest(BaseModel):
    provider: str
    api_key: str = ""
    api_base: str | None = None
    config_id: str | None = None


class ModelCatalogResponse(BaseModel):
    models: list[str]


# ─── Customer (widget) config ───────────────────────────────────


class AutoReplyRule(BaseModel):
    id: str | None = None
    name: str | None = None
    trigger_text: str | None = None
    keywords: list[str] = Field(default_factory=list)
    channels: list[str] = Field(default_factory=list)
    asset: dict[str, Any] | None = None
    threshold: float | None = None
    reply_text: str | None = None
    enabled: bool = True


class CustomerConfigCreate(BaseModel):
    name: str
    short_code: str | None = None
    ai_config_id: str | None = None
    skill_ids: list[str] | None = None
    knowledge_base_ids: list[str] | None = None
    auto_reply_rules: list[AutoReplyRule] = Field(default_factory=list)
    channel_prompt: str | None = None
    welcome_message: str | None = None
    offline_message: str | None = None
    theme: dict[str, Any] | None = None
    domains: str | None = None
    position: str = "right"
    enabled: bool = True
    widget_session_ttl_hours: int = 24
    workspace_mode: str | None = None

    # ── Phase 1: Product Config extension ──
    agent_name: str | None = None
    business_name: str | None = None
    tone: str | None = None
    response_style: str | None = None
    ai_identity_script: str | None = None
    out_of_context_message: str | None = None
    emoji_enabled: bool = True
    language_default: str = "en"
    language_auto_detect: bool = True
    session_timeout_hours: int = 24
    debounce_window_seconds: int = 2
    memory_window_n: int = 200
    price_validity_hours: int = 24

    # ── TRD §4.1.1 persona field parity ──
    role: str | None = None

    # ── TRD §4.3.2 Human Mimicry: typing/response delay tuning ──
    typing_delay_enabled: bool = True
    typing_speed_min_ms: int = 20
    typing_speed_max_ms: int = 80
    response_delay_min_ms: int = 500
    response_delay_max_ms: int = 3000

    # ── Phase 2: Message Ingestion Pipeline ──
    unsupported_message_fallback: str | None = None

    # ── Phase 4: Mode Detection ──
    support_keywords: list[str] | None = None

    # ── Phase 5: Question Bank Service ──
    question_bank_confidence_threshold: float = 0.5

    # ── Phase 7: Escalation Handling + Voice/File Reading ──
    escalation_keywords: list[str] | None = None
    escalation_handover_message: str | None = None
    feature_voice_enabled: bool = False
    feature_file_reading_enabled: bool = False

    # ── TRD §4.5: configurable unsupported-file-type reply ──
    unsupported_file_message: str = (
        "I can only process text, images, and document files. "
        "How can I assist you?"
    )

    # ── Phase 9: Grade thresholds ──
    grade_failure_threshold: float | None = None
    grade_low_threshold: float | None = None

    # ── TRD compliance pass: chunked responses (§4.1.2/§4.3.2) ──
    chunk_size: int = 1000

    # ── Sales conversation flow fix: unpriceable-task escalation ──
    escalate_on_unpriceable_quote: bool = True

    # ── Complete-sales-flow: urgent-deadline forces full payment (opt-in) ──
    urgent_deadline_hours: int | None = None

    # ── Support Bot Script §6/§11 support settings ──
    # Every field here is Admin-Panel-managed per product (§11 "no developer
    # involvement needed for day-to-day management"). All optional: an omitted
    # value keeps whatever is stored, and the document's own defaults carry
    # the script's verbatim wording where there is any.
    default_currency: str | None = None
    outreach_file_ready_message: str | None = None
    outreach_submission_confirmed_message: str | None = None
    outreach_results_available_message: str | None = None
    outreach_revision_ready_message: str | None = None
    order_status_template_in_progress: str | None = None
    order_status_template_delayed: str | None = None
    order_status_template_completed: str | None = None
    escalation_contact_support: str | None = None
    escalation_contact_sales: str | None = None
    followup_escalation_days: int | None = None
    file_sharing_contact: str | None = None
    feature_file_sharing_enabled: bool | None = None

    # ── Engine Room multi-bot scoping ──
    # Engine Room's admin panel sends the id of the native Bot this product
    # is linked to when it creates/updates the product here; we echo it back
    # as `?bot_id=` on every outbound call so the records Engine Room creates
    # are tagged to that bot instead of landing untagged. Optional — omitted
    # by any caller that doesn't have a bot (the field simply stays None).
    engine_room_bot_id: str | None = None
    # Full-script mode opt-in (see FULL_SCRIPT_MIGRATION_PLAN.md) -- optional,
    # so a payload that doesn't know about this field leaves it unchanged
    # rather than resetting it to False on every unrelated save.
    full_script_mode: bool | None = None
    # Engine Room's "AI_module Generic SaaS Refactor Brief" item 1 (2026-08-06):
    # Engine Room injects this on EVERY create/update -- the complete,
    # admin-authored operating document (persona, negotiation ladder,
    # pricing/fee rules, instalment rules, escalation config) as one Markdown
    # string, or an admin's own hand-edited text. Previously silently
    # dropped (no field existed here at all) -- this is what closes that.
    # Treated as OPAQUE end to end: never parsed for fixed section headings,
    # since an admin-edited script need not match Engine Room's generated
    # shape. See `services/full_script_service.py`.
    full_script: str | None = None


class CustomerConfigResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    short_code: str | None = None
    user_id: str
    ai_config_id: str | None = None
    skill_ids: list[str] | None = None
    knowledge_base_ids: list[str] | None = None
    auto_reply_rules: list[dict[str, Any]] | None = None
    channel_prompt: str | None = None
    welcome_message: str | None = None
    offline_message: str | None = None
    theme: dict[str, Any] | None = None
    domains: str | None = None
    position: str
    pre_chat_fields: list[dict[str, Any]] | None = None
    enabled: bool
    widget_session_ttl_hours: int
    plan: str
    workspace_mode: str | None = None
    trial_ends_at: datetime | None = None
    subscription_ends_at: datetime | None = None
    skill_bindings: dict[str, Any] | None = None
    template_id: str | None = None
    channel_category: str
    usage_messages_month: int
    usage_tokens_month: int
    usage_documents_count: int
    usage_storage_bytes: int
    usage_messages_limit: int
    usage_tokens_limit: int
    last_usage_reset_at: datetime

    # ── Phase 1: Product Config extension ──
    agent_name: str | None = None
    business_name: str | None = None
    tone: str | None = None
    response_style: str | None = None
    ai_identity_script: str | None = None
    out_of_context_message: str | None = None
    emoji_enabled: bool
    language_default: str
    language_auto_detect: bool
    session_timeout_hours: int
    debounce_window_seconds: int
    memory_window_n: int
    price_validity_hours: int

    # ── TRD §4.1.1 persona field parity ──
    role: str | None = None

    # ── TRD §4.3.2 Human Mimicry: typing/response delay tuning ──
    typing_delay_enabled: bool = True
    typing_speed_min_ms: int = 20
    typing_speed_max_ms: int = 80
    response_delay_min_ms: int = 500
    response_delay_max_ms: int = 3000

    # ── Phase 2: Message Ingestion Pipeline ──
    unsupported_message_fallback: str | None = None

    # ── Phase 4: Mode Detection ──
    support_keywords: list[str] | None = None

    # ── Phase 5: Question Bank Service ──
    question_bank_confidence_threshold: float

    # ── Phase 7: Escalation Handling + Voice/File Reading ──
    escalation_keywords: list[str] | None = None
    escalation_handover_message: str | None = None
    feature_voice_enabled: bool
    feature_file_reading_enabled: bool

    # ── TRD §4.5: configurable unsupported-file-type reply ──
    unsupported_file_message: str = (
        "I can only process text, images, and document files. "
        "How can I assist you?"
    )

    # ── Phase 9: Grade thresholds ──
    grade_failure_threshold: float | None = None
    grade_low_threshold: float | None = None

    # ── TRD compliance pass: chunked responses (§4.1.2/§4.3.2) ──
    chunk_size: int

    # ── Sales conversation flow fix: unpriceable-task escalation ──
    escalate_on_unpriceable_quote: bool

    # ── Complete-sales-flow: urgent-deadline forces full payment (opt-in) ──
    urgent_deadline_hours: int | None = None

    # ── Support Bot Script §6/§11 support settings ──
    # Echoed back so the Admin Panel renders the live values (including the
    # script-default outreach wording) rather than blank inputs.
    default_currency: str | None = None
    outreach_file_ready_message: str | None = None
    outreach_submission_confirmed_message: str | None = None
    outreach_results_available_message: str | None = None
    outreach_revision_ready_message: str | None = None
    order_status_template_in_progress: str | None = None
    order_status_template_delayed: str | None = None
    order_status_template_completed: str | None = None
    escalation_contact_support: str | None = None
    escalation_contact_sales: str | None = None
    followup_escalation_days: int | None = None
    file_sharing_contact: str | None = None
    feature_file_sharing_enabled: bool = True

    # ── Engine Room multi-bot scoping ──
    # Echoed back so Engine Room's admin panel can confirm the link it just
    # created round-tripped, without a second read.
    engine_room_bot_id: str | None = None
    full_script_mode: bool = False
    full_script: str | None = None

    created_at: datetime
    updated_at: datetime


# ─── Question Bank scenarios (TRD §4.8.2/§7.2 -- Admin Panel manages these
# per product; §4.8.4 step 6: "Team adds new scenario to question bank via
# Admin Panel") ──────────────────────────────────────────────────


class QuestionBankScenarioCreate(BaseModel):
    scenario_number: int | None = None
    category: str | None = None
    trigger_description: str
    bot_response: str
    action_type: str
    order_id_required: bool = True
    confidence_threshold_override: float | None = None
    sort_order: int = 0
    active: bool = True


class QuestionBankScenarioUpdate(BaseModel):
    """All fields optional -- only what's provided gets changed (PATCH)."""

    scenario_number: int | None = None
    category: str | None = None
    trigger_description: str | None = None
    bot_response: str | None = None
    action_type: str | None = None
    order_id_required: bool | None = None
    confidence_threshold_override: float | None = None
    sort_order: int | None = None
    active: bool | None = None


class QuestionBankScenarioResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    product_id: str
    scenario_number: int | None = None
    category: str | None = None
    trigger_description: str
    bot_response: str
    action_type: str
    order_id_required: bool
    confidence_threshold_override: float | None = None
    sort_order: int
    active: bool
    created_at: datetime
    updated_at: datetime


class QuestionBankReseedResponse(BaseModel):
    scenario_count: int


# ─── Uploaded asset (widget branding / auto-reply attachments) ─


class UploadedAssetResponse(BaseModel):
    url: str
    name: str
    mime: str
    size: int
    type: str
