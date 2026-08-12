# Engine Room + Admin Panel — Implementation Status

**Verified directly against `backend/src` and `frontend/src` on 2026-07-23.**
Every claim below was checked by reading the actual code (grep + read +
import-check), not inherited from `SALES_BOT_IMPLEMENTATION.md` or
`ARCHITECTURE.md`'s own prior claims — both of those files were themselves
found to be significantly out of date and were corrected in this same pass.
See those two files for the script-clause-by-clause and contract-level detail;
this file is the flat "what's actually built" inventory for this repo's two
modules: **Module 2 (Engine Room)** and **Module 3 (Admin Panel)**. Module 1
(Bot Engine) is a separate, external service this repo talks to over HTTP
(`AI_MODULE_BASE_URL`) and is out of scope here.

**All 51 `🔧 ENGINE ROOM` / `🖥 ADMIN PANEL` tasks listed in
`SALES_BOT_IMPLEMENTATION.md` §0.5/§0.6 (the 50 Engine Room items — B9, C20,
D3/D4/D7/D8, E1–E17, F11/F12, G4/G7/G8/G9, H1–H9, I8, K2/K5/K6,
L2–L6/L11–L13, M2–M7 — plus N6) are now implemented and code-verified, with
one deliberate exception: **D4** is a data-loading step, not code — the
pricing engine already accepts any university/task via `POST /pricing/upload`,
nobody has uploaded the real catalogue yet (see `PRICING_EXCEL_TEMPLATE.md`).
Every other one has a `✅`/citation below and in `SALES_BOT_IMPLEMENTATION.md`'s
own phase-by-phase checklist.**

---

## 1. Engine Room (Module 2) — backend/src

### 1.1 Pricing Engine
`services/pricing_service.py`, `controllers/pricing_controller.py`
(`/api/v1/engine-room/pricing/*`)

- ✅ Six price points per task (`opening_price`, `second_offer`, `third_offer`,
  `first_discount`, `second_discount`, `break_even_cost`) —
  `models_mongo/pricing_rule.py`.
- ✅ Two-sheet UAE/International ingest via Excel upload
  (`upload_pricing_excel`, `POST /pricing/upload`).
- ✅ University + degree filtering with wildcard fallback (`None` = wildcard
  row, not a literal `"Any University"` string).
- ✅ University of Europe semester pricing (`UOE_SEMESTER_PRICING`,
  `is_uoe_university`, `get_uoe_semester_price`, `PricingRule.is_semester_based`)
  — Bachelors/Masters Sem 1 opening + break-even.
- ✅ **Mid-semester extras priced separately (C20) — fixed 2026-07-23, was a
  real gap.** `get_price` used to check `is_uoe_university` unconditionally
  and return the semester package for *any* task a UOE client asked about, no
  way to price one specific extra assignment. Now the semester shortcut only
  fires for a generic quote (no task name given); a named task tries the
  normal per-task table first (`_build_uoe_semester_response` extracted for
  reuse), falling back to the semester package only if that specific task
  isn't in the table.
- ✅ "Other Services" catalogue + writer-meeting fee
  (`OTHER_SERVICES`, `get_writer_meeting_price` — AED 600 quote / AED 300 floor).
- ✅ Whole-module bundle pricing (`get_module_price`) — sums `third_offer`
  across every assignment in the module; if any assignment is missing from the
  table, returns `None` rather than estimating (caller escalates).
- ✅ Leicester recurring-client "last order price" exception
  (`get_leicester_recurring_price`) — **fixed 2026-07-23**, was defined but
  never called anywhere until wired into `negotiation_service.py` this pass.
- ✅ Unpriceable task/university → escalation via `pricing_not_found`, never a
  guessed price.


### 1.2 Negotiation Engine (13-stage ladder)
`services/negotiation_service.py`, `controllers/negotiation_controller.py`
(`/api/v1/engine-room/negotiation/*`)

- ✅ All 13 stages implemented exactly per spec (`NEGOTIATION_STAGES`):
  opening → rigorous-process USP → 50/50 → urgent-full-upfront →
  10%-loyalty-discount (`opening_price × 0.90`, exact) → Extra Amount 2 →
  portal-management USP → Fixed Cost → freelance-alternatives USP →
  Fixed Cost − 1st Discount → ask-budget → accept-at-or-above-break-even →
  hold-at-break-even-below.
