# STRUCTURE — AI Module ("Bot Engine")

Confidential — Internal Use Only
Corresponds to: `Sales_n_Support_BOT_-_REUSEABLE_AI_PART.zip`
Maps to Onboarding Guide: **Module 1 — Bot Engine** (conversation, memory, mimicry, voice, file reading, language)

---

## 0. What this ZIP actually is

This is **not** a purpose-built Sales/Support bot — or rather, wasn't, when this ZIP was
first delivered. It started as a slice of a generic, reusable multi-channel AI chatbot /
RAG engine (FastAPI + SQLAlchemy 2.0 async + Pydantic v2, backed by a vector store for RAG,
`apscheduler` for scheduling, `loguru` for logging), already solving ~60% of "Module 1"
generically (channel adapters, conversation/message storage, knowledge base + RAG,
skills/workflows, scheduling), and at that point knew **nothing** about orders, pricing,
negotiation, CRM, WhatsApp-specific business flows, or the Question Bank. Section 3 below
was written against that original gap and still accurately describes what was reusable
vs. new **as of the start of the build**. **As of Phase 9 (`PHASE_9_REPORT.md`), every one
of those gaps is closed**: order lookup, sales-mode negotiation relay, CRM reads/writes
(via `services/crm_client.py`), WhatsApp-specific dedupe/debounce/escalation, and the
Question Bank are all built and wired live into `bot/engine.py::process_message`. Treat
this file as the historical build reference (what was reusable, what had to be built, and
why) — `CLAUDE.md`'s Project status section and `PHASE_9_REPORT.md` are the current-state
source of truth.

Tech stack detected: **Python 3.11+, FastAPI, SQLAlchemy 2.0 (async, `Mapped[...]` style),
Pydantic v2 + pydantic-settings, httpx, apscheduler, loguru, python-jose (JWT), OpenAI SDK.**

**Status note (MongoDB cutover):** the tech-stack line above and Sections 1-2 below
describe the codebase **as delivered / as-built on MySQL + SQLAlchemy** — accurate
history, not current state. The storage layer has since been fully migrated to
**MongoDB Atlas via Motor + Beanie** (see `CLAUDE.md`'s migration notes): every
`models/*.py` SQLAlchemy class Section 2's table maps to now has a corresponding
Beanie document under `app/mongo/documents/` instead, `core/database.py`'s async
engine/session is unused by the running app (kept on disk only for
`scripts/migrate_mysql_to_mongo.py`'s one-time real-data migration reader),
`core/migrations.py`'s patch runner has no Mongo equivalent (Beanie creates
collections/indexes directly via `init_beanie()`), and every service/route in
Sections 1 and 3 that used to take a SQLAlchemy `db: AsyncSession` now talks to
Mongo directly with no such parameter. Table names below map 1:1 to Mongo
collection names (e.g. `conversations` table → `conversations` collection); field
names are unchanged except where explicitly noted in Section 2's own text (e.g.
`customer_id`→`product_id`, `visitor_id`→`client_id` are already covered inline
below since those renames happened before the Mongo cutover). Treat Sections 1-2 as
"what shape this started as and evolved into on the old stack," and `app/mongo/
documents/*.py`'s own docstrings as the current schema source of truth.

---

## 1. Full Folder Structure (as delivered)

