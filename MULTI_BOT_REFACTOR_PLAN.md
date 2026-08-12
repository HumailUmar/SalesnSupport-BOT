# Multi-Bot Refactor Plan

## Goal

Turn this from "one tenant workspace = one bot's worth of settings" into a real
multi-bot SaaS: a tenant can create multiple independent bots. Each bot has its
own persona/LLM config, negotiation stages, question bank, instalment settings,
payment settings, pricing rules, CRM clients, automation config, and
conversations — fully isolated from every other bot, including the tenant's
existing data (which becomes "Bot #1: Sales Bot").

Frontend becomes:
- **`/bots`** — landing page listing all bots for the tenant + "Create Bot" button.
- **`/bots/:botId/*`** — a bot workspace: same sidebar pages as today (Dashboard,
  Pricing, Negotiations, Negotiation Stages, Payments, Instalments, Automation,
  CRM, Human Required, Question Bank, LLM Config/Persona, AI Conversations,
  VA Engine, Settings), all scoped to that one bot, plus a persistent
  test-chat panel on the right so you can message the bot while configuring it.
- Creating a new bot starts with an empty persona form; every other page
  (negotiation stages, question bank, pricing, etc.) starts empty until filled in.

## Architecture findings (why this isn't a small change)

- There is **no existing native "Bot" entity**. `Bots.tsx` today manages
  `CustomerConfig` records that live entirely in a separate external service
  ("AI_module"), reached only via server-side proxy
  (`ai_module_admin_service.py`). That's where persona, LLM config, and
  question-bank *scenario content* live.
- This backend's own data (pricing rules, negotiation state, instalment
  plans, payments, CRM fallback cache, automation sequences) is scoped only
  by `tenant_id` — flat, one workspace per tenant.
- `ProductConfig` (currency/VAT/negotiation-stage-templates/instalment
  maxima/automation config/etc.) is *already* dual-scoped by
  `(tenant_id, product_id)`, but every caller in the codebase hardcodes
  `product_id = "academic-support"` (`ProductConfigService.DEFAULT_PRODUCT_ID`).
  This is the closest existing thing to "one bot's settings" and becomes the
  seed for the new `Bot` entity.