- ✅ USP stages structurally cannot carry a price change (`price_source: "hold"`
  is fixed per stage in a static dict) — "never combine USP + price drop" is
  guaranteed by construction, no runtime assertion needed.
- ✅ Break-even enforced as an absolute floor (`_enforce_offer_invariant`);
  offers never increase within one quote version (clamped to running minimum).
- ✅ New clients start at `opening_price`; recurring clients start at
  `third_offer` (fixed cost, not opening); Leicester recurring clients start
  from last order price except MN3509/MN3510 (fixed 2026-07-23, see §1.1).
- ✅ Urgent orders skip the 50/50 offer, require full payment upfront.
- ✅ **Module-bundle ladder (M4/M5) — fixed 2026-07-23, was a real pricing
  bug.** Previously, only the *opening* quote (M3, Σ Fixed Cost) was
  correctly summed — every later stage and the break-even floor priced off
  whichever single `PricingRule` happened to match by task name, not the
  module total. Now `_calculate_module_pricing_aggregate` sums all six price
  points across every task at negotiation start
  (`NegotiationState.module_discount1_price`/`module_discount2_price`, plus
  `break_even_price` = the real Σ break-even), and
  `_calculate_module_stage_price` runs the module's own short ladder — Σ
  Fixed Cost (stage 1) → Σ Discount 1 (1st objection) → Σ Discount 2 (2nd
  objection) → Σ Break-Even (every objection after that, held). Module
  bundles also no longer get the individual ladder's stage-13 "accept below
  break-even as last resort" exception — M5 says never go below it, and now
  the floor-enforcement check agrees.
- ✅ **1st/2nd Discount interpretation — fixed 2026-07-23, was a real
  undercharging bug.** These fields are percentages (0–100), confirmed by
  every pricing schema (`schemas/pricing.py`'s `ge=0, le=100` on
  Create/Update, "First discount percentage" on the response schema) and the
  Excel upload validator. The negotiation code used to guess "absolute AED
  value if less than Fixed Cost, else percentage" — since a 0–100 value is
  almost always less than any realistic Fixed Cost, that branch fired for
  every real row, charging e.g. a `first_discount` of `15` (meaning 15%) as a
  literal AED 15. Now always interpreted as a percentage off `third_offer`,
  consistently in both the individual Stage 10 step and the new module
  aggregate.
- ✅ **Negotiation stage script text — now admin-editable, built 2026-07-23.**
  The 13 stages' client-facing wording (previously fixed in code as
  `DEFAULT_STAGE_TEMPLATES`) can now be overridden per tenant via
  `ProductConfig.negotiation_stage_templates` and the Admin Panel's new
  **Negotiation Stages** page. Pricing/logic per stage (`price_source`,
  `kind`, discount rules) stays code-defined and is not exposed as editable —
  only the sentence text a client actually reads. See §1.9 and §2.

### 1.3 VAT & Transaction Fees
`models_mongo/pricing_rule.py`

- ✅ 5% VAT + 4% transaction fee, applied to the final agreed price only
  (`calculate_vat`, `calculate_transaction_fee`, `calculate_total_with_fees`).
  Exact worked example (AED 1,000 → 1,090) matches spec.
- ✅ **Configurability — fixed 2026-07-23, was a real bug.** `PricingRule`
  already had its own `vat_rate`/`transaction_fee_rate` fields (default
  0.05/0.04), but `calculate_vat`/`calculate_transaction_fee` hardcoded the
  literals `0.05`/`0.04` instead of reading `self.vat_rate`/
  `self.transaction_fee_rate` — so changing those fields on a row had zero
  effect. Now reads the row's own rate; default behavior is identical, but
  the fields are genuinely usable if a rate ever needs to change (per-row,
  not currently exposed as an Excel column — see `PRICING_EXCEL_TEMPLATE.md`).

### 1.4 Payments
`services/payment/{payment_service,stripe_service}.py`,
`controllers/{payment_controller,payment_webhooks}.py`
(`/api/v1/engine-room/payment*`, public webhook routes)