```
ai_part/
├── api/                          # FastAPI routers (HTTP layer)
│   ├── agent.py                  # Agent/AI-config CRUD endpoints
│   ├── auth.py                   # Login/JWT/session endpoints
│   ├── channel.py                # Channel connect/config endpoints (WhatsApp, Telegram, etc.)
│   ├── chat.py                   # Chat/conversation endpoints (send message, get history)
│   ├── dashboard.py               # Basic usage/analytics endpoints
│   ├── health.py                  # Health check endpoint
│   ├── knowledge.py                # Knowledge base / document upload endpoints
│   ├── settings.py                 # Key-value settings endpoints
│   ├── skill.py / skill_schedule.py # "Skills" (tools/automations) + their schedules
│   ├── speech.py                    # Voice/STT endpoints
│   ├── uploads.py                   # File upload endpoint (images/docs)
│   ├── wechat_public.py              # WeChat-specific webhook verification
│   ├── widget.py                     # Embeddable web chat widget endpoints
│   ├── workflow.py                   # Multi-step "skill workflow" endpoints
│   └── workspace.py                   # Workspace/tenant-level endpoints
│
├── bot/                          # Core conversation/response engine — HEART OF THE BOT
│   ├── engine.py                 # Main orchestrator: receives message → builds prompt → calls LLM → returns reply
│   ├── handler.py                # Per-channel message handler glue
│   ├── auto_reply_rules.py       # Keyword/semantic auto-reply rule matching (⭐ reusable base for Question Bank intent matching)
│   ├── chat_extensions.py        # Extra behaviours layered onto core chat (hooks)
│   ns.py -> dsml_parser.py       # Parses a custom "DSML" scripting format for bot logic
│   ├── messages.py                # Message formatting/templating helpers
│   ├── patent_links.py / patent_search_followup.py  # Domain-specific (patent vertical) — NOT relevant, ignore/remove
│   ├── provider.py               # LLM provider abstraction (model selection)
│   ├── query_rewrite_chat.py     # Rewrites user query using conversation context before RAG/LLM call
│   ├── reply_persist.py          # Persists bot replies to DB
│   └── skill_context.py          # Injects skill/tool context into the prompt
│
├── channels/                     # Channel adapters — ⭐ DIRECTLY REUSABLE
│   ├── base_adapter.py           # Abstract adapter interface (send/receive contract)
│   ├── whatsapp_adapter.py       # ⭐ WhatsApp Cloud API adapter — core channel for this project
│   ├── telegram_adapter.py, slack_adapter.py, line_adapter.py, dingtalk_adapter.py, wechat_adapter.py
│
├── cli/                          # Command-line entry point (local dev/admin tasks)
│
├── core/
│   ├── config.py                 # Pydantic settings (env vars)
│   ├── database.py                # Async SQLAlchemy engine/session + declarative Base
│   ├── event_bus.py                # Internal pub/sub for decoupled events (⭐ good hook point for "mode switch" events)
│   ├── migrations.py                # Alembic-style migration runner helper
│   ├── security.py                  # JWT / password hashing helpers
│   └── skills_paths.py               # Resolves file paths for skill plugins
│
├── customer/
│   └── manager.py                 # CustomerConfig (= "product config" in our BRD) CRUD logic
│
├── data/                          # Sample workflow templates (patent-vertical demo data) — NOT relevant, ignore
│
├── knowledge/                     # RAG / knowledge base engine — ⭐ REUSABLE for "file reading" + FAQ grounding
│   ├── chunking.py, chunk_store.py, embedder.py, local_embedder.py
│   ├── milvus_client.py / milvus_runtime.py   # Vector DB client (Milvus) — swap for a lighter store if needed
│   ├── rag.py / rag_config.py / rerank.py / query_rewriter.py / bm25.py
│   └── importer.py                # Document ingestion pipeline
│
├── middleware/
│   ├── auth.py, maintenance.py, ratelimit.py
│
├── models/                        # SQLAlchemy ORM models = CURRENT DB SCHEMA (see Section 2)
│
├── services/                      # Business logic layer, one file per concern
│   ├── agent_service.py            # AI persona/config service
│   ├── auth_service.py
│   ├── channel_service.py           # Generic channel CRUD
│   ├── chat_service.py               # Conversation/message persistence + retrieval
│   ├── dashboard_service.py
│   ├── embedding_model_service.py / model_capabilities.py / model_catalog.py
│   ├── field_encryption.py           # ⭐ REUSABLE — encrypt-at-rest helper (use for CRM/portal credential fields)
│   ├── knowledge_service.py
│   ├── llm_credentials.py            # Per-tenant LLM API key storage (BYOK groundwork)
│   ├── maintenance_gate.py / subscription_gate.py  # Feature-flag style gates (⭐ pattern to reuse for our per-product feature flags)
│   ├── notification_service.py / notification_providers.py
│   ├── retrieval_log_service.py
│   ├── settings_service.py
│   ├── skill_service.py / skill_filter.py / skill_schedule_service.py
│   ├── sms/ (base.py, dev.py)
│   ├── stt_service.py                # ⭐ Voice-note transcription — reusable for "voice note transcription" requirement
│   ├── storage_service.py
│   ├── whatsapp_channel_service.py / telegram_channel_service.py / wechat_* / dingtalk_* / line_* / slack_channel_service.py
│   ├── widget_chat_service.py
│   └── workflow_service.py
│
├── websocket/
│   └── route.py                   # Live conversation feed over websocket (⭐ reusable for Admin Panel "live conversations" screen)
│
└── worker/
    ├── jobs.py                    # Background job definitions
    ├── main.py                    # Worker process entrypoint
    └── skill_scheduler.py          # Runs scheduled skills (⭐ base for "proactive outreach" / milestone-triggered messages)
```

