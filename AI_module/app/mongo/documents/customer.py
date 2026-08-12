"""Beanie counterpart of app.models.customer (MySQL `customer_configs` +
`webhook_configs` tables).

Field-for-field port — see DATABASE_SCHEMA.md #10 and #11.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import Field
from pymongo import ASCENDING, IndexModel

from app.mongo.documents.base import TimestampedDocument, utcnow


class CustomerConfig(TimestampedDocument):
    """The "Product Config" document — its `id` doubles as `product_id`
    everywhere else in this schema (question_bank_scenarios.product_id,
    processed_message_ids.product_id, etc., and — once ported —
    conversations.customer_id/product_id)."""

    name: str
    short_code: str | None = None
    user_id: str
    ai_config_id: str | None = None
    skill_ids: list[str] | None = None
    knowledge_base_ids: list[str] | None = None
    auto_reply_rules: list[dict] | None = None
    channel_prompt: str | None = None
    welcome_message: str | None = None
    offline_message: str | None = None
    theme: dict | None = None
    domains: str | None = None
    position: str = "right"  # left, right
    pre_chat_fields: list[dict] | None = None
    enabled: bool = True
    widget_session_ttl_hours: int = 24

    # Channel rental / vertical RAG fields
    plan: str = "free"  # free, free_trial, pro, enterprise
    workspace_mode: str | None = None  # null=auto from plan; local | container
    trial_ends_at: datetime | None = None
    subscription_ends_at: datetime | None = None
    skill_bindings: dict | None = None
    template_id: str | None = None
    channel_category: str = "customer_service"

    # Usage tracking
    usage_messages_month: int = 0
    usage_tokens_month: int = 0
    usage_documents_count: int = 0
    usage_storage_bytes: int = 0
    usage_messages_limit: int = 1000
    usage_tokens_limit: int = 100000
    last_usage_reset_at: datetime = Field(default_factory=utcnow)

    # Phase 1 — Product Config extension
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

    # TRD §4.1.1 persona field this schema had no equivalent for -- "Bot's
    # role" (e.g. "Sales and Support Agent"), distinct from `tone`/
    # `response_style`. Additive; every other §4.1.1 field already existed
    # under a different name (see ARCHITECTURE.md §4's persona field-mapping
    # table for the full TRD-name -> this-schema-name list).
    role: str | None = None

    # TRD §4.3.2 Human Mimicry -- Admin Panel-configurable typing/response
    # delay tuning. `typing_speed_min_ms`/`typing_speed_max_ms` are ms-per-
    # character (the "typing..." duration for a reply of a given length);
    # `response_delay_min_ms`/`response_delay_max_ms` bound the adaptive
    # pace-matching delay `services/mimicry_service.py` already computed
    # from hardcoded constants. Defaults match the TRD's own §4.3.2 table.
    typing_delay_enabled: bool = True
    typing_speed_min_ms: int = 20
    typing_speed_max_ms: int = 80
    response_delay_min_ms: int = 500
    response_delay_max_ms: int = 3000

    # Phase 2
    unsupported_message_fallback: str | None = None

    # Phase 4
    support_keywords: list[str] | None = None

    # Phase 5
    question_bank_confidence_threshold: float = 0.5

    # Phase 7
    escalation_keywords: list[str] | None = None
    escalation_handover_message: str | None = None
    feature_voice_enabled: bool = False
    feature_file_reading_enabled: bool = False

    # ── TRD §4.5 "Unsupported types" ────────────────────────────────────
    # "If file type is unsupported, send configurable response." The default
    # is the TRD's own wording, verbatim. Config rather than a constant
    # because §4.5 says "configurable"; a product that never accepts files
    # can reword it to say so.
    unsupported_file_message: str = (
        "I can only process text, images, and document files. "
        "How can I assist you?"
    )

    # Phase 9
    grade_failure_threshold: float | None = None
    grade_low_threshold: float | None = None

    # TRD §4.1.2/§4.3.2 chunked responses
    chunk_size: int = 1000

    # Sales conversation flow fix (Backend TRD §4.1.2 "if task not in
    # table -> escalate"): the mock pricing engine returns a generic
    # fallback band (`"fallback": true`) instead of a hard error when a
    # task/university combination isn't in its table, so a demo doesn't
    # break -- but the real Engine Room escalates instead of quoting one.
    # True (default) treats a fallback quote as "not priceable" and
    # escalates to a human, matching real production behaviour; a product
    # can opt out (quote the fallback band anyway) to keep a demo flowing.
    escalate_on_unpriceable_quote: bool = True

    # Complete-sales-flow spec, "INSTALLMENT FLOW -> Urgent Task? YES -> Force
    # Full Payment": when the confirmed deadline is within this many hours from
    # now, the bot requires full upfront payment and does not offer an
    # instalment plan. Opt-in and OFF by default (None/0 -> never treated as
    # urgent, so no behaviour change for products that don't configure it) --
    # "urgent" is inherently product-specific, so the threshold is config-driven
    # rather than a hardcoded constant. Evaluated against
    # Conversation.confirmed_deadline_iso (the normalised date); a deadline that
    # couldn't be normalised to ISO is never treated as urgent.
    urgent_deadline_hours: int | None = None

    # ── DSS Sales Bot Script v2 §S3 "VAT & Transaction Fee" ──────────────
    # Both apply to the FINAL agreed price only, after all negotiation is
    # complete -- never to an intermediate negotiation offer (S3: "Applied to
    # final agreed price only"). Percentages, not multipliers: 5.0 == 5%.
    # Config-driven rather than constants because the BRD (§04(a) Function 3)
    # requires "VAT % configured per product" and the Phase 1 -> Phase 2 gate
    # is "zero hardcoded values". Default 0.0 == feature off, so every
    # existing product and the whole legacy test contract is unchanged until
    # a product actually configures them.
    vat_percent: float = 0.0
    transaction_fee_percent: float = 0.0

    # ── S5 "Payment Handling" gateway order ─────────────────────────────
    # The script does NOT let the bot ask which gateway the client wants:
    # the default link is sent first, and the fallback is offered only if the
    # client refuses it or reports a problem with it. Stored as the internal
    # Engine Room names ("stripe"/"meezan"), never the display labels.
    #
    # ORDER DEVIATES FROM THE PDF, ON INSTRUCTION. DSS Sales Bot Script v2 S5
    # says "Default: Meezan Bank secure payment link sent first" with Stripe
    # as the fallback. The business has since instructed the opposite --
    # **Stripe is the default, Meezan is the second option** -- so that is
    # what ships. The mechanism is unchanged and entirely config-driven, so
    # flipping back is a two-value edit here, not a code change.
    default_payment_method: str = "stripe"
    fallback_payment_method: str = "meezan"

    # ── §1 "After-Hours" ────────────────────────────────────────────────
    # "Agent is available 24 hours a day, 7 days a week. If there is ever a
    # period of unavailability, send an auto-reply informing the client of
    # expected response time."
    #
    # The bot is 24/7 by design, so this fires only while the platform is
    # genuinely in maintenance. Without it the chat path simply 503s and the
    # client gets nothing at all -- the one outcome §1 rules out.
    unavailable_auto_reply: str | None = (
        "Thanks for your message — we're carrying out brief scheduled "
        "maintenance right now. I'll get back to you within the hour."
    )

    # ── S6 "Post-Payment" app handover ──────────────────────────────────
    # BRD §04(a) Function 7: "App download link sent (configurable field per
    # product in admin panel)" -- so the DSS link is a default, not a literal
    # buried in the reply builder.
    app_download_link: str | None = "https://digitalskyservices.app.link/install"

    # ── S6 "Proactive Outreach" / BRD Function 8 ────────────────────────
    # "A configurable lead time before each upcoming deadline (default: 4
    # weeks)". Days rather than weeks so a product can compress it.
    outreach_lead_time_days: int = 28

    # ── S8 "Human Handover Inactivity Timeout" / BRD Function 10 ────────
    # After a manual escalation the bot goes silent. If BOTH sides then go
    # quiet -- no client message AND no human reply -- for this many
    # continuous minutes, the conversation is released back to the bot so a
    # client who comes back later is not met with permanent silence because
    # an agent forgot to hand it over. Decision **D-5**: this module runs the
    # clock, because it is the only side that can see the client half of
    # "mutual". 0 disables the timer entirely.
    handover_inactivity_minutes: int = 15

    # ── S11 "Instalment Plans" maxima, per order type ───────────────────
    # The script fixes these per order type (DBA month-wise <=5 and <=1 year;
    # DBA chapter-wise exactly 4; MBA monthly <=3; single assignment 50/50
    # exactly 2). Config-driven per the BRD's "Instalment manager ...
    # maximum instalments, split rules" admin module.
    instalment_max_dba_monthly: int = 5
    instalment_max_dba_monthly_months: int = 12
    instalment_count_dba_chapterwise: int = 4
    instalment_max_mba_monthly: int = 3
    instalment_count_single_assignment: int = 2

    # ── Support Bot Script §6 proactive milestone outreach / §11.4 ──────
    # "When key order milestone events occur in the CRM, the system triggers
    # an automatic message to the client without them needing to ask." Engine
    # Room owns the WHEN (it detects the milestone and calls
    # `POST /api/bot/message/send` with the matching `template_name`); this
    # module owns the WHAT -- the same split every other automation follows.
    #
    # Defaults are the script's own wording verbatim. `{service}` is the only
    # placeholder, filled from the call's `variables` (service/task/order
    # name) and dropped to a neutral phrase when absent, so a template can
    # never go out with a hole in it.
    outreach_file_ready_message: str = (
        "Your {service} is ready. Please check your app or let us know if you "
        "would like it shared directly."
    )
    outreach_submission_confirmed_message: str = (
        "Your submission has been confirmed. You will receive an update on "
        "the outcome in due course."
    )
    outreach_results_available_message: str = (
        "Your results are now available. Please check your portal or let me "
        "know if you need any assistance."
    )
    outreach_revision_ready_message: str = (
        "Your revised file is ready following the feedback you shared. Please "
        "review and let us know if any further changes are needed."
    )

    # ── Currency of last resort ─────────────────────────────────────────
    # Every price the funnel quotes carries the currency Engine Room priced it
    # in (`pricing_rules.currency`), so this is never consulted mid-sale. It
    # exists for the case that has no quote to read: a RETURNING client whose
    # new conversation asks "how much did I pay?" about an order placed weeks
    # ago. Without it `format_money` falls back to a bare "$" and quotes an AED
    # order in dollars.
    #
    # Defaults to None, not "AED", so the mock/test contract's "$100.00"
    # assertions are untouched — a product opts in.
    default_currency: str | None = None

    # ── Support Bot Script §11.3 Order Status Templates ─────────────────
    # Response templates for order status queries. Left as None by default:
    # the seeded Question Bank already answers status questions, and an empty
    # value means "use the Question Bank", never "say nothing".
    order_status_template_in_progress: str | None = None
    order_status_template_delayed: str | None = None
    order_status_template_completed: str | None = None

    # ── Support Bot Script §11.5 Support Escalation Contacts ────────────
    # "Who gets notified when support escalation is triggered. Separate from
    # sales contacts if needed." Sent to Engine Room with the escalation so
    # their notifier can route it; `None` keeps their tenant-wide default.
    escalation_contact_support: str | None = None
    escalation_contact_sales: str | None = None

    # ── Support Bot Script §11.7 Follow-Up Timing ───────────────────────
    # "How many days before the bot escalates if no response from team on a
    # query." `None` disables it -- the feature is opt-in, so a product that
    # has not configured it behaves exactly as before.
    followup_escalation_days: int | None = None

    # ── Support Bot Script §8 / §11.9 File Sharing ──────────────────────
    # "Who gets notified when a client requests file sharing via support bot."
    file_sharing_contact: str | None = None
    # Phase 1 is communication-only (the bot promises the file and notifies
    # the team). Defaults ON because §8 describes it as standard behaviour,
    # not an opt-in feature; a product that handles file requests some other
    # way turns it off rather than having to know to turn it on.
    feature_file_sharing_enabled: bool = True

    # ── Engine Room multi-bot scoping ───────────────────────────────────
    # Engine Room now hosts several independent "Bots" per tenant, each
    # owning its own pricing rules, negotiation stages, instalment settings,
    # payments, CRM clients and automation sequences, scoped by `bot_id`.
    # One Engine Room Bot links to one CustomerConfig (its own
    # `ai_customer_config_id`); this is the reverse pointer, sent to us in
    # the create/update payload for this product and echoed back as
    # `?bot_id=` on every outbound Engine Room call
    # (`services/crm_client.py::_BOT_SCOPED_PATHS`).
    #
    # Nullable and optional throughout: a product created before this
    # existed, or one never linked to a native bot, leaves it None and every
    # call omits the parameter — which is exactly today's behaviour, since
    # Engine Room falls back to tenant-wide scope for untagged records.
    engine_room_bot_id: str | None = None

    # ── Full-script mode (see FULL_SCRIPT_MIGRATION_PLAN.md) ─────────────
    # When True, `bot/engine.py::process_message` skips the hardcoded
    # `support_pipeline`/`negotiation_service` stage machine entirely and
    # drives the whole conversation off this bot's stored `full_script`
    # (below) plus the generic `bot/system_prompt.py::CORE_SYSTEM_PROMPT`.
    # Delivery of the script itself no longer depends on `engine_room_bot_id`
    # (Engine Room pushes it directly on every customer-config save) — but
    # `engine_room_bot_id` still matters for every OTHER full-script-mode
    # tool call this bot makes (pricing, scenario matching, payments,
    # instalments all read `?bot_id=`-scoped Engine Room data), so a bot
    # without one linked will still fail those calls even with a script on
    # file. Defaults False so every existing product is completely
    # unaffected until explicitly opted in per the migration's phased
    # rollout (shadow mode, then per-bot cutover).
    full_script_mode: bool = False

    # ── Full Script content (Engine Room's "AI_module Generic SaaS Refactor
    # Brief" item 1, 2026-08-06) ──────────────────────────────────────────
    # The actual operating document itself -- persona, negotiation ladder,
    # pricing/fee rules, instalment rules, escalation config, assembled by
    # Engine Room into one Markdown string, OR an admin's own hand-edited
    # text (Engine Room: "an admin can now hand-edit the Full Script... Do
    # not parse it expecting fixed section headings. Treat it as opaque
    # prompt text."). Pushed on EVERY POST/PUT /api/agents/customer-configs
    # -- this is authoritative and REPLACES any built-in script, never
    # supplements it. `services/full_script_service.get_full_script` reads
    # this field directly; there is no separate fetch or cache, because the
    # document is already fresh every turn (loaded fresh per request same
    # as every other field here).
    full_script: str | None = None

    # ── S4 negotiation: "Discount offer is valid for 24 hours" ──────────
    # Reuses price_validity_hours above as the single source of truth for the
    # "this offer is valid for N hours" wording; declared here only as a
    # pointer so a future contributor doesn't add a second, drifting field.

    class Settings:
        name = "customer_configs"
        indexes = [
            # Partial index, not sparse -- see user.py's Settings.indexes
            # comment for why sparse alone doesn't reproduce MySQL's "unique
            # constraint allows multiple NULLs" here (verified against a
            # real local Mongo instance).
            IndexModel(
                [("short_code", ASCENDING)],
                unique=True,
                partialFilterExpression={"short_code": {"$type": "string"}},
            ),
            IndexModel([("user_id", ASCENDING)]),
            IndexModel([("template_id", ASCENDING)]),
        ]


class WebhookConfig(TimestampedDocument):
    user_id: str
    name: str
    url: str
    events: str  # comma-separated event names
    enabled: bool = True

    class Settings:
        name = "webhook_configs"
        indexes = [IndexModel([("user_id", ASCENDING)])]