- ✅ Stripe + Meezan gateway support, provider order configurable
  (`_get_provider_order`, `DEFAULT_PROVIDER_ORDER`), caller (Bot Engine)
  specifies `payment_method` per request — no gateway-choice question needed
  server-side.
- ✅ Webhook idempotency (duplicate webhook → no double-processing).
- ✅ Instalment linkage on payment links (`is_instalment`,
  `instalment_plan_id`, `instalment_number`).
- ✅ Payment link failure → automatic retry after exactly 2 minutes
  (`payment_service.py:115`, `countdown=120`), then escalates if the retry
  fails.
- ✅ CRM-unavailable-after-payment handled without telling the client — order
  data staged durably (see §1.6), never silently dropped.

### 1.5 Instalment Plans
`services/instalment_service.py`, `controllers/instalment_controller.py`
(`/api/v1/engine-room/instalment/*`)

- ✅ DBA month-wise: max 5 instalments, max 1 year total span
  (`_calculate_dba_monthly`).
- ✅ DBA chapter-wise: exactly 4, tied to chapter delivery dates
  (`_calculate_dba_chapter_wise`).
- ✅ MBA monthly: max 3, no chapter-wise option (`_calculate_mba_monthly`).
- ✅ Single assignment: exactly 2 (50/50 split) (`_calculate_single_split`).
- ✅ Module bundle: one instalment per assignment, tied to each assignment's
  delivery date (`_calculate_module_bundle_per_assignment`).
- ✅ **Hard deadline validation — added 2026-07-23**
  (`_validate_schedule_against_deadline`): every instalment must land on/before
  the actual deadline and in chronological order, or plan creation raises
  `ValueError`. Previously the per-type calculators only clamped individual
  dates, which could silently produce an out-of-order or still-late schedule
  when the sale-to-deadline window was too tight.
- ✅ Missed instalment: automated pre-due reminder (3 days before) + up to 3
  overdue reminders, then order status → `hold` (never cancelled) —
  `check_overdue_instalments`, runs daily via Celery Beat.
- ✅ CRM sync on plan creation: every instalment row written with
  `amount`/`due_date`/`status="pending"` (`write_instalment_schedule`).

### 1.6 Error Handling / Durability
`services/crm_bridge_service.py`, `tasks/engine_room_tasks.py`

- ✅ CRM order-creation failure → persisted to a real Mongo collection
  (`LocalCrmOrder`), not held only in memory — survives a container restart.
- ✅ Retried every 5 minutes until successful (`retry_crm_order_creation_task`,
  `countdown=300`).