**Added since the MongoDB cutover — not part of the original ZIP, not in the
tree above.** Sits alongside `models/` (which stayed on disk, unused by the
running app, only for `scripts/migrate_mysql_to_mongo.py`'s sake — see the
Status note above `models/`'s entry in the tree above). Every service/route
that used to take a SQLAlchemy `db: AsyncSession` now imports directly from
here instead:

```
├── mongo/
│   ├── client.py                  # Motor client + init_beanie()/close_mongo() — wired into app/main.py's startup lifespan
│   └── documents/                 # One Beanie Document class per collection — CURRENT DB SCHEMA (see Section 2)
│       ├── __init__.py             # DOCUMENT_MODELS — every model below MUST be listed here or it silently never gets a collection (same footgun models/__init__.py had on the old stack)
│       ├── base.py                 # Shared Document base
│       ├── user.py, ai_config.py, customer.py    # users / ai_configs / customer_configs + webhook_configs (CustomerConfig, WebhookConfig both live in customer.py)
│       ├── channel.py, channel_template.py         # channels / channel_templates
│       ├── conversation.py, message.py              # conversations / messages — see Section 2, TRD-mirror fields included
│       ├── conversation_summary.py                   # conversation_summaries
│       ├── knowledge.py                               # knowledge_bases / documents / document_chunks
│       ├── embedding_model.py                          # embedding_models
│       ├── skill.py, skill_schedule.py, workflow.py     # skills / skill_schedules / skill_workflow* / channel_workflow_bindings
│       ├── question_bank.py                              # question_bank_scenarios
│       ├── dedupe.py                                       # processed_message_ids
│       ├── unsupported_message.py                          # unsupported_message_log
│       ├── escalation_event.py                              # escalation_events
│       ├── portal_order.py                                   # portal_orders
│       ├── retrieval_log.py                                   # retrieval_logs
│       ├── setting.py                                          # settings
│       └── sms_send_log.py                                     # sms_send_logs
```

---

## 2. Existing Database Schema (as-built — 18 tables)

| Table | Owner concept | Key columns | Notes for this project |
|---|---|---|---|
| `users` | Platform user/tenant owner | id, email, hashed_password | Maps loosely to "client/tenant" — will be repurposed as the internal ops user, not the WhatsApp client |
| `ai_configs` | Persona settings | model, temperature, system_prompt | ⭐ Extend with our Persona Settings (agent name, tone, AI-identity script, emoji flag, out-of-context message) |
| `channels` | Channel connection | channel_type, config(JSON), enabled | ⭐ Reuse as-is for WhatsApp/App/Web Chat/Instagram toggle (Channel Settings in BRD) |
| `channel_templates` | Preset channel config bundles | — | Low relevance — can ignore |
| `customer_configs` | **= our "Product Config"** | skill_ids, knowledge_base_ids, welcome_message, plan, channel_category, usage_* | ⭐⭐ This is the closest existing analog to "one config row per product." Needs new columns: pricing_table_ref, currency, negotiation settings, payment method toggles, escalation keywords, feature flags — see Section 3 |
| `webhook_configs` | Outbound webhook subscriptions | url, events | Reusable for CRM-bound outbound events if needed |
| `conversations` | Chat thread | user_id, customer_id, visitor_id, status, order_id, negotiation_stage, last_quoted_price/at, payment_method, crm_client_id, pending_order_task, mode, client_id, product_id, started_at, last_activity_at, session_timeout, is_active | ⭐ Reuse — visitor_id doubles as WhatsApp phone number key. Every TRD §4.2.4 column name is now literally present: `order_id` (renamed from a first-draft `confirmed_order_id`), `mode` (renamed from `last_detected_mode`), and `client_id`/`product_id`/`started_at`/`last_activity_at`/`is_active` (auto-synced mirrors of `visitor_id`/`customer_id`/`created_at`/`last_seen_at`/`status` via a `before_insert`/`before_update` event listener in `models/conversation.py` — those canonical fields stay as the shared-platform names since they're used by every channel, not just Sales/Support). `session_timeout` is the one genuine (non-mirror) value: a per-conversation snapshot of `CustomerConfig.session_timeout_hours`, set at conversation creation. `payment_method` (`null` → `"pending"` → `"stripe"`/`"meezan"`), `crm_client_id` (Engine Room's CRM client id, distinct from the TRD-mirror `client_id` above which is just the phone number), and `pending_order_task` (what's being bought, captured from the price-query message) together drive the sales payment flow's final step — see `services/order_fulfillment_service.py` below. `mode`/`is_active` etc. are display/audit only — mode is still evaluated fresh every message |
| `messages` | Individual message | conversation_id, role, content, extra_data(JSON), message_type, language, message_id, sender, content_english | ⭐ Reuse — this **is** the "conversation memory" table required by BRD. Every TRD §4.2.4 column name is now literally present: `message_type`/`language`/`message_id` (message_id is the external channel message id, from WhatsApp's inbound id) plus `sender` and `content_english`, both auto-synced mirrors of `role`/`content` via the same event-listener pattern as `conversations` (`role`/`content` stay canonical — `role` because it's the shared-platform field, `content` because Phase 3's always-English design was confirmed explicitly rather than inverted; `content_english` is a literal duplicate of `content`, not a second, different-language value) |
| `knowledge_bases` / `documents` / `document_chunks` | RAG store | — | ⭐ Reuse for "file reading" + FAQ grounding, not required for Question Bank matching itself |
| `embedding_models` | Embedding model config | — | Reusable, HuggingFace free-tier embeddings can be registered here |
| `skills` / `skill_schedules` / `skill_schedule_runs` | Tool/automation registry + cron-like scheduling | — | ⭐ Reusable skeleton for "proactive outreach" and milestone-based triggers |
| `skill_workflows` / `skill_workflow_steps` / `skill_workflow_runs` / `skill_workflow_step_runs` / `skill_workflow_templates` / `skill_workflow_approvals` / `channel_workflow_bindings` | Multi-step automations | — | Overkill for Phase 1 — reuse only if time allows, otherwise a simpler automation table is faster to build (see Engine Room module, which already has `followup_configs`/`followup_history`/`followup_items`) |
| `portal_orders` | **SaaS billing order for buying a channel template** | amount_cents, status, payment_method | ⚠️ NOT the same as a CRM "order." Do not confuse — rename/ignore, build a real `orders` reference table instead (owned by Engine Room via CRM, cached here only if the bot needs local lookup) |
| `retrieval_logs` | RAG query logs | — | Keep for debugging |
| `settings` | Global key-value settings | key, value, category | Reusable for platform-wide flags |
| `sms_send_logs` | SMS send audit | — | Low relevance unless SMS channel added in Phase 3 |

---

## 3. What Must Be Added (net-new for this project)

These do not exist anywhere in the reusable code and are **your team's real Phase-1 build**:

### 3.1 New/extended tables (all scoped `product_id` → `customer_configs.id`)
- `product_config_extensions` (or extend `customer_configs` directly):
  persona (agent_name, business_name, tone, response_style, ai_identity_script, out_of_context_message, emoji_enabled),
  language_setting, session_timeout_hours, debounce_window_seconds, memory_window_n, price_validity_hours
- `question_bank_scenarios`: product_id, trigger_description, bot_response, action_type (enum: crm_read_respond / crm_action_required / escalate_to_team_lead / trigger_sales_bot / response_only — exact values per `services/question_bank_service.py`; TRD §4.8.2 names this field `system_action` with different enum spelling — kept as-is, confirmed with the user, since 40 seeded scenarios and three phases of tests already depend on the current names), confidence_threshold override, active, order_id_required (TRD compliance pass, default true — matches every seeded scenario's actual behavior; not yet wired into the order-gating sequence, see CLAUDE.md)
- `mode_detection_log` (optional, for tuning): message_id, detected_mode (sales/support), confidence
- `conversation_summaries`: conversation_id, summary, covers_up_to_message_id, generated_at — powers "Conversation Memory Management" (only last N raw messages sent to LLM + summary of the rest). `summary`/`generated_at` (TRD compliance pass) renamed from a first-draft `summary_text`/reused `updated_at` for exact TRD field-name parity
- `processed_message_ids`: message_id (unique — TRD compliance pass, renamed from a first-draft `whatsapp_message_id`; dedup was never actually WhatsApp-specific), processed_at, expires_at (TTL 24h — the TTL itself was already enforced by computing `processed_at + 24h` at query time, this column is a stored copy for a future cleanup sweep/Admin Panel view)
- `unsupported_message_log`: conversation_id, message_type, raw_payload — "Unsupported Message Types" standard
- `escalation_events` (bot-side mirror; Engine Room/CRM owns the source of truth): conversation_id, reason, escalated_at, released_at, auto_released(bool)

### 3.2 New services/modules
- `services/mode_detector.py` — sales vs. support mode detection (active order lookup via Engine Room API, Order ID regex, keyword list from `question_bank_scenarios`)
- `services/order_identifier.py` — calls Engine Room's CRM-bridge API to fetch a client's active orders and disambiguate when there are multiple
- `services/question_bank_service.py` — intent matching against `question_bank_scenarios` using the LLM (reuse `bot/auto_reply_rules.py` pattern), confidence threshold check, fallback to "unanswered question" flow
- `services/mimicry_service.py` — typing-indicator delay + adaptive response speed (net new — not present anywhere in either zip)
- `services/language_detector.py` — Arabic/English/mixed detection (net new; `stt_service.py`/LLM can be reused for detection, but no dedicated module exists yet)
- `services/dedupe_service.py` — message-ID dedupe using `processed_message_ids`
- `services/crm_client.py` — thin HTTP client wrapping the CI3 connector endpoints defined in the API Spec (talks to Engine Room or directly to CI3 per the Integration Lead's decision). As of the TRD compliance pass this covers every §7.1 row including `get_negotiation_state`/`create_payment_link`/`get_payment_status`; `create_payment_link` now takes a `payment_method` (`"stripe"`/`"meezan"`) argument too — see `services/negotiation_service.py` below and CLAUDE.md for the full quote→negotiate→gateway-choice→link flow that calls it
- `services/response_chunking.py` — TRD compliance pass, net new: splits a long reply into several smaller sequential WhatsApp messages (`CustomerConfig.chunk_size`, TRD §4.1.2/§4.3.2) instead of one long block
- `services/llm_recovery_service.py` — TRD compliance pass, net new: background retry loop (~3 minutes, TRD §4.9.2) for a persistently-unavailable LLM provider, extending `bot/engine.py`'s own fast synchronous retry (~15s) without blocking the client-facing reply on a literal 3-minute wait
- `services/negotiation_service.py` — extended for the demo/sales flow: `detect_price_query`/`detect_price_agreement`/`detect_payment_method` (pure keyword detectors) and `compute_total_price` (a demo-only formula over Engine Room's quote fields) drive `support_pipeline._route_sales`'s full "how much? → (too expensive → negotiate)? → agree → which gateway, Stripe or Meezan? → full or instalment? → payment link(s)" loop against `crm_client.py`'s `get_pricing_quote`/`advance_negotiation`/`create_payment_link`/`create_instalment_plan`. `Conversation.payment_method` tracks the gateway ask→select state (`None` → not yet agreed, `"pending"` → gateway asked, `"stripe"`/`"meezan"` → chosen); `Conversation.payment_plan` (new column) tracks the follow-up full-vs-instalment ask→select state the same way (`None` → gateway not yet chosen, `"pending"` → plan asked, `"full"`/`"instalment"` → chosen + link(s) generated). `detect_payment_plan_choice` (pure keyword detector) and `build_instalment_schedule` (an even-split demo convention, same caveat as `compute_total_price`'s own docstring) back the instalment branch — wires up `POST /instalments/create` (ARCHITECTURE.md §3.1), which `crm_client.py`/the mock already implemented but nothing called until now
- `services/order_fulfillment_service.py` — net new: closes the loop the payment-link flow above leaves open. `confirm_payment_and_create_order` (called from the new `POST /api/bot/payment/confirmed` endpoint, Engine Room → Bot Engine) registers the CRM client first if `Conversation.crm_client_id` isn't already known (a brand-new sales enquiry that went straight to a quote), then calls `crm_client.create_order` with the cached quote/task (via the shared `negotiation_service.effective_total`, not the plain opening quote — see CLAUDE.md's stage-machine section for the pricing bug this closed), and persists the resulting `order_id` back onto the conversation — the same `Conversation.order_id`/`confirmed_order_snapshot` fields support-mode order identification already uses. It also now sends the client a real payment-confirmation message and delivers app credentials (Onboarding Guide §19.5) — previously missing entirely on this path.

**Sales flow logic fix (see CLAUDE.md's "Sales conversation flow: explicit
stage machine" section for full detail)**: `_route_sales` above is now
structured around an explicit S0-S9 stage sequence rather than the flat
detector chain the two paragraphs above still describe in outline. Two
genuinely new pieces beyond what's described above: (1) a hard gate
requiring `Conversation.confirmed_deadline` before any price is quoted
(new `negotiation_service.detect_explicit_deadline`, reusing the pre-
existing `pending_deadline_clarification` mechanism); (2) an unpriceable
task (`GET /pricing/quote` erroring, or returning the mock's own
`"fallback": true` band) escalates via the existing hand-over sequence
instead of quoting, gated by new `CustomerConfig.escalate_on_unpriceable_
quote` (default `True`). The previous "any reply after a proceed offer
counts as agreement" fallback described implicitly above is gone —
replaced by `negotiation_service.classify_sales_reply_intent`, a
constrained-enum LLM classifier used only once every deterministic
detector has already missed, mirroring `question_bank_service.
default_intent_match`'s "LLM classifies, code decides" split.

### 3.3 Integration touch points — **done as of Phase 9**
- ~~`bot/engine.py` must be extended to: (1) run mode detection before generating a reply, (2) route to Question Bank service in support mode, (3) route to Engine Room's negotiation/pricing service in sales mode, (4) never let the LLM freelance an answer outside the Question Bank in support mode.~~
  Built as `services/support_pipeline.py::route_message()`, called from `bot/engine.py::process_message` right after auto-reply matching and before any LLM call. A forced verbatim reply (Question Bank match, order-ID prompt, negotiation script, escalation holding message) short-circuits the LLM branch entirely and falls into the existing persistence code — see `PHASE_9_REPORT.md` §5 for the exact insertion strategy. General sales conversation (pitching, greeting) is the one case deliberately left LLM-driven, matching `ARCHITECTURE.md` §2's diagram.
- ~~`channels/whatsapp_adapter.py` needs the dedupe + rate-limit/debounce logic wired in before messages reach `bot/engine.py`.~~
  Built in Phase 2 (`services/dedupe_service.py`, `services/debounce_service.py`, wired into `services/whatsapp_channel_service.py::handle_whatsapp_webhook`) — predates Phase 9, listed here for completeness since this bullet was the other half of the original "integration touch points" pair.

---

## 4. What Should Be Removed/Ignored (dead weight, do not waste time on it)
`bot/patent_links.py`, `bot/patent_search_followup.py`, `data/patent_workflow_showcase.py`,
`data/workflow_templates.py`, `api/wechat_public.py` (unless WeChat is ever in scope),
`channels/dingtalk_adapter.py`, `channels/line_adapter.py`, `channels/slack_adapter.py` (keep only if useful as a reference implementation for adapter pattern — not needed for Phase 1 channels which are WhatsApp + Mobile App + Web Chat).