- **Decision:** introduce a native `Bot` Mongo document. `Bot.id` becomes the
  single `bot_id` used everywhere: as `ProductConfig.product_id`, as a new
  `bot_id` field added to PricingRule/NegotiationState/InstalmentPlan/Payment/
  LocalCrmClient/LocalCrmOrder/AutomationSequence/AutomationExecution/
  AutomationOptOut, and reusing the `product_id` field that `Conversation`
  and `EscalationEvent` already have. `Bot.ai_customer_config_id` links to the
  external AI_module `CustomerConfig` that owns persona/LLM config/question-bank
  content for that bot (created/linked from the bot workspace's Persona tab).
- Existing tenant data migrates to a new "Sales Bot" (`Bot #1`) per tenant:
  mint a new `Bot.id`, rewrite the existing `ProductConfig` row's `product_id`
  to that id, backfill the new `bot_id` field onto every existing
  tenant-scoped row in the models above.

## Phases

### Phase 0 — Backend foundation
- [x] `backend/src/models_mongo/bot.py` — new `Bot` document (tenant_id, name,
      status, ai_customer_config_id, timestamps)
- [x] `backend/src/services/bot_service.py` — create/list/get/update/delete,
      with tenant-ownership checks
- [x] `backend/src/controllers/bot_controller.py` — `GET/POST /bots`,
      `GET/PATCH/DELETE /bots/{bot_id}`
- [x] Register router in `router_registry.py` + model in
      `models_mongo/__init__.py` — verified end-to-end (create/list/get/patch/delete)
      against the running dev server

### Phase 1 — Data model: add `bot_id` to every scoped collection
- [x] `PricingRule` — add `bot_id`
- [x] `NegotiationState` — add `bot_id`
- [x] `InstalmentPlan` — add `bot_id`
- [x] `Payment` — add `bot_id`
- [x] `LocalCrmClient`, `LocalCrmOrder` — add `bot_id`
- [x] `AutomationSequence`, `AutomationExecution`, `AutomationOptOut` — add `bot_id`
- [x] Add compound indexes `(tenant_id, bot_id)` where missing. NOTE:
      `AutomationOptOut`'s unique index was renamed
      `unique_tenant_client` -> `unique_tenant_bot_client` with a new field
      list; the OLD index is NOT auto-dropped by Beanie, so the Phase 3
      migration script must explicitly drop it or the old
      (tenant_id, client_id) uniqueness stays silently enforced.
      Verified: backend boots clean, no index-conflict errors.

### Phase 2 — Thread `bot_id` through backend services/controllers
- [x] Design decision: `bot_id` is an **optional** query param
      (`src/middleware/bot_context.py::get_verified_bot_id`), not required.
      Some callers of these Engine Room APIs (the external AI_module service
      driving live customer conversations) predate the multi-bot concept and
      may not send it yet — omitting it means "no bot filter" (matches every
      bot under the tenant), identical to today's behavior for a tenant with
      only its one migrated bot. Passing it is required for real per-bot
      isolation once a tenant has more than one bot; the admin dashboard
      always sends it. When given, it's verified against `BotService.get_bot`
      (404 if it doesn't belong to the tenant — same as a nonexistent id, no
      enumeration signal).
- [x] `pricing_service.py` / `pricing_controller.py` — calculate, bundle,
      upload, rules CRUD all bot_id-aware
- [x] `negotiation_service.py` / `negotiation_controller.py` — replaced
      `DEFAULT_PRODUCT_ID` with real `bot_id` (falls back to the constant
      when absent) in start_negotiation, custom stages, stage templates
- [x] `instalment_service.py` / `instalment_controller.py` — calculate,
      create, urgent-deadline gate all bot_id-aware
- [x] `payment_controller.py` / `stripe_service.py` / `meezan_service.py` /
      `payment_service.py` — create-link path tags bot_id
- [x] `crm_bridge_service.py` / `crm_controller.py` — scoped to the local
      fallback-cache operations (find/create client, create order) since the
      real CRM is an external CodeIgniter system outside this repo's control;
      read-by-known-id operations (grades, deadline, feedback, etc.) don't
      need it
- [x] `automation_service.py` / `automation_controller.py` — trigger,
      sequence create/list, opt-out all bot_id-aware
- [x] `dashboard_controller.py` — stats, recent-activity, settings
      (get/put), negotiation/payments/instalments/automation-sequences/
      automation-executions/crm-clients list endpoints all bot_id-aware
- [x] `product_config_service.py` callers — all fixed (grepped for
      remaining `DEFAULT_PRODUCT_ID`/`academic-support` hardcodes, none left
      unaddressed)
- [ ] `escalation_controller.py` / `escalation_service.py` — **deferred**,
      lower priority than the frontend rebuild; `EscalationEvent` already has
      a `product_id` field ready to reuse as `bot_id` when this is picked up
- [x] Verified end-to-end against the dev DB: created a second bot, added a
      pricing rule scoped to it, confirmed Bot 1's list doesn't show it and
      vice versa; confirmed omitting `bot_id` returns the full legacy
      tenant-wide view; confirmed a bogus `bot_id` 404s; confirmed
      Settings isolation (Bot 1 shows its saved config, Bot 2 shows defaults)

### Phase 3 — Migration script
- [x] `backend/migrate_to_multi_bot.py`: for each tenant, create "Sales Bot"
      (idempotent -- finds existing by tenant+name), repoint
      `ProductConfig.product_id`, backfill `bot_id` on all rows from Phase 1,
      drop the stale `AutomationOptOut` unique index. Run against the dev DB:
      migrated the real tenant's 237 pricing rules, 138 negotiation states,
      33 instalment plans, 153 payments, 38 CRM clients, 112 CRM orders, 6
      automation sequences, 11 automation executions into one new Sales Bot.
      Re-run verified idempotent (zero duplicate work second time).

### Phase 4 — Frontend: Bot list + Create Bot
- [x] `frontend/src/pages/BotsList.tsx` — landing page, grid of bots + "Create Bot"
- [x] Create-bot flow: name-only (starts DRAFT, empty everywhere — persona is
      filled in from inside the workspace's Persona tab, not at creation time,
      matching "for new bot first all settings should be entered... until
      user enters then")
- [x] Route `/bots` as the new landing page (catch-all `*` also redirects here)

### Phase 5 — Frontend: Bot workspace shell
- [x] `frontend/src/components/Layout/BotWorkspaceLayout.tsx` — sidebar +
      persistent test-chat panel (collapsible), reading `:botId` from the route,
      fetches the bot for its name/status header
- [x] Nested routes `/bots/:botId/*`: Dashboard (index), Persona, Pricing,
      Negotiations, Negotiation Stages, Question Bank, Payments, Instalments,
      Automation, CRM, AI Conversations, VA Engine, Human Required,
      LLM Configs, Settings
- [x] Every native Engine Room page (Dashboard, Pricing, Negotiations,
      Negotiation Stages, Payments, Instalments, Automation, CRM, Settings)
      reads `botId` via `useParams` and passes `?bot_id=` on its API calls
- [x] `NegotiationStages.tsx`'s hardcoded `PRODUCT_ID = 'academic-support'`
      replaced with the route's real `botId`
- [x] `QuestionBank.tsx` adapted: its `:botId` used to mean the AI_module
      CustomerConfig id directly; now the route's `:botId` is the native bot,
      resolved to that bot's `ai_customer_config_id` before any AI_module
      call, with a "set up persona first" empty state when unlinked
- [x] Bot context (name/status) shown in workspace sidebar header
- [ ] **Not done**: `VAEngine.tsx`, `AiConversations.tsx`, `LLMConfigs.tsx`
      still call their endpoints without bot scoping (VA Engine's backend
      route was out of Phase 2's scope; AI Conversations' list endpoint has no
      product/bot filter param today; LLM Configs is a shared tenant-wide
      library, not per-bot, by design) — functionally unchanged from before
      this refactor, just now reachable from inside the bot workspace
- [x] Type collision caught and fixed: a pre-existing `Bot` type already meant
      "AI_module CustomerConfig" — the new native entity is `EngineBot` instead
- [x] Verified: `tsc --noEmit` clean, full `npm run build` succeeds

### Phase 6 — Test-chat side panel
- [x] `frontend/src/components/Layout/TestChatPanel.tsx` — adapted from
      `BotChat.tsx`'s SSE streaming logic into a slim persistent panel, wired
      to the current bot's `ai_customer_config_id`; shows a "set up a persona"
      prompt linking to the Persona tab when the bot has none linked yet

### Phase 7 — Cleanup & verification
- [x] Old flat global routes removed from `App.tsx` entirely — replaced by
      `/bots` (landing) and `/bots/:botId/*` (workspace). `/pending-requests`
      kept as a standalone platform-admin route outside any bot's workspace.
- [x] Deleted the now-fully-superseded files: `DashboardLayout.tsx` (replaced
      by `BotWorkspaceLayout.tsx`), `Bots.tsx` (the old AI_module
      CustomerConfig list — superseded by native `BotsList.tsx` + the
      per-bot `Persona.tsx` tab), `BotChat.tsx` (the old full-page tester —
      superseded by the persistent `TestChatPanel.tsx`). Verified no other
      file imports any of them, then confirmed `tsc --noEmit` still clean
      after removal.
- [x] Verified data isolation end-to-end against the dev DB (backend): created
      a second bot, added a pricing rule scoped only to it, confirmed Bot 1's
      list doesn't show it and vice versa; confirmed a brand-new bot's
      `/settings` returns defaults (not Bot 1's saved config); confirmed a
      bogus `bot_id` 404s. **Not independently re-verified through an actual
      browser session** — no browser-automation tool was available in this
      environment; verification here is `tsc --noEmit` + `npm run build`
      (both clean) plus the backend API tests above, not a live click-through.
- [ ] `RUN.md` not updated — the run commands themselves (backend/frontend
      startup) are unchanged by this refactor, nothing to update there.

### Known gaps / follow-ups (not done in this pass)
- `escalation_controller.py` / `escalation_service.py` (Human Required page)
  not bot-scoped yet — `EscalationEvent` already has a `product_id` field
  ready to reuse as `bot_id` when picked up.
- `VAEngine.tsx`, `AiConversations.tsx`, `LLMConfigs.tsx` are reachable from
  the bot workspace but not actually bot-scoped server-side yet (VA Engine's
  route wasn't in Phase 2's scope; AI Conversations' list endpoint has no
  product/bot filter today; LLM Configs is intentionally a shared tenant-wide
  library rather than per-bot).
- Live customer conversations are driven by the external AI_module service,
  which this repo doesn't control. Engine Room's `bot_id` query param is
  optional specifically so AI_module's existing calls (which don't send it
  yet) keep working unchanged — but that also means a *second* bot's live
  conversations won't get real pricing/negotiation isolation until AI_module
  itself is updated to pass `bot_id`. Everything reachable from the admin
  dashboard is fully isolated today; the external live-chat path is not, for
  any bot beyond the first.
- No browser-based click-through test was performed (tool unavailable this
  session) — recommend a manual pass through `/bots` → create a bot → fill in
  persona → test chat → each sidebar page before treating this as fully done.

---
Progress is tracked by checking off boxes above as each task completes.