- ✅ AI-model-unavailable holding message + 3-minute escalation threshold
  (Bot-Engine-side behavior, relayed through this repo's escalation contract).

### 1.7 Escalation / Human Handover
`services/escalation_service.py`, `controllers/escalation_controller.py`
(`/api/v1/engine-room/escalation/*`) — **distinct from the generic**
`controllers/escalations.py` (`/escalations/*`), which is a separate, more
generic escalation CRUD module not used by the Admin Panel's Human-Required
page.

- ✅ CRM "Agent Handling" flag + full-context team notification on escalation
  (`flag_escalation`).
- ✅ 15-minute auto-release timer (`release_expired_escalations`, runs via
  Celery Beat every 5 minutes) — this is a simple "no agent activity" timer,
  not a verified **mutual**-silence (client-and-human) timer; that distinction
  is Bot-Engine-side (`I10` in `SALES_BOT_IMPLEMENTATION.md`), unverifiable
  from this repo.
- ✅ "Hand Over To Bot" release path, shared by both the CRM button and the
  auto-release timer (`POST /api/bot/mode/force-support` on the Bot Engine
  side, called via `ai_module_bridge_service.py::force_support`).

### 1.8 Automation / Follow-Up Engine
`services/automation_service.py`, `controllers/automation_controller.py`
(`/api/v1/engine-room/automation/*`), `celery_app.py`

- ✅ Real Celery Beat scheduler — `execute_automation_steps` every 300s,
  `check_overdue_instalments` daily, `cleanup_expired_discounts` hourly,
  `release_expired_escalations` every 5 min. Not stub functions waiting to be
  wired up.
- ✅ Time-based multi-step sequences with per-step message templates, CRM
  actions (`update_lead_status`/`add_comment`/`mark_priority`/`escalate`), and
  additional actions (`notify_team`/`escalate_senior`/`mark_urgent`).
- ✅ Sequence stops immediately on client response
  (`stop_execution_by_conversation`).
- ✅ Separate sequences per client type (`new`/`recurring`/`all`).
- ✅ Final step of every sequence escalates to a senior team member.
- ✅ Missed-instalment trigger coverage (`check_overdue_instalments`).
- ✅ **Trigger-event enumeration (H7) — fixed 2026-07-23.** The six BRD F9
  events were already enumerated for sequence *creation*
  (`AutomationSequenceCreate`'s validator), but two trigger events the
  system's own Celery tasks actually fire — `proactive_sales` (G10 outreach)
  and `support_milestone_<name>` — were **rejected by that same validator**,
  making it impossible for an admin to ever create a sequence for them. Fixed
  by widening the validator to accept both, with `support_milestone_*` matched
  by prefix since the milestone name is templated at trigger time.
- ✅ **Real bug found and fixed alongside H7: proactive outreach (G10) and
  support-milestone automation had never actually worked.** Both
  `engine_room_tasks.py` Celery jobs called
  `automation_service.trigger_automation(...)` — a method that doesn't exist
  anywhere on `AutomationService` (only `trigger_sequence` does). Every run
  raised `AttributeError`, silently swallowed by the surrounding
  `try/except`, so this had zero observable effect since it shipped. Now
  calls the real `trigger_sequence(AutomationTriggerRequest(...))`.
- ✅ **Multi-order sequences (G9) — fixed 2026-07-23.** `trigger_sequence`
  used to stop *any* active execution for the conversation before starting a
  new one, so a second order's follow-up would silently kill the first
  order's. Now scoped by `order_id`: a new order-scoped trigger only replaces
  an execution for the *same* order (or, for conversation-level triggers with
  no order_id, another conversation-level one) — concurrent orders in one
  conversation now keep independent sequences.
  `stop_execution_by_conversation` (fired on client reply, H4) was updated to
  match — it now stops *every* active execution for the conversation, not
  just the most recently created one, so a client reply still correctly
  halts all of them regardless of how many orders are in flight.
- ✅ **Rate limiting, opt-out, WhatsApp 24h window — built 2026-07-23**, was
  completely missing before this pass:
  - Redis-backed sliding-window rate limit, per tenant, configurable via
    `ProductConfig.automation_rate_limit_per_hour` (default 20/hour), fails
    open if Redis is down.
  - New `AutomationOptOut` collection + `opt_out_client`/`is_client_opted_out`,
    checked before starting a sequence and before every send; new endpoint
    `POST /api/v1/engine-room/automation/opt-out`. Every automated message now
    appends an opt-out footer (`ProductConfig.automation_opt_out_footer`).
  - WhatsApp's 24h customer-service window: checks conversation
    `last_activity_at` against `ProductConfig.automation_whatsapp_window_hours`
    (default 24) before sending over WhatsApp; falls back to the app channel
    if lapsed, rather than risk a free-form message outside the window.
  - Not built: randomized human-like send pacing/jitter within the allowed
    rate (volume is capped; timing within the window isn't staggered).

### 1.9 Product Configuration (Engine Room's own settings)
`models_mongo/product_config.py`, `services/product_config_service.py`,
`controllers/product_config_controller.py` — **new controller, built 2026-07-23**
(`/api/v1/engine-room/config[/{product_id}]`, full CRUD: `GET`/`POST`/`PUT`/`DELETE`)

- ✅ Data model already covered VAT/fee rates, negotiation stage count and
  discount validity, instalment maxima per order type, escalation
  contacts/timer, automation check interval, proactive outreach lead time,
  payment provider order, plus the three new H9 fields (rate limit, opt-out
  footer, WhatsApp window hours) and the new `negotiation_stage_templates`
  field (§1.2).
- ✅ **The service had zero call sites anywhere in the codebase before this
  pass** (the model existed, `ProductConfigService()` was never instantiated
  outside its own file). Now consumed by `automation_service.py` (rate
  limit/opt-out/WhatsApp window), `negotiation_service.py` (stage template
  overrides), and `engine_room_tasks.py`'s proactive-outreach job
  (`proactive_outreach_weeks_before`, pre-existing). A dedicated
  **product_id convention fix**: the earlier draft of this work read/wrote
  `ProductConfig` keyed by `(tenant_id, tenant_id)`; `dashboard_controller.py`'s
  existing `/settings` endpoint already hardcodes `product_id =
  "academic-support"` as the one Engine Room product per tenant, so every new
  call site now uses that same constant (`ProductConfigService.DEFAULT_PRODUCT_ID`)
  — otherwise settings saved from the Admin Panel's Settings page would
  silently never have applied to automation or negotiation.
- ✅ New endpoints: `GET/PUT /api/v1/engine-room/config/{product_id}/negotiation-stages`
  — list all 13 stages (structural info read-only, script text editable) and
  save per-stage overrides; empty string reverts a stage to its default.
  Extended to `POST/PUT/DELETE .../negotiation-stages/custom[/{stage_id}]` —
  admins can now add/delete extra stages appended *after* the fixed 13 (pure
  objection-handling rounds, never price-moving — see
  `SALES_BOT_IMPLEMENTATION.md`'s negotiation-stages note for why the fixed
  13 themselves aren't addable/deletable). Frontend: `NegotiationStages.tsx`.
- ✅ **Negotiation stage count + discount validity — wired 2026-07-23, was a
  real gap.** `start_negotiation` now reads `ProductConfig.negotiation_max_stages`
  as an upper bound on the ladder length (never below 13, the fixed floor;
  interacts with the custom-stage count above — e.g. 3 custom stages +
  a configured cap of 15 means only 2 of the 3 are reachable) and
  `ProductConfig.negotiation_discount_validity_hours` (default 24) is stored
  on each negotiation at start and used everywhere a discount's expiry is
  set, replacing a hardcoded `24` literal in `advance_negotiation`.
- ✅ **Per-order-type instalment maxima — wired 2026-07-23, partially (by
  design).** DBA month-wise and MBA month-wise now read
  `ProductConfig.instalment_dba_max_monthly`/`instalment_mba_max_monthly`
  (defaults 5/3) instead of hardcoded caps — these are the two the DSS script
  itself calls a "**maximum**." DBA chapter-wise ("**fixed** 4 instalments")
  and single-assignment ("50/50", definitionally 2) are *not* wired — the
  script's own wording marks them as structural, not a configurable cap, and
  their calculators are architecturally tied to that literal count (4
  chapters; a 50/50 halving). Their `ProductConfig` fields
  (`instalment_dba_chapter_wise`, `instalment_single_assignment`) exist but
  are intentionally unused.
- ✅ VAT/fee is correctly read from each `PricingRule`'s own rate (§1.3)
  rather than `ProductConfig`'s tenant-wide rate — a deliberate, more
  granular alternative, not a gap.

### 1.10 CRM Bridge
`services/crm_bridge_service.py`, `controllers/crm_controller.py`
(`/api/v1/engine-room/crm/*`)

- ✅ Client find/create, order create/read/update, lead status/comments,
  instalment schedule read/write, order deadline/grades/submission,
  team notifications, module schedule read.
- ✅ **Client tagging (university + degree) — fixed 2026-07-23.** Was calling
  the bridge method with kwargs that didn't match its real signature
  (`TypeError` on every call). Now correctly tags via `product_code` +
  `metadata`, and checks the response for an `error` key instead of treating
  any truthy dict as success.
- ✅ **Sales team notified on order creation — added 2026-07-23.** Was entirely
  missing; now fires a best-effort `TeamNotificationRequest` right after a
  successful CRM order creation.
- ✅ Local fallback client/order records when the real CRM is unreachable
  (durable, not in-memory — see §1.6).

### 1.11 Module Schedule
`services/module_schedule_service.py`

- ✅ Loads the full assignment schedule for a university+degree from CRM
  (`load_schedule_from_crm`).
- ✅ Exposes next-due assignment per client (`get_next_due_assignment`) —
  what a recurring client gets quoted immediately without asking.

### 1.12 Extra Engine Room surface (billing / enterprise / VA / health)
Not part of the DSS sales script but present and real:

- ✅ `billing.py` — agent pricing/revenue/earnings, credits, subscriptions
  (create/upgrade/cancel/verify), Stripe/Paddle webhooks, usage/LLM-cost
  analytics.
- ✅ `engine_room_billing_controller.py` — tenant onboarding, white-label,
  multi-agent assignment, marketplace add-ons, VIP queue.
- ✅ `engine_room_enterprise_controller.py` — lead scoring, A/B test variants,
  accounting invoice sync, LMS (Moodle) scraping, Instagram/SMS channel
  webhooks.
- ✅ `engine_room_health.py` — `/health` endpoint.
- ⚠️ `va_engine_controller.py` — **investigated 2026-07-23: this is a
  genuinely unfinished backend feature, not just a missing UI, and building
  a normal admin page for it would misrepresent it as working.** Concretely:
  `VAManualTriggerRequest`'s `access_token` has no real source —
  `va_engine_service.py::poll_ms_graph`/`poll_canvas_lms` call the real MS
  Graph/Canvas REST APIs but there is no OAuth flow or credential storage
  anywhere in this codebase to obtain a token from (the controller's own
  fallback is the literal string `"dummy_token"`); `poll_blackboard_lms` is
  an explicit stub (`return {"status": "scraping_queued"}`, does nothing);
  and `run_background_monitor` — the method that would make this an actual
  automated engine rather than a one-off manual call — is a bare `pass`, not
  wired into Celery Beat or anywhere else. **Added a page anyway,
  `VAEngine.tsx`, but scoped honestly as a manual diagnostic tool**: a form
  for client_id/action/access_token that calls the real `/trigger` endpoint
  and shows the raw response, with an explicit on-page warning about what
  does and doesn't actually work (Blackboard always returns the stub
  response; nothing runs automatically; a valid token must be supplied by
  hand each time). Turning this into a real feature needs OAuth/credential
  infrastructure (the same category of gap as D-6's deferred portal-credential
  decision) and a real Blackboard poller — out of scope for a "wire it up" pass.

---

## 2. Admin Panel (Module 3) — frontend/src + its proxy layer in backend/src

All pages below are routed in `App.tsx`, present in `DashboardLayout`'s nav
(except the intentionally-public auth/payment-redirect pages, reached via
direct link/redirect rather than the sidebar), and confirmed calling real,
non-stub backend endpoints.

| Page | Purpose | Backend |
|---|---|---|
| `Dashboard.tsx` | Home stats + recent activity | `dashboard_controller.py` |
| `Bots.tsx` | Create/edit/delete products ("bots") | proxies external Bot Engine via `ai_module_admin_controller.py` |
| `LLMConfigs.tsx` | LLM provider config CRUD + test connection + model list | same proxy |
| `QuestionBank.tsx` | Per-bot Question Bank scenario CRUD + reseed defaults | same proxy |
| `AiConversations.tsx` | Conversation list/detail/summary/memory/export/close/hand-over | same proxy |
| `Pricing.tsx` | Pricing rule view/upload | `pricing_controller.py` |
| `Instalments.tsx` | Instalment plan view | `instalment_controller.py` / `dashboard_controller.py` |
| `Negotiations.tsx` | Negotiation list + advance | `negotiation_controller.py` / `dashboard_controller.py` |
| `NegotiationStages.tsx` | Edit the 13 fixed stages' script text, add/delete custom stages appended after them | `product_config_controller.py` (new, 2026-07-23) |
| `VAEngine.tsx` | Manual diagnostic trigger for email/LMS polling — **not** a working automation, see §1.12 | `va_engine_controller.py` (new page, 2026-07-23) |
| `Payments.tsx` | Payment list + create link | `payment_controller.py` / `dashboard_controller.py` |
| `Automation.tsx` | Sequence/execution list, stop a run | `automation_controller.py` |
| `CRM.tsx` | Client list + per-client orders | `crm_controller.py` |
| `HumanRequired.tsx` | Active escalations, take-over / hand-over-to-bot | `escalation_controller.py` |
| `PendingRequests.tsx` | Approve/reject pending signups, add to workspace | `admin_accounts_controller.py` |
| `Settings.tsx` | Engine Room settings view/edit | `dashboard_controller.py` |
| `Login.tsx` / `Register.tsx` | Auth | `controllers/console/auth.py` (`/console/api/auth/*`) |
| `BotChat.tsx` | Live chat widget preview + history | streams from the external Bot Engine directly, history via `dashboard_controller.py` |
| `PaymentSuccess.tsx` / `PaymentFailed.tsx` / `PaymentRedirect.tsx` | Post-payment result pages | `payment_controller.py` (receipt) |

**Auth model:** JWT (`Authorization: Bearer <token>`) for everything except
the Bot-Engine hand-over proxy, which additionally uses a shared secret
(`AI_MODULE_API_KEY`, matching the external Bot Engine's own
`ENGINE_ROOM_API_KEY`) — confirmed in `services/ai_module_bridge_service.py`.

**Not yet exposed in the UI:** the automation opt-out endpoint (§1.8) and the
general `product_config_controller.py` CRUD's other fields (VAT/fee,
escalation contacts, instalment maxima, etc. — everything except negotiation
stage templates, which now has `NegotiationStages.tsx`) have no frontend page
calling them yet — API-only as of this pass. `Settings.tsx` covers a subset
of the same data through the older `/engine-room/settings` endpoint.

---

## 3. What's still genuinely open

None of these are among the 51 `SALES_BOT_IMPLEMENTATION.md` tasks confirmed
above (D4 aside) — they're either minor caveats on an already-done item, or a
feature outside the DSS script entirely. Pulled out here for visibility
rather than buried in §1's per-section notes:

- **Pricing catalogue not seeded (D4)** — a data/ops task, not code: the
  ~20-university acceptance list has no Excel uploaded yet. See
  `PRICING_EXCEL_TEMPLATE.md` for the exact format to use.
- No strict-ordering guarantee on concurrently-queued CRM order retries (§1.6).
- No human-like send pacing/jitter within the automation rate-limit window (§1.8).
- **`va_engine_controller.py` is a genuinely unfinished backend feature**
  (no OAuth/credential infrastructure, Blackboard polling is a stub, no
  automated scheduling) — a diagnostic-only admin page now exists
  (`VAEngine.tsx`) but does not make the underlying capability real; see §1.12.
- The mutual-silence (vs. simple no-activity) distinction on the 15-minute
  escalation timer is Bot-Engine-side and unverifiable from this repo (§1.7).

---

## 4. What changed in the 2026-07-23 session

For full citations see `SALES_BOT_IMPLEMENTATION.md`'s per-phase
`**Verified 2026-07-23:**` / `**Done 2026-07-23:**` notes and
`ARCHITECTURE.md`'s corrected §3.4 / §3.1a-7 / top status note.

**First pass — bugs fixed:**
- `client_identification_service.py::tag_client_to_university` — wrong keyword
  arguments to `CRMBridgeService.tag_client_to_product`, raised `TypeError` on
  every call.
- `negotiation_service.py::start_negotiation` — Leicester recurring clients'
  "last order price" logic existed in `pricing_service.py` but was never
  called.

**First pass — built new:**
- `controllers/product_config_controller.py` + `schemas/product_config.py` —
  full CRUD for Engine Room's own settings.
- `models_mongo/automation_opt_out.py` + automation rate limiting / opt-out /
  WhatsApp-window logic in `automation_service.py`.
- Hard instalment-deadline validation
  (`instalment_service.py::_validate_schedule_against_deadline`).
- Sales-team order-creation notification (`crm_bridge_service.py::create_order`).

**Second pass — bugs fixed:**
- `negotiation_service.py` — module-bundle stages 2+ priced off one arbitrary
  matched `PricingRule` instead of the module's own summed price points (M4/M5).
- `negotiation_service.py` — `first_discount`/`second_discount` misread as an
  absolute AED price instead of a percentage, undercharging every real
  discount stage (confirmed by the field's `ge=0, le=100` schema constraint,
  contradicting the code's own prior assumption).
- `models_mongo/pricing_rule.py` — `calculate_vat`/`calculate_transaction_fee`
  hardcoded `0.05`/`0.04` instead of reading the row's own `vat_rate`/
  `transaction_fee_rate` fields, making them silently unconfigurable.
- `engine_room_tasks.py` — both the proactive-outreach (G10) and
  support-milestone automation Celery jobs called a method
  (`AutomationService.trigger_automation`) that has never existed; every run
  raised `AttributeError`, caught and logged, with zero real effect. Neither
  feature had ever actually fired a single message.
- `automation_service.py`/`automation_controller.py` — a new order's automation
  trigger silently stopped *any* other active execution for the same
  conversation, so a second concurrent order's follow-up killed the first
  order's (G9). Now scoped per-order; a client reply still stops all of them.
- `schemas/automation.py` — the trigger-event validator rejected the two
  trigger events the system's own Celery tasks actually use
  (`proactive_sales`, `support_milestone_*`), making it impossible to ever
  create an admin-configured sequence for either (H7).
- Every new `ProductConfig` call site from the first pass used
  `(tenant_id, tenant_id)` as a guessed product_id key; corrected to match
  `dashboard_controller.py`'s existing `"academic-support"` convention so
  Admin-Panel-saved settings actually take effect.

**Second pass — built new:**
- Negotiation stage script text is now admin-editable per tenant
  (`ProductConfig.negotiation_stage_templates`,
  `GET/PUT /api/v1/engine-room/config/{product_id}/negotiation-stages`,
  `frontend/src/pages/NegotiationStages.tsx`, routed as **Negotiation Stages**
  in the sidebar). Pricing/stage logic stays code-defined.
- `PRICING_EXCEL_TEMPLATE.md` — the exact column/sheet format the upload
  parser accepts, written from the parser's own code rather than guessed,
  closing the D4 data gap's documentation side.

**Third pass — built new:**
- Custom negotiation stages: admins can add/delete extra stages appended
  after the fixed 13 (`ProductConfig.custom_negotiation_stages`,
  `POST/PUT/DELETE /api/v1/engine-room/config/{product_id}/negotiation-stages/custom[/{stage_id}]`).
  Always non-price-moving by construction; the fixed 13 stay fixed since
  they're the six-price-point pricing ladder, not just conversation script.
- Wired three more `ProductConfig` fields into runtime behavior:
  `negotiation_max_stages` (caps the ladder length, floored at 13),
  `negotiation_discount_validity_hours` (replaces a hardcoded `24` in
  `advance_negotiation`), and `instalment_dba_max_monthly`/
  `instalment_mba_max_monthly` (replace hardcoded `5`/`3` caps in
  `instalment_service.py`). Deliberately did *not* wire
  `instalment_dba_chapter_wise`/`instalment_single_assignment` — the DSS
  script calls those "fixed"/"50/50," not a configurable maximum, and their
  calculators are structurally tied to that literal count.
- `VAEngine.tsx` — a manual diagnostic trigger page for
  `va_engine_controller.py`, scoped honestly (on-page warning) rather than
  presented as a working automated feature, since the backend behind it has
  no OAuth/credential infrastructure, an explicitly stubbed Blackboard
  poller, and an unimplemented background monitor loop.

**Fourth pass — full 51-task re-verification against `SALES_BOT_IMPLEMENTATION.md`:**
- `pricing_service.py::get_price` — fixed C20 (mid-semester extras were
  always absorbed into the UOE semester package with no way to price a named
  extra task separately; now tries the per-task table first when a task name
  is given, falling back to the semester package only if that task isn't in
  the table).
- Corrected two stale doc entries that were actually already done:
  B9 (University of Leicester exception) is the same fix as E17, just
  described from the client-identification phase — never had its own
  checkbox flipped; N6's "still open" note referenced hardcoded VAT/negotiation/instalment
  constants that the third pass above had already fixed, just not reflected
  in N6's own text yet.
- With C20 fixed and B9/N6 corrected, all 50 Engine Room tasks + N6 are now
  ✅ in `SALES_BOT_IMPLEMENTATION.md`
