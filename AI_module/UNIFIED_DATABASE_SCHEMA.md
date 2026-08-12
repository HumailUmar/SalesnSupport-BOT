# Unified Database Schema — Backend + AI Engine Module → MongoDB Atlas

**Purpose:** this is the single, authoritative target schema for the shared MongoDB Atlas database that both the Backend service (currently PostgreSQL) and the AI Engine module (currently MySQL) will migrate onto. It merges [`backend/DATABASE_SCHEMA.md`](backend/DATABASE_SCHEMA.md) (137 tables) and [`DATABASE_SCHEMA_AI.md`](DATABASE_SCHEMA_AI.md) (31 tables) into **163 collections**, resolving every table-name collision between the two source schemas.

- **Target:** MongoDB Atlas, one database, shared by both services
- **Sources:** Backend PostgreSQL schema (SQLAlchemy 2.0, `backend/src/models/*.py`, 137 tables) + AI Engine MySQL schema (SQLAlchemy 2.0 async, `app/models/*.py`, 31 tables)
- **Collisions found and resolved:** 5 (`conversations`, `messages`, `documents`, `knowledge_bases`, and `document_segments`/`document_chunks` folded together) — see [Unified Collections](#unified-collections-hard-conflicts--resolved)
- **Concept-level overlaps deliberately left unmerged:** 5 pairs — see [Flagged Overlaps](#flagged-overlaps--not-auto-merged)
- **Generated:** 2026-07-14

## How conflicts were resolved

Two different kinds of "conflict" showed up comparing the schemas, and they're handled differently on purpose:

1. **Hard conflicts (name collisions).** Both schemas defined a table with the exact same name (`conversations`, `messages`, `documents`, `knowledge_bases`) representing genuinely the same real-world entity — the same chat session, the same message, the same document. MongoDB cannot have two different collections named `conversations`, so these **had to** be merged into one canonical shape. Each merge below is a field-by-field reconciliation: every field from both sources is accounted for, renamed where the two sides disagreed on naming, and enum/status values are unioned rather than one side's values winning arbitrarily. `document_segments` (Backend) and `document_chunks` (AI) don't share a name but are direct children of the now-merged `documents` collection, so they were folded together too — leaving them split by origin system would have undermined the point of unifying `documents` at all.
2. **Soft overlaps (different names, similar concepts).** Some tables clearly do similar jobs under different names (`accounts` vs `users`, `agents` vs `customer_configs`, `platform_settings` vs `settings`) but MongoDB doesn't force a resolution — two differently-named collections can coexist without conflict. Merging these would be a real product decision (which side is authoritative, what breaks in either service's application code) that this document doesn't have enough information to make unilaterally. They're listed in [Flagged Overlaps](#flagged-overlaps--not-auto-merged) for both teams to decide on deliberately, not silently merged or silently ignored.

Everything else — 132 Backend-only tables and 26 AI-only tables — had no name collision at all and is carried forward as its own collection, unchanged in shape, owned by whichever service originally defined it.

## ID and reference strategy

Both source schemas already use client-generated **UUID v4 strings** as primary keys (Postgres native `UUID`, MySQL `String(36)`) rather than database auto-increment integers — this is what makes a clean migration possible. **Recommendation: keep the UUID string as MongoDB's `_id` field everywhere.** This means every foreign-key value in both existing databases is already valid in the unified schema without remapping — a `agent_id` or `conversation_id` string found in either source database today will still correctly point at the right document after migration.

**Exceptions needing conversion:** a number of Backend tables override the UUID PK with an `Integer` autoincrement id (`knowledge_bases`, `data_sources`, `data_source_documents`, `data_source_sync_jobs`, `kb_sync_cursors`, `kb_entities`, `kb_relationships`, `agent_knowledge_bases`, `agent_mcp_servers`, `oauth_apps`), and AI's `sms_send_logs` does too. These need a real UUID generated and every referencing column remapped during migration — this is the one place the migration script can't just copy IDs across as-is.

**Referential integrity:** MongoDB does not enforce foreign keys. Every `*_id` reference field in this document is a plain string, not an enforced constraint — this matches how a meaningful minority of tables in both source schemas were *already* built (several Backend tables like `agent_tool_call_logs`, `llm_token_usage`, `agent_a2a_tasks` intentionally have no FK constraint so records survive parent deletion; AI's `portal_orders`, `retrieval_logs`, `sms_send_logs` are similarly FK-free by design). Application code (or MongoDB Atlas Triggers, as a closer analog to a database-level `ON DELETE CASCADE`) now has to do this work uniformly, not just for the previously-FK-free tables.

## Encryption at rest

A number of Backend columns store Fernet-encrypted values, decrypted only through a Python property (`MCPServer.auth_config`, `PhoneProviderCredential.credentials_encrypted`, `OktaTenant.client_secret`, `UserOAuthToken.access_token`/`refresh_token`, `DatabaseConnection.connection_params`, `PlatformSettings.stripe_secret_key`, `AgentWidget.api_key`, and others — see the full Backend section below for the complete list). These cannot be copied as raw bytes into Mongo and read by a different service without sharing Backend's encryption key — each needs an explicit decrypt-then-re-encrypt step during migration, or a shared secrets-management approach going forward if AI Engine needs to read any of them.

## Timestamp consistency

A meaningful number of tables in **both** source schemas use naive (non-timezone) `DateTime` columns instead of timezone-aware ones — this was already flagged as an internal Backend inconsistency (`AutomationSequence`, `Payment`, `NegotiationState`, bot-conversation tables, etc.) and AI's schema is consistently timezone-aware per its own documentation (*"All `datetime` columns are timezone-aware"*) with one stated exception (`sms_send_logs.created_at` has no default, caller must set explicitly). **Recommendation: store all timestamps in Mongo as UTC `Date` values uniformly** — this is a good opportunity to eliminate the naive/aware inconsistency permanently, since Mongo's `Date` type has no separate "naive" mode to accidentally fall back into.

---

## Unified Table Index (163 collections)

- `account_providers` — Backend
- `accounts` — Backend
- `activity_logs` — Backend
- `agent_a2a_tasks` — Backend
- `agent_api_keys` — Backend
- `agent_api_usages` — Backend
- `agent_approval_requests` — Backend
- `agent_computes` — Backend
- `agent_context_files` — Backend
- `agent_discount_codes` — Backend
- `agent_domains` — Backend
- `agent_knowledge_bases` — Backend
- `agent_lens_alerts` — Backend
- `agent_llm_configs` — Backend
- `agent_mcp_servers` — Backend
- `agent_output_configs` — Backend
- `agent_output_deliveries` — Backend
- `agent_pricing` — Backend
- `agent_public_profiles` — Backend
- `agent_ratings` — Backend
- `agent_revenue` — Backend
- `agent_roles` — Backend
- `agent_sub_agents` — Backend
- `agent_subscriptions` — Backend
- `agent_templates` — Backend
- `agent_tool_call_logs` — Backend
- `agent_tools` — Backend
- `agent_user_subscriptions` — Backend
- `agent_users` — Backend
- `agent_versions` — Backend
- `agent_webhook_events` — Backend
- `agent_webhooks` — Backend
- `agent_widgets` — Backend
- `agents` — Backend
- `ai_configs` — AI Engine
- `analysis_jobs` — Backend
- `app_reviews` — Backend
- `app_store_sources` — Backend
- `apps` — Backend
- `automation_executions` — Backend
- `automation_sequences` — Backend
- `automation_steps` — Backend
- `brain_domains` — Backend
- `channel_templates` — AI Engine
- `channel_workflow_bindings` — AI Engine
- `channels` — AI Engine
- `charts` — Backend
- `client_module_schedules` — Backend
- `conversation_shares` — Backend
- `conversation_summaries` — AI Engine
- `conversations` — **UNIFIED** (Backend + AI Engine)
- `creator_profiles` — Backend
- `credit_balances` — Backend
- `credit_topups` — Backend
- `credit_transactions` — Backend
- `custom_tools` — Backend
- `customer_configs` — AI Engine
- `daily_digests` — Backend
- `data_source_documents` — Backend
- `data_source_sync_jobs` — Backend
- `data_sources` — Backend
- `database_connections` — Backend
- `datasets` — Backend
- `debate_sessions` — Backend
- `diagrams` — Backend
- `document_chunks` — **UNIFIED** (Backend `document_segments` + AI Engine `document_chunks`)
- `documents` — **UNIFIED** (Backend + AI Engine)
- `email_templates` — Backend
- `embedding_models` — AI Engine
- `erasure_requests` — Backend
- `escalation_events` — AI Engine
- `followup_configs` — Backend
- `followup_history` — Backend
- `followup_items` — Backend
- `ghostwriter_drafts` — Backend
- `human_contacts` — Backend
- `human_escalations` — Backend
- `instalment_plans` — Backend
- `instalment_schedules` — Backend
- `integration_configs` — Backend
- `kb_entities` — Backend
- `kb_relationships` — Backend
- `kb_sync_cursors` — Backend
- `knowledge_bases` — **UNIFIED** (Backend + AI Engine)
- `llm_token_usages` — Backend
- `load_tests` — Backend
- `mcp_servers` — Backend
- `messages` — **UNIFIED** (Backend + AI Engine)
- `monitoring_integrations` — Backend
- `negotiation_states` — Backend
- `oauth_apps` — Backend
- `okta_tenants` — Backend
- `payments` — Backend
- `permissions` — Backend
- `phone_calls` — Backend
- `phone_numbers` — Backend
- `phone_provider_credentials` — Backend
- `platform_settings` — Backend
- `portal_orders` — AI Engine
- `pricing_rules` — Backend
- `processed_message_ids` — AI Engine
- `product_configs` — Backend
- `project_agents` — Backend
- `projects` — Backend
- `proxy_configs` — Backend
- `question_bank_scenarios` — AI Engine
- `question_bank_templates` — Backend
- `retrieval_logs` — AI Engine
- `review_analytics` — Backend
- `role_permissions` — Backend
- `roles` — Backend
- `saml_configs` — Backend
- `scheduled_tasks` — Backend
- `scim_tokens` — Backend
- `settings` — AI Engine
- `skill_schedule_runs` — AI Engine
- `skill_schedules` — AI Engine
- `skill_workflow_approvals` — AI Engine
- `skill_workflow_runs` — AI Engine
- `skill_workflow_step_runs` — AI Engine
- `skill_workflow_steps` — AI Engine
- `skill_workflow_templates` — AI Engine
- `skill_workflows` — AI Engine
- `skills` — AI Engine
- `slack_bots` — Backend
- `slack_conversations` — Backend
- `sms_send_logs` — AI Engine
- `social_auth_providers` — Backend
- `subscription_plans` — Backend
- `task_executions` — Backend
- `task_notifications` — Backend
- `team_invitations` — Backend
- `teams_bots` — Backend
- `teams_conversations` — Backend
- `telegram_bots` — Backend
- `telegram_conversations` — Backend
- `tenant_account_joins` — Backend
- `tenant_compute_configs` — Backend
- `tenant_portals` — Backend
- `tenant_subscriptions` — Backend
- `tenants` — Backend
- `test_results` — Backend
- `test_runs` — Backend
- `test_scenarios` — Backend
- `unsupported_message_log` — AI Engine
- `upload_files` — Backend
- `usage_analytics` — Backend
- `user_oauth_tokens` — Backend
- `users` — AI Engine
- `video_generation_jobs` — Backend
- `voice_api_keys` — Backend
- `voice_usage` — Backend
- `webhook_configs` — AI Engine
- `whatsapp_bots` — Backend
- `whatsapp_conversations` — Backend
- `widget_agent_routes` — Backend
- `widget_analytics` — Backend
- `widget_push_subscriptions` — Backend
- `wiki_articles` — Backend
- `wiki_compilation_jobs` — Backend
- `workflow_executions` — Backend
- `workflow_step_executions` — Backend
- `writing_style_profiles` — Backend

---

# Unified Collections (Hard Conflicts — Resolved)

Five collections exist in **both** source schemas under names that would literally collide in a single MongoDB database (`conversations`, `messages`, `documents`, `knowledge_bases`), plus one pair that shares no name but is a direct child of a merged parent and must be reconciled alongside it (`document_segments` [Backend] + `document_chunks` [AI] → unified `document_chunks`). These five are **not** two collections with a discriminator field — they are genuinely merged into one canonical shape each, because the alternative (e.g. `conversations` and `ai_conversations` side by side) would defeat the entire point of moving to one shared database: neither service could see the other's chat data.

Everything else in this document (the other ~160 tables) had no name collision and is kept as its own collection, owned by whichever service originally defined it — see the [Flagged Overlaps](#flagged-overlaps--not-auto-merged) section for concept-level (not name-level) duplicates that were deliberately **not** forced together here.

**ID strategy:** both source schemas already use client-generated UUID v4 strings as primary keys (Postgres `UUID`, MySQL `String(36)`) instead of auto-increment integers — the one exception being Backend's `knowledge_bases`/`data_sources`/`kb_entities`/etc., which use `Integer` autoincrement, and AI's `sms_send_logs`, which does too. **Recommendation: use the UUID string directly as MongoDB's `_id` everywhere**, and convert the handful of Integer-PK tables to UUID during migration. This avoids remapping a single foreign key across either schema — every `*_id` reference column in both source systems keeps the exact same value after migration, it just becomes a plain string field pointing at another document's `_id` instead of an enforced SQL foreign key (Mongo doesn't enforce referential integrity; application code and/or Atlas triggers must do what the DB used to).

---

## Unified Collection: `conversations`

**Merges:** Backend `conversations` (`models/conversation.py`) + AI Engine `conversations` (`app/models/conversation.py`)

**Why they're the same entity:** both represent one chat session between an end-customer/visitor and a bot. This is confirmed by Backend's own Engine Room tables (`negotiation_states`, `payments`, `instalment_plans`, `automation_executions`, `client_module_schedules`) already referencing a `conversation_id`/`client_id` as a loose, **non-FK-constrained** string column — the comment pattern across those models is "no FK constraint (record lives in a different service)". That's exactly what a cross-database reference without shared infrastructure looks like today; once both services share one Mongo database, `conversation_id` can and should become a real reference.

| Field | Type | Source | Notes |
|---|---|---|---|
| `_id` | string (UUID) | both (`id`) | canonical primary key |
| `tenant_id` | string (UUID) | **new, denormalized** | not present on either source table directly (Backend derives it via `agent_id`→`agents.tenant_id`); added here so both services can filter/index without a join. Backfill from `agents.tenant_id` at migration time. |
| `title` | string | Backend `name` (default `"New Conversation"`) | renamed from `name` for clarity; AI's `title` field maps directly |
| `status` | enum string | Backend `status` (ACTIVE/ARCHIVED/DELETED/ESCALATED) + AI `status` (active/closed) | **union enum:** `ACTIVE`, `ARCHIVED`, `DELETED`, `ESCALATED`, `CLOSED` (added from AI). `is_active` (below) is a derived mirror, not independently settable. |
| `is_active` | boolean | AI mirror field | **derived/mirror**, kept for AI's existing call sites: `true` iff `status == "ACTIVE"`. Must be kept in sync by application code or a Mongo change-stream/Atlas Trigger (Mongo has no `before_insert` event listener equivalent — this replaces the SQLAlchemy listener AI currently uses). |
| `source` | string | Backend `source` (default `"web"`) | immutable channel set at creation: web, widget, api, slack, whatsapp, telegram, teams, etc. |
| `app_id` | string (UUID), nullable | Backend `app_id` | reference to Backend `apps` |
| `agent_id` | string (UUID), nullable | Backend `agent_id` | reference to Backend `agents`; composite-indexed with `client_id` (see below) |
| `account_id` | string (UUID), nullable | Backend `account_id` | reference to Backend `accounts` — the internal staff/operator account, if any, tied to this conversation |
| `ai_user_id` | string (UUID), nullable | AI `user_id` | reference to AI `users` — AI's equivalent "internal operator" reference. **Not merged with `account_id`** — see [Flagged Overlaps](#flagged-overlaps--not-auto-merged) (`accounts` vs `users`). Kept as a parallel field until that overlap is resolved. |
| `ai_config_id` | string (UUID), nullable | AI `ai_config_id` | reference to AI `ai_configs` (LLM provider config used for this session) |
| `product_id` | string (UUID), nullable | AI `customer_id` (AI's doc: *"this is the product_id"*) | reference to AI `customer_configs`. **Not merged with `agent_id`** even though both represent "which configured bot instance" — see Flagged Overlaps. Kept parallel. |
| `client_id` | string, nullable, indexed | Backend `external_user_id` + AI `visitor_id`/`client_id` (already a TRD mirror pair in AI) | **canonicalized name** — chosen because Backend's own Engine Room tables (`negotiation_states.client_id`, `payments.client_id`, `instalment_plans.client_id`, `automation_executions.client_id`) already use this exact name today as their (currently unenforced) cross-service reference. Using it here means those tables can finally get a real reference. |
| `client_org_id` | string, nullable | Backend `external_org_id` | |
| `client_name` | string, nullable | Backend `external_user_name` | |
| `client_email` | string, nullable | Backend `external_user_email` | |
| `client_phone` | string, nullable | Backend `external_user_phone` | |
| `client_ip` | string, nullable | AI `client_ip` | Backend had no equivalent column |
| `contact_info` | text, nullable | AI `contact_info` | unstructured fallback contact capture; kept alongside the structured `client_*` fields above rather than replaced by them |
| `session_id` | string, nullable | Backend `session_id` | |
| `summary` | text, nullable | Backend `summary` | short human-readable summary |
| `context_summary` | text, nullable | Backend `context_summary` | LLM-generated rolling summary for context-window continuity |
| `summary_updated_at` | datetime, nullable | Backend | |
| `summary_message_count` | integer | Backend, default 0 | message count when summary was last generated |
| `total_tokens_estimated` | integer | Backend, default 0 | |
| `message_count` | integer | Backend, default 0 | |
| `closed_at` | datetime, nullable | Backend | set when `status` transitions to `CLOSED`/`ARCHIVED` |
| `last_activity_at` | datetime, nullable | Backend `last_activity_at` = AI `last_seen_at` (already mirrored in AI as `last_activity_at`) | single field now, no mirror needed |
| `handoff_status` | string, default `"none"` | Backend | |
| `handoff_at` | datetime, nullable | Backend | |
| `handoff_summary` | text, nullable | Backend | |
| `mode` | string, nullable | AI `mode` | audit-only cache, never read back by AI's `mode_detector` per AI's own doc — kept as-is |
| `order_id` | string, nullable, indexed | **identical field, both sides** | CRM order ID — exact same name and purpose in both source schemas already |
| `confirmed_order_snapshot` | object, nullable | AI | display cache, not source of truth |
| `negotiation_stage` | integer, default 1 | AI | **denormalized cache** of state that is authoritatively tracked in Backend's `negotiation_states` collection (`current_stage`). Recommended: once unified, treat `negotiation_states` as source of truth and this field as a fast-read cache updated whenever `negotiation_states` changes for this conversation. |
| `last_quoted_price` | object, nullable | AI | cached pricing-quote response |
| `last_quoted_at` | datetime, nullable | AI | |
| `payment_method` | string, nullable | AI | cache; source of truth is `payments.payment_provider` once a `payments` row exists |
| `payment_plan` | string, nullable | AI | `full` / `instalment` |
| `payment_confirmed_at` | datetime, nullable | AI | set only from a real payment-confirmed webhook |
| `crm_client_id` | string, nullable | AI | Engine Room's CRM client id — note this is distinct from `client_id` above (AI's own doc calls this out explicitly) |
| `pending_order_task` | text, nullable | AI | |
| `pending_support_query` | text, nullable | AI | |
| `pending_cancel_choice` | string, nullable | AI | |
| `pending_new_task_text` | text, nullable | AI | |
| `session_timeout` | integer, nullable | AI | genuine snapshot of `customer_configs.session_timeout_hours` at creation time — **not a mirror field**, per AI's own documentation |
| `created_at` | datetime | both | |
| `updated_at` | datetime | both | |
| `deleted_at` / `deleted_by` | datetime / string, nullable | Backend (soft delete) | AI had no soft-delete concept; applies uniformly now |

**Indexes to carry forward:** `(tenant_id)`, `(agent_id, client_id)` (was Backend's `ix_conversations_agent_external_user`), `(product_id)`, `(client_id)`, `(order_id)`, `(status)`.

---

## Unified Collection: `messages`

**Merges:** Backend `messages` (`models/message.py`) + AI Engine `messages` (`app/models/message.py`)

| Field | Type | Source | Notes |
|---|---|---|---|
| `_id` | string (UUID) | both | |
| `conversation_id` | string (UUID), indexed | both | references unified `conversations` |
| `role` | enum string | Backend (USER/ASSISTANT/SYSTEM/OPERATOR) + AI (user/assistant/system/tool) | **union enum:** `USER`, `ASSISTANT`, `SYSTEM`, `OPERATOR`, `TOOL`. These are genuinely different 4th values (Backend's OPERATOR = human handoff; AI's TOOL = function/tool-call result) — both are kept as distinct valid values, not merged into each other. |
| `sender` | enum string, nullable | AI mirror field | **derived/mirror**, kept for AI's TRD-contract call sites: `user`→`client`, everything else→`bot`. Must be app/trigger-synced going forward (see `conversations.is_active` note on why Mongo needs an explicit sync step here). |
| `content` | text | both | always the English-normalized text, per AI's existing design invariant — preserved as a hard rule in the unified schema |
| `content_english` | text, nullable | AI mirror field | **redundant** by definition since `content` is already always-English — kept only because AI's external TRD-facing API contract reads this field name; not recommended for new code. Flagged for removal once AI's API layer is updated to read `content` directly. |
| `metadata` | object, nullable | Backend `message_metadata` + AI `extra_data` | renamed to a single canonical name; AI's known sub-keys (`client_content`, `client_language` — used for non-English rendering) are preserved as nested keys, not top-level fields |
| `status` | enum string, default `COMPLETED` | Backend (PENDING/PROCESSING/COMPLETED/FAILED) | AI had no per-message status (messages are written once, synchronously, after generation) — defaults to `COMPLETED` for AI-originated rows |
| `error` | text, nullable | Backend | |
| `prompt_tokens` | integer, nullable | AI | |
| `completion_tokens` | integer, nullable | AI | |
| `token_count` | integer, nullable | Backend | **derived convenience field** = `prompt_tokens + completion_tokens` where both are known; kept for Backend call sites that read a single total |
| `message_type` | string, nullable | AI | `text`, `voice`, `file`, `image` |
| `attachments` | array, nullable | Backend | structured file-upload list; complements `message_type`'s coarse tag |
| `language` | string, nullable | AI | detected language of this turn |
| `position` | integer, nullable | Backend | ordinal position in conversation; can be backfilled from `created_at` ordering if absent |
| `external_message_id` | string, nullable, indexed | AI `message_id` | renamed to avoid confusion with the document's own `_id`; external channel message id (e.g. WhatsApp inbound id) |
| `user_id` | string (UUID), nullable | AI | which internal operator (AI `users`) sent an OPERATOR-role message, if applicable — same "not merged with `account_id`" caveat as `conversations.ai_user_id` |
| `created_at` | datetime | both | |
| `updated_at` | datetime | Backend only | AI messages were treated as immutable (no `updated_at`); field now present uniformly, defaults to `created_at`, only changes on edit |

**Indexes to carry forward:** `(conversation_id, created_at)`, `(external_message_id)`.

---

## Unified Collection: `documents`

**Merges:** Backend `documents` (`models/document.py`) + AI Engine `documents` (`app/models/knowledge.py`)

| Field | Type | Source | Notes |
|---|---|---|---|
| `_id` | string (UUID) | both | |
| `tenant_id` | string (UUID), indexed | Backend | AI documents get this denormalized from their `knowledge_base`'s owner once AI's user/tenant model is reconciled (see Flagged Overlaps) — nullable until then |
| `knowledge_base_id` | string (UUID), indexed | both | now references the **unified** `knowledge_bases` collection; Backend's Integer PK is converted to UUID as part of this merge (resolves the Integer-vs-UUID inconsistency flagged in the Backend-only schema doc) |
| `title` | string | Backend `name` + AI `title` | canonicalized as `title` |
| `content` | text, nullable | both | extracted/raw text |
| `content_type` | string, default `"text"` | Backend | format of the content: text/html/markdown/pdf/csv |
| `source_type` | string, nullable | Backend `source_type` + AI `source` | ingestion origin tag (slack, gmail, csv, manual, etc.) — AI's generic `source` string maps here |
| `external_url` | text, nullable | Backend `external_url` + AI `source_url` | same slot, Backend's name kept as canonical |
| `external_id` | string, nullable | Backend | |
| `data_source_id` | string (UUID), nullable | Backend | references Backend `data_sources` (also converted to UUID PK) |
| `status` | enum string | Backend (PENDING/PROCESSING/COMPLETED/ERROR/ARCHIVED) + AI (pending/processing/indexed/failed) | **union enum**, with AI's values mapped: `indexed`→`COMPLETED`, `failed`→`ERROR`. Final set: `PENDING`, `PROCESSING`, `COMPLETED`, `ERROR`, `ARCHIVED`. |
| `error` | text, nullable | Backend | |
| `chunk_count` | integer, default 0 | AI | denormalized count of this document's chunks in the unified `document_chunks` collection; Backend gains this as a useful new field (previously would have required a count query against `document_segments`) |
| `word_count` / `char_count` | integer, nullable | Backend | |
| `s3_bucket` / `s3_key` / `s3_url` | string, nullable | Backend | |
| `file_size` | integer, nullable | Backend | |
| `mime_type` | string, nullable | Backend | |
| `original_filename` | string, nullable | Backend | |
| `upload_source` | string, default `"data_source"` | Backend | ui/api/data_source |
| `has_images` / `image_count` / `images` | boolean / integer / array | Backend | |
| `doc_metadata` | object, nullable | Backend | e.g. `{channel, user, timestamp}` |
| `source_created_at` / `source_updated_at` | datetime, nullable | Backend | |
| `created_at` / `updated_at` | datetime | both | |

---

## Unified Collection: `document_chunks`

**Merges:** Backend `document_segments` (`models/document_segment.py`) + AI Engine `document_chunks` (`app/models/knowledge.py`)

**Why this one's included even though the names don't collide:** once `documents` is a single collection, its child chunk records can't stay split across two differently-named collections depending on which service created the parent document — that would make every retrieval query service-aware. This is a required consequence of merging `documents`, not an optional judgment call like the [Flagged Overlaps](#flagged-overlaps--not-auto-merged) below. The collection is named `document_chunks` (AI's name) since it's the more explicit term.

| Field | Type | Source | Notes |
|---|---|---|---|
| `_id` | string (UUID) | both | |
| `document_id` | string (UUID), indexed | both | references unified `documents` |
| `knowledge_base_id` | string (UUID), indexed | AI (denormalized) | Backend gains this denormalization — good Mongo practice, avoids a join to find a chunk's KB |
| `tenant_id` | string (UUID), indexed | Backend (denormalized) | |
| `chunk_index` | integer, default 0 | AI `chunk_index` + Backend `position` | canonicalized as `chunk_index` (AI's more explicit name) |
| `content` | text | both | |
| `answer` | text, nullable | Backend | Q&A-paired answer text (distinct concept from `parent_content` below — kept separate) |
| `parent_content` | text, nullable | AI | small-to-big hierarchical retrieval: the larger parent chunk this child summarizes/belongs to |
| `chunk_type` | string, default `"child"` | AI | `child` or `parent`; Backend-originated flat segments default to `child` |
| `word_count` / `tokens` | integer, nullable | Backend | |
| `keywords` | array, nullable | Backend | |
| `index_node_id` / `index_node_hash` | string, nullable | Backend | pointer into the external vector DB (Qdrant/Pinecone/etc.) — **the actual embedding vectors are not stored in Mongo by either source system**, consistent with both existing designs |
| `hit_count` | integer, default 0 | Backend | retrieval hit counter |
| `enabled` | boolean, default true | Backend | |
| `disabled_at` / `disabled_by` | datetime / string, nullable | Backend | |
| `status` | string, default `"waiting"` | Backend | |
| `error` | text, nullable | Backend | |
| `created_by` / `updated_by` | string (UUID), nullable | Backend | |
| `indexing_at` / `completed_at` / `stopped_at` | datetime, nullable | Backend | |
| `dataset_id` | string (UUID), nullable | Backend | optional link to Backend's separate `datasets` collection (not merged, no collision) |
| `created_at` / `updated_at` | datetime | both | |

---

## Unified Collection: `knowledge_bases`

**Merges:** Backend `knowledge_bases` (`models/knowledge_base.py`) + AI Engine `knowledge_bases` (`app/models/knowledge.py`)

| Field | Type | Source | Notes |
|---|---|---|---|
| `_id` | string (UUID) | both | Backend's Integer PK converted to UUID |
| `tenant_id` | string (UUID), indexed | Backend | |
| `owner_user_id` | string (UUID), nullable | AI `user_id` | kept parallel to `tenant_id`, not merged into it — same `accounts`-vs-`users` caveat as elsewhere |
| `name` | string | both | |
| `description` | text, nullable | both | |
| `status` | enum string | Backend (ACTIVE/INACTIVE/ERROR/INITIALIZING) | canonical; see `enabled` below |
| `enabled` | boolean | AI mirror | **derived/mirror** = `status == "ACTIVE"`, kept for AI call sites |
| `is_global` | boolean, default false | Backend | available to all agents in tenant; no AI equivalent, defaults false for AI-created KBs |
| `vector_db_provider` | string, nullable | Backend (enum: QDRANT/PINECONE/WEAVIATE/CHROMA/MILVUS) | AI's doc doesn't specify a vector store choice explicitly — **flagged: confirm with the AI team which vector DB their embeddings actually land in**, since `embedding_dimension`/`embedding_provider` in their schema imply vectors exist somewhere outside this table, same as Backend |
| `vector_db_config` | object, nullable | Backend | |
| `embedding_provider` | string, nullable | Backend (enum) + AI (free string) | loosened to free string (union of Backend's 5 enum values + whatever AI uses) since AI needs custom values |
| `embedding_model` | string, nullable | both | |
| `embedding_api_base` | string, nullable | AI | custom endpoint override; Backend had no equivalent |
| `embedding_dimension` | integer, nullable | AI, default 768 | Backend doesn't store this explicitly (implied by provider); kept for AI compatibility |
| `embedding_config` | object, nullable | Backend | may contain encrypted `api_key` |
| `chunking_strategy` | string | Backend (enum: FIXED/SEMANTIC/EMAIL/SLACK/DOCUMENT/CODE) + AI `chunk_strategy` | canonicalized name and Backend's richer value set |
| `chunk_size` | integer | both (**different defaults**: Backend 1500, AI 500) | per-KB configured value, not a global constant — differing defaults across the two source systems is not a functional conflict, just worth the teams agreeing on one going forward for newly-created KBs |
| `chunk_overlap` | integer | both (Backend 150, AI 50) | same note as above |
| `min_chunk_size` | integer, nullable | Backend `min_chunk_size` + AI `chunk_min_size` | canonicalized name |
| `max_chunk_size` | integer, nullable | Backend only | |
| `chunk_semantic_threshold` | float, nullable | AI | |
| `chunk_parent_enabled` | boolean, nullable | AI | enables the parent/child chunk hierarchy used by `document_chunks.parent_content` |
| `chunking_config` | object, nullable | Backend | |
| `retrieval_mode` | string, nullable | AI, default `"hybrid"` | Backend has no per-KB retrieval-mode field; this is a genuine enhancement AI brings, kept as-is. Distinct from (and layered under) Backend's per-**agent** override config on the `agent_knowledge_bases` junction — those operate at different levels and aren't in conflict. |
| `retrieval_top_k` / `retrieval_candidate_k` | integer, nullable | AI | |
| `rerank_enabled` / `rerank_top_n` / `rerank_provider` / `rerank_model` | mixed, nullable | AI | |
| `retrieval_bm25_enabled` / `retrieval_bm25_k1` / `retrieval_bm25_b` | mixed, nullable | AI | |
| `retrieval_query_rewrite_enabled` / `retrieval_query_rewrite_count` | mixed, nullable | AI | |
| `indexed_embedding_key` | string, nullable | AI | `provider\|model\|dim\|base` of last successful full index |
| `reindex_status` | string, default `"idle"` | AI | |
| `total_documents` / `total_chunks` | integer, default 0 | Backend | denormalized counters; recompute against unified `documents`/`document_chunks` |
| `created_at` / `updated_at` | datetime | both | |

---

## Flagged Overlaps — NOT auto-merged

These pairs represent conceptually similar entities under **different names**, so MongoDB has no forced collision — nothing breaks by leaving them as separate collections. Merging them would be a real product/architecture decision (which population is authoritative, what happens to existing foreign keys, whether application logic in either service assumes the split) that neither the backend schema doc nor the AI schema doc gives enough information to make unilaterally. They're listed here so both teams can decide deliberately, rather than the decision being made silently by omission.

| Backend | AI Engine | Why they look related | Recommendation |
|---|---|---|---|
| `accounts` | `users` | Both are "internal human operator" tables (staff/admin/agent), not end-customers. `conversations.account_id` and `conversations.ai_user_id` likely often refer to the same physical person today, just recorded in two different systems. | Discuss whether AI's `users` should become a thin pointer into Backend's `accounts` (recommended, since Backend's RBAC via `roles`/`permissions` is more developed), or whether AI genuinely needs operator accounts independent of Backend/tenant membership. |
| `agents` | `customer_configs` | Both represent "one configured bot instance for a client" — LLM config, tools/skills, knowledge bases, theme/welcome message, monetization/plan. `conversations.agent_id` and `conversations.product_id` may end up pointing at what should be the same record. | Highest-value follow-up merge after this pass. Needs a field-by-field diff similar to the ones done above — deferred here because it touches deep application logic in both services (routing, billing, tool execution) beyond schema shape. |
| `document_segments` (folded into `document_chunks` above) | — | (resolved above — not actually a flag, listed for completeness since it was a name-based near-miss, not a leftover) | done |
| `roles` / `permissions` / `role_permissions` | `users.role` (plain string) | Backend has full RBAC; AI just has a string field with informal values (`admin`, `agent`, custom). | Low urgency — AI's simple string can keep working standalone. If/when `accounts`/`users` are merged, AI would inherit Backend's RBAC naturally. |
| `platform_settings` | `settings` | Both are configuration stores, but different shapes: Backend's is a single wide row (or per-tenant override rows) of named columns; AI's is a generic key-value table (`key`/`value`/`category`). | Keep separate — a KV store and a structured settings row serve different access patterns; forcing one shape would lose information either way. |
| `conversations.context_summary` (embedded fields) | `conversation_summaries` (separate table) | Both solve "rolling summary for context-window continuity" — Backend embeds 3 fields directly on the conversation; AI uses a dedicated 1:1 table with richer provenance (`covers_up_to_message_id`, `covers_message_count`, `generated_at`). | AI's dedicated-table approach is the better pattern (keeps `conversations` lean, has full audit trail) — recommend Backend's embedded fields be deprecated in favor of AI's `conversation_summaries` collection once both services read/write it. Not forced here since it changes Backend's summarization code path. |


---

# Backend-Owned Collections (132, unchanged from source Postgres schema)

Full field-level detail for every Backend table not involved in a merge above. Mixin reference (BaseModel/TenantMixin/SoftDeleteMixin/StatusMixin) and per-batch notes are preserved from the source document.

## Batch A: Activity Logs, Agents Core

### `activity_logs`
**Model:** `ActivityLog` — source: `models/activity_log.py`
**Mixins:** BaseModel
**Description:** Comprehensive audit trail of user/tenant actions for security, compliance, and debugging (with hash-chained tamper detection).

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK (from BaseModel) |
| created_at | DateTime(tz) | No | now() | from BaseModel |
| updated_at | DateTime(tz) | No | now() | from BaseModel |
| tenant_id | UUID | Yes | - | FK -> tenants.id (CASCADE), indexed; null for platform-level activities |
| account_id | UUID | Yes | - | FK -> accounts.id (SET NULL), indexed |
| activity_type | Enum(ActivityType) | No | - | indexed; see ActivityType enum |
| action | String(100) | No | - | indexed, e.g. 'login', 'create_agent' |
| resource_type | String(50) | Yes | - | indexed, e.g. 'agent', 'user', 'tenant' |
| resource_id | UUID | Yes | - | indexed |
| description | Text | Yes | - | human-readable description |
| activity_metadata | JSONB | Yes | - | additional context |
| ip_address | String(45) | Yes | - | supports IPv6 |
| user_agent | Text | Yes | - | - |
| status | String(20) | No | "success" | success / failure / pending (note: overrides BaseModel-style default, this is class-declared not StatusMixin) |
| error_message | Text | Yes | - | - |
| entry_hash | String(64) | Yes | - | indexed; SHA-256 HMAC chained with previous entry hash (nullable for legacy rows) |

**Relationships:**
- `tenant` -> `Tenant` (many-to-one)
- `account` -> `Account` (many-to-one)

**Enums used:**
- `ActivityType`: AUTH, ACCOUNT, TENANT, TEAM, AGENT, CONVERSATION, RESOURCE, SECURITY, SYSTEM

---

### `agents`
**Model:** `Agent` — source: `models/agent.py`
**Mixins:** BaseModel, StatusMixin, TenantMixin
**Description:** Core AI agent configuration (LLM settings, tools, prompts, multi-agent hierarchy, monetization, voice/phone, workflow routing).

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK (BaseModel) |
| created_at / updated_at | DateTime(tz) | No | now() | BaseModel |
| status | String(50) | No | "ACTIVE" | StatusMixin, indexed |
| tenant_id | UUID | No | - | TenantMixin, indexed |
| agent_name | String(255) | No | - | indexed; unique with tenant_id via `uq_agent_name_tenant` |
| slug | String(255) | Yes | - | unique, indexed; global URL slug |
| agent_type | String(50) | No | "LLM" | e.g. llm, research, code |
| description | Text | Yes | - | - |
| system_prompt | Text | Yes | - | - |
| llm_config | JSON | No | - | provider, model, api_key etc. |
| tools_config | JSON | Yes | - | - |
| agent_metadata | JSON | Yes | - | - |
| observability_config | JSON | Yes | - | Langfuse tracing config |
| suggestion_prompts | JSON | Yes | - | array of {title, description, icon, prompt} |
| voice_enabled | Boolean | No | False | - |
| voice_config | JSON | Yes | - | STT/TTS providers |
| phone_config | JSON | Yes | - | inbound call config |
| is_public | Boolean | No | False | marketplace visibility |
| portal_visibility | String(20) | No | "hidden" | hidden \| public \| members_only |
| allow_subscriptions | Boolean | No | False | - |
| likes_count | Integer | No | 0 | - |
| dislikes_count | Integer | No | 0 | - |
| avatar | String(255) | Yes | - | avatar URL |
| usage_count | Integer | No | 0 | - |
| category | String(100) | Yes | - | e.g. Support, Engineering, Sales |
| tags | ARRAY(String) | Yes | - | - |
| execution_count | Integer | No | 0 | - |
| success_count | Integer | No | 0 | - |
| created_by | UUID | Yes | - | FK -> accounts.id (SET NULL), indexed |
| role_id | UUID | Yes | - | FK -> agent_roles.id (SET NULL), indexed |
| human_contact_id | UUID | Yes | - | FK -> human_contacts.id (SET NULL), indexed |
| parent_agent_id | UUID | Yes | - | FK -> agents.id (SET NULL), indexed; self-referential |
| allow_transfer | Boolean | No | False | - |
| transfer_scope | String(50) | No | "sub_agents" | sub_agents \| siblings \| parent |
| output_key | String(255) | Yes | - | state key for auto-saved output |
| autonomous_enabled | Boolean | No | False | - |
| routing_mode | String(30) | No | "fixed" | fixed \| round_robin \| cost_opt \| intent \| latency_opt |
| routing_config | JSON | Yes | - | quality_floor, max_cost_per_1k, etc. |
| execution_backend | String(30) | No | "celery" (server_default) | celery \| lambda \| cloud_run |
| email_template_id | UUID | Yes | - | FK -> email_templates.id (SET NULL), indexed |
| workflow_type | String(50) | Yes | - | sequential \| loop \| parallel \| custom |
| workflow_config | JSON | Yes | - | workflow-specific config |

**Constraints:** UniqueConstraint(agent_name, tenant_id) named `uq_agent_name_tenant`

**Relationships:**
- `tools` -> `AgentTool` (one-to-many), back_populates `agent`, cascade delete-orphan
- `knowledge_bases` -> `AgentKnowledgeBase` (one-to-many), cascade delete-orphan
- `mcp_servers` -> `AgentMCPServer` (one-to-many), cascade delete-orphan
- `context_files` -> `AgentContextFile` (one-to-many), cascade delete-orphan, ordered by display_order
- `conversations` -> `Conversation` (one-to-many), cascade delete-orphan
- `widgets` -> `AgentWidget` (one-to-many), cascade delete-orphan
- `slack_bots` -> `SlackBot` (one-to-many), cascade delete-orphan
- `charts` -> `Chart` (one-to-many), cascade delete-orphan
- `domains` -> `AgentDomain` (one-to-many), cascade delete-orphan
- `api_keys` -> `AgentApiKey` (one-to-many), cascade delete-orphan
- `pricing` -> `AgentPricing` (one-to-one), cascade delete-orphan
- `email_template` -> `EmailTemplate` (many-to-one), via `email_template_id`
- `usage_analytics` -> `UsageAnalytics` (one-to-many), cascade delete-orphan
- `llm_configs` -> `AgentLLMConfig` (one-to-many), cascade delete-orphan, lazy=selectin, ordered by display_order
- `whatsapp_bots` -> `WhatsAppBot` (one-to-many), cascade delete-orphan
- `teams_bots` -> `TeamsBot` (one-to-many), cascade delete-orphan
- `telegram_bots` -> `TelegramBot` (one-to-many), cascade delete-orphan
- `role` -> `AgentRole` (many-to-one), via `role_id`
- `human_contact` -> `HumanContact` (many-to-one), via `human_contact_id`
- `parent_agent` -> `Agent` (self many-to-one), via `parent_agent_id`, backref `direct_sub_agents`
- `compute` -> `AgentCompute` (one-to-one), cascade delete-orphan
- `followup_items` -> `FollowupItem` (one-to-many), cascade delete-orphan
- `followup_config` -> `FollowupConfig` (one-to-one), cascade delete-orphan
- `subscriptions` -> `AgentSubscription` (one-to-many), cascade delete-orphan
- `public_profile` -> `AgentPublicProfile` (one-to-one)

---

### `agent_a2a_tasks`
**Model:** `AgentA2ATask` — source: `models/agent_a2a_task.py`
**Mixins:** None (inherits `Base` directly — fields declared manually, not via BaseModel)
**Description:** Persists a Google A2A protocol task for async agent execution, tracking lifecycle from submission through completion.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK |
| agent_id | UUID | No | - | no FK constraint declared |
| tenant_id | UUID | No | - | no FK constraint declared |
| task_id | String(255) | No | - | unique, indexed; stable across polls |
| context_id | String(255) | No | uuid4 string | conversation context for multi-turn continuity |
| status | String(50) | No | A2ATaskStatus.SUBMITTED | see A2ATaskStatus enum |
| input_message | JSONB | No | dict | A2A message format: {role, parts:[{type,text}]} |
| output_text | String | Yes | - | - |
| error_code | String(100) | Yes | - | - |
| error_message | String(2000) | Yes | - | - |
| caller_info | JSONB | Yes | - | {ip, caller_agent_id} |
| expires_at | DateTime(tz) | Yes | - | - |
| created_at | DateTime(tz) | No | now() | manually declared |
| updated_at | DateTime(tz) | No | now() | manually declared, onupdate now() |

**Indexes:** `ix_a2a_task_agent_status` (agent_id, status), `ix_a2a_task_tenant_status` (tenant_id, status)

**Relationships:** None declared (no FK constraints; agent_id/tenant_id are plain UUID columns)

**Enums used:**
- `A2ATaskStatus`: SUBMITTED, WORKING, INPUT_REQUIRED ("input-required"), COMPLETED, FAILED, CANCELED

---

### `agent_api_keys`
**Model:** `AgentApiKey` — source: `models/agent_api_key.py`
**Mixins:** BaseModel, TenantMixin
**Description:** API keys enabling external applications to interact with agents programmatically via REST API.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK (BaseModel) |
| created_at / updated_at | DateTime(tz) | No | now() | BaseModel |
| tenant_id | UUID | No | - | TenantMixin, indexed |
| agent_id | UUID | No | - | FK -> agents.id (CASCADE), indexed |
| key_name | String(255) | No | - | human-readable name |
| api_key | String(255) | No | - | unique, indexed; hashed |
| key_prefix | String(20) | No | - | indexed; e.g. sk_live_abc123... |
| permissions | ARRAY(String) | No | ["chat"] | allowed operations: chat, execute, stream, mcp_server, a2a |
| rate_limit_per_minute | Integer | No | 60 | 0 = unlimited |
| rate_limit_per_hour | Integer | No | 1000 | 0 = unlimited |
| rate_limit_per_day | Integer | No | 10000 | 0 = unlimited |
| allowed_ips | ARRAY(Text) | Yes | - | null = all IPs |
| allowed_origins | ARRAY(Text) | Yes | - | null = all origins (CORS) |
| expires_at | DateTime(tz) | Yes | - | indexed |
| last_used_at | DateTime(tz) | Yes | - | - |
| is_active | Boolean | No | True | indexed |
| key_metadata | JSONB | Yes | - | created_by, purpose, environment |

**Relationships:**
- `agent` -> `Agent` (many-to-one), back_populates `api_keys`
- `usage_records` -> `AgentApiUsage` (one-to-many), back_populates `api_key`, cascade delete-orphan

---

### `agent_api_usages`
**Model:** `AgentApiUsage` — source: `models/agent_api_usage.py`
**Mixins:** BaseModel
**Description:** Tracks usage statistics of agent API keys for analytics, billing, and rate limiting.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK (BaseModel) |
| created_at / updated_at | DateTime(tz) | No | now() | BaseModel |
| api_key_id | UUID | No | - | FK -> agent_api_keys.id (CASCADE), indexed |
| endpoint | String(255) | No | - | indexed |
| method | String(10) | No | - | GET/POST/PUT/DELETE etc. |
| status_code | Integer | No | - | indexed |
| response_time_ms | Integer | Yes | - | - |
| tokens_used | Integer | Yes | - | for LLM calls |
| ip_address | String(45) | Yes | - | indexed; IPv6 max length |
| user_agent | Text | Yes | - | - |
| request_metadata | JSONB | Yes | - | headers, query params, body size |
| error_message | Text | Yes | - | - |

**Relationships:**
- `api_key` -> `AgentApiKey` (many-to-one), back_populates `usage_records`

---

### `agent_approval_requests`
**Model:** `AgentApprovalRequest` — source: `models/agent_approval.py`
**Mixins:** None (inherits `Base` directly — fields declared manually)
**Description:** Pending human approval gate (Human-in-the-Loop) for an autonomous agent tool-call action.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK |
| task_id | UUID | Yes | - | FK -> scheduled_tasks.id (CASCADE) |
| conversation_id | UUID | Yes | - | no FK constraint |
| tenant_id | UUID | No | - | no FK constraint |
| agent_id | UUID | No | - | no FK constraint |
| agent_name | String(255) | No | - | - |
| tool_name | String(255) | No | - | the gated tool call |
| tool_args | JSONB | No | dict | - |
| tool_args_hash | String(64) | No | - | sha256(json(sorted tool_args)) |
| status | Enum(ApprovalStatus) | No | ApprovalStatus.PENDING | named `approval_status_enum` |
| notification_channel | String(50) | No | - | slack \| whatsapp \| whatsapp_web \| chat |
| notification_ref | JSONB | No | dict | channel-specific routing info |
| expires_at | DateTime(tz) | No | - | - |
| responded_at | DateTime(tz) | Yes | - | - |
| execution_result | JSONB | Yes | - | - |
| created_at | DateTime(tz) | No | now() | manually declared |
| updated_at | DateTime(tz) | No | now() | manually declared, onupdate now() |

**Indexes:** `ix_approval_task_status` (task_id, status), `ix_approval_tenant_status` (tenant_id, status), `ix_approval_agent_status` (agent_id, status), `ix_approval_conversation_status` (conversation_id, status)

**Relationships:** None declared (agent_id/tenant_id/conversation_id are plain UUID columns; task_id has FK but no relationship() declared)

**Enums used:**
- `ApprovalStatus`: PENDING, APPROVED, REJECTED, EXPIRED, EXECUTED

---

### `agent_computes`
**Model:** `AgentCompute` — source: `models/agent_compute.py`
**Mixins:** BaseModel, TenantMixin
**Description:** Assigns an isolated compute target (local, remote SSH server, or platform-managed) to an agent for command/file-system tool execution.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK (BaseModel) |
| created_at / updated_at | DateTime(tz) | No | now() | BaseModel |
| tenant_id | UUID | No | - | TenantMixin, indexed |
| agent_id | UUID | No | - | FK -> agents.id (CASCADE), unique, indexed (1:1) |
| compute_type | String(50) | No | ComputeType.LOCAL | indexed; local \| remote_server \| platform_managed |
| status | String(50) | No | ComputeStatus.ACTIVE | indexed; active \| inactive \| error (class-declared, not StatusMixin) |
| remote_host | Text | Yes | - | hostname/IP |
| remote_port | Integer | Yes | 22 | SSH port |
| remote_user | Text | Yes | "root" | SSH username |
| remote_auth_type | String(50) | Yes | "key" | key \| password |
| remote_credentials_encrypted | Text | Yes | - | Fernet-encrypted SSH key/password |
| remote_base_path | Text | Yes | "/tmp/agent_workspace" | working dir on remote host |
| timeout_seconds | Integer | No | 300 | per-command timeout |
| max_output_chars | Integer | No | 8000 | max stdout chars returned |
| allowed_commands_override | JSON | Yes | - | array of allowed command names; null = global default |
| last_connected_at | DateTime(tz) | Yes | - | - |
| error_message | Text | Yes | - | last connection/execution error |

**Relationships:**
- `agent` -> `Agent` (one-to-one), back_populates `compute`

**Enums used:**
- `ComputeType`: LOCAL, REMOTE_SERVER, PLATFORM_MANAGED
- `ComputeStatus`: ACTIVE, INACTIVE, ERROR

---

### `agent_context_files`
**Model:** `AgentContextFile` — source: `models/agent_context_file.py`
**Mixins:** BaseModel, TenantMixin
**Description:** Files providing permanent context automatically included in an agent's system prompt (PDF, DOCX, TXT, MD, CSV, HTML).

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK (BaseModel) |
| created_at / updated_at | DateTime(tz) | No | now() | BaseModel |
| tenant_id | UUID | No | - | TenantMixin, indexed |
| agent_id | UUID | No | - | FK -> agents.id (CASCADE), indexed |
| filename | String(255) | No | - | original filename |
| file_type | String(100) | No | - | MIME type |
| file_size | BigInteger | No | - | bytes |
| s3_key | String(500) | No | - | S3 storage key |
| s3_bucket | String(255) | No | - | - |
| extracted_text | Text | Yes | - | - |
| extraction_status | String(50) | No | "PENDING" | indexed; PENDING/COMPLETED/FAILED |
| extraction_error | Text | Yes | - | - |
| display_order | Integer | No | 0 | lower = first |

**Relationships:**
- `agent` -> `Agent` (many-to-one), back_populates `context_files`

---

### `agent_discount_codes`
**Model:** `AgentDiscountCode` — source: `models/agent_discount_code.py`
**Mixins:** BaseModel
**Description:** Promotional discount code associated with an agent's pricing record.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK (BaseModel) |
| created_at / updated_at | DateTime(tz) | No | now() | BaseModel |
| agent_pricing_id | UUID | No | - | FK -> agent_pricing.id (CASCADE) |
| tenant_id | UUID | No | - | FK -> tenants.id (CASCADE); creator's tenant |
| code | String(50) | No | - | indexed; discount code string |
| discount_type | Enum(DiscountType) | No | - | PERCENTAGE \| FLAT_CREDITS |
| discount_value | Numeric(10,2) | No | - | percent 0-100 or flat credit value |
| max_uses | Integer | Yes | - | null = unlimited |
| used_count | Integer | No | 0 | - |
| valid_from | DateTime(tz) | Yes | - | - |
| valid_until | DateTime(tz) | Yes | - | null = no expiry |
| is_active | Boolean | No | True | - |

**Constraints:** UniqueConstraint(agent_pricing_id, code) named `uq_discount_code_pricing_code`

**Relationships:**
- `agent_pricing` -> `AgentPricing` (many-to-one), back_populates `discount_codes`
- `tenant` -> `Tenant` (many-to-one)

**Enums used:**
- `DiscountType`: PERCENTAGE, FLAT_CREDITS

---

### `agent_domains`
**Model:** `AgentDomain` — source: `models/agent_domain.py`
**Mixins:** BaseModel, TenantMixin
**Description:** Custom domain / subdomain configuration for publicly hosted agents, including SSL and DNS verification.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK (BaseModel) |
| created_at / updated_at | DateTime(tz) | No | now() | BaseModel |
| tenant_id | UUID | No | - | TenantMixin, indexed |
| agent_id | UUID | No | - | FK -> agents.id (CASCADE), indexed |
| domain | String(255) | Yes | - | unique, indexed; custom domain name |
| subdomain | String(255) | No | - | unique, indexed; e.g. myagent.synkora.ai |
| is_custom_domain | Boolean | No | False | - |
| is_verified | Boolean | No | False | - |
| verification_token | String(255) | Yes | - | - |
| verification_method | String(50) | Yes | - | DNS, file, etc. |
| ssl_enabled | Boolean | No | True | - |
| ssl_certificate | Text | Yes | - | JSON details |
| dns_records | Text | Yes | - | JSON |
| status | String(50) | No | "pending" | pending/active/failed (class-declared, not StatusMixin) |
| last_verified_at | DateTime (no tz specified) | Yes | - | - |
| error_message | Text | Yes | - | - |
| chat_page_config | JSONB | Yes | - | chat page customization |

**Relationships:**
- `agent` -> `Agent` (many-to-one), back_populates `domains`, lazy=selectin

---

### `agent_knowledge_bases`
**Model:** `AgentKnowledgeBase` — source: `models/agent_knowledge_base.py`
**Mixins:** BaseModel, TimestampMixin (note: TimestampMixin is redundant/already part of BaseModel; PK is overridden below)
**Description:** Association (junction) table between agents and knowledge bases, with per-pair retrieval configuration.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | Integer | No | autoincrement | PK — overrides BaseModel's UUID id with an Integer autoincrement PK |
| created_at / updated_at | DateTime(tz) | No | now() | TimestampMixin/BaseModel |
| agent_id | UUID | No | - | FK -> agents.id (CASCADE), indexed |
| knowledge_base_id | Integer | No | - | FK -> knowledge_bases.id (CASCADE), indexed |
| retrieval_config | JSON | Yes | dict | e.g. {max_results, min_score, max_context_tokens, rerank, include_metadata} |
| is_active | Boolean | No | True | - |

**Relationships:**
- `agent` -> `Agent` (many-to-one), back_populates `knowledge_bases`
- `knowledge_base` -> `KnowledgeBase` (many-to-one), back_populates `agents`

---

### `agent_lens_alerts`
**Model:** `AgentLensAlert` — source: `models/agent_lens_alert.py`
**Mixins:** BaseModel, TenantMixin
**Description:** Threshold-based monitoring/alert configuration per agent metric (e.g., failure rate, cost, latency).

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK (BaseModel) |
| created_at / updated_at | DateTime(tz) | No | now() | BaseModel |
| tenant_id | UUID | No | - | TenantMixin, indexed |
| agent_id | UUID | No | - | indexed; no FK constraint declared |
| name | String(255) | No | - | - |
| metric | String(50) | No | - | failure_rate \| cost_per_session \| avg_latency_ms \| total_cost_usd \| token_count |
| condition | String(10) | No | - | gt \| lt |
| threshold | Numeric(14,4) | No | - | - |
| window_minutes | Integer | No | 60 (server_default) | - |
| notify_method | String(20) | No | "email" (server_default) | email \| webhook |
| notify_config | JSONB | Yes | - | {email, url} |
| is_active | Boolean | No | true (server_default) | - |
| last_triggered_at | DateTime(tz) | Yes | - | - |

**Indexes:** `ix_lens_alert_tenant_agent` (tenant_id, agent_id)

**Relationships:** None declared

---

### `agent_llm_configs`
**Model:** `AgentLLMConfig` — source: `models/agent_llm_config.py`
**Mixins:** BaseModel, TenantMixin
**Description:** Stores multiple LLM configurations per agent (provider, model, credentials, routing rules).

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK (BaseModel) |
| created_at / updated_at | DateTime(tz) | No | now() | BaseModel |
| tenant_id | UUID | No | - | TenantMixin, indexed |
| agent_id | UUID | No | - | FK -> agents.id (CASCADE), indexed |
| name | String(255) | No | - | display name |
| provider | String(50) | No | - | google, OPENAI, anthropic, LITELLM |
| model_name | String(255) | No | - | - |
| api_key | Text | No | - | encrypted |
| api_base | String(500) | Yes | - | for LiteLLM |
| temperature | Float | Yes | 0.7 | - |
| max_tokens | Integer | Yes | - | - |
| top_p | Float | Yes | - | - |
| additional_params | JSONB | Yes | - | - |
| is_default | Boolean | No | False | indexed |
| display_order | Integer | No | 0 | - |
| enabled | Boolean | No | True | indexed |
| routing_rules | JSONB | Yes | - | intents, min/max_complexity, cost_per_1k_input/output, priority, is_fallback |
| routing_weight | Float | Yes | - | weight for round_robin/weighted random routing (0.0-1.0, default 1.0) |

**Relationships:**
- `agent` -> `Agent` (many-to-one), back_populates `llm_configs`

---

### `agent_mcp_servers`
**Model:** `AgentMCPServer` — source: `models/agent_mcp_server.py`
**Mixins:** BaseModel, TimestampMixin
**Description:** Association (junction) table between agents and MCP (Model Context Protocol) servers.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | Integer | No | autoincrement | PK — overrides BaseModel's UUID id |
| created_at / updated_at | DateTime(tz) | No | now() | TimestampMixin/BaseModel |
| agent_id | UUID | No | - | FK -> agents.id (CASCADE), indexed |
| mcp_server_id | UUID | No | - | FK -> mcp_servers.id (CASCADE), indexed |
| mcp_config | JSON | Yes | dict | e.g. {enabled_tools, timeout, max_retries, tool_config} |
| is_active | Boolean | No | True | - |

**Relationships:**
- `agent` -> `Agent` (many-to-one), back_populates `mcp_servers`
- `mcp_server` -> `MCPServer` (many-to-one), back_populates `agents`

---

### `agent_output_configs`
**Model:** `AgentOutputConfig` — source: `models/agent_output_config.py`
**Mixins:** BaseModel, TenantMixin
**Description:** Configuration for where/how agent responses are routed (Slack, Email, Webhook, MS Teams, Discord). Multiple configs allowed per agent.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK (BaseModel) |
| created_at / updated_at | DateTime(tz) | No | now() | BaseModel |
| tenant_id | UUID | No | - | TenantMixin, indexed |
| agent_id | UUID | No | - | FK -> agents.id (CASCADE), indexed |
| oauth_app_id | Integer | Yes | - | FK -> oauth_apps.id (SET NULL), indexed; for Slack/Email via OAuth |
| slack_bot_id | UUID | Yes | - | FK -> slack_bots.id (SET NULL), indexed; alt to oauth_app_id |
| provider | Enum(OutputProvider) | No | - | indexed |
| name | String(255) | No | - | user-friendly name |
| description | Text | Yes | - | - |
| config | JSON | No | - | provider-specific config (channel_id, recipients, webhook url/headers/method, etc.) |
| conditions | JSON | Yes | - | conditional routing, e.g. {webhook_event_type} |
| output_template | Text | Yes | - | Jinja2 template |
| is_enabled | Boolean | No | True | - |
| send_on_webhook_trigger | Boolean | No | True | - |
| send_on_chat_completion | Boolean | No | False | - |
| retry_on_failure | Boolean | No | True | - |
| max_retries | Integer | No | 3 | - |

**Relationships:**
- `agent` -> `Agent` (many-to-one), backref `output_configs` (passive_deletes)
- `oauth_app` -> `OAuthApp` (many-to-one), backref `agent_outputs`
- `slack_bot` -> `SlackBot` (many-to-one), via `slack_bot_id`
- `deliveries` -> `AgentOutputDelivery` (one-to-many), back_populates `output_config`, cascade delete-orphan

---

### `agent_output_deliveries`
**Model:** `AgentOutputDelivery` — source: `models/agent_output_config.py`
**Mixins:** BaseModel, TenantMixin
**Description:** Tracks individual delivery attempts (status, retries, errors) for each time an agent response is sent to a configured output.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK (BaseModel) |
| created_at / updated_at | DateTime(tz) | No | now() | BaseModel |
| tenant_id | UUID | No | - | TenantMixin, indexed |
| output_config_id | UUID | No | - | FK -> agent_output_configs.id (CASCADE), indexed |
| agent_id | UUID | No | - | FK -> agents.id (CASCADE), indexed |
| webhook_event_id | UUID | Yes | - | FK -> agent_webhook_events.id (SET NULL), indexed; set if triggered by webhook |
| status | Enum(DeliveryStatus) | No | DeliveryStatus.PENDING | indexed |
| provider | Enum(OutputProvider) | No | - | - |
| formatted_output | Text | Yes | - | formatted message sent |
| raw_response | Text | Yes | - | original agent response |
| attempt_count | Integer | No | 0 | - |
| last_attempt_at | DateTime(tz) | Yes | - | - |
| delivered_at | DateTime(tz) | Yes | - | - |
| error_message | Text | Yes | - | - |
| error_details | JSON | Yes | - | stack trace, response codes |
| provider_response | JSON | Yes | - | raw response from Slack/Email/Webhook |
| provider_message_id | String(500) | Yes | - | external message ID |

**Relationships:**
- `output_config` -> `AgentOutputConfig` (many-to-one), back_populates `deliveries`
- `agent` -> `Agent` (many-to-one)
- `webhook_event` -> `AgentWebhookEvent` (many-to-one)

**Enums used (shared by both models above):**
- `OutputProvider`: SLACK ("slack"), EMAIL ("email"), WEBHOOK ("webhook"), MS_TEAMS ("ms_teams"), DISCORD ("discord")
- `DeliveryStatus`: PENDING, SENDING, DELIVERED, FAILED, RETRYING

---

### `agent_pricing`
**Model:** `AgentPricing` — source: `models/agent_pricing.py`
**Mixins:** BaseModel
**Description:** Monetization settings for an agent (pricing model, credit costs, revenue share).

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK (BaseModel) |
| created_at / updated_at | DateTime(tz) | No | now() | BaseModel |
| agent_id | UUID | No | - | FK -> agents.id (CASCADE), unique, indexed |
| tenant_id | UUID | No | - | FK -> tenants.id (CASCADE), indexed; creator tenant |
| pricing_model | Enum(PricingModel) | No | PricingModel.FREE | indexed |
| credits_per_use | Integer | Yes | - | for PER_USE model |
| monthly_subscription_credits | Integer | Yes | - | - |
| revenue_share_percentage | Numeric(5,2) | No | 70.00 | creator's share % |
| is_active | Boolean | No | True | indexed |
| total_uses | Integer | No | 0 | - |
| total_revenue_credits | Integer | No | 0 | - |
| session_credits | Integer | Yes | - | single session access |
| daily_credits | Integer | Yes | - | 24hr access |
| weekly_credits | Integer | Yes | - | 7-day access |
| trial_messages | Integer | Yes | 0 | free messages before paywall |
| email_subscription_model | String(20) | No | "FREE" | FREE, ONE_TIME, MONTHLY |
| email_subscription_price_cents | Integer | Yes | - | - |
| email_subscription_trial_emails | Integer | Yes | 0 | - |

**Relationships:**
- `agent` -> `Agent` (one-to-one), back_populates `pricing`
- `tenant` -> `Tenant` (many-to-one), back_populates `agent_pricing`
- `revenue_records` -> `AgentRevenue` (one-to-many), back_populates `agent_pricing`, ordered by created_at desc
- `discount_codes` -> `AgentDiscountCode` (one-to-many), back_populates `agent_pricing`, cascade delete-orphan
- `user_subscriptions` -> `AgentUserSubscription` (one-to-many), back_populates `agent_pricing`, cascade delete-orphan

**Enums used:**
- `PricingModel`: FREE, PER_USE, SUBSCRIPTION, SESSION, DAILY, WEEKLY, MONTHLY

---

### `agent_public_profiles`
**Model:** `AgentPublicProfile` — source: `models/agent_public_profile.py`
**Mixins:** BaseModel
**Description:** Public landing/marketing page data for an agent (marketplace listing content).

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK (BaseModel) |
| created_at / updated_at | DateTime(tz) | No | now() | BaseModel |
| agent_id | UUID | No | - | FK -> agents.id (CASCADE), unique, indexed |
| tenant_id | UUID | No | - | FK -> tenants.id (CASCADE), indexed; creator tenant |
| slug | String(100) | No | - | unique, indexed; global URL slug |
| tagline | String(255) | Yes | - | - |
| long_description | Text | Yes | - | Markdown |
| hero_image_url | String(500) | Yes | - | - |
| preview_video_url | String(500) | Yes | - | - |
| gallery_images | JSONB | Yes | - | [{url, caption, order}] |
| example_conversations | JSONB | Yes | - | [{title, messages:[{role,content}]}] |
| creator_bio | Text | Yes | - | - |
| creator_display_name | String(255) | Yes | - | - |
| seo_title | String(255) | Yes | - | - |
| seo_description | String(500) | Yes | - | - |
| og_image_url | String(500) | Yes | - | - |
| cta_label | String(100) | Yes | "Try it free" | - |
| accent_color | String(20) | Yes | - | hex/CSS color |
| is_published | Boolean | No | False | - |
| view_count | Integer | No | 0 | - |

**Relationships:**
- `agent` -> `Agent` (one-to-one), back_populates `public_profile`
- `tenant` -> `Tenant` (many-to-one), back_populates `public_profiles`

---

### `agent_ratings`
**Model:** `AgentRating` — source: `models/agent_rating.py`
**Mixins:** BaseModel
**Description:** User likes/dislikes for agents.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK (BaseModel) |
| created_at / updated_at | DateTime(tz) | No | now() | BaseModel |
| agent_id | UUID | No | - | FK -> agents.id (CASCADE), indexed |
| user_id | String(255) | No | - | indexed; email, session ID, or UUID |
| rating | String(20) | No | - | 'like' or 'dislike' |

**Constraints:** UniqueConstraint(agent_id, user_id) named `uq_agent_user_rating`

**Relationships:**
- `agent` -> `Agent` (many-to-one), backref `ratings` (passive_deletes)

---

### `agent_revenue`
**Model:** `AgentRevenue` — source: `models/agent_revenue.py`
**Description:** Tracks revenue distribution (creator vs. platform share) for agent monetization transactions.
**Mixins:** BaseModel

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK (BaseModel) |
| created_at / updated_at | DateTime(tz) | No | now() | BaseModel |
| agent_pricing_id | UUID | No | - | FK -> agent_pricing.id (CASCADE), indexed |
| tenant_id | UUID | No | - | FK -> tenants.id (CASCADE), indexed; creator tenant |
| transaction_id | UUID | Yes | - | FK -> credit_transactions.id (SET NULL), indexed |
| total_credits | Integer | No | - | total credits from transaction |
| creator_credits | Integer | No | - | credits allocated to creator |
| platform_credits | Integer | No | - | credits allocated to platform |
| revenue_share_percentage | Numeric(5,2) | No | - | share % at time of transaction |
| status | Enum(RevenueStatus) | No | RevenueStatus.PENDING | indexed |
| payout_reference | String(255) | Yes | - | e.g. Stripe transfer ID |
| notes | Text | Yes | - | - |

**Relationships:**
- `agent_pricing` -> `AgentPricing` (many-to-one), back_populates `revenue_records`
- `tenant` -> `Tenant` (many-to-one), back_populates `agent_revenues`
- `transaction` -> `CreditTransaction` (many-to-one), back_populates `agent_revenue`

**Enums used:**
- `RevenueStatus`: PENDING, PROCESSING, PAID, FAILED

---

### `agent_roles`
**Model:** `AgentRole` — source: `models/agent_role.py`
**Mixins:** BaseModel, TenantMixin
**Description:** Role templates (PM, QA, BA, etc.) defining behavior, system-prompt templates, and suggested tools for agents.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK (BaseModel) |
| created_at / updated_at | DateTime(tz) | No | now() | BaseModel |
| tenant_id | UUID | No | - | TenantMixin, indexed; null for system templates (note: TenantMixin declares nullable=False, but docstring says nullable for system templates — see code note below) |
| role_type | String(50) | No | - | indexed; project_manager, qa_engineer, etc. |
| role_name | String(255) | No | - | human-readable |
| description | Text | Yes | - | - |
| system_prompt_template | Text | No | - | placeholders: {project_name}, {project_description}, {human_name} |
| suggested_tools | JSON | Yes | list | tool names suggested for role |
| default_capabilities | JSON | Yes | dict | default capabilities/permissions |
| is_system_template | Boolean | No | False | read-only system template flag |

**Relationships:** None declared

**Enums used:**
- `AgentRoleType` (defined but not directly bound to a column; role_type is a plain String): PROJECT_MANAGER, PRODUCT_OWNER, QA_ENGINEER, CODE_REVIEWER, BUSINESS_ANALYST, SCRUM_MASTER, TECH_LEAD, CUSTOM

---

### `agent_sub_agents`
**Model:** `AgentSubAgent` — source: `models/agent_sub_agent.py`
**Mixins:** BaseModel
**Description:** Junction table for parent-child agent relationships enabling multi-agent/workflow systems.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK (BaseModel) |
| created_at / updated_at | DateTime(tz) | No | now() | BaseModel |
| parent_agent_id | UUID | No | - | FK -> agents.id (CASCADE), indexed |
| sub_agent_id | UUID | No | - | FK -> agents.id (CASCADE), indexed |
| execution_order | Integer | No | 0 | - |
| is_active | Boolean | No | True | - |
| execution_config | JSONB | Yes | - | ADK-style workflow config: input_keys, output_key, condition, timeout_seconds, retry_on_error |
| config | JSONB | Yes | - | legacy config field, kept for backward compatibility |

**Relationships:**
- `sub_agent` -> `Agent` (many-to-one), via `sub_agent_id`
- `parent_agent` -> `Agent` (many-to-one), via `parent_agent_id`

---

### `agent_subscriptions`
**Model:** `AgentSubscription` — source: `models/agent_subscription.py`
**Mixins:** BaseModel
**Description:** Email subscription to an agent's scheduled task output/report (distinct from paid access — see AgentUserSubscription).

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK (BaseModel) |
| created_at / updated_at | DateTime(tz) | No | now() | BaseModel |
| agent_id | UUID | No | - | FK -> agents.id (CASCADE), indexed |
| email | String(255) | No | - | - |
| unsubscribe_token | UUID | No | uuid4 | unique |
| is_active | Boolean | No | True | - |
| paid_subscription_id | UUID | Yes | - | FK -> agent_user_subscriptions.id (SET NULL); NULL = free subscription |

**Constraints:** UniqueConstraint(agent_id, email) named `uq_agent_subscription_agent_email`

**Relationships:**
- `agent` -> `Agent` (many-to-one), back_populates `subscriptions`

---

### `agent_templates`
**Model:** `AgentTemplate` — source: `models/agent_template.py`
**Mixins:** BaseModel
**Description:** Pre-built role-based agent configurations that users can clone to quickly create new agents.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK (BaseModel) |
| created_at / updated_at | DateTime(tz) | No | now() | BaseModel |
| name | String(255) | No | - | indexed |
| slug | String(255) | No | - | unique, indexed |
| description | Text | Yes | - | - |
| category | String(100) | No | - | indexed; e.g. Product, Engineering |
| system_prompt | Text | No | - | - |
| tags | JSON | Yes | list | for search/filtering |
| suggested_tools | JSON | Yes | list | suggested tool integrations |
| icon | String(50) | Yes | - | icon identifier |
| color | String(20) | Yes | - | theme color hex |
| is_active | Boolean | No | True | visibility flag |
| usage_count | Integer | No | 0 | times used |

**Relationships:** None declared

---

### `agent_tools`
**Model:** `AgentTool` — source: `models/agent_tool.py`
**Mixins:** BaseModel
**Description:** Agent-specific tool configurations (encrypted API keys/settings per tool per agent).

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK (BaseModel) |
| created_at / updated_at | DateTime(tz) | No | now() | BaseModel |
| agent_id | UUID | No | - | FK -> agents.id (CASCADE), indexed |
| tool_name | String(100) | No | - | indexed; e.g. web_search, github, GMAIL |
| config | JSONB | No | dict | tool config (API keys, settings) |
| enabled | Boolean | No | True | indexed |
| oauth_app_id | Integer | Yes | - | FK -> oauth_apps.id (SET NULL), indexed |
| custom_tool_id | UUID | Yes | - | FK -> custom_tools.id (CASCADE), indexed |
| operation_id | String(100) | Yes | - | specific operation ID from custom tool's OpenAPI schema |
| slack_bot_id | UUID | Yes | - | FK -> slack_bots.id (SET NULL), indexed |

**Constraints:** UniqueConstraint(agent_id, tool_name) named `uq_agent_tool`

**Relationships:**
- `agent` -> `Agent` (many-to-one), back_populates `tools`
- `oauth_app` -> `OAuthApp` (many-to-one), via `oauth_app_id`
- `custom_tool` -> `CustomTool` (many-to-one), via `custom_tool_id`
- `slack_bot` -> `SlackBot` (many-to-one), via `slack_bot_id`

---

### `agent_tool_call_logs`
**Model:** `AgentToolCallLog` — source: `models/agent_tool_call_log.py`
**Mixins:** BaseModel
**Description:** Persisted tool-call telemetry beyond the 24h Redis TTL. Deliberately has no FK constraints so rows survive agent/conversation deletion.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK (BaseModel) |
| created_at / updated_at | DateTime(tz) | No | now() | BaseModel |
| tenant_id | UUID | No | - | no FK constraint (by design) |
| agent_id | UUID | Yes | - | no FK constraint |
| conversation_id | UUID | Yes | - | no FK constraint |
| message_id | UUID | Yes | - | no FK constraint |
| tool_name | String(255) | No | - | - |
| tool_args | JSONB | Yes | - | - |
| tool_result | JSONB | Yes | - | truncated to 2 KB |
| success | Boolean | No | true (server_default) | - |
| duration_ms | Integer | Yes | - | - |
| retry_count | Integer | No | 0 (server_default) | - |
| error_message | Text | Yes | - | - |

**Indexes:** `ix_tool_call_tenant_agent_created` (tenant_id, agent_id, created_at), `ix_tool_call_conversation_created` (conversation_id, created_at), `ix_tool_call_tenant_success` (tenant_id, success)

**Relationships:** None declared

---

### `agent_users`
**Model:** `AgentUser` — source: `models/agent_user.py`
**Mixins:** BaseModel
**Description:** Links accounts to agents they interact with, tracking usage/engagement metrics. Actual user profile data lives in the `accounts` table.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK (BaseModel) |
| created_at / updated_at | DateTime(tz) | No | now() | BaseModel |
| agent_id | UUID | No | - | FK -> agents.id (CASCADE), indexed |
| account_id | UUID | No | - | FK -> accounts.id (CASCADE), indexed |
| tenant_id | UUID | No | - | FK -> tenants.id (CASCADE), indexed; agent owner's tenant |
| source | String(50) | No | - | indexed; widget, api, slack, public_page, etc. |
| source_details | JSONB | Yes | - | widget_id, channel_id, referrer, etc. |
| session_count | Integer | No | 0 | - |
| message_count | Integer | No | 0 | - |
| user_metadata | JSONB | Yes | - | preferences, tags, etc. |
| notes | Text | Yes | - | internal notes |

**Relationships:**
- `agent` -> `Agent` (many-to-one), backref `agent_users` (passive_deletes)
- `account` -> `Account` (many-to-one), backref `agent_interactions`
- `tenant` -> `Tenant` (many-to-one)

---

### `agent_user_subscriptions`
**Model:** `AgentUserSubscription` — source: `models/agent_user_subscription.py`
**Mixins:** BaseModel
**Description:** Paid access subscription granting a user the right to chat with or receive emails from a monetized agent (distinct from `AgentSubscription`, which is for free email notification subscribers).

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK (BaseModel) |
| created_at / updated_at | DateTime(tz) | No | now() | BaseModel |
| agent_id | UUID | No | - | FK -> agents.id (CASCADE) |
| agent_pricing_id | UUID | No | - | FK -> agent_pricing.id (CASCADE); pricing at time of purchase |
| subscriber_tenant_id | UUID | Yes | - | FK -> tenants.id (SET NULL); null for guest checkouts |
| guest_email | String(255) | Yes | - | for guest (non-account) subscribers |
| guest_token_hash | String(64) | Yes | - | unique; SHA-256 hash of browser cookie token for guest access |
| stripe_subscription_id | String(255) | Yes | - | - |
| stripe_customer_id | String(255) | Yes | - | - |
| pricing_tier | String(30) | No | - | SESSION\|DAILY\|WEEKLY\|MONTHLY\|EMAIL_ONE_TIME\|EMAIL_MONTHLY |
| amount_cents | Integer | No | - | price paid at time of purchase |
| status | Enum(SubscriptionAccessStatus) | No | SubscriptionAccessStatus.ACTIVE | - |
| started_at | DateTime(tz) | No | now() | - |
| expires_at | DateTime(tz) | Yes | - | null = no expiry |
| cancelled_at | DateTime(tz) | Yes | - | - |

**Indexes:** `ix_agent_user_sub_agent_tenant` (agent_id, subscriber_tenant_id), `ix_agent_user_sub_tenant_status` (subscriber_tenant_id, status)

**Relationships:**
- `agent` -> `Agent` (many-to-one)
- `agent_pricing` -> `AgentPricing` (many-to-one), back_populates `user_subscriptions`
- `subscriber_tenant` -> `Tenant` (many-to-one)

**Enums used:**
- `SubscriptionAccessStatus`: ACTIVE, CANCELLED, EXPIRED

---

### `agent_versions`
**Model:** `AgentVersion` — source: `models/agent_version.py`
**Mixins:** BaseModel
**Description:** Version snapshot of an agent's configuration for rollback and audit history.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK (BaseModel) |
| created_at / updated_at | DateTime(tz) | No | now() | BaseModel |
| agent_id | UUID | No | - | FK -> agents.id (CASCADE), indexed |
| tenant_id | UUID | No | - | indexed; no FK constraint declared |
| created_by | UUID | Yes | - | FK -> accounts.id (SET NULL) |
| version_number | Integer | No | - | auto-incremented per agent (app-level) |
| change_description | String(500) | Yes | - | optional commit message |
| snapshot | JSONB | No | - | full snapshot of mutable agent fields at this point in time |
| changed_fields | JSONB | Yes | - | which fields changed from previous version |

**Relationships:**
- `agent` -> `Agent` (many-to-one), via `agent_id`
- `created_by_account` -> `Account` (many-to-one), via `created_by`

---

### `agent_webhooks`
**Model:** `AgentWebhook` — source: `models/agent_webhook.py`
**Mixins:** BaseModel
**Description:** Webhook configuration for triggering agents from external events (GitHub, ClickUp, Jira, Slack, custom).

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK (BaseModel) |
| created_at / updated_at | DateTime(tz) | No | now() | BaseModel |
| agent_id | UUID | No | - | FK -> agents.id (CASCADE), indexed |
| name | String(255) | No | - | webhook name/description |
| provider | String(50) | No | - | indexed; github, clickup, jira, slack, custom |
| event_types | JSONB | Yes | - | e.g. ['pull_request', 'issue', 'task_updated'] |
| webhook_url | String(500) | No | - | unique, indexed |
| secret | Text | Yes | - | encrypted webhook secret |
| is_active | Boolean | No | True | indexed |
| config | JSONB | Yes | - | filters, conditions, mappings |
| retry_config | JSONB | Yes | {max_retries:3, retry_delay:60} | - |
| success_count | Integer | No | 0 | - |
| failure_count | Integer | No | 0 | - |
| last_triggered_at | DateTime(tz) | Yes | - | - |

**Indexes:** `idx_webhook_active_provider` (is_active, provider)

**Relationships:**
- `agent` -> `Agent` (many-to-one), backref `webhooks` (passive_deletes)
- `events` -> `AgentWebhookEvent` (one-to-many), back_populates `webhook`, cascade delete-orphan, ordered by created_at desc

---

### `agent_webhook_events`
**Model:** `AgentWebhookEvent` — source: `models/agent_webhook.py`
**Mixins:** BaseModel
**Description:** Individual webhook event deliveries and their processing status/results.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK (BaseModel) |
| created_at / updated_at | DateTime(tz) | No | now() | BaseModel |
| webhook_id | UUID | No | - | FK -> agent_webhooks.id (CASCADE), indexed |
| event_id | String(255) | Yes | - | indexed; external event ID from provider |
| event_type | String(100) | No | - | indexed |
| payload | JSONB | No | - | full webhook payload |
| parsed_data | JSONB | Yes | - | - |
| status | String(50) | No | "pending" | indexed; pending/processing/success/failed/retry |
| error_message | Text | Yes | - | - |
| retry_count | Integer | No | 0 | - |
| agent_execution_id | String(255) | Yes | - | associated agent execution/conversation ID |
| processing_started_at | DateTime(tz) | Yes | - | - |
| processing_completed_at | DateTime(tz) | Yes | - | - |

**Indexes:** `idx_webhook_event_status` (webhook_id, status), `idx_webhook_event_created` (webhook_id, created_at), `idx_event_type_status` (event_type, status), `idx_webhook_event_delivery_id` (webhook_id, event_id) — composite for replay protection

**Relationships:**
- `webhook` -> `AgentWebhook` (many-to-one), back_populates `events`

---

## Mixin Reference (from `models/base.py`)

- **`BaseModel`** (abstract): `id` (UUID PK, default uuid4), `created_at` (DateTime tz, default now()), `updated_at` (DateTime tz, default now(), onupdate now()). Auto-generates `__tablename__` from CamelCase class name (snake_case + "s"). Provides `to_dict()`, `update_from_dict()` (blocks mass-assignment of protected fields: id, created_at, updated_at, tenant_id, password_hash, password_encrypted, api_key, secret, token, status, deleted_at, is_admin, is_platform_admin, role, permissions, two_factor_secret, reset_token, verification_token).
- **`TenantMixin`**: `tenant_id` (UUID, not null, indexed).
- **`SoftDeleteMixin`**: `deleted_at` (DateTime tz, nullable), `deleted_by` (UUID, nullable). Provides `is_deleted` property, `soft_delete()`, `restore()`.
- **`StatusMixin`**: `status` (String(50), not null, default "ACTIVE", indexed). Provides `is_active` property.
- **`TimestampMixin`**: `created_at`, `updated_at` (same as in BaseModel — used standalone by models that don't need the UUID PK behavior, though in this batch it's always combined with BaseModel).

Note: Several models in this batch (`AgentA2ATask`, `AgentApprovalRequest`) inherit directly from `Base` (not `BaseModel`) and manually redeclare `id`/`created_at`/`updated_at` columns without FK constraints on their tenant/agent reference columns — this is a deliberate pattern for high-volume/ephemeral tables that must survive parent-row deletion or avoid FK overhead.

## Batch B: Apps, Conversations, Documents, Billing

> Base mixin reference (from `models/base.py`):
> - `BaseModel`: abstract base = `UUIDMixin` + `TimestampMixin` + to_dict/update_from_dict helpers. Adds `id` (UUID, PK, default uuid4), `created_at` (timestamptz, not null), `updated_at` (timestamptz, not null, onupdate=now).
> - `TenantMixin`: adds `tenant_id` (UUID, not null, indexed) — **no FK constraint**.
> - `SoftDeleteMixin`: adds `deleted_at` (timestamptz, nullable), `deleted_by` (UUID, nullable).
> - `StatusMixin`: adds `status` (String(50), not null, default "ACTIVE", indexed). Not used by any model in this batch (models below define their own `status` columns directly).
> - Several files in this batch bypass `BaseModel` and instead inherit `Base` directly with `UUIDMixin`/`TimestampMixin`/`SoftDeleteMixin` piecemeal (`App`, `Conversation`, `ConversationShare`), or inherit `Base` and hand-declare `id`/`created_at`/`updated_at` themselves with **no timezone on the DateTime columns** (`AutomationSequence`, `AutomationStep`, `AutomationExecution`, `FollowupItem`, `FollowupHistory`, `FollowupConfig`, `GhostwriterDraft`, `Chart`). This is called out per table below.

---

### `agent_widgets`
**Model:** `AgentWidget` — source: `models/agent_widget.py`
**Mixins:** BaseModel, TenantMixin
**Description:** Embedded HTML/JS widget configuration exposing an Agent to external websites.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK (BaseModel) |
| created_at | DateTime(tz) | No | now() | BaseModel |
| updated_at | DateTime(tz) | No | now() | BaseModel, onupdate=now() |
| tenant_id | UUID | No | - | indexed (TenantMixin), no FK |
| agent_id | UUID | No | - | FK -> agents.id (ondelete CASCADE), indexed |
| widget_name | String(255) | No | - | |
| api_key | Text | No | - | SECURITY: encrypted API key |
| key_prefix | String(32) | Yes | - | unique, indexed; first 16 chars of key for lookup |
| allowed_domains | ARRAY(Text) | Yes | - | null = all domains allowed |
| theme_config | JSONB | Yes | - | widget appearance/behavior config |
| rate_limit | Integer | No | 100 | max requests/hour |
| is_active | Boolean | No | True | indexed |
| identity_secret | Text | Yes | - | SECURITY: encrypted HMAC secret |
| identity_verification_required | Boolean | No | False | |
| enable_agent_routing | Boolean | No | False | when True, agent resolved via widget_agent_routes table |
| mobile_allowed | Boolean | No | False | when True, Origin header check skipped |
| fcm_server_key | Text | Yes | - | SECURITY: encrypted FCM server key |

**Relationships:**
- `agent` -> `Agent` (many-to-one), back_populates `widgets`
- `routes` -> `WidgetAgentRoute` (one-to-many), cascade `all, delete-orphan`

---

### `widget_analytics`
**Model:** `WidgetAnalytics` — source: `models/agent_widget.py`
**Mixins:** BaseModel
**Description:** Usage analytics per widget session.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK (BaseModel) |
| created_at | DateTime(tz) | No | now() | BaseModel |
| updated_at | DateTime(tz) | No | now() | BaseModel |
| widget_id | UUID | No | - | FK -> agent_widgets.id (ondelete CASCADE), indexed |
| session_id | String(255) | No | - | indexed |
| messages_count | Integer | No | 0 | |
| domain | String(255) | Yes | - | indexed |
| user_agent | Text | Yes | - | |

**Relationships:**
- `widget` -> `AgentWidget` (many-to-one)

---

### `analysis_jobs`
**Model:** `AnalysisJob` — source: `models/analysis_job.py`
**Mixins:** BaseModel, TenantMixin
**Description:** Tracks background database query/write jobs.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK (BaseModel) |
| created_at | DateTime(tz) | No | now() | BaseModel |
| updated_at | DateTime(tz) | No | now() | BaseModel |
| tenant_id | UUID | No | - | indexed (TenantMixin), no FK |
| agent_id | UUID | No | - | no FK constraint |
| conversation_id | UUID | No | - | no FK constraint |
| status | Enum(`JobStatus`) (`analysis_job_status`) | No | PENDING | |
| job_type | Enum(`JobType`) (`analysis_job_type`) | No | READ | |
| source_type | String(50) | Yes | - | |
| connection_id | UUID | Yes | - | |
| query | Text | Yes | - | |
| analysis_spec | JSONB | Yes | dict | |
| result_summary | JSONB | Yes | - | |
| write_log | JSONB | Yes | - | |
| rows_processed | Integer | Yes | - | |
| error | Text | Yes | - | |
| started_at | DateTime(tz) | Yes | - | |
| completed_at | DateTime(tz) | Yes | - | |

**Relationships:** none declared.

**Enums used:**
- `JobStatus`: PENDING, RUNNING, COMPLETED, FAILED
- `JobType`: READ, WRITE

---

### `apps`
**Model:** `App` — source: `models/app.py`
**Mixins:** UUIDMixin (id), TimestampMixin (created_at, updated_at), SoftDeleteMixin (deleted_at, deleted_by) — inherits `Base` directly, NOT the combined `BaseModel`
**Description:** A configured AI application with prompts/model settings; container for Conversations.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK (UUIDMixin) |
| created_at | DateTime(tz) | No | now() | TimestampMixin |
| updated_at | DateTime(tz) | No | now() | TimestampMixin |
| deleted_at | DateTime(tz) | Yes | - | SoftDeleteMixin |
| deleted_by | UUID | Yes | - | SoftDeleteMixin |
| tenant_id | UUID | No | - | FK -> tenants.id |
| created_by | UUID | No | - | FK -> accounts.id |
| updated_by | UUID | Yes | - | FK -> accounts.id |
| name | String(255) | No | - | |
| description | Text | Yes | - | |
| mode | Enum(`AppMode`, non-native, len 50) | No | CHAT | |
| icon | String(255) | No (default) | "🤖" | |
| icon_background | String(50) | No (default) | "#6366F1" | |
| model_config | JSON | No | dict | |
| app_config | JSON | No | dict | |
| status | Enum(`AppStatus`, non-native, len 50) | No | DRAFT | |

**Relationships:**
- `tenant` -> `Tenant` (many-to-one), back_populates `apps`
- `creator` -> `Account` (many-to-one, via `created_by`), back_populates `created_apps`
- `updater` -> `Account` (many-to-one, via `updated_by`), back_populates `updated_apps`
- `conversations` -> `Conversation` (one-to-many), cascade `all, delete-orphan`

**Enums used:**
- `AppMode`: COMPLETION, CHAT, AGENT, WORKFLOW
- `AppStatus`: DRAFT, ACTIVE, INACTIVE, ARCHIVED

---

### `app_reviews`
**Model:** `AppReview` — source: `models/app_review.py`
**Mixins:** BaseModel
**Description:** Individual app store review with sentiment/topic analysis results.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK (BaseModel) |
| created_at | DateTime(tz) | No | now() | BaseModel |
| updated_at | DateTime(tz) | No | now() | BaseModel |
| app_store_source_id | UUID | No | - | FK -> app_store_sources.id (ondelete CASCADE) |
| review_id | String(255) | No | - | store-specific review ID |
| author_name | String(255) | Yes | - | |
| rating | Integer | No | - | 1-5 stars |
| title | Text | Yes | - | |
| content | Text | No | - | |
| language | String(10) | Yes | - | e.g. 'en' |
| country | String(10) | Yes | - | e.g. 'US' |
| app_version | String(50) | Yes | - | |
| device_type | String(100) | Yes | - | |
| review_date | DateTime(tz) | No | - | |
| thumbs_up_count | Integer | Yes | 0 | |
| sentiment | String(50) | Yes | - | positive/negative/neutral/mixed |
| sentiment_score | Float | Yes | - | -1 to 1 |
| topics | JSONB | Yes | - | |
| issues | JSONB | Yes | - | with severity levels |
| features_mentioned | JSONB | Yes | - | |
| has_response | Boolean | No | False | |
| response_text | Text | Yes | - | |
| response_date | DateTime(tz) | Yes | - | |

**Relationships:**
- `source` -> `AppStoreSource` (many-to-one, via `app_store_source_id`), back_populates `reviews`

**Enums used:**
- `ReviewSentiment` (declared, used informally via `sentiment` String column): POSITIVE, NEGATIVE, NEUTRAL, MIXED

---

### `app_store_sources`
**Model:** `AppStoreSource` — source: `models/app_store_source.py`
**Mixins:** BaseModel, TenantMixin
**Description:** Configured app store source (Google Play/Apple) for collecting reviews, linked to a knowledge base.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK (BaseModel) |
| created_at | DateTime(tz) | No | now() | BaseModel |
| updated_at | DateTime(tz) | No | now() | BaseModel |
| tenant_id | UUID | No | - | indexed (TenantMixin), no FK |
| knowledge_base_id | Integer | Yes | - | FK -> knowledge_bases.id (ondelete CASCADE) |
| store_type | String(50) | No | - | google_play or apple_app_store |
| app_id | String(255) | No | - | package name / App ID |
| app_name | String(255) | No | - | |
| sync_frequency | String(50) | No | SyncFrequency.DAILY | daily/weekly/monthly |
| last_sync_at | DateTime(tz) | Yes | - | |
| next_sync_at | DateTime(tz) | Yes | - | |
| min_rating | Integer | Yes | - | filter 1-5 |
| languages | JSONB | Yes | - | list of language codes |
| countries | JSONB | Yes | - | list of country codes |
| status | String(50) | No | SourceStatus.ACTIVE | active/paused/error |
| total_reviews_collected | Integer | No | 0 | |
| config | JSONB | Yes | - | |
| last_error | Text | Yes | - | |

**Relationships:**
- `knowledge_base` -> `KnowledgeBase` (many-to-one), back_populates `app_store_sources`
- `reviews` -> `AppReview` (one-to-many), cascade `all, delete-orphan`
- `analytics` -> `ReviewAnalytics` (one-to-many), cascade `all, delete-orphan`

**Enums used:**
- `StoreType`: GOOGLE_PLAY, APPLE_APP_STORE
- `SyncFrequency`: DAILY, WEEKLY, MONTHLY
- `SourceStatus`: ACTIVE, PAUSED, ERROR

---

### `automation_sequences`
**Model:** `AutomationSequence` — source: `models/automation_sequence.py`
**Mixins:** None — inherits `Base` directly; `id`/`created_at`/`updated_at` hand-declared (plain `DateTime`, **no timezone**)
**Description:** Defines a series of automated follow-up steps triggered by client-interaction events (e.g. negotiation silence, payment link sent).

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK |
| tenant_id | UUID | No | - | FK -> tenants.id, indexed |
| name | String(255) | No | - | |
| trigger_event | String(100) | No | - | indexed; e.g. mid_negotiation_silence, post_quote_silence, payment_link_sent_standard |
| client_type | String(50) | Yes | "all" | 'new'/'recurring'/'all' |
| is_active | Boolean | Yes | True | indexed |
| priority | Integer | Yes | 10 | lower = higher priority |
| description | Text | Yes | - | |
| extra_metadata | JSON | Yes | - | |
| created_at | DateTime (no tz) | No | utcnow | |
| updated_at | DateTime (no tz) | Yes | utcnow | onupdate=utcnow |

**Relationships:**
- `tenant` -> `Tenant` (many-to-one)
- `steps` -> `AutomationStep` (one-to-many), cascade `all, delete-orphan`, ordered by `step_number`
- `executions` -> `AutomationExecution` (one-to-many), back_populates `sequence`

---

### `automation_steps`
**Model:** `AutomationStep` — source: `models/automation_sequence.py`
**Mixins:** None — inherits `Base` directly; hand-declared `id`/timestamps (no timezone)
**Description:** Individual timed step (message + CRM action) within an automation sequence.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK |
| sequence_id | UUID | No | - | FK -> automation_sequences.id, indexed |
| step_number | Integer | No | - | |
| delay_hours | Integer | No | - | hours from previous step/trigger |
| message_template | Text | No | - | supports `{client_name}`, `{order_id}`, etc. placeholders |
| crm_action | String(100) | Yes | - | update_lead_status/add_comment/mark_priority/escalate |
| crm_action_data | JSON | Yes | - | |
| additional_action | String(100) | Yes | - | notify_team/escalate_senior/mark_urgent |
| additional_action_data | JSON | Yes | - | |
| is_final_step | Boolean | Yes | False | |
| escalate_if_no_response | Boolean | Yes | False | |
| notes | Text | Yes | - | |
| created_at | DateTime (no tz) | No | utcnow | |
| updated_at | DateTime (no tz) | Yes | utcnow | onupdate=utcnow |

**Relationships:**
- `sequence` -> `AutomationSequence` (many-to-one), back_populates `steps`

---

### `automation_executions`
**Model:** `AutomationExecution` — source: `models/automation_sequence.py`
**Mixins:** None — inherits `Base` directly; hand-declared `id`/timestamps (no timezone)
**Description:** Tracks a running instance of an automation sequence for a specific client/conversation.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK |
| tenant_id | UUID | No | - | FK -> tenants.id, indexed |
| sequence_id | UUID | No | - | FK -> automation_sequences.id, indexed |
| conversation_id | String(255) | No | - | indexed |
| client_id | String(255) | No | - | indexed |
| order_id | String(255) | Yes | - | indexed |
| trigger_event | String(100) | No | - | |
| status | String(50) | No | "active" | indexed; active/completed/stopped/failed/escalated |
| current_step_number | Integer | No | 1 | alias property `current_step` |
| next_run_at | DateTime (no tz) | No | - | indexed; alias property `next_step_at` |
| completed_steps | JSON | Yes | list | list of step numbers; alias `steps_completed` |
| failed_steps | JSON | Yes | list | |
| client_responded_at | DateTime (no tz) | Yes | - | |
| escalated_at | DateTime (no tz) | Yes | - | |
| escalated_to | String(255) | Yes | - | |
| stopped_at | DateTime (no tz) | Yes | - | |
| stop_reason | String(100) | Yes | - | |
| context_data | JSON | Yes | - | used for template replacement / step_history |
| notes | Text | Yes | - | |
| error_message | Text | Yes | - | |
| created_at | DateTime (no tz) | No | utcnow | |
| updated_at | DateTime (no tz) | Yes | utcnow | onupdate=utcnow |
| completed_at | DateTime (no tz) | Yes | - | |

**Relationships:**
- `tenant` -> `Tenant` (many-to-one)
- `sequence` -> `AutomationSequence` (many-to-one), back_populates `executions`

---

### `brain_domains`
**Model:** `BrainDomain` — source: `models/brain_domain.py`
**Mixins:** BaseModel
**Description:** Tenant-owned, named/weighted grouping of DataSource records defining a "Company Brain" knowledge silo (e.g. trading, engineering).

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK (BaseModel) |
| created_at | DateTime(tz) | No | now() | BaseModel |
| updated_at | DateTime(tz) | No | now() | BaseModel |
| tenant_id | UUID | No | - | FK -> tenants.id (CASCADE), indexed; unique with `slug` (`uq_brain_domain_tenant_slug`) |
| name | String(120) | No | - | e.g. 'Trading' |
| slug | String(80) | No | - | indexed; permission-safe id, unique per tenant |
| description | Text | Yes | - | passed to LLM query classifier |
| rerank_weight | Float | No | 1.0 | multiplier on result scores |
| is_active | Boolean | No | True | indexed |
| knowledge_base_id | Integer | Yes | - | FK -> knowledge_bases.id (SET NULL), indexed |

**Relationships:**
- `tenant` -> `Tenant` (many-to-one, via `tenant_id`)
- `knowledge_base` -> `KnowledgeBase` (many-to-one, via `knowledge_base_id`)
- `data_sources` -> `DataSource` (one-to-many), back_populates `brain_domain`

---

### `charts`
**Model:** `Chart` — source: `models/chart.py`
**Mixins:** None — inherits `Base` directly; hand-declared `id`/timestamps (plain `DateTime`, tz stripped before storage — column is TIMESTAMP WITHOUT TIME ZONE)
**Description:** Stores chart configuration/data generated by an agent within a conversation.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK |
| tenant_id | UUID | No | - | FK -> tenants.id |
| agent_id | UUID | Yes | - | FK -> agents.id |
| conversation_id | UUID | Yes | - | FK -> conversations.id |
| message_id | UUID | Yes | - | FK -> messages.id |
| title | String(255) | No | - | |
| description | Text | Yes | - | |
| chart_type | String(50) | No | - | bar, line, pie, scatter, etc. |
| library | String(50) | No | "chartjs" | chartjs or plotly |
| config | JSON | No | - | Chart.js/Plotly config |
| data | JSON | No | - | chart data |
| query | Text | Yes | - | original query that generated the data |
| created_at | DateTime (no tz) | No | now (tz stripped) | |
| updated_at | DateTime (no tz) | No | now (tz stripped) | onupdate |

**Relationships:**
- `tenant` -> `Tenant`, back_populates `charts`
- `agent` -> `Agent`, back_populates `charts`
- `conversation` -> `Conversation`, back_populates `charts`
- `message` -> `Message`, back_populates `charts`

---

### `client_module_schedules`
**Model:** `ClientModuleSchedule` — source: `models/client_module_schedule.py`
**Mixins:** BaseModel
**Description:** Tracks upcoming module/assignment schedule for recurring clients, enabling instant recurring quotes.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK (BaseModel) |
| created_at | DateTime(tz) | No | now() | BaseModel |
| updated_at | DateTime(tz) | No | now() | BaseModel |
| tenant_id | UUID | No | - | indexed, no FK |
| client_id | String(255) | No | - | indexed |
| client_phone | String(50) | Yes | - | indexed |
| client_email | String(255) | Yes | - | indexed |
| university | String(255) | No | - | |
| degree | String(255) | No | - | |
| course_code | String(100) | Yes | - | |
| course_name | String(255) | Yes | - | |
| module_code | String(100) | Yes | - | indexed |
| module_name | String(255) | No | - | |
| assignment_number | Integer | Yes | - | |
| assignment_type | String(100) | No | - | Assignment/Essay/Thesis/etc. |
| due_date | Date | No | - | indexed |
| semester | String(50) | Yes | - | e.g. "Fall 2024" |
| academic_year | String(20) | Yes | - | e.g. "2024-2025" |
| status | String(50) | No | 'scheduled' | indexed; scheduled/in_progress/completed/cancelled |
| order_id | String(255) | Yes | - | indexed |
| order_placed_date | Date | Yes | - | |
| order_completed_date | Date | Yes | - | |
| last_quoted_price | String(20) | Yes | - | |
| last_paid_price | String(20) | Yes | - | |
| is_urgent | Boolean | Yes | False | |
| is_bundle_part | Boolean | Yes | False | part of whole-module bundle |
| crm_order_id | String(255) | Yes | - | indexed |
| crm_client_id | String(255) | Yes | - | indexed |
| notes | Text | Yes | - | |
| custom_data | JSONB | Yes | - | |

**Relationships:** none declared.

---

### `conversations` — **MERGED, see Unified Collections section below**
> Backend's original `conversations` table has been merged with the AI Engine's `conversations` table into a single canonical `conversations` collection. See [Unified Collection: conversations](#unified-collection-conversations).

---

### `conversation_shares`
**Model:** `ConversationShare` — source: `models/conversation_share.py`
**Mixins:** UUIDMixin (id), TimestampMixin (created_at, updated_at) — inherits `Base` directly
**Description:** Time-limited, publicly accessible share link to a conversation; only the SHA-256 hash of the share token is persisted.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK |
| created_at | DateTime(tz) | No | now() | |
| updated_at | DateTime(tz) | No | now() | |
| conversation_id | UUID | No | - | FK -> conversations.id (ondelete CASCADE) |
| tenant_id | UUID | No | - | indexed, no FK |
| created_by | UUID | No | - | FK -> accounts.id (ondelete CASCADE) |
| share_token_hash | String(64) | No | - | SHA-256 hex digest; unique index `ix_conversation_shares_token_hash` |
| expires_at | DateTime(tz) | No | - | |
| revoked_at | DateTime(tz) | Yes | None | composite index with `conversation_id` (`ix_conversation_shares_conversation_id`) |

**Relationships:** none declared (FKs only).

---

### `creator_profiles`
**Model:** `CreatorProfile` — source: `models/creator_profile.py`
**Mixins:** BaseModel
**Description:** Public creator/developer profile, one per tenant, for marketplace/monetization features.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK (BaseModel) |
| created_at | DateTime(tz) | No | now() | BaseModel |
| updated_at | DateTime(tz) | No | now() | BaseModel |
| tenant_id | UUID | No | - | FK -> tenants.id (CASCADE), unique, indexed |
| username | String(50) | No | - | unique, indexed; public URL segment |
| display_name | String(255) | Yes | - | |
| bio | Text | Yes | - | |
| avatar_url | String(500) | Yes | - | |
| banner_image_url | String(500) | Yes | - | |
| website_url | String(500) | Yes | - | |
| twitter_url | String(500) | Yes | - | |
| linkedin_url | String(500) | Yes | - | |
| github_url | String(500) | Yes | - | |
| stripe_account_id | String(255) | Yes | - | Stripe Connect account ID |
| stripe_onboarding_complete | Boolean | No | False | |
| is_public | Boolean | No | True | |
| total_earnings_credits | Integer | No | 0 | |

**Relationships:**
- `tenant` -> `Tenant` (many-to-one), back_populates `creator_profile`

---

### `credit_balances`
**Model:** `CreditBalance` — source: `models/credit_balance.py`
**Mixins:** BaseModel
**Description:** Current credit balance per tenant.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK (BaseModel) |
| created_at | DateTime(tz) | No | now() | BaseModel |
| updated_at | DateTime(tz) | No | now() | BaseModel |
| tenant_id | UUID | No | - | FK -> tenants.id (CASCADE), unique, indexed |
| total_credits | Integer | No | 0 | |
| used_credits | Integer | No | 0 | |
| available_credits | Integer | No | 0 | computed field |
| last_reset_at | DateTime(tz) | Yes | - | |

**Relationships:**
- `tenant` -> `Tenant` (many-to-one), back_populates `credit_balance`
- `transactions` -> `CreditTransaction` (one-to-many), back_populates `credit_balance`, ordered by `created_at desc`

---

### `credit_topups`
**Model:** `CreditTopup` — source: `models/credit_topup.py`
**Mixins:** BaseModel
**Description:** Records a credit purchase/top-up (Stripe or Paddle).

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK (BaseModel) |
| created_at | DateTime(tz) | No | now() | BaseModel |
| updated_at | DateTime(tz) | No | now() | BaseModel |
| tenant_id | UUID | No | - | FK -> tenants.id (CASCADE), indexed |
| credits | Integer | No | - | number of credits purchased |
| amount | Numeric(10,2) | No | - | amount paid |
| status | Enum(`TopupStatus`) | No | PENDING | indexed |
| payment_method | String(50) | Yes | - | e.g. stripe, paddle |
| payment_provider | String(20) | No | "stripe" | indexed; 'stripe' or 'paddle' |
| stripe_payment_intent_id | String(255) | Yes | - | unique, indexed |
| paddle_transaction_id | String(255) | Yes | - | unique, indexed |
| completed_at | DateTime(tz) | Yes | - | |

**Relationships:**
- `tenant` -> `Tenant` (many-to-one), back_populates `credit_topups`

**Enums used:**
- `TopupStatus`: PENDING, PROCESSING, COMPLETED, FAILED, REFUNDED

---

### `credit_transactions`
**Model:** `CreditTransaction` — source: `models/credit_transaction.py`
**Mixins:** BaseModel
**Description:** Audit-trail record of every credit addition/deduction.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK (BaseModel) |
| created_at | DateTime(tz) | No | now() | BaseModel |
| updated_at | DateTime(tz) | No | now() | BaseModel |
| credit_balance_id | UUID | No | - | FK -> credit_balances.id (CASCADE), indexed |
| tenant_id | UUID | No | - | FK -> tenants.id (CASCADE), indexed |
| transaction_type | Enum(`TransactionType`) | No | - | indexed |
| amount | Integer | No | - | positive = addition, negative = deduction |
| balance_after | Integer | No | - | |
| description | Text | Yes | - | |
| reference_id | UUID | Yes | - | indexed; points to subscription/topup/etc. |
| reference_type | String(50) | Yes | - | |
| transaction_metadata | Text | Yes | - | JSON string |
| idempotency_key | String(255) | Yes | - | unique, indexed |

**Relationships:**
- `credit_balance` -> `CreditBalance` (many-to-one), back_populates `transactions`
- `tenant` -> `Tenant` (many-to-one), back_populates `credit_transactions`
- `agent_revenue` -> `AgentRevenue` (one-to-one), back_populates `transaction`

**Enums used:**
- `TransactionType`: PURCHASE, SUBSCRIPTION_ALLOCATION, USAGE, REFUND, ADJUSTMENT, AGENT_REVENUE
- `ActionType`: CHAT_MESSAGE, AGENT_EXECUTION, TOOL_USE, FILE_UPLOAD, KNOWLEDGE_BASE_QUERY, CHAT_MESSAGE_GPT4, CHAT_MESSAGE_GPT35, CHAT_MESSAGE_CLAUDE, CHAT_MESSAGE_GEMINI (used only as an application-level cost lookup, not a DB column type)

---

### `custom_tools`
**Model:** `CustomTool` — source: `models/custom_tool.py`
**Mixins:** BaseModel
**Description:** Custom tool imported from an OpenAPI spec, made available to agents.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK (BaseModel) |
| created_at | DateTime(tz) | No | now() | BaseModel |
| updated_at | DateTime(tz) | No | now() | BaseModel |
| tenant_id | UUID | No | - | FK -> tenants.id (CASCADE), indexed; unique with `name` (`uq_custom_tool_name`) |
| name | String(100) | No | - | indexed |
| description | Text | Yes | - | |
| openapi_schema | JSONB | No | - | complete OpenAPI spec |
| server_url | String(500) | No | - | |
| auth_type | String(20) | No | AuthType.NONE | |
| auth_config | JSONB | No | dict | encrypted authentication configuration |
| enabled | Boolean | No | True | indexed |
| icon | String(200) | Yes | - | |
| tags | JSONB | Yes | list | |

**Relationships:**
- `tenant` -> `Tenant` (many-to-one), back_populates `custom_tools`

**Enums used:**
- `AuthType`: NONE (none), BASIC (basic), BEARER (bearer), API_KEY (api_key), CUSTOM (custom)

---

### `daily_digests`
**Model:** `DailyDigest` — source: `models/daily_digest.py`
**Mixins:** BaseModel, TenantMixin
**Description:** Pre-computed nightly summary for a data source, generated by a Celery beat task.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK (BaseModel) |
| created_at | DateTime(tz) | No | now() | BaseModel |
| updated_at | DateTime(tz) | No | now() | BaseModel |
| tenant_id | UUID | No | - | indexed (TenantMixin), no FK; composite index with `digest_date` (`ix_daily_digests_tenant_date`) |
| data_source_id | Integer | No | - | FK -> data_sources.id (CASCADE), indexed; unique with `digest_date` (`uq_daily_digest_source_date`) |
| source_type | String(50) | No | - | |
| digest_date | Date | No | - | |
| structured_data | JSONB | No | dict | |
| summary_text | Text | Yes | - | |
| status | String(20) | No | DigestStatus.PENDING | indexed (`ix_daily_digests_status`) |
| error | Text | Yes | - | |
| items_processed | Integer | No | 0 | |

**Relationships:** none declared.

**Enums used:**
- `DigestStatus`: pending, processing, completed, failed

---

### `data_sources`
**Model:** `DataSource` — source: `models/data_source.py`
**Mixins:** BaseModel, TimestampMixin (redundant with BaseModel) — **note: `id` is overridden to `Integer` autoincrement PK, not the BaseModel UUID**
**Description:** External integration/connector configuration (Slack, Gmail, GitHub, etc.) feeding a knowledge base.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | Integer | No | autoincrement | PK (overrides BaseModel's UUID id) |
| created_at | DateTime(tz) | No | now() | BaseModel/TimestampMixin |
| updated_at | DateTime(tz) | No | now() | BaseModel/TimestampMixin |
| tenant_id | UUID | No | - | FK -> tenants.id (CASCADE), indexed |
| knowledge_base_id | Integer | Yes | - | FK -> knowledge_bases.id (SET NULL), indexed |
| name | String(255) | No | - | |
| type | Enum(`DataSourceType`) | No | - | indexed |
| status | Enum(`DataSourceStatus`) | No | INACTIVE | |
| oauth_app_id | Integer | Yes | - | FK -> oauth_apps.id (SET NULL) |
| access_token_encrypted | Text | Yes | - | |
| refresh_token_encrypted | Text | Yes | - | |
| token_expires_at | DateTime(tz) | Yes | - | |
| config | JSON | No | dict | e.g. `{workspace_id, channels}` for Slack |
| sync_enabled | Boolean | No | True | |
| sync_frequency_minutes | Integer | No | 60 | |
| last_sync_at | DateTime(tz) | Yes | - | |
| next_sync_at | DateTime(tz) | Yes | - | |
| total_documents | Integer | No | 0 | |
| last_error | Text | Yes | - | |
| brain_domain_id | UUID | Yes | - | FK -> brain_domains.id (SET NULL), indexed |
| custom_connector_config | JSON | No | dict | used when type=CUSTOM: `{connector_class, ...kwargs}` |

**Relationships:**
- `tenant` -> `Tenant`, back_populates `data_sources`
- `knowledge_base` -> `KnowledgeBase`, back_populates `data_sources`
- `oauth_app` -> `OAuthApp` (many-to-one)
- `brain_domain` -> `BrainDomain`, back_populates `data_sources`
- `documents` -> `Document` (one-to-many), cascade `all, delete-orphan`
- `data_source_documents` -> `DataSourceDocument` (one-to-many), cascade `all, delete-orphan`
- `sync_jobs` -> `DataSourceSyncJob` (one-to-many), cascade `all, delete-orphan`

**Enums used:**
- `DataSourceType`: SLACK, GMAIL, GOOGLE_DRIVE, NOTION, CONFLUENCE, GITHUB, GITLAB, TELEGRAM, MANUAL, WEB, CUSTOM, JIRA, CLICKUP, LINEAR, ASANA, DATADOG, DATABRICKS, DOCKER_LOGS, CSV_FILE, ZIP_FILE
- `DataSourceStatus`: ACTIVE, INACTIVE, ERROR, SYNCING
- `SyncStatus`: PENDING, IN_PROGRESS, COMPLETED, FAILED

---

### `data_source_documents`
**Model:** `DataSourceDocument` — source: `models/data_source.py`
**Mixins:** BaseModel, TimestampMixin (redundant) — **`id` overridden to `Integer` autoincrement PK**
**Description:** Individual documents/items pulled from a data source (raw ingestion record; distinct from the RAG `documents` table).

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | Integer | No | autoincrement | PK |
| created_at | DateTime(tz) | No | now() | |
| updated_at | DateTime(tz) | No | now() | |
| data_source_id | Integer | No | - | FK -> data_sources.id (CASCADE), indexed |
| tenant_id | UUID | No | - | FK -> tenants.id (CASCADE), indexed |
| external_id | String(255) | No | - | indexed; e.g. Slack/Gmail message ID |
| external_url | Text | Yes | - | |
| title | String(500) | Yes | - | |
| content | Text | No | - | |
| content_type | String(50) | No | "text" | text/html/markdown |
| doc_metadata | JSON | No | dict | |
| storage_tier | String(20) | No | "hot" | hot/warm/archive |
| embedding_id | String(255) | Yes | - | indexed; Qdrant point ID |
| is_embedded | Boolean | No | False | |
| source_created_at | DateTime(tz) | Yes | - | |
| source_updated_at | DateTime(tz) | Yes | - | |

**Relationships:**
- `data_source` -> `DataSource`, back_populates `data_source_documents`
- `tenant` -> `Tenant`

---

### `data_source_sync_jobs`
**Model:** `DataSourceSyncJob` — source: `models/data_source.py`
**Mixins:** BaseModel, TimestampMixin (redundant) — **`id` overridden to `Integer` autoincrement PK**
**Description:** Sync job run tracking for a data source.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | Integer | No | autoincrement | PK |
| created_at | DateTime(tz) | No | now() | |
| updated_at | DateTime(tz) | No | now() | |
| data_source_id | Integer | No | - | FK -> data_sources.id (CASCADE), indexed |
| tenant_id | UUID | No | - | FK -> tenants.id (CASCADE), indexed |
| status | Enum(`SyncStatus`) | No | PENDING | indexed |
| started_at | DateTime(tz) | Yes | - | |
| completed_at | DateTime(tz) | Yes | - | |
| error_message | Text | Yes | - | |
| documents_processed | Integer | No | 0 | |
| documents_added | Integer | No | 0 | |
| documents_updated | Integer | No | 0 | |
| documents_deleted | Integer | No | 0 | |
| documents_failed | Integer | No | 0 | |

**Relationships:**
- `data_source` -> `DataSource`, back_populates `sync_jobs`
- `tenant` -> `Tenant`

---

### `database_connections`
**Model:** `DatabaseConnection` — source: `models/database_connection.py`
**Mixins:** BaseModel, TimestampMixin (redundant)
**Description:** Universal external database connection (Postgres, MySQL, MongoDB, BigQuery, etc.) usable by any agent for data analysis tools.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK (BaseModel) |
| created_at | DateTime(tz) | No | now() | |
| updated_at | DateTime(tz) | No | now() | |
| tenant_id | UUID | No | - | FK -> tenants.id (CASCADE), indexed |
| name | String(255) | No | - | |
| description | String(1000) | Yes | - | |
| database_type | String(50) | No | - | indexed |
| host | String(255) | Yes | - | |
| port | Integer | Yes | - | |
| database_name | String(255) | Yes | - | |
| username | String(255) | Yes | - | |
| password_encrypted | Text | Yes | - | |
| database_path | String(500) | Yes | - | SQLite-specific |
| connection_params (attr `_connection_params_enc`) | JSONB | Yes | - | column name `connection_params`; sensitive keys (`service_account_json`, `private_key`, `private_key_id`, `s3_secret_access_key`) stored as `enc:<fernet_token>`; accessed via `connection_params` property (decrypts) / `get_safe_connection_params()` (omits sensitive keys) |
| status | String(50) | No | "active" (server_default) | indexed |
| last_tested_at | DateTime(tz) | Yes | - | |
| test_result | Text | Yes | - | |
| deleted_at | DateTime(tz) | Yes | - | manually declared (no `deleted_by` — not full SoftDeleteMixin) |

**Relationships:**
- `tenant` -> `Tenant`, back_populates `database_connections`
- many-to-many with `Agent` via association table `database_connection_agents` (not an ORM model)

**Enums used:**
- `DatabaseConnectionType`: POSTGRESQL, ELASTICSEARCH, MYSQL, MONGODB, SQLITE, BIGQUERY, SUPABASE, SNOWFLAKE, SQLSERVER, CLICKHOUSE, DUCKDB, DATADOG, DATABRICKS, DOCKER

**Association table (plain `Table`, not a class):**
- `database_connection_agents`: `database_connection_id` (UUID, PK, FK -> database_connections.id CASCADE), `agent_id` (UUID, PK, FK -> agents.id CASCADE), `created_at` (DateTime, default utcnow)

---

### `datasets`
**Model:** `Dataset` — source: `models/dataset.py`
**Mixins:** BaseModel (fields `id`, `created_at`, `updated_at` explicitly re-declared in class body, same semantics)
**Description:** Collection of documents forming a searchable knowledge base, with its own embedding configuration.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK (re-declared) |
| tenant_id | UUID | No | - | FK -> tenants.id (CASCADE), indexed |
| name | String(255) | No | - | |
| description | Text | Yes | - | |
| embedding_model | String(100) | No | "text-embedding-3-small" | |
| embedding_dimension | Integer | No | 1536 | |
| retrieval_model_config | JSONB | Yes | - | |
| created_by | UUID | Yes | - | FK -> accounts.id (SET NULL), indexed |
| created_at | DateTime(tz) | No | utcnow | re-declared |
| updated_at | DateTime(tz) | No | utcnow | re-declared, onupdate=utcnow |

**Relationships:**
- `tenant` -> `Tenant`, back_populates `datasets`
- `creator` -> `Account` (many-to-one)

---

### `debate_sessions`
**Model:** `DebateSession` — source: `models/debate_session.py`
**Mixins:** BaseModel, TenantMixin
**Description:** Multi-agent debate session for "AI War Room" — participants, transcript, and synthesized verdict.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK (BaseModel) |
| created_at | DateTime(tz) | No | now() | BaseModel |
| updated_at | DateTime(tz) | No | now() | BaseModel |
| tenant_id | UUID | No | - | indexed (TenantMixin), no FK |
| topic | Text | No | - | debate topic/question |
| debate_type | String(50) | No | "structured" | structured or freeform |
| rounds | Integer | No | 3 | total rounds |
| current_round | Integer | No | 0 | |
| status | String(50) | No | "pending" | pending/active/synthesizing/completed/error |
| is_public | Boolean | No | False | |
| allow_external | Boolean | No | False | |
| share_token | String(64) | Yes | - | unique, indexed |
| participants | JSON | No | list | `[{id, agent_id, agent_name, role, is_external, color}]` |
| messages | JSON | No | list | `[{id, participant_id, agent_name, round, content, is_verdict, created_at}]` |
| synthesizer_agent_id | UUID | Yes | - | no FK constraint |
| verdict | Text | Yes | - | |
| completed_at | DateTime(tz) | Yes | - | |
| created_by | UUID | Yes | - | no FK constraint |
| debate_metadata | JSON | Yes | dict | |

**Relationships:** none declared.

---

### `diagrams`
**Model:** `Diagram` — source: `models/diagram.py`
**Mixins:** BaseModel
**Description:** Generated technical diagram (architecture/flowchart/sequence) spec and rendered asset keys.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK (BaseModel) |
| created_at | DateTime(tz) | No | now() | BaseModel |
| updated_at | DateTime(tz) | No | now() | BaseModel |
| tenant_id | UUID | No | - | FK -> tenants.id, indexed |
| agent_id | UUID | Yes | - | FK -> agents.id |
| conversation_id | UUID | Yes | - | FK -> conversations.id |
| message_id | UUID | Yes | - | FK -> messages.id |
| title | String(255) | No | - | |
| description | Text | Yes | - | |
| diagram_type | String(50) | No | - | architecture, flowchart, sequence, etc. |
| style | Integer | Yes | - | 1-7 |
| spec | JSON | No | - | full JSON spec |
| svg_key | String(500) | Yes | - | S3 object key |
| png_key | String(500) | Yes | - | S3 object key |

**Relationships:** none declared (FKs only, no ORM relationship() calls).

---

### `documents` — **MERGED, see Unified Collections section below**
> Backend's original `documents` table (RAG document store) has been merged with the AI Engine's `documents` table into a single canonical `documents` collection. See [Unified Collection: documents](#unified-collection-documents).

---

### `document_segments` — **MERGED into `document_chunks`, see Unified Collections section below**
> Backend's original `document_segments` table (RAG chunks) has been folded together with the AI Engine's `document_chunks` table into one canonical `document_chunks` collection, since both are child records of the now-unified `documents` collection. See [Unified Collection: document_chunks](#unified-collection-document_chunks).

---

### `email_templates`
**Model:** `EmailTemplate` — source: `models/email_template.py`
**Mixins:** BaseModel
**Description:** Reusable email template (built-in, custom HTML, or third-party provider) assignable to an agent.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK (BaseModel) |
| created_at | DateTime(tz) | No | now() | BaseModel |
| updated_at | DateTime(tz) | No | now() | BaseModel |
| tenant_id | UUID | No | - | FK -> tenants.id (CASCADE), indexed |
| name | String(100) | No | - | |
| description | String(500) | Yes | - | |
| template_type | Enum(`EmailTemplateType`) | No | BUILTIN | indexed |
| builtin_name | String(50) | Yes | - | 'editorial'/'minimal'/'micromobility'/'data-engineering' |
| html_content | Text | Yes | - | for CUSTOM_HTML type, Jinja2 vars supported |
| external_provider | String(50) | Yes | - | sendgrid/mailchimp/brevo |
| external_template_id | String(200) | Yes | - | |
| external_config | JSON | Yes | - | e.g. `{integration_id, from_email}` |
| preview_html | Text | Yes | - | cached preview |
| is_active | Boolean | No | True | indexed |

**Relationships:**
- `agents` -> `Agent` (one-to-many, via `Agent.email_template_id`), back_populates `email_template`

**Enums used:**
- `EmailTemplateType`: BUILTIN, CUSTOM_HTML, SENDGRID, MAILCHIMP, BREVO

---

### `erasure_requests`
**Model:** `ErasureRequest` — source: `models/erasure_request.py`
**Mixins:** BaseModel
**Description:** GDPR Article 17 right-to-erasure request audit trail. `account_id`/`tenant_id` intentionally have no FK so the record survives account anonymization.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK (BaseModel) |
| created_at | DateTime(tz) | No | now() | BaseModel |
| updated_at | DateTime(tz) | No | now() | BaseModel |
| account_id | UUID | No | - | indexed, **no FK** (account may be anonymised, not deleted) |
| tenant_id | UUID | No | - | indexed, no FK |
| requested_by | UUID | No | - | account or admin who requested it |
| status | String(20) | No | "pending" | indexed; pending -> processing -> completed \| failed |
| completed_at | DateTime(tz) | Yes | - | |
| error_message | Text | Yes | - | |
| erased_summary | Text | Yes | - | human-readable counts per entity type |

**Relationships:** none declared.

---

### `followup_items`
**Model:** `FollowupItem` — source: `models/followup.py`
**Mixins:** None — inherits `Base` directly; hand-declared `id`/timestamps (`DateTime(timezone=True)`)
**Description:** Item requiring proactive follow-up (from Slack message/thread, email, or manual entry), with scheduling/escalation state.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK |
| tenant_id | UUID | No | - | FK -> tenants.id (CASCADE), indexed |
| agent_id | UUID | No | - | FK -> agents.id (CASCADE), indexed |
| title | String(500) | No | - | |
| description | Text | Yes | - | |
| initial_message | Text | No | - | |
| source_type | String(50) | No | - | indexed |
| source_id | String(255) | No | - | |
| source_url | String(1000) | Yes | - | |
| channel_id | String(255) | Yes | - | |
| channel_name | String(255) | Yes | - | |
| assignee | String(255) | Yes | - | indexed |
| mentioned_users | JSONB | Yes | - | |
| mentioned_user_names | JSONB | Yes | - | |
| status | String(50) | No | "pending" | indexed |
| priority | String(20) | No | "medium" | indexed |
| followup_frequency_hours | Integer | No | 24 | |
| max_followup_attempts | Integer | No | 3 | |
| current_attempt_count | Integer | No | 0 | |
| last_followup_at | DateTime(tz) | Yes | - | |
| next_followup_at | DateTime(tz) | Yes | - | indexed |
| completed_at | DateTime(tz) | Yes | - | |
| completion_reason | String(500) | Yes | - | |
| response_text | Text | Yes | - | |
| escalated | Boolean | No | False | |
| escalated_at | DateTime(tz) | Yes | - | |
| escalation_targets | JSONB | Yes | - | |
| context | JSONB | Yes | - | |
| created_at | DateTime(tz) | No | utcnow | indexed |
| updated_at | DateTime(tz) | No | utcnow | onupdate=utcnow |

**Relationships:**
- `tenant` -> `Tenant`, back_populates `followup_items`
- `agent` -> `Agent`, back_populates `followup_items`
- `history` -> `FollowupHistory` (one-to-many), cascade `all, delete-orphan`, ordered by `sent_at desc`

---

### `followup_history`
**Model:** `FollowupHistory` — source: `models/followup.py`
**Mixins:** None — inherits `Base` directly; hand-declared `id`/timestamps
**Description:** Each individual follow-up attempt/message sent for a FollowupItem.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK |
| followup_item_id | UUID | No | - | FK -> followup_items.id (CASCADE), indexed |
| attempt_number | Integer | No | - | |
| message_sent | Text | No | - | |
| message_channel | String(50) | No | - | |
| ai_reasoning | Text | Yes | - | |
| ai_tone | String(50) | Yes | - | |
| sent_at | DateTime(tz) | No | utcnow | |
| response_received | Boolean | No | False | |
| response_at | DateTime(tz) | Yes | - | |
| response_text | Text | Yes | - | |
| created_at | DateTime(tz) | No | utcnow | |

**Relationships:**
- `followup_item` -> `FollowupItem`, back_populates `history`

---

### `followup_configs`
**Model:** `FollowupConfig` — source: `models/followup.py`
**Mixins:** None — inherits `Base` directly; hand-declared `id`/timestamps
**Description:** Agent-specific default settings for follow-up scheduling and monitoring.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK |
| tenant_id | UUID | No | - | FK -> tenants.id (CASCADE), indexed |
| agent_id | UUID | No | - | FK -> agents.id (CASCADE), unique, indexed |
| default_followup_frequency_hours | Integer | No | 24 | |
| default_max_attempts | Integer | No | 3 | |
| monitoring_keywords | JSONB | Yes | - | |
| monitored_channels | JSONB | Yes | - | |
| escalation_targets | JSONB | Yes | - | |
| working_hours_only | Boolean | No | True | |
| timezone | String(50) | No | "UTC" | |
| quiet_hours_start | String(5) | Yes | - | |
| quiet_hours_end | String(5) | Yes | - | |
| created_at | DateTime(tz) | No | utcnow | |
| updated_at | DateTime(tz) | No | utcnow | onupdate=utcnow |

**Relationships:**
- `tenant` -> `Tenant`, back_populates `followup_configs`
- `agent` -> `Agent` (one-to-one), back_populates `followup_config`

**Enums used (StrEnum, informal — columns are plain String):**
- `FollowupStatus`: pending, in_progress, completed, cancelled, escalated
- `FollowupPriority`: low, medium, high, urgent
- `FollowupSourceType`: slack_message, slack_thread, email, manual

---

### `ghostwriter_drafts`
**Model:** `GhostwriterDraft` — source: `models/ghostwriter_draft.py`
**Mixins:** None — inherits `Base` directly (`from src.core.database import Base`); hand-declared `id`/timestamps (plain `DateTime`, **no timezone**)
**Description:** Draft content (email/brief/proposal) generated by the Ghostwriter Agent emulating a person's writing style.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK |
| tenant_id | UUID | No | - | FK -> tenants.id; index `idx_ghostwriter_draft_tenant` |
| agent_id | UUID | Yes | - | FK -> agents.id; index `idx_ghostwriter_draft_agent` |
| content_type | String | No | - | email, brief, proposal, etc. |
| person_identifier | String | No | - | who to emulate; index `idx_ghostwriter_draft_person` |
| topic | Text | No | - | |
| purpose | Text | Yes | - | |
| additional_context | Text | Yes | - | |
| tone_adjustment | String | Yes | - | more_formal/more_casual/etc. |
| draft_content | Text | No | - | |
| style_profile_id | UUID | Yes | - | FK -> writing_style_profiles.id; index `idx_ghostwriter_draft_style_profile` |
| sources_used | JSON | Yes | list | list of source references |
| confidence_score | Float | Yes | 0.0 | 0-1 |
| generation_time_ms | Integer | Yes | - | |
| model_used | String | Yes | - | |
| provider_used | String | Yes | - | |
| user_rating | Integer | Yes | - | 1-5 |
| user_feedback | Text | Yes | - | |
| was_edited | Boolean | Yes | False | |
| final_version | Text | Yes | - | if user edited |
| created_at | DateTime (no tz) | Yes | utcnow | index `idx_ghostwriter_draft_created` |
| updated_at | DateTime (no tz) | Yes | utcnow | onupdate=utcnow |

**Relationships:**
- `style_profile` -> `WritingStyleProfile` (many-to-one), back_populates `drafts`

---

## All enums (consolidated)

- `JobStatus` (analysis_job.py): PENDING, RUNNING, COMPLETED, FAILED
- `JobType` (analysis_job.py): READ, WRITE
- `AppMode` (app.py): COMPLETION, CHAT, AGENT, WORKFLOW
- `AppStatus` (app.py): DRAFT, ACTIVE, INACTIVE, ARCHIVED
- `ReviewSentiment` (app_review.py): POSITIVE, NEGATIVE, NEUTRAL, MIXED
- `StoreType` (app_store_source.py): GOOGLE_PLAY, APPLE_APP_STORE
- `SyncFrequency` (app_store_source.py): DAILY, WEEKLY, MONTHLY
- `SourceStatus` (app_store_source.py): ACTIVE, PAUSED, ERROR
- `ConversationStatus` (conversation.py): ACTIVE, ARCHIVED, DELETED, ESCALATED
- `TopupStatus` (credit_topup.py): PENDING, PROCESSING, COMPLETED, FAILED, REFUNDED
- `TransactionType` (credit_transaction.py): PURCHASE, SUBSCRIPTION_ALLOCATION, USAGE, REFUND, ADJUSTMENT, AGENT_REVENUE
- `ActionType` (credit_transaction.py): CHAT_MESSAGE, AGENT_EXECUTION, TOOL_USE, FILE_UPLOAD, KNOWLEDGE_BASE_QUERY, CHAT_MESSAGE_GPT4, CHAT_MESSAGE_GPT35, CHAT_MESSAGE_CLAUDE, CHAT_MESSAGE_GEMINI
- `AuthType` (custom_tool.py): none, basic, bearer, api_key, custom
- `DigestStatus` (daily_digest.py): pending, processing, completed, failed
- `DataSourceType` (data_source.py): SLACK, GMAIL, GOOGLE_DRIVE, NOTION, CONFLUENCE, GITHUB, GITLAB, TELEGRAM, MANUAL, WEB, CUSTOM, JIRA, CLICKUP, LINEAR, ASANA, DATADOG, DATABRICKS, DOCKER_LOGS, CSV_FILE, ZIP_FILE
- `DataSourceStatus` (data_source.py): ACTIVE, INACTIVE, ERROR, SYNCING
- `SyncStatus` (data_source.py): PENDING, IN_PROGRESS, COMPLETED, FAILED
- `DatabaseConnectionType` (database_connection.py): POSTGRESQL, ELASTICSEARCH, MYSQL, MONGODB, SQLITE, BIGQUERY, SUPABASE, SNOWFLAKE, SQLSERVER, CLICKHOUSE, DUCKDB, DATADOG, DATABRICKS, DOCKER
- `DocumentStatus` (document.py): PENDING, PROCESSING, COMPLETED, ERROR, ARCHIVED
- `EmailTemplateType` (email_template.py): BUILTIN, CUSTOM_HTML, SENDGRID, MAILCHIMP, BREVO
- `FollowupStatus` (followup.py): pending, in_progress, completed, cancelled, escalated
- `FollowupPriority` (followup.py): low, medium, high, urgent
- `FollowupSourceType` (followup.py): slack_message, slack_thread, email, manual

## Batch C: Support, Payments, Knowledge Base, Roles

### `human_contacts`
**Model:** `HumanContact` — source: `models/human_contact.py`
**Mixins:** BaseModel, TenantMixin
**Description:** Human team member that agents can escalate to; supports Slack/WhatsApp/Email notifications.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| + BaseModel fields | id (UUID PK), created_at, updated_at | - | - | - |
| + TenantMixin | tenant_id | No | - | indexed |
| name | String(255) | No | - | Full name of contact |
| email | String(255) | Yes | - | indexed |
| slack_user_id | String(100) | Yes | - | indexed; e.g. U1234567890 |
| slack_workspace_id | String(100) | Yes | - | Slack workspace/team ID |
| whatsapp_number | String(50) | Yes | - | with country code |
| account_id | UUID | Yes | - | FK -> accounts.id ON DELETE SET NULL, indexed |
| preferred_channel | String(50) | No | "email" | slack / whatsapp / email |
| is_active | Boolean | No | True | |
| timezone | String(100) | Yes | "UTC" | |
| notification_preferences | String(50) | No | "all" | all / urgent_only / none |

**Relationships:**
- None declared via `relationship()` (account_id is a plain FK column)

---

### `human_escalations`
**Model:** `HumanEscalation` — source: `models/human_escalation.py`
**Mixins:** BaseModel, TenantMixin
**Description:** Tracks escalations from agents to humans across Slack/WhatsApp/Email with full lifecycle tracking.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| + BaseModel fields | id, created_at, updated_at | - | - | - |
| + TenantMixin | tenant_id | No | - | indexed |
| project_id | UUID | No | - | FK -> projects.id ON DELETE CASCADE, indexed |
| conversation_id | UUID | Yes | - | FK -> conversations.id ON DELETE SET NULL, indexed |
| from_agent_id | UUID | Yes | - | FK -> agents.id ON DELETE SET NULL, indexed |
| to_human_id | UUID | Yes | - | FK -> human_contacts.id ON DELETE SET NULL, indexed |
| reason | String(50) | No | - | indexed; see EscalationReason values |
| priority | String(20) | No | EscalationPriority.MEDIUM ("medium") | indexed |
| subject | String(500) | No | - | |
| message | Text | No | - | |
| context_summary | Text | Yes | - | AI-generated conversation summary |
| status | String(50) | No | EscalationStatus.PENDING ("pending") | indexed |
| notification_channels | JSON | Yes | dict | e.g. {"slack": true, "email": true} |
| notification_sent_at | DateTime(tz) | Yes | - | |
| notification_metadata | JSON | Yes | dict | message IDs etc. |
| human_response | Text | Yes | - | |
| resolved_at | DateTime(tz) | Yes | - | |
| resolution_notes | Text | Yes | - | |
| expires_at | DateTime(tz) | Yes | - | |

**Relationships:**
- `project` -> `Project` (many-to-one), via `project_id`, back_populates `escalations`
- `conversation` -> `Conversation` (many-to-one), via `conversation_id`
- `from_agent` -> `Agent` (many-to-one), via `from_agent_id`
- `to_human` -> `HumanContact` (many-to-one), via `to_human_id`

**Enums used:**
- `EscalationReason`: UNCERTAINTY, APPROVAL_NEEDED, COMPLEX_DECISION, BLOCKER, REVIEW_REQUIRED, CUSTOMER_REQUEST, SECURITY_CONCERN, BUDGET_APPROVAL
- `EscalationStatus`: PENDING, NOTIFIED, IN_PROGRESS, RESOLVED, EXPIRED, CANCELLED
- `EscalationPriority`: LOW, MEDIUM, HIGH, URGENT

---

### `instalment_plans`
**Model:** `InstalmentPlan` — source: `models/instalment_plan.py`
**Mixins:** None — inherits plain `Base` directly; all fields (including id/timestamps) declared in class body
**Description:** Instalment payment schedule configuration for DBA/MBA/Single Assignment orders.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK |
| tenant_id | UUID | No | - | FK -> tenants.id, indexed |
| conversation_id | String(255) | No | - | indexed |
| client_id | String(255) | No | - | indexed |
| order_id | String(255) | Yes | - | indexed; CRM Order ID |
| order_type | String(50) | No | - | 'dba_thesis' / 'mba_dissertation' / 'single_assignment' |
| plan_type | String(50) | No | - | 'monthly' / 'chapter_wise' / 'split' |
| total_amount | Float | No | - | |
| amount_paid | Float | No | 0.0 | |
| amount_pending | Float | No | - | |
| total_instalments | Integer | No | - | |
| instalments_paid | Integer | No | 0 | |
| order_deadline | Date | No | - | |
| sale_date | Date | No | datetime.utcnow | |
| status | String(50) | Yes | "active" | indexed; active/completed/on_hold/cancelled |
| missed_instalments_count | Integer | Yes | 0 | |
| last_missed_instalment_date | Date | Yes | - | |
| follow_up_sequence_triggered | Boolean | Yes | False | |
| notes | Text | Yes | - | |
| created_at | DateTime | No | utcnow | |
| updated_at | DateTime | Yes | utcnow | onupdate utcnow |
| completed_at | DateTime | Yes | - | |

**Relationships:**
- `tenant` -> `Tenant` (many-to-one)
- `schedules` -> `InstalmentSchedule` (one-to-many), back_populates `plan`, cascade `all, delete-orphan`
- `payments` -> `Payment` (one-to-many), back_populates `instalment_plan`

---

### `instalment_schedules`
**Model:** `InstalmentSchedule` — source: `models/instalment_plan.py`
**Mixins:** None — plain `Base`
**Description:** A single instalment entry within an InstalmentPlan (due date, amount, status).

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK |
| plan_id | UUID | No | - | FK -> instalment_plans.id, indexed |
| instalment_number | Integer | No | - | 1, 2, 3... |
| amount | Float | No | - | |
| due_date | Date | No | - | indexed |
| status | String(50) | Yes | "pending" | indexed; pending/paid/overdue/waived |
| paid_date | Date | Yes | - | |
| payment_id | UUID | Yes | - | FK -> payments.id |
| chapter_number | Integer | Yes | - | for chapter-wise plans |
| chapter_name | String(255) | Yes | - | |
| reminder_sent | Boolean | Yes | False | |
| reminder_sent_at | DateTime | Yes | - | |
| follow_up_count | Integer | Yes | 0 | |
| notes | Text | Yes | - | |
| created_at | DateTime | No | utcnow | |
| updated_at | DateTime | Yes | utcnow | onupdate utcnow |

**Relationships:**
- `plan` -> `InstalmentPlan` (many-to-one), back_populates `schedules`
- `payment` -> `Payment` (many-to-one)

---

### `integration_configs`
**Model:** `IntegrationConfig` — source: `models/integration_config.py`
**Mixins:** BaseModel
**Description:** Flexible JSON-based configuration store for integrations (email, payment, storage, analytics, monitoring); supports super-admin defaults and per-tenant overrides.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| + BaseModel fields | id, created_at, updated_at | - | - | - |
| tenant_id | UUID | Yes | - | indexed; NULL = super admin default settings |
| integration_type | String(50) | No | - | indexed; email/payment/storage/analytics/monitoring |
| provider | String(50) | No | - | indexed; smtp/sendgrid/stripe/s3 etc. |
| config_data | Text | No | - | JSON config with encrypted credentials |
| is_active | Boolean | No | False | |
| is_default | Boolean | No | False | default config for this integration type |
| is_platform_config | Boolean | No | False | applies to all tenants |
| created_by | UUID | Yes | - | user who created config |

Table constraint: `UniqueConstraint(tenant_id, integration_type, provider, is_default)` name `uq_integration_config_tenant_type_provider_default`

**Relationships:**
- None declared

---

### `kb_sync_cursors`
**Model:** `KBSyncCursor` — source: `models/kb_brain.py`
**Mixins:** BaseModel, TimestampMixin (note: `id` is redeclared as `Integer autoincrement` in the class body, overriding BaseModel's UUID `id`)
**Description:** Persistent incremental sync cursor per DataSource feeding a KnowledgeBase.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | Integer | No | autoincrement | PK (overrides BaseModel UUID id) |
| + TimestampMixin | created_at, updated_at | - | - | - |
| tenant_id | UUID | No | - | FK -> tenants.id ON DELETE CASCADE, indexed |
| knowledge_base_id | Integer | No | - | FK -> knowledge_bases.id ON DELETE CASCADE, indexed |
| data_source_id | Integer | No | - | FK -> data_sources.id ON DELETE CASCADE, indexed |
| cursor_type | String(50) | No | - | "since_ts" / "page_token" / "event_id" / "checkpoint" |
| cursor_value | Text | No | - | opaque connector-specific value |
| docs_seen | Integer | No | 0 | |

Table constraint: `UniqueConstraint(data_source_id, cursor_type)` name `uq_kb_cursor_source_type`

**Relationships:**
- `tenant` -> `Tenant` (many-to-one)
- `knowledge_base` -> `KnowledgeBase` (many-to-one)
- `data_source` -> `DataSource` (many-to-one)

---

### `kb_entities`
**Model:** `KBEntity` — source: `models/kb_brain.py`
**Mixins:** BaseModel, TimestampMixin (`id` overridden to Integer autoincrement)
**Description:** Canonical entity resolved across multiple data sources within a KnowledgeBase (person/project/repo/team/channel dedup).

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | Integer | No | autoincrement | PK |
| + TimestampMixin | created_at, updated_at | - | - | - |
| tenant_id | UUID | No | - | FK -> tenants.id ON DELETE CASCADE, indexed |
| knowledge_base_id | Integer | No | - | FK -> knowledge_bases.id ON DELETE CASCADE, indexed |
| entity_type | String(50) | No | - | indexed; "person"/"project"/"repo"/"team"/"channel" |
| canonical_name | String(255) | No | - | |
| email | String(255) | Yes | - | indexed; primary dedup key for person entities |
| identifiers | JSON | No | dict | e.g. {"slack_user_id":..., "github_login":...} |
| display_names | JSON | No | list | |

Table constraint: `UniqueConstraint(knowledge_base_id, email)` name `uq_kb_entity_kb_email`

**Relationships:**
- `tenant` -> `Tenant` (many-to-one)
- `knowledge_base` -> `KnowledgeBase` (many-to-one)
- `source_relationships` -> `KBRelationship` (one-to-many), via `source_entity_id`, back_populates `source_entity`, cascade `all, delete-orphan`
- `target_relationships` -> `KBRelationship` (one-to-many), via `target_entity_id`, back_populates `target_entity`, cascade `all, delete-orphan`

---

### `kb_relationships`
**Model:** `KBRelationship` — source: `models/kb_brain.py`
**Mixins:** BaseModel, TimestampMixin (`id` overridden to Integer autoincrement)
**Description:** Typed directional edge in the knowledge graph (entity->entity or entity->document).

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | Integer | No | autoincrement | PK |
| + TimestampMixin | created_at, updated_at | - | - | - |
| tenant_id | UUID | No | - | FK -> tenants.id ON DELETE CASCADE, indexed |
| knowledge_base_id | Integer | No | - | FK -> knowledge_bases.id ON DELETE CASCADE, indexed |
| source_entity_id | Integer | Yes | - | FK -> kb_entities.id ON DELETE CASCADE, indexed |
| target_entity_id | Integer | Yes | - | FK -> kb_entities.id ON DELETE CASCADE, indexed |
| source_doc_id | Integer | Yes | - | FK -> data_source_documents.id ON DELETE SET NULL, indexed |
| relation_type | String(100) | No | - | indexed; "authored"/"assigned_to"/"mentioned_in"/"resolved_by"/"reviewed"/"commented_on" |
| rel_metadata | JSON | No | dict | |
| occurred_at | DateTime(tz) | Yes | - | |

**Relationships:**
- `tenant` -> `Tenant` (many-to-one)
- `knowledge_base` -> `KnowledgeBase` (many-to-one)
- `source_entity` -> `KBEntity` (many-to-one), via `source_entity_id`, back_populates `source_relationships`
- `target_entity` -> `KBEntity` (many-to-one), via `target_entity_id`, back_populates `target_relationships`

---

### `knowledge_bases` — **MERGED, see Unified Collections section below**
> Backend's original `knowledge_bases` table has been merged with the AI Engine's `knowledge_bases` table into a single canonical `knowledge_bases` collection. See [Unified Collection: knowledge_bases](#unified-collection-knowledge_bases).

---

### `llm_token_usages`
**Model:** `LLMTokenUsage` — source: `models/llm_token_usage.py`
**Mixins:** BaseModel
**Description:** Per-call LLM token/cost record for analytics and billing. Deliberately has no FK constraints so it survives agent/conversation deletion.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| + BaseModel fields | id, created_at, updated_at | - | - | - |
| tenant_id | UUID | No | - | no FK (by design) |
| agent_id | UUID | Yes | - | no FK (by design) |
| conversation_id | UUID | Yes | - | no FK (by design) |
| provider | String(50) | No | - | openai/anthropic/google... |
| model_name | String(255) | No | - | |
| input_tokens | Integer | No | server_default "0" | |
| output_tokens | Integer | No | server_default "0" | |
| cache_read_tokens | Integer | Yes | - | Anthropic cache_read_input_tokens |
| cache_creation_tokens | Integer | Yes | - | Anthropic cache_creation_input_tokens |
| cached_input_tokens | Integer | Yes | - | OpenAI cached_tokens |
| estimated_cost_usd | Numeric(12,8) | Yes | - | |
| optimization_flags | JSONB | Yes | - | prompt_cache_hit, response_cache_hit, routing_mode, batch_id, batch_status |

Indexes: `ix_llm_usage_tenant_created`(tenant_id, created_at); `ix_llm_usage_tenant_agent_created`(tenant_id, agent_id, created_at); `ix_llm_usage_tenant_model`(tenant_id, model_name)

**Relationships:**
- None (no FK constraints by design)

---

### `load_tests`
**Model:** `LoadTest` — source: `models/load_test.py`
**Mixins:** BaseModel, TenantMixin
**Description:** Configuration for AI agent load tests (target URLs, auth, load pattern, proxy config).

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| + BaseModel fields | id, created_at, updated_at | - | - | - |
| + TenantMixin | tenant_id | No | - | indexed |
| name | String(255) | No | - | indexed |
| description | Text | Yes | - | |
| target_url | String(2048) | No | - | |
| target_type | Enum(TargetType) | No | HTTP | |
| auth_config_encrypted | Text | Yes | - | encrypted auth config |
| request_config | JSON | No | dict | method/content_type/body/headers/timeouts etc. |
| load_config | JSON | No | dict | executor/stages/max_vus/duration/think_time |
| proxy_config_id | UUID | Yes | - | FK -> proxy_configs.id ON DELETE SET NULL, indexed |
| status | Enum(LoadTestStatus) | No | DRAFT | indexed |
| schedule_config | JSON | Yes | - | enabled/cron/timezone/max_runs |

Indexes: `ix_load_tests_tenant_status`(tenant_id,status); `ix_load_tests_tenant_name`(tenant_id,name)

**Relationships:**
- `proxy_config` -> `ProxyConfig` (many-to-one), back_populates `load_tests`
- `test_runs` -> `TestRun` (one-to-many), back_populates `load_test`, cascade `all, delete-orphan`, ordered by `created_at` desc
- `scenarios` -> `TestScenario` (one-to-many), back_populates `load_test`, cascade `all, delete-orphan`

**Enums used:**
- `LoadTestStatus`: DRAFT, READY, RUNNING, PAUSED
- `TargetType`: HTTP, SSE, WEBSOCKET, OPENAI_COMPATIBLE, ANTHROPIC, GOOGLE, CUSTOM

---

### `mcp_servers`
**Model:** `MCPServer` — source: `models/mcp_server.py`
**Mixins:** BaseModel, StatusMixin, TenantMixin
**Description:** Model Context Protocol server configuration extending agent capabilities. Sensitive fields Fernet-encrypted at rest.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| + BaseModel fields | id, created_at, updated_at | - | - | - |
| + StatusMixin | status | No | "ACTIVE" | indexed |
| + TenantMixin | tenant_id | No | - | indexed |
| name | String(255) | No | - | indexed |
| url | String(500) | Yes | - | required for http transport |
| description | Text | Yes | - | |
| transport_type | String(20) | No | "http" | http / stdio |
| command | String(500) | Yes | - | for stdio transport (e.g. 'npx') |
| args | JSON | Yes | - | command arguments array |
| env_vars (db col `env_vars`, python attr `_env_vars_enc`) | Text | Yes | - | Fernet-encrypted JSON; access via `.env_vars` property |
| server_type | String(50) | No | "http" | http/websocket/grpc |
| auth_type | String(50) | No | "none" | none/api_key/oauth/bearer |
| auth_config (db col `auth_config`, python attr `_auth_config_enc`) | Text | Yes | - | Fernet-encrypted JSON; access via `.auth_config` property |
| headers (db col `headers`, python attr `_headers_enc`) | Text | Yes | - | Fernet-encrypted JSON; access via `.headers` property |
| capabilities | JSON | Yes | - | server capabilities/available tools |
| server_metadata | JSON | Yes | - | |

**Relationships:**
- `agents` -> `AgentMCPServer` (one-to-many), back_populates `mcp_server`, cascade `all, delete-orphan`

---

### `messages` — **MERGED, see Unified Collections section below**
> Backend's original `messages` table has been merged with the AI Engine's `messages` table into a single canonical `messages` collection. See [Unified Collection: messages](#unified-collection-messages).

---

### `monitoring_integrations`
**Model:** `MonitoringIntegration` — source: `models/monitoring_integration.py`
**Mixins:** BaseModel, TenantMixin
**Description:** External monitoring platform connection config for exporting load test metrics (DataDog, Grafana, etc.).

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| + BaseModel fields | id, created_at, updated_at | - | - | - |
| + TenantMixin | tenant_id | No | - | indexed |
| name | String(255) | No | - | indexed |
| provider | Enum(MonitoringProvider) | No | - | indexed |
| config_data_encrypted | Text | Yes | - | encrypted API keys/endpoints |
| is_active | Boolean | No | True | indexed |
| export_settings | JSON | Yes | - | auto_export/metric_prefix/include_tags/aggregation_interval_sec |
| last_sync_at | DateTime(tz) | Yes | - | |
| sync_status | String(50) | Yes | - | success/failed/pending |
| sync_error | Text | Yes | - | |

Indexes: `ix_monitoring_integrations_tenant_active`(tenant_id,is_active); `ix_monitoring_integrations_tenant_provider`(tenant_id,provider)

**Relationships:**
- None declared

**Enums used:**
- `MonitoringProvider`: DATADOG, OPENTELEMETRY, GRAFANA_CLOUD, PROMETHEUS, WEBHOOK, SLACK, PAGERDUTY

---

### `negotiation_states`
**Model:** `NegotiationState` — source: `models/negotiation_state.py`
**Mixins:** None — plain `Base`, all fields declared directly
**Description:** Tracks price-negotiation state per conversation through a 13-stage negotiation flow.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK |
| tenant_id | UUID | No | - | FK -> tenants.id, indexed |
| conversation_id | String(255) | No | - | unique, indexed |
| client_id | String(255) | No | - | indexed |
| current_stage | Integer | No | 1 | 1-13 |
| max_stage | Integer | No | 13 | |
| order_id | String(255) | Yes | - | CRM order ID |
| pricing_rule_id | UUID | Yes | - | FK -> pricing_rules.id |
| task_name | String(255) | No | - | |
| client_region | String(50) | No | - | 'UAE' or 'International' |
| university | String(255) | Yes | - | |
| degree | String(255) | Yes | - | |
| initial_price | Float | No | - | opening price |
| current_price | Float | No | - | current offer |
| break_even_price | Float | No | - | |
| agreed_price | Float | Yes | - | final agreed price |
| price_history | JSON | Yes | list | [{"stage","price","timestamp"}] |
| last_discount_offered | Float | Yes | - | |
| discount_valid_until | DateTime | Yes | - | |
| discount_validity_hours | Integer | Yes | 24 | |
| client_stated_budget | Float | Yes | - | |
| is_urgent | Boolean | Yes | False | |
| is_recurring_client | Boolean | Yes | False | |
| instalment_offered | Boolean | Yes | False | |
| instalment_stage | Integer | Yes | - | stage when instalment offered |
| status | String(50) | Yes | "active" | indexed; active/completed/abandoned/escalated |
| negotiation_result | String(50) | Yes | - | agreed/rejected/escalated/expired |
| has_university_exception | Boolean | Yes | False | |
| university_exception_notes | Text | Yes | - | |
| is_module_bundle | Boolean | No | False | DB column name |
| is_module_pricing | Boolean | Yes | False | alias for backwards compatibility |
| module_tasks | JSON | Yes | - | list of tasks in bundle |
| notes | Text | Yes | - | |
| escalation_reason | Text | Yes | - | |
| created_at | DateTime | No | utcnow | |
| updated_at | DateTime | Yes | utcnow | onupdate utcnow |
| completed_at | DateTime | Yes | - | |

**Relationships:**
- `tenant` -> `Tenant` (many-to-one)
- `pricing_rule` -> `PricingRule` (many-to-one)

---

### `oauth_apps`
**Model:** `OAuthApp` — source: `models/oauth_app.py`
**Mixins:** None — plain `Base` (from `core.database`); `id` is Integer, not UUID
**Description:** OAuth application credentials per provider/tenant; supports multi-account and platform-level (Synkora-provided) apps.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | Integer | No | - | PK, indexed |
| tenant_id | UUID | Yes | - | FK -> tenants.id ON DELETE CASCADE, indexed; NULL for platform-level apps |
| provider | String(50) | No | - | indexed; github/gmail/slack/gitlab/zoom etc. |
| app_name | String(255) | No | - | |
| is_platform_app | Boolean | No | False | indexed |
| auth_method | String(20) | No | "oauth" | 'oauth' or 'api_token' |
| client_id | String(255) | Yes | - | |
| client_secret | Text | Yes | - | encrypted |
| redirect_uri | String(500) | Yes | - | |
| scopes | JSON | Yes | - | list of scopes |
| api_token | Text | Yes | - | encrypted |
| access_token | Text | Yes | - | encrypted |
| refresh_token | Text | Yes | - | encrypted |
| token_expires_at | DateTime | Yes | - | |
| is_active | Boolean | Yes | True | |
| is_default | Boolean | Yes | False | default app for provider+tenant |
| tags | JSON | Yes | list | |
| is_internal_tool | Boolean | Yes | False | |
| description | Text | Yes | - | |
| config | JSON | Yes | - | additional provider-specific config |
| created_at | DateTime | No | utcnow | |
| updated_at | DateTime | No | utcnow | onupdate utcnow |

**Relationships:**
- `tenant` -> `Tenant` (many-to-one), back_populates `oauth_apps`

---

### `okta_tenants`
**Model:** `OktaTenant` — source: `models/okta_tenant.py`
**Mixins:** BaseModel
**Description:** Okta OIDC/SAML SSO configuration per tenant.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| + BaseModel fields | id, created_at, updated_at | - | - | - |
| tenant_id | UUID | No | - | FK -> tenants.id ON DELETE CASCADE, indexed |
| domain | String(255) | No | - | e.g. company.okta.com |
| client_id | String(255) | No | - | |
| client_secret | String(500) | No | - | encrypted |
| issuer_url | String(500) | No | - | |
| authorization_server_id | String(255) | Yes | - | |
| saml_metadata_url | String(500) | Yes | - | |
| saml_entity_id | String(500) | Yes | - | |
| jit_provisioning_enabled | String(10) | No | "true" | |
| role_mapping | String(2000) | Yes | - | JSON mapping Okta groups to roles |
| enabled | String(10) | No | "true" | |

**Relationships:**
- `tenant` -> `Tenant` (many-to-one), via `tenant_id`

---

### `payments`
**Model:** `Payment` — source: `models/payment.py`
**Mixins:** None — plain `Base`
**Description:** Payment transaction record for Stripe/Meezan Bank, including payment link generation and webhook confirmation tracking.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK |
| tenant_id | UUID | No | - | FK -> tenants.id, indexed |
| conversation_id | String(255) | No | - | indexed |
| client_id | String(255) | No | - | indexed |
| order_id | String(255) | Yes | - | indexed; CRM order ID |
| negotiation_state_id | UUID | Yes | - | FK -> negotiation_states.id |
| provider (db col `payment_provider`) | String(50) | No | - | indexed; 'stripe' or 'meezan' |
| payment_id | String(255) | Yes | - | unique, indexed; provider's payment ID |
| amount | Float | No | - | |
| currency | String(10) | No | "AED" | |
| vat_amount | Float | No | - | |
| transaction_fee_amount | Float | No | - | |
| total_amount | Float | No | - | |
| payment_link | Text | Yes | - | |
| payment_link_id | String(255) | Yes | - | unique, indexed |
| status | String(50) | No | "pending" | indexed; see PaymentStatus values |
| webhook_received | Boolean | No | False | |
| webhook_payload (db col `webhook_data`) | JSON | Yes | - | |
| error_message | Text | Yes | - | |
| retry_count | Integer | No | 0 | |
| is_instalment | Boolean | Yes | False | |
| instalment_plan_id | UUID | Yes | - | FK -> instalment_plans.id |
| instalment_number | Integer | Yes | - | which instalment (1,2,3...) |
| created_at | DateTime | No | utcnow | |
| updated_at | DateTime | Yes | utcnow | onupdate utcnow |
| payment_started_at | DateTime | Yes | - | |
| completed_at (db col `payment_completed_at`) | DateTime | Yes | - | |
| payment_failed_at | DateTime | Yes | - | |

**Relationships:**
- `tenant` -> `Tenant` (many-to-one)
- `negotiation_state` -> `NegotiationState` (many-to-one)
- `instalment_plan` -> `InstalmentPlan` (many-to-one), back_populates `payments`

**Enums used:**
- `PaymentStatus`: PENDING, LINK_GENERATED, LINK_OPENED, PAYMENT_STARTED, PAYMENT_PENDING, PAYMENT_SUCCEEDED, PAYMENT_FAILED, EXPIRED

---

### `permissions`
**Model:** `Permission` — source: `models/permission.py`
**Mixins:** BaseModel
**Description:** Granular permission for RBAC, format `{resource}.{action}` (e.g. `agents.create`).

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| + BaseModel fields | id, created_at, updated_at | - | - | - |
| name | String(255) | No | - | unique, indexed; e.g. 'agents.create' |
| resource | String(100) | No | - | indexed; e.g. 'agents', 'knowledge_bases' |
| action | String(50) | No | - | create/read/update/delete |
| description | Text | Yes | - | |
| is_system | Boolean | No | True | system vs custom permission |

**Relationships:**
- `role_permissions` -> `RolePermission` (one-to-many), back_populates `permission`, cascade `all, delete-orphan`

---

### `phone_calls`
**Model:** `PhoneCall` — source: `models/phone_call.py`
**Mixins:** BaseModel, TenantMixin
**Description:** Record of a single inbound phone call, linked to a Conversation for transcript storage (Agent Lens).

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| + BaseModel fields | id, created_at, updated_at | - | - | - |
| + TenantMixin | tenant_id | No | - | indexed |
| agent_id | UUID | No | - | FK -> agents.id ON DELETE CASCADE, indexed |
| phone_number_id | UUID | Yes | - | FK -> phone_numbers.id ON DELETE SET NULL, indexed |
| conversation_id | UUID | Yes | - | FK -> conversations.id ON DELETE SET NULL, indexed |
| provider | String(50) | No | "vapi" | |
| provider_call_id | String(255) | No | - | indexed |
| caller_number | String(20) | Yes | - | E.164 |
| status | String(20) | No | PhoneCallStatus.RINGING | |
| started_at | DateTime(tz) | Yes | - | |
| answered_at | DateTime(tz) | Yes | - | |
| ended_at | DateTime(tz) | Yes | - | |
| duration_seconds | Integer | Yes | - | |
| recording_url | Text | Yes | - | |
| cost_cents | Integer | Yes | - | |
| call_metadata | JSON | Yes | - | provider-specific extras |

**Relationships:**
- None declared (plain FK columns only)

**Enums used:**
- `PhoneCallStatus`: RINGING, ACTIVE, COMPLETED, FAILED, NO_ANSWER

---

### `phone_numbers`
**Model:** `PhoneNumber` — source: `models/phone_number.py`
**Mixins:** BaseModel, TenantMixin
**Description:** Phone number (BYOP or platform-provisioned) linked to an agent.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| + BaseModel fields | id, created_at, updated_at | - | - | - |
| + TenantMixin | tenant_id | No | - | indexed |
| agent_id | UUID | No | - | FK -> agents.id ON DELETE CASCADE, indexed |
| provider | String(50) | No | "vapi" | call platform provider |
| phone_number | String(20) | No | - | E.164 format |
| is_provisioned | Boolean | No | False | False = BYOP, True = platform-provisioned |
| provider_number_id | String(255) | Yes | - | nullable for BYOP |
| is_active | Boolean | No | True | |

**Relationships:**
- None declared

---

### `phone_provider_credentials`
**Model:** `PhoneProviderCredential` — source: `models/phone_provider_credential.py`
**Mixins:** BaseModel, TenantMixin
**Description:** Encrypted API credentials for call platform providers (e.g. Vapi).

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| + BaseModel fields | id, created_at, updated_at | - | - | - |
| + TenantMixin | tenant_id | No | - | indexed |
| provider | String(50) | No | - | e.g. 'vapi' |
| credentials_encrypted | Text | No | - | Fernet-encrypted JSON, e.g. {"api_key": "..."} |
| is_active | Boolean | No | True | |

**Relationships:**
- None declared

---

### `platform_settings`
**Model:** `PlatformSettings` — source: `models/platform_settings.py`
**Mixins:** BaseModel
**Description:** Global platform configuration (Stripe, branding, SMTP, storage, rate limits, maintenance mode); typically one record.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| + BaseModel fields | id, created_at, updated_at | - | - | - |
| tenant_id | UUID | Yes | - | NULL for super admin/default settings |
| stripe_secret_key | Text | Yes | - | encrypted |
| stripe_publishable_key | String(500) | Yes | - | not encrypted |
| stripe_webhook_secret | Text | Yes | - | encrypted |
| stripe_enabled | String(10) | No | "false" | |
| payment_gateway | String(50) | No | "stripe" | |
| platform_name | String(255) | Yes | - | |
| platform_logo_url | String(500) | Yes | - | |
| support_email | String(255) | Yes | - | |
| primary_color | String(7) | Yes | "#3498db" | hex |
| secondary_color | String(7) | Yes | "#2c3e50" | hex |
| features_enabled | Text | Yes | - | JSON string |
| smtp_host | String(255) | Yes | - | |
| smtp_port | String(10) | Yes | - | |
| smtp_username | String(255) | Yes | - | |
| smtp_password | Text | Yes | - | encrypted |
| smtp_from_email | String(255) | Yes | - | |
| smtp_from_name | String(255) | Yes | - | |
| storage_provider | String(50) | No | "s3" | s3/minio/local |
| storage_config | Text | Yes | - | JSON string, may contain credentials |
| analytics_enabled | String(10) | No | "false" | |
| analytics_config | Text | Yes | - | JSON string |
| rate_limit_config | Text | Yes | - | JSON string |
| maintenance_mode | String(10) | No | "false" | |
| maintenance_message | Text | Yes | - | |
| app_base_url | String(500) | Yes | - | |
| compute_ssh_known_hosts | Text | Yes | - | SSH known_hosts content |
| compute_default_timeout | String(20) | No | "300" | seconds |
| compute_default_max_output | String(20) | No | "8000" | max stdout chars |
| compute_default_base_path | String(500) | No | "/tmp/agent_workspace" | |
| custom_config | Text | Yes | - | JSON string |

**Relationships:**
- None declared

---

### `pricing_rules`
**Model:** `PricingRule` — source: `models/pricing_rule.py`
**Mixins:** None — plain `Base`
**Description:** Dynamic pricing rules parsed from Excel (UAE/International, semester-based, module/bundle pricing).

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK |
| tenant_id | UUID | No | - | FK -> tenants.id, indexed |
| client_region | String(50) | No | - | indexed; 'UAE' or 'International' |
| university | String(255) | Yes | - | indexed |
| degree | String(100) | Yes | - | |
| task_name | String(255) | No | - | indexed |
| opening_price (db col `extra_amount_1`) | Float | No | - | |
| second_offer (db col `extra_amount_2`) | Float | No | - | |
| third_offer (db col `fixed_cost`) | Float | No | - | |
| first_discount | Float | No | - | |
| second_discount | Float | No | - | |
| break_even_cost | Float | No | - | |
| currency | String(3) | No | "AED" | |
| vat_rate | Float | No | 0.05 | |
| transaction_fee_rate | Float | No | 0.04 | |
| is_assignment | Boolean | Yes | True | |
| is_semester_based | Boolean | Yes | False | |
| is_module | Boolean | Yes | False | bundle/module pricing |
| service_category | String(100) | Yes | - | e.g. thesis/dissertation/assignment/support |
| is_active | Boolean | Yes | True | indexed |
| created_at | DateTime | No | utcnow | |
| updated_at | DateTime | Yes | utcnow | onupdate utcnow |

**Relationships:**
- `tenant` -> `Tenant` (many-to-one), back_populates `pricing_rules`

---

### `product_configs`
**Model:** `ProductConfig` — source: `models/product_config.py`
**Mixins:** None — plain `Base`
**Description:** Per-tenant, per-product configuration driving Engine Room behavior (pricing, negotiation, instalments, automation, escalation, feature flags) without hardcoded values.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK |
| tenant_id | UUID | No | - | indexed; no FK declared |
| product_id | String(50) | No | - | indexed |
| product_name | String(200) | Yes | - | |
| currency_code | String(3) | Yes | "AED" | |
| vat_rate | Numeric(5,4) | Yes | 0.0500 | |
| transaction_fee_rate | Numeric(5,4) | Yes | 0.0400 | |
| negotiation_max_stages | Integer | Yes | 13 | |
| negotiation_discount_validity_hours | Integer | Yes | 24 | |
| break_even_enforcement | Boolean | Yes | True | |
| fifty_fifty_enabled | Boolean | Yes | True | |
| writer_meeting_base_fee | Numeric(10,2) | Yes | 0.00 | |
| writer_meeting_min_fee | Numeric(10,2) | Yes | 0.00 | |
| instalment_dba_max_monthly | Integer | Yes | 5 | |
| instalment_dba_chapter_wise | Integer | Yes | 4 | |
| instalment_mba_max_monthly | Integer | Yes | 3 | |
| instalment_single_assignment | Integer | Yes | 2 | |
| automation_check_interval_minutes | Integer | Yes | 5 | |
| proactive_outreach_weeks_before | Integer | Yes | 4 | |
| escalation_trigger_keywords | JSON | Yes | list | e.g. ["refund","cancel"] |
| escalation_sales_contact | String(200) | Yes | - | |
| escalation_support_contact | String(200) | Yes | - | |
| auto_release_minutes | Integer | Yes | 15 | |
| failure_percentage | Numeric(5,2) | Yes | 40.00 | Question Bank grade threshold |
| low_marks_percentage | Numeric(5,2) | Yes | 50.00 | |
| payment_provider_order | JSON | Yes | ["meezan","stripe"] | |
| stripe_enabled | Boolean | Yes | True | |
| meezan_enabled | Boolean | Yes | True | |
| pricing_validity_hours | Integer | Yes | 24 | |
| session_timeout_hours | Integer | Yes | 24 | |
| followup_first_delay_hours | Integer | Yes | 2 | |
| followup_second_delay_hours | Integer | Yes | 24 | |
| followup_final_delay_hours | Integer | Yes | 72 | |
| va_engine_enabled | Boolean | Yes | False | Phase 2 |
| va_engine_monitoring_interval_hours | Integer | Yes | 24 | |
| va_engine_portal_type | String(50) | Yes | - | canvas/blackboard etc. |
| plan_tier | String(50) | Yes | - | basic/professional/enterprise |
| billing_enabled | Boolean | Yes | False | |
| white_label_enabled | Boolean | Yes | False | |
| multi_agent_enabled | Boolean | Yes | False | |
| max_concurrent_agents | Integer | Yes | 1 | |
| custom_settings | JSON | Yes | dict | flexible future field |
| created_at | DateTime | Yes | utcnow | |
| updated_at | DateTime | Yes | utcnow | onupdate utcnow |

Table constraint: `UniqueConstraint(tenant_id, product_id)` name `unique_tenant_product`

**Relationships:**
- None declared

---

### `projects`
**Model:** `Project` — source: `models/project.py`
**Mixins:** BaseModel, TenantMixin
**Description:** Lightweight project context grouping agents and sharing state; task management delegated to external PM tools (Jira/ClickUp/GitHub).

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| + BaseModel fields | id, created_at, updated_at | - | - | - |
| + TenantMixin | tenant_id | No | - | indexed |
| name | String(255) | No | - | indexed |
| description | Text | Yes | - | |
| status | String(50) | No | ProjectStatus.ACTIVE ("active") | indexed |
| knowledge_base_id | Integer | Yes | - | FK -> knowledge_bases.id ON DELETE SET NULL, indexed |
| external_project_ref | JSON | Yes | dict | {"jira":..., "clickup":..., "github":...} |
| shared_context | JSON | Yes | dict | real-time shared state between agents |
| project_settings | JSON | Yes | dict | |

**Relationships:**
- `agents` -> `ProjectAgent` (one-to-many), back_populates `project`, cascade `all, delete-orphan`
- `escalations` -> `HumanEscalation` (one-to-many), back_populates `project`, cascade `all, delete-orphan`
- `knowledge_base` -> `KnowledgeBase` (many-to-one), via `knowledge_base_id`

**Enums used:**
- `ProjectStatus`: ACTIVE, ON_HOLD, COMPLETED, ARCHIVED

---

### `project_agents`
**Model:** `ProjectAgent` — source: `models/project_agent.py`
**Mixins:** BaseModel (no TenantMixin — tenant enforced via Project/Agent)
**Description:** Association table linking agents to projects (many-to-many).

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| + BaseModel fields | id, created_at, updated_at | - | - | - |
| project_id | UUID | No | - | FK -> projects.id ON DELETE CASCADE, indexed |
| agent_id | UUID | No | - | FK -> agents.id ON DELETE CASCADE, indexed |

Table constraint: `UniqueConstraint(project_id, agent_id)` name `uq_project_agent`

**Relationships:**
- `project` -> `Project` (many-to-one), back_populates `agents`
- `agent` -> `Agent` (many-to-one)

---

### `proxy_configs`
**Model:** `ProxyConfig` — source: `models/proxy_config.py`
**Mixins:** BaseModel, TenantMixin
**Description:** LLM proxy gateway configuration for mock responses during load testing (avoids real API costs).

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| + BaseModel fields | id, created_at, updated_at | - | - | - |
| + TenantMixin | tenant_id | No | - | indexed |
| name | String(255) | No | - | indexed |
| provider | Enum(ProxyProvider) | No | OPENAI | |
| api_key_hash | String(128) | No | - | unique, indexed; SHA-256 hash |
| api_key_prefix | String(16) | No | - | e.g. 'sk-proxy-' |
| mock_config | JSON | No | dict | latency/response/errors/models settings |
| rate_limit | Integer | No | 100 | requests per second |
| is_active | Boolean | No | True | indexed |
| usage_count | Integer | No | 0 | total requests served |
| total_tokens_generated | Integer | No | 0 | |

Indexes: `ix_proxy_configs_tenant_active`(tenant_id,is_active); `ix_proxy_configs_tenant_name`(tenant_id,name)

**Relationships:**
- `load_tests` -> `LoadTest` (one-to-many), back_populates `proxy_config`

**Enums used:**
- `ProxyProvider`: OPENAI, ANTHROPIC, GOOGLE, AZURE_OPENAI, CUSTOM

---

### `question_bank_templates`
**Model:** `QuestionBankTemplate` — source: `models/question_bank_template.py`
**Mixins:** None — plain `Base`
**Description:** Pre-defined bot response templates per question-bank scenario, with placeholders replaced by CRM data at runtime.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK |
| scenario_code | String(20) | No | - | unique, indexed |
| scenario_name | String(200) | No | - | |
| scenario_category | String(50) | No | - | e.g. "Order & Delivery", "Feedback & Revisions" |
| response_template | Text | No | - | contains placeholders like [Order Deadline Date] |
| action_type | String(50) | No | - | "crm_read"/"escalate"/"sales_handoff"/"no_action" |
| requires_crm_data | Boolean | No | False | |
| context_note | Text | Yes | - | developer notes |
| is_active | Boolean | No | True | |
| created_at | DateTime | No | utcnow | |
| updated_at | DateTime | No | utcnow | onupdate utcnow |

Indexes: `ix_qb_template_scenario_active`(scenario_code, is_active); `ix_qb_template_category`(scenario_category)

**Relationships:**
- None declared

---

### `review_analytics`
**Model:** `ReviewAnalytics` — source: `models/review_analytics.py`
**Mixins:** BaseModel
**Description:** Aggregated app-review analytics (ratings, sentiment, topics, issues) over a time period.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| + BaseModel fields | id, created_at, updated_at | - | - | - |
| app_store_source_id | UUID | No | - | FK -> app_store_sources.id ON DELETE CASCADE |
| period_type | String(50) | No | - | daily/weekly/monthly |
| period_start | DateTime(tz) | No | - | |
| period_end | DateTime(tz) | No | - | |
| total_reviews | Integer | No | 0 | |
| average_rating | Float | Yes | - | |
| rating_distribution | JSONB | Yes | - | e.g. {'1':5,'2':10,...} |
| sentiment_distribution | JSONB | Yes | - | e.g. {'positive':60,'negative':20,...} |
| sentiment_trend | String(50) | Yes | - | improving/declining/stable |
| top_topics | JSONB | Yes | - | [{'topic','count'}] |
| top_issues | JSONB | Yes | - | [{'issue','count','severity'}] |
| top_features | JSONB | Yes | - | [{'feature','count'}] |
| rating_change | Float | Yes | - | change from previous period |
| review_volume_change | Float | Yes | - | percentage change from previous period |

**Relationships:**
- `source` -> `AppStoreSource` (many-to-one), back_populates `analytics`, via `app_store_source_id`

**Enums used:**
- `PeriodType`: DAILY, WEEKLY, MONTHLY
- `SentimentTrend`: IMPROVING, DECLINING, STABLE

---

### `roles`
**Model:** `Role` — source: `models/role.py`
**Mixins:** BaseModel
**Description:** Role for RBAC; assignable to users within a tenant (or NULL tenant for system roles).

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| + BaseModel fields | id, created_at, updated_at | - | - | - |
| tenant_id | UUID | Yes | - | FK -> tenants.id ON DELETE CASCADE, indexed; NULL for system roles |
| name | String(100) | No | - | indexed; e.g. 'Admin', 'Editor', 'Viewer' |
| description | Text | Yes | - | |
| is_system | Boolean | No | False | cannot be deleted |
| is_default | Boolean | No | False | default role for new users |

**Relationships:**
- `role_permissions` -> `RolePermission` (one-to-many), back_populates `role_obj`, cascade `all, delete-orphan`
- `tenant` -> `Tenant` (many-to-one), via `tenant_id`

---

### `role_permissions`
**Model:** `RolePermission` — source: `models/role_permission.py`
**Mixins:** BaseModel
**Description:** Maps permissions to roles, optionally scoped to a tenant.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| + BaseModel fields | id, created_at, updated_at | - | - | - |
| role_id | UUID | No | - | FK -> roles.id ON DELETE CASCADE, indexed |
| permission_id | UUID | No | - | FK -> permissions.id ON DELETE CASCADE, indexed |
| tenant_id | UUID | Yes | - | FK -> tenants.id ON DELETE CASCADE; NULL for platform-wide |

Table constraint: `UniqueConstraint(role_id, permission_id)` name `uq_role_id_permission`

**Relationships:**
- `role_obj` -> `Role` (many-to-one), back_populates `role_permissions`
- `permission` -> `Permission` (many-to-one), back_populates `role_permissions`
- `tenant` -> `Tenant` (many-to-one), via `tenant_id`

---

## All Enum Classes (Batch C)

- `EscalationReason` (human_escalation.py): UNCERTAINTY, APPROVAL_NEEDED, COMPLEX_DECISION, BLOCKER, REVIEW_REQUIRED, CUSTOMER_REQUEST, SECURITY_CONCERN, BUDGET_APPROVAL
- `EscalationStatus` (human_escalation.py): PENDING, NOTIFIED, IN_PROGRESS, RESOLVED, EXPIRED, CANCELLED
- `EscalationPriority` (human_escalation.py): LOW, MEDIUM, HIGH, URGENT
- `VectorDBProvider` (knowledge_base.py): QDRANT, PINECONE, WEAVIATE, CHROMA, MILVUS
- `EmbeddingProvider` (knowledge_base.py): SENTENCE_TRANSFORMERS, OPENAI, COHERE, HUGGINGFACE, LITELLM
- `KnowledgeBaseStatus` (knowledge_base.py): ACTIVE, INACTIVE, ERROR, INITIALIZING
- `ChunkingStrategy` (knowledge_base.py): FIXED, SEMANTIC, EMAIL, SLACK, DOCUMENT, CODE
- `LoadTestStatus` (load_test.py): DRAFT, READY, RUNNING, PAUSED
- `TargetType` (load_test.py): HTTP, SSE, WEBSOCKET, OPENAI_COMPATIBLE, ANTHROPIC, GOOGLE, CUSTOM
- `MessageRole` (message.py): USER, ASSISTANT, SYSTEM, OPERATOR
- `MessageStatus` (message.py): PENDING, PROCESSING, COMPLETED, FAILED
- `MonitoringProvider` (monitoring_integration.py): DATADOG, OPENTELEMETRY, GRAFANA_CLOUD, PROMETHEUS, WEBHOOK, SLACK, PAGERDUTY
- `PaymentStatus` (payment.py): PENDING, LINK_GENERATED, LINK_OPENED, PAYMENT_STARTED, PAYMENT_PENDING, PAYMENT_SUCCEEDED, PAYMENT_FAILED, EXPIRED
- `PhoneCallStatus` (phone_call.py): RINGING, ACTIVE, COMPLETED, FAILED, NO_ANSWER
- `ProjectStatus` (project.py): ACTIVE, ON_HOLD, COMPLETED, ARCHIVED
- `ProxyProvider` (proxy_config.py): OPENAI, ANTHROPIC, GOOGLE, AZURE_OPENAI, CUSTOM
- `PeriodType` (review_analytics.py): DAILY, WEEKLY, MONTHLY
- `SentimentTrend` (review_analytics.py): IMPROVING, DECLINING, STABLE

## Batch D: SSO, Tenants, Testing, Uploads, Bots

> Base mixin reference (from `models/base.py`):
> - **BaseModel** = `Base` + `UUIDMixin` (`id` UUID PK, default `uuid4`) + `TimestampMixin` (`created_at`, `updated_at` timestamptz, not null). `BaseModel` is abstract; `__tablename__` auto-derives from class name (CamelCase -> snake_case + "s") unless overridden explicitly.
> - **TenantMixin** = `tenant_id` UUID, not null, indexed (no DB-level FK constraint declared in the mixin itself — individual models sometimes redeclare `tenant_id` with an explicit `ForeignKey("tenants.id")` to add that constraint).
> - **SoftDeleteMixin** = `deleted_at` (timestamptz, nullable), `deleted_by` (UUID, nullable), plus `is_deleted` property, `soft_delete()`, `restore()` methods.
> - **StatusMixin** = `status` (String(50), not null, default `"ACTIVE"`, indexed), plus `is_active` property.
> - Several models in this batch (`ScheduledTask`, `SlackBot`, `TeamsBot`, `TelegramBot`, `WhatsAppBot`, and their `*Conversation` siblings, `WritingStyleProfile`) inherit directly from `Base` (not `BaseModel`) and hand-declare their own `id`, `created_at`, `updated_at` columns — these are noted explicitly per table below since they do NOT get the mixin treatment.

---

### `saml_configs`
**Model:** `SAMLConfig` — source: `models/saml_config.py`
**Mixins:** BaseModel
**Description:** SAML 2.0 IdP configuration for a tenant; one record per tenant (unique constraint on tenant_id).

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id, created_at, updated_at | — | — | — | + BaseModel fields |
| tenant_id | UUID | No | - | FK -> tenants.id (CASCADE), unique, indexed — one SAML config per tenant |
| idp_metadata_url | String(500) | Yes | - | URL to fetch IdP metadata XML (mutually exclusive with idp_metadata_xml) |
| idp_metadata_xml | Text | Yes | - | Raw IdP metadata XML |
| sp_entity_id | String(500) | No | - | SP Entity ID / Issuer |
| acs_url | String(500) | No | - | Assertion Consumer Service URL |
| email_attribute | String(100) | No | "email" | SAML attribute containing user email |
| name_attribute | String(100) | Yes | "displayName" | SAML attribute containing display name |
| jit_provisioning | Boolean | No | True | Auto-create accounts on first SAML login |
| force_saml | Boolean | No | False | If True, password login disabled for tenant |
| is_active | Boolean | No | True | Whether SAML SSO is enabled |

**Relationships:** none declared explicitly (tenant_id is a plain FK column, no `relationship()`).

**Enums used:** none

---

### `scheduled_tasks`
**Model:** `ScheduledTask` — source: `models/scheduled_task.py`
**Mixins:** none (inherits `Base` directly; hand-declares id/timestamps)
**Description:** Scheduled Task Model — cron/interval jobs (database_query, chart_generation, report, etc.) per tenant.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK |
| tenant_id | UUID | No | - | FK -> tenants.id (CASCADE), indexed |
| name | String(255) | No | - | |
| description | Text | Yes | - | |
| task_type | String(50) | No | - | indexed; 'database_query', 'chart_generation', 'report' |
| schedule_type | String(20) | No | - | 'cron', 'interval' |
| cron_expression | String(100) | Yes | - | |
| interval_seconds | Integer | Yes | - | |
| config | JSONB | No | dict | task-specific config, incl. database_connection_id, query |
| is_active | Boolean | No | True | indexed |
| last_run_at | DateTime(tz) | Yes | - | |
| next_run_at | DateTime(tz) | Yes | - | indexed |
| created_at | DateTime(tz) | No | utcnow | |
| updated_at | DateTime(tz) | No | utcnow | onupdate utcnow |
| created_by | UUID | No | - | no FK constraint declared |

**Relationships:**
- `tenant` -> `Tenant` (many-to-one), back_populates `scheduled_tasks`
- `executions` -> `TaskExecution` (one-to-many), cascade all, delete-orphan, back_populates `task`
- `notifications` -> `TaskNotification` (one-to-many), cascade all, delete-orphan, back_populates `task`

**Enums used:**
- `TaskStatus` (StrEnum, defined here but not bound to a column in this file): PENDING, RUNNING, SUCCESS, FAILED, AWAITING_APPROVAL, CANCELLED

---

### `task_executions`
**Model:** `TaskExecution` — source: `models/scheduled_task.py`
**Mixins:** none (inherits `Base` directly)
**Description:** Individual execution record of a scheduled task.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK |
| task_id | UUID | No | - | FK -> scheduled_tasks.id (CASCADE), indexed |
| status | String(20) | No | - | indexed; 'pending','running','success','failed','cancelled' |
| celery_task_id | String(36) | Yes | - | indexed; Celery task UUID for revoke |
| started_at | DateTime(tz) | No | - | indexed |
| completed_at | DateTime(tz) | Yes | - | |
| result | JSONB | Yes | - | |
| error_message | Text | Yes | - | |
| execution_time_seconds | Float | Yes | - | |
| created_at | DateTime(tz) | No | utcnow | |

**Relationships:**
- `task` -> `ScheduledTask` (many-to-one), back_populates `executions`

**Enums used:** none (status is a plain string)

---

### `task_notifications`
**Model:** `TaskNotification` — source: `models/scheduled_task.py`
**Mixins:** none (inherits `Base` directly)
**Description:** Notification config (email/slack/webhook) attached to a scheduled task.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK |
| task_id | UUID | No | - | FK -> scheduled_tasks.id (CASCADE), indexed |
| notification_type | String(20) | No | - | indexed; 'email','slack','webhook' |
| config | JSONB | No | dict | |
| is_active | Boolean | No | True | |
| created_at | DateTime(tz) | No | utcnow | |
| updated_at | DateTime(tz) | No | utcnow | onupdate utcnow |

**Relationships:**
- `task` -> `ScheduledTask` (many-to-one), back_populates `notifications`

**Enums used:** none

---

### `scim_tokens`
**Model:** `SCIMToken` — source: `models/scim_token.py`
**Mixins:** BaseModel, TenantMixin
**Description:** SCIM Bearer Token for IdP authentication (Okta/Azure AD provisioning); tokens stored as SHA-256 hashes only.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id, created_at, updated_at | — | — | — | + BaseModel fields |
| tenant_id | UUID | No | - | + TenantMixin, indexed |
| token_hash | String(64) | No | - | unique, indexed; SHA-256 hex digest of plaintext token |
| description | String(200) | Yes | - | e.g. "Okta provisioning" |
| is_active | Boolean | No | True | indexed |
| last_used_at | DateTime(tz) | Yes | - | updated via `touch()` method |

**Relationships:** none declared

**Enums used:** none

---

### `slack_bots`
**Model:** `SlackBot` — source: `models/slack_bot.py`
**Mixins:** none (inherits `Base` directly)
**Description:** Slack Bot configuration with Socket Mode / Event Mode support for agent integration.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK |
| agent_id | UUID | No | - | FK -> agents.id (CASCADE) |
| tenant_id | UUID | No | - | FK -> tenants.id (CASCADE) |
| bot_name | String(255) | No | - | |
| slack_app_id | String(255) | No | - | |
| slack_bot_token | Text | No | - | encrypted bot token (xoxb-*) |
| slack_app_token | Text | Yes | - | encrypted app-level token for Socket Mode (xapp-*) |
| connection_mode | String(20) | No | "socket" | 'socket' or 'event' |
| signing_secret | Text | Yes | - | encrypted signing secret for Event Mode |
| webhook_url | Text | Yes | - | auto-generated for Event Mode |
| slack_workspace_id | String(255) | Yes | - | auto-detected |
| slack_workspace_name | String(255) | Yes | - | auto-detected |
| created_by | UUID | Yes | - | FK -> accounts.id (SET NULL) |
| is_active | Boolean | No | True | |
| connection_status | String(50) | No | "disconnected" | connected/disconnected/error |
| last_connected_at | DateTime | Yes | - | |
| assigned_worker_id | String(255) | Yes | - | worker pool assignment |
| worker_connected_at | DateTime | Yes | - | |
| created_at | DateTime | No | utcnow | |
| updated_at | DateTime | No | utcnow | onupdate utcnow |
| deleted_at | DateTime | Yes | - | soft delete (manual, not via mixin) |

**Relationships:**
- `agent` -> `Agent` (many-to-one), back_populates `slack_bots`
- `tenant` -> `Tenant` (many-to-one)
- `conversations` -> `SlackConversation` (one-to-many), cascade all, delete-orphan, back_populates `slack_bot`

**Enums used:** none (mode/status are plain strings)

---

### `slack_conversations`
**Model:** `SlackConversation` — source: `models/slack_bot.py`
**Mixins:** none (inherits `Base` directly)
**Description:** Mapping between Slack threads and agent conversations.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK |
| slack_bot_id | UUID | No | - | FK -> slack_bots.id (CASCADE) |
| conversation_id | UUID | No | - | FK -> conversations.id (CASCADE) |
| slack_channel_id | String(255) | No | - | |
| slack_user_id | String(255) | No | - | |
| slack_thread_ts | String(255) | Yes | - | thread timestamp for threaded conversations |
| created_at | DateTime | No | utcnow | |
| updated_at | DateTime | No | utcnow | onupdate utcnow |

**Relationships:**
- `slack_bot` -> `SlackBot` (many-to-one), back_populates `conversations`
- `conversation` -> `Conversation` (many-to-one)

**Enums used:** none

---

### `social_auth_providers`
**Model:** `SocialAuthProvider` — source: `models/social_auth_provider.py`
**Mixins:** BaseModel
**Description:** OAuth configuration for social login providers (Google, GitHub, Microsoft, Apple); can be per-tenant or global.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id, created_at, updated_at | — | — | — | + BaseModel fields |
| tenant_id | UUID | Yes | - | FK -> tenants.id (CASCADE), indexed; null = global/platform-wide config |
| provider_name | String(50) | No | - | google, github, microsoft, apple |
| client_id | String(500) | No | - | OAuth client ID |
| client_secret | String(1000) | No | - | encrypted OAuth client secret |
| redirect_uri | String(500) | No | - | |
| config | String(2000) | Yes | - | JSON string of extra provider config |
| enabled | String(10) | No | "true" | stored as string |

**Relationships:**
- `tenant` -> `Tenant` (many-to-one), via `foreign_keys=[tenant_id]`

**Constraints:** UniqueConstraint(tenant_id, provider_name) — `uq_tenant_provider` (one config per provider per tenant)

**Enums used:** none

---

### `account_providers`
**Model:** `AccountProvider` — source: `models/social_auth_provider.py`
**Mixins:** BaseModel
**Description:** Links user accounts to multiple authentication providers (social login linking).

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id, created_at, updated_at | — | — | — | + BaseModel fields |
| account_id | UUID | No | - | FK -> accounts.id (CASCADE), indexed |
| provider | String(50) | No | - | local, google, github, microsoft, apple, okta |
| provider_user_id | String(255) | No | - | user ID from provider |
| provider_email | String(255) | Yes | - | may differ from account email |
| provider_metadata | JSONB | Yes | - | additional provider data |
| connected_at | String(50) | No | - | timestamp string when connected |
| last_used_at | String(50) | Yes | - | timestamp string of last login use |

**Relationships:**
- `account` -> `Account` (many-to-one), via `foreign_keys=[account_id]`, back_populates `linked_providers`

**Constraints:** UniqueConstraint(account_id, provider) `uq_account_provider`; UniqueConstraint(provider, provider_user_id) `uq_provider_user`

**Enums used:** none

---

### `subscription_plans`
**Model:** `SubscriptionPlan` — source: `models/subscription_plan.py`
**Mixins:** BaseModel
**Description:** Available subscription plans with pricing and credit allocations (credit-based pricing system).

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id, created_at, updated_at | — | — | — | + BaseModel fields |
| name | String(100) | No | - | unique; e.g. Free, Starter, Professional, Enterprise |
| tier | Enum(PlanTier) | No | FREE | indexed |
| description | Text | Yes | - | |
| price_monthly | Numeric(10,2) | No | Decimal("0.00") | USD |
| price_yearly | Numeric(10,2) | Yes | - | USD, discounted |
| credits_monthly | Integer | No | 0 | |
| credits_rollover | Boolean | No | False | |
| max_agents | Integer | Yes | - | null = unlimited |
| max_team_members | Integer | Yes | - | null = unlimited |
| max_api_calls_per_month | Integer | Yes | - | null = unlimited |
| max_knowledge_bases | Integer | Yes | - | null = unlimited |
| max_data_sources | Integer | Yes | - | null = unlimited |
| max_custom_tools | Integer | Yes | - | null = unlimited |
| max_database_connections | Integer | Yes | - | null = unlimited |
| max_mcp_servers | Integer | Yes | - | null = unlimited |
| max_scheduled_tasks | Integer | Yes | - | null = unlimited |
| max_widgets | Integer | Yes | - | null = unlimited |
| max_slack_bots | Integer | Yes | - | null = unlimited |
| max_api_keys | Integer | Yes | - | null = unlimited |
| features | JSONB | Yes | - | plan features/limits object |
| is_active | Boolean | No | True | indexed |
| stripe_product_id | String(255) | Yes | - | |
| stripe_price_id | String(255) | Yes | - | monthly |
| paddle_product_id | String(255) | Yes | - | |
| paddle_price_id | String(255) | Yes | - | monthly |

**Relationships:**
- `subscriptions` -> `TenantSubscription` (one-to-many), back_populates `plan`

**Enums used:**
- `PlanTier` (StrEnum): FREE, HOBBY, STARTER, PROFESSIONAL, ENTERPRISE

---

### `team_invitations`
**Model:** `TeamInvitation` — source: `models/team_invitation.py`
**Mixins:** BaseModel
**Description:** Email-based team member invitations with expiry and unique tokens.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id, created_at, updated_at | — | — | — | + BaseModel fields |
| tenant_id | UUID | No | - | FK -> tenants.id (CASCADE), indexed |
| email | String(255) | No | - | indexed; invitee email |
| role | String(50) | No | - | OWNER/ADMIN/EDITOR/MEMBER, assigned upon acceptance |
| invited_by | UUID | Yes | - | FK -> accounts.id (SET NULL) |
| token | String(255) | No | - | unique, indexed; secure random token |
| status | Enum(InvitationStatus) | No | PENDING | indexed |
| expires_at | DateTime(tz) | No | - | |
| accepted_at | DateTime(tz) | Yes | - | |
| revoked_at | DateTime(tz) | Yes | - | |

**Relationships:**
- `tenant` -> `Tenant` (many-to-one), via backref `invitations`
- `inviter` -> `Account` (many-to-one), via `foreign_keys=[invited_by]`

**Enums used:**
- `InvitationStatus` (StrEnum): PENDING, ACCEPTED, EXPIRED, REVOKED

---

### `teams_bots`
**Model:** `TeamsBot` — source: `models/teams_bot.py`
**Mixins:** none (inherits `Base` directly)
**Description:** Microsoft Teams Bot configuration for agent integration.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK |
| agent_id | UUID | No | - | FK -> agents.id (CASCADE) |
| tenant_id | UUID | No | - | FK -> tenants.id (CASCADE) |
| bot_name | String(255) | No | - | |
| app_id | String(255) | No | - | Microsoft App ID |
| app_password | Text | No | - | encrypted Microsoft App Password |
| teams_tenant_id | String(255) | Yes | - | Microsoft Teams Tenant ID (optional for multi-tenant) |
| webhook_url | String(500) | Yes | - | Bot Framework messaging endpoint |
| is_active | Boolean | No | True | |
| connection_status | String(50) | No | "disconnected" | connected/disconnected/error |
| last_message_at | DateTime | Yes | - | |
| created_at | DateTime | No | utcnow | |
| updated_at | DateTime | No | utcnow | onupdate utcnow |
| deleted_at | DateTime | Yes | - | manual soft delete |

**Relationships:**
- `agent` -> `Agent` (many-to-one), back_populates `teams_bots`
- `tenant` -> `Tenant` (many-to-one)
- `conversations` -> `TeamsConversation` (one-to-many), cascade all, delete-orphan, back_populates `teams_bot`

**Enums used:** none

---

### `teams_conversations`
**Model:** `TeamsConversation` — source: `models/teams_bot.py`
**Mixins:** none (inherits `Base` directly)
**Description:** Mapping between Teams conversations and agent conversations.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK |
| teams_bot_id | UUID | No | - | FK -> teams_bots.id (CASCADE) |
| conversation_id | UUID | No | - | FK -> conversations.id (CASCADE) |
| teams_conversation_id | String(255) | No | - | Teams conversation ID |
| teams_user_id | String(255) | No | - | Teams user ID (AAD object ID) |
| teams_user_name | String(255) | Yes | - | |
| teams_channel_id | String(255) | Yes | - | channel ID if in a channel |
| teams_team_id | String(255) | Yes | - | team ID if in a team |
| created_at | DateTime | No | utcnow | |
| updated_at | DateTime | No | utcnow | onupdate utcnow |

**Relationships:**
- `teams_bot` -> `TeamsBot` (many-to-one), back_populates `conversations`
- `conversation` -> `Conversation` (many-to-one)

**Enums used:** none

---

### `telegram_bots`
**Model:** `TelegramBot` — source: `models/telegram_bot.py`
**Mixins:** none (inherits `Base` directly)
**Description:** Telegram Bot configuration with long polling (default) or webhook support.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK |
| agent_id | UUID | No | - | FK -> agents.id (CASCADE), indexed |
| tenant_id | UUID | No | - | FK -> tenants.id (CASCADE), indexed |
| bot_name | String(255) | No | - | display name |
| bot_username | String(255) | Yes | - | @username without @, auto-detected |
| bot_token | Text | No | - | encrypted token from BotFather |
| telegram_bot_id | BigInteger | Yes | - | Telegram's numeric bot ID, auto-detected |
| use_webhook | Boolean | No | False | use webhook instead of long polling |
| webhook_url | Text | Yes | - | if use_webhook true |
| webhook_secret | Text | Yes | - | encrypted webhook validation secret |
| created_by | UUID | Yes | - | FK -> accounts.id (SET NULL) |
| is_active | Boolean | No | True | |
| connection_status | String(50) | No | "disconnected" | connected/disconnected/error |
| last_connected_at | DateTime | Yes | - | |
| last_error | Text | Yes | - | |
| assigned_worker_id | String(255) | Yes | - | worker pool |
| worker_connected_at | DateTime | Yes | - | |
| created_at | DateTime | No | utcnow | |
| updated_at | DateTime | No | utcnow | onupdate utcnow |
| deleted_at | DateTime | Yes | - | manual soft delete |

**Relationships:**
- `agent` -> `Agent` (many-to-one), back_populates `telegram_bots`
- `tenant` -> `Tenant` (many-to-one)
- `conversations` -> `TelegramConversation` (one-to-many), cascade all, delete-orphan, back_populates `telegram_bot`

**Enums used:** none

---

### `telegram_conversations`
**Model:** `TelegramConversation` — source: `models/telegram_bot.py`
**Mixins:** none (inherits `Base` directly)
**Description:** Mapping between Telegram chats/users and agent conversations.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK |
| telegram_bot_id | UUID | No | - | FK -> telegram_bots.id (CASCADE), indexed |
| conversation_id | UUID | No | - | FK -> conversations.id (CASCADE), indexed |
| telegram_chat_id | BigInteger | No | - | |
| telegram_chat_type | String(50) | No | - | private, group, supergroup, channel |
| telegram_chat_title | String(255) | Yes | - | for groups/channels |
| telegram_user_id | BigInteger | No | - | user who initiated |
| telegram_user_name | String(255) | Yes | - | username without @ |
| telegram_user_display | String(255) | Yes | - | display name (first + last) |
| last_bot_message_id | BigInteger | Yes | - | last message ID sent by bot, for replies |
| created_at | DateTime | No | utcnow | |
| updated_at | DateTime | No | utcnow | onupdate utcnow |

**Relationships:**
- `telegram_bot` -> `TelegramBot` (many-to-one), back_populates `conversations`
- `conversation` -> `Conversation` (many-to-one)

**Table args:** comment only — "Mapping between Telegram chats and agent conversations" (intended unique constraint on chat+user+bot is described in a comment but NOT actually enforced in code)

**Enums used:** none

---

### `tenants`
**Model:** `Tenant` — source: `models/tenant.py`
**Mixins:** BaseModel, StatusMixin
**Description:** Tenant (Organization) model — represents an organization/workspace that contains users and resources; core multi-tenancy root.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id, created_at, updated_at | — | — | — | + BaseModel fields |
| status | String(50) | No | "ACTIVE" | + StatusMixin, indexed |
| name | String(255) | No | - | Tenant name |
| plan | Enum(TenantPlan) | No | FREE | Subscription plan |
| tenant_type | Enum(TenantType) | No | EXTERNAL | PLATFORM for platform tenant, EXTERNAL for customer tenants |
| domain | String(255) | Yes | - | unique, indexed; email domain for auto-assigning users |
| mfa_required | String(10) | No | "false" | stored as string; admin-enforced 2FA for all members |
| auto_assign_domain_users | String(10) | No | "false" | stored as string |
| disabled_platform_oauth_providers | JSON | Yes | list | list of disabled platform OAuth providers e.g. ['github','slack'] |

**Relationships (extensive — Tenant is the multi-tenancy root):**
- `members` -> `TenantAccountJoin` (one-to-many), cascade all delete-orphan, back_populates `tenant`
- `apps` -> `App` (one-to-many), cascade all delete-orphan, back_populates `tenant`
- `datasets` -> `Dataset` (one-to-many), cascade all delete-orphan, back_populates `tenant`
- `data_sources` -> `DataSource` (one-to-many), cascade all delete-orphan, back_populates `tenant`
- `knowledge_bases` -> `KnowledgeBase` (one-to-many), cascade all delete-orphan, back_populates `tenant`
- `oauth_apps` -> `OAuthApp` (one-to-many), cascade all delete-orphan, back_populates `tenant`
- `custom_tools` -> `CustomTool` (one-to-many), cascade all delete-orphan, back_populates `tenant`
- `charts` -> `Chart` (one-to-many), cascade all delete-orphan, back_populates `tenant`
- `database_connections` -> `DatabaseConnection` (one-to-many), cascade all delete-orphan, back_populates `tenant`
- `scheduled_tasks` -> `ScheduledTask` (one-to-many), cascade all delete-orphan, back_populates `tenant`
- `subscriptions` -> `TenantSubscription` (one-to-many), cascade all delete-orphan, back_populates `tenant`
- `credit_balance` -> `CreditBalance` (one-to-one, uselist=False), cascade all delete-orphan, back_populates `tenant`
- `credit_transactions` -> `CreditTransaction` (one-to-many), cascade all delete-orphan, back_populates `tenant`
- `credit_topups` -> `CreditTopup` (one-to-many), cascade all delete-orphan, back_populates `tenant`
- `usage_analytics` -> `UsageAnalytics` (one-to-many), cascade all delete-orphan, back_populates `tenant`
- `agent_pricing` -> `AgentPricing` (one-to-many), cascade all delete-orphan, back_populates `tenant`
- `agent_revenues` -> `AgentRevenue` (one-to-many), cascade all delete-orphan, back_populates `tenant`
- `files` -> `UploadFile` (one-to-many), cascade all delete-orphan, back_populates `tenant`
- `followup_items` -> `FollowupItem` (one-to-many), cascade all delete-orphan, back_populates `tenant`
- `followup_configs` -> `FollowupConfig` (one-to-many), cascade all delete-orphan, back_populates `tenant`
- `creator_profile` -> `CreatorProfile` (one-to-one, uselist=False), back_populates `tenant`, lazy="select"
- `public_profiles` -> `AgentPublicProfile` (one-to-many), cascade all delete-orphan, back_populates `tenant`
- `pricing_rules` -> `PricingRule` (one-to-many), cascade all delete-orphan, back_populates `tenant`

**Enums used:**
- `TenantPlan` (StrEnum): FREE, BASIC, PRO, ENTERPRISE
- `TenantStatus` (StrEnum, defined but not directly bound to a column here — status uses StatusMixin's plain String): ACTIVE, SUSPENDED, DELETED
- `TenantType` (StrEnum): PLATFORM, EXTERNAL

---

### `accounts`
**Model:** `Account` — source: `models/tenant.py`
**Mixins:** BaseModel, StatusMixin
**Description:** User account model — represents a user who can belong to multiple tenants with different roles.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id, created_at, updated_at | — | — | — | + BaseModel fields |
| status | String(50) | No | "ACTIVE" | + StatusMixin, indexed |
| name | String(255) | No | - | User full name |
| email | String(255) | No | - | unique, indexed |
| password_hash | String(255) | Yes | - | null for OAuth users |
| interface_language | String(10) | No | "en-US" | |
| timezone | String(50) | No | "UTC" | |
| avatar_url | String(500) | Yes | - | |
| phone | String(20) | Yes | - | |
| bio | String(500) | Yes | - | |
| company | String(255) | Yes | - | |
| job_title | String(100) | Yes | - | |
| location | String(100) | Yes | - | |
| website | String(255) | Yes | - | |
| two_factor_enabled | String(10) | No | "false" | stored as string |
| two_factor_secret | String(255) | Yes | - | encrypted |
| two_factor_backup_codes | JSON | Yes | - | hashed (SHA-256) 2FA backup codes, each consumed on use |
| last_login_at | String(50) | Yes | - | timestamp string |
| last_login_ip | String(45) | Yes | - | supports IPv6 |
| auth_provider | String(20) | No | "local" | local, google, github, microsoft, apple, okta |
| provider_user_id | String(255) | Yes | - | user ID from OAuth provider |
| provider_metadata | String(2000) | Yes | - | JSON string of additional provider data |
| okta_tenant_id | UUID | Yes | - | FK -> okta_tenants.id (SET NULL); for SSO users |
| is_platform_admin | String(10) | No | "false" | stored as string |
| notification_preferences | String(1000) | Yes | - | JSON string |
| reset_token | String(255) | Yes | - | indexed |
| reset_token_expires_at | String(50) | Yes | - | |
| email_verification_token | String(255) | Yes | - | indexed |
| email_verification_sent_at | String(50) | Yes | - | |

**Relationships:**
- `tenant_memberships` -> `TenantAccountJoin` (one-to-many), via `foreign_keys="[TenantAccountJoin.account_id]"`, cascade all delete-orphan, back_populates `account`
- `created_apps` -> `App` (one-to-many), via `foreign_keys="App.created_by"`, back_populates `creator`
- `updated_apps` -> `App` (one-to-many), via `foreign_keys="App.updated_by"`, back_populates `updater`
- `conversations` -> `Conversation` (one-to-many), back_populates `account`
- `linked_providers` -> `AccountProvider` (one-to-many), cascade all delete-orphan, back_populates `account`

**Notes:** overrides `to_dict()` to always exclude `password_hash`.

**Enums used:**
- `AccountRole` (StrEnum, used on TenantAccountJoin.role, defined here): OWNER, ADMIN, EDITOR, NORMAL
- `AccountStatus` (StrEnum, defined but not directly bound — status uses StatusMixin plain String): ACTIVE, INACTIVE, SUSPENDED, DELETED

---

### `tenant_account_joins`
**Model:** `TenantAccountJoin` — source: `models/tenant.py`
**Mixins:** BaseModel
**Description:** Association table for tenant-account many-to-many relationship; links users to tenants with specific roles.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id, created_at, updated_at | — | — | — | + BaseModel fields |
| tenant_id | UUID | No | - | FK -> tenants.id (CASCADE), indexed |
| account_id | UUID | No | - | FK -> accounts.id (CASCADE), indexed |
| role | Enum(AccountRole) | No | NORMAL | user role in tenant |
| invited_by | UUID | Yes | - | FK -> accounts.id (SET NULL) |
| joined_at | String(50) | Yes | - | timestamp string |
| custom_permissions | String(2000) | Yes | - | JSON string of custom permission overrides |
| role_id | UUID | Yes | - | FK -> roles.id (SET NULL), indexed; for granular permission control |

**Relationships:**
- `tenant` -> `Tenant` (many-to-one), back_populates `members`
- `account` -> `Account` (many-to-one), via `foreign_keys=[account_id]`, back_populates `tenant_memberships`
- `assigned_role` -> `Role` (many-to-one), via `foreign_keys=[role_id]`

**Constraints:** UniqueConstraint(tenant_id, account_id) `uq_tenant_account`

**Enums used:** see `AccountRole` above (OWNER, ADMIN, EDITOR, NORMAL)

---

### `tenant_compute_configs`
**Model:** `TenantComputeConfig` — source: `models/tenant_compute_config.py`
**Mixins:** BaseModel, TenantMixin
**Description:** Per-tenant S3 workspace overrides for the shared compute container; falls back to platform defaults (COMPUTE_S3_BUCKET / COMPUTE_S3_REGION) if unset.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id, created_at, updated_at | — | — | — | + BaseModel fields |
| tenant_id | UUID | No | - | + TenantMixin, indexed; also unique via table constraint `uq_tenant_compute_configs_tenant_id` |
| s3_bucket | String(300) | Yes | - | S3 bucket for tenant's agent workspaces |
| s3_region | String(50) | Yes | - | AWS region |

**Relationships:** none declared

**Enums used:** none

---

### `tenant_portals`
**Model:** `TenantPortal` — source: `models/tenant_portal.py`
**Mixins:** BaseModel
**Description:** White-label portal configuration for a tenant; controls the public-facing branded portal (independent of the main platform). One portal per tenant.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id, created_at, updated_at | — | — | — | + BaseModel fields |
| tenant_id | UUID | No | - | FK -> tenants.id (CASCADE), indexed; also unique via `uq_tenant_portal_tenant` |
| portal_enabled | Boolean | No | False | whether portal is publicly accessible |
| subdomain | String(100) | Yes | - | unique, indexed; auto-generated subdomain slug |
| portal_domain | String(255) | Yes | - | unique, indexed; optional custom domain |
| branding_config | JSONB | Yes | - | logo_url, favicon_url, primary_color, secondary_color, font_family, site_title, tagline, footer_text, social_links{twitter,linkedin,github,website} |
| featured_agent_slugs | JSONB | Yes | - | ordered list of agent slugs featured on portal home |
| seo_config | JSONB | Yes | - | meta_description, og_image_url |

**Relationships:** none declared

**Enums used:** none

---

### `tenant_subscriptions`
**Model:** `TenantSubscription` — source: `models/tenant_subscription.py`
**Mixins:** BaseModel
**Description:** Tracks active subscriptions for tenants with billing and renewal information.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id, created_at, updated_at | — | — | — | + BaseModel fields |
| tenant_id | UUID | No | - | FK -> tenants.id (CASCADE), indexed |
| plan_id | UUID | No | - | FK -> subscription_plans.id (RESTRICT), indexed |
| status | Enum(SubscriptionStatus) | No | TRIAL | indexed |
| billing_cycle | Enum(BillingCycle) | No | MONTHLY | |
| current_period_start | DateTime(tz) | No | utcnow | |
| current_period_end | DateTime(tz) | No | - | |
| trial_end | DateTime(tz) | Yes | - | |
| cancelled_at | DateTime(tz) | Yes | - | |
| payment_provider | String(20) | No | "stripe" | indexed; 'stripe' or 'paddle' |
| stripe_subscription_id | String(255) | Yes | - | unique, indexed |
| stripe_customer_id | String(255) | Yes | - | indexed |
| paddle_subscription_id | String(255) | Yes | - | unique, indexed |
| paddle_customer_id | String(255) | Yes | - | indexed |
| auto_renew | String(10) | No | "true" | stored as string |

**Relationships:**
- `tenant` -> `Tenant` (many-to-one), back_populates `subscriptions`
- `plan` -> `SubscriptionPlan` (many-to-one), back_populates `subscriptions`

**Enums used:**
- `BillingCycle` (StrEnum): MONTHLY, YEARLY
- `SubscriptionStatus` (StrEnum): ACTIVE, CANCELLED, EXPIRED, SUSPENDED, TRIAL

---

### `test_results`
**Model:** `TestResult` — source: `models/test_result.py`
**Mixins:** BaseModel
**Description:** Granular load-test metric data points (time-series) for real-time visualization and post-test analysis.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id, created_at, updated_at | — | — | — | + BaseModel fields |
| test_run_id | UUID | No | - | FK -> test_runs.id (CASCADE), indexed |
| timestamp | DateTime(tz) | No | - | indexed; data point timestamp |
| metric_type | Enum(MetricType) | No | - | indexed |
| metric_value | Float | No | - | |
| percentile | Enum(PercentileType) | Yes | - | percentile type if aggregated |
| tags | JSON | Yes | - | scenario, status_code, url, method, error_type |

**Relationships:**
- `test_run` -> `TestRun` (many-to-one), back_populates `results`, lazy="select"

**Indexes:** `ix_test_results_run_timestamp` (test_run_id, timestamp); `ix_test_results_run_metric` (test_run_id, metric_type); `ix_test_results_run_metric_time` (test_run_id, metric_type, timestamp)

**Enums used:**
- `MetricType` (StrEnum): HTTP_REQ_DURATION (http_req_duration), HTTP_REQ_BLOCKED (http_req_blocked), HTTP_REQ_CONNECTING (http_req_connecting), HTTP_REQ_TLS_HANDSHAKING (http_req_tls_handshaking), HTTP_REQ_SENDING (http_req_sending), HTTP_REQ_WAITING (http_req_waiting), HTTP_REQ_RECEIVING (http_req_receiving), HTTP_REQ_FAILED (http_req_failed), HTTP_REQS (http_reqs), VUS (vus), VUS_MAX (vus_max), DATA_RECEIVED (data_received), DATA_SENT (data_sent), ITERATIONS (iterations), ITERATION_DURATION (iteration_duration), TTFT (ttft), TOKENS_PER_SEC (tokens_per_sec), TOTAL_TOKENS (total_tokens), INPUT_TOKENS (input_tokens), OUTPUT_TOKENS (output_tokens), ERRORS (errors), ERROR_RATE (error_rate), STREAM_CHUNKS (stream_chunks), STREAM_DURATION (stream_duration)
- `PercentileType` (StrEnum): P50 (p50), P75 (p75), P90 (p90), P95 (p95), P99 (p99), AVG (avg), MIN (min), MAX (max), COUNT (count), RATE (rate)

---

### `test_runs`
**Model:** `TestRun` — source: `models/test_run.py`
**Mixins:** BaseModel, TenantMixin
**Description:** Individual load test execution — stores execution state, generated K6 script, and summary metrics.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id, created_at, updated_at | — | — | — | + BaseModel fields |
| tenant_id | UUID | No | - | + TenantMixin, indexed |
| load_test_id | UUID | No | - | FK -> load_tests.id (CASCADE), indexed |
| status | Enum(TestRunStatus) | No | PENDING | indexed |
| started_at | DateTime(tz) | Yes | - | |
| completed_at | DateTime(tz) | Yes | - | |
| k6_script | Text | Yes | - | generated K6 JS test script |
| k6_options | JSON | Yes | - | env, tags, thresholds |
| summary_metrics | JSON | Yes | - | http_req_duration_p50/p95/p99/avg/min/max, http_reqs, http_reqs_per_sec, http_req_failed, vus_max, data_received, data_sent, iterations, ttft_p50, ttft_p95, tokens_per_sec_avg |
| error_message | Text | Yes | - | |
| executor_info | JSON | Yes | - | type (docker/kubernetes), container_id, image, node |
| peak_vus | Integer | Yes | - | |
| total_requests | Integer | Yes | - | |

**Relationships:**
- `load_test` -> `LoadTest` (many-to-one), back_populates `test_runs`, lazy="select"
- `results` -> `TestResult` (one-to-many), cascade all delete-orphan, lazy="select", order_by timestamp, back_populates `test_run`

**Indexes:** `ix_test_runs_tenant_status` (tenant_id, status); `ix_test_runs_load_test_status` (load_test_id, status); `ix_test_runs_started_at` (started_at)

**Enums used:**
- `TestRunStatus` (StrEnum): PENDING (pending), INITIALIZING (initializing), RUNNING (running), STOPPING (stopping), COMPLETED (completed), FAILED (failed), CANCELLED (cancelled)

---

### `test_scenarios`
**Model:** `TestScenario` — source: `models/test_scenario.py`
**Mixins:** BaseModel
**Description:** Reusable test scenario configurations — named scenarios with prompts and weights for distributed load testing.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id, created_at, updated_at | — | — | — | + BaseModel fields |
| load_test_id | UUID | No | - | FK -> load_tests.id (CASCADE), indexed |
| name | String(255) | No | - | indexed |
| description | Text | Yes | - | |
| weight | Integer | No | 1 | distribution weight (1-100) |
| prompts | JSON | No | list | array of {role, content, is_template} |
| think_time_config | JSON | Yes | - | min_ms, max_ms, distribution (uniform/exponential/constant) |
| variables | JSON | Yes | - | variable definitions for prompt templating (list / random_int / random_float / uuid types) |
| request_overrides | JSON | Yes | - | model, temperature, max_tokens, stream overrides |
| display_order | Integer | No | 0 | |

**Relationships:**
- `load_test` -> `LoadTest` (many-to-one), back_populates `scenarios`, lazy="select"

**Indexes:** `ix_test_scenarios_load_test_order` (load_test_id, display_order)

**Enums used:** none

---

### `upload_files`
**Model:** `UploadFile` — source: `models/upload_file.py`
**Mixins:** Base + UUIDMixin + TimestampMixin (i.e. same fields as BaseModel, but composed directly rather than via BaseModel)
**Description:** Metadata about uploaded files (local/S3/Azure storage, image/document/audio/video type classification).

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id, created_at, updated_at | — | — | — | + BaseModel-equivalent fields (via UUIDMixin/TimestampMixin) |
| tenant_id | UUID | No | - | FK -> tenants.id (CASCADE), indexed |
| created_by | UUID | Yes | - | FK -> accounts.id (SET NULL), indexed |
| name | String(255) | No | - | |
| key | String(500) | No | - | unique; storage key |
| size | Integer (implicit) | No | - | size in bytes |
| extension | String(50) | No | - | |
| mime_type | String(255) | No | - | |
| file_type | String(50) (enum-backed) | No | OTHER | FileType enum |
| source | String(50) (enum-backed) | No | UPLOAD | FileSource enum |
| storage_type | String(50) | No | "local" | local, s3, azure, etc. |
| hash | String(64) | Yes | - | |
| metadata_ (db column name `metadata`) | Text | Yes | - | mapped Python attr `metadata_` to avoid SQLAlchemy reserved name; stores dict-like data as text |

**Relationships:**
- `tenant` -> `Tenant` (many-to-one), back_populates `files`
- `creator` -> `Account` (many-to-one, optional)

**Enums used:**
- `FileType` (StrEnum): IMAGE, DOCUMENT, AUDIO, VIDEO, OTHER
- `FileSource` (StrEnum): UPLOAD, URL, GENERATED

---

### `usage_analytics`
**Model:** `UsageAnalytics` — source: `models/usage_analytics.py`
**Mixins:** BaseModel
**Description:** Tracks daily usage metrics per tenant (and optionally per agent) for analytics and reporting.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id, created_at, updated_at | — | — | — | + BaseModel fields |
| tenant_id | UUID | No | - | FK -> tenants.id (CASCADE), indexed |
| agent_id | UUID | Yes | - | FK -> agents.id (CASCADE), indexed; null for tenant-wide metrics |
| date | Date | No | - | indexed |
| metric_type | String(50) | No | - | indexed; e.g. chat_messages, file_uploads, api_calls |
| total_count | Integer | No | 0 | |
| credits_consumed | Integer | No | 0 | |

**Relationships:**
- `tenant` -> `Tenant` (many-to-one), back_populates `usage_analytics`
- `agent` -> `Agent` (many-to-one), back_populates `usage_analytics`

**Enums used:** none

---

### `user_oauth_tokens`
**Model:** `UserOAuthToken` — source: `models/user_oauth_token.py`
**Mixins:** BaseModel
**Description:** Per-user OAuth token storage for connecting individual accounts to OAuth apps (vs a single shared token at OAuthApp level). Tokens Fernet-encrypted at rest, exposed via Python properties.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id, created_at, updated_at | — | — | — | + BaseModel fields |
| account_id | UUID | No | - | FK -> accounts.id (CASCADE), indexed |
| oauth_app_id | Integer | No | - | FK -> oauth_apps.id (CASCADE), indexed |
| _access_token_enc (db col `access_token`) | Text | No | - | Fernet-encrypted; exposed via `access_token` property (encrypt on write / decrypt on read) — never read column directly |
| _refresh_token_enc (db col `refresh_token`) | Text | Yes | - | Fernet-encrypted; exposed via `refresh_token` property |
| token_expires_at | DateTime(tz) | Yes | - | |
| provider_user_id | String(255) | Yes | - | |
| provider_email | String(255) | Yes | - | |
| provider_username | String(255) | Yes | - | e.g. GitHub login |
| provider_display_name | String(255) | Yes | - | |
| scopes | Text | Yes | - | comma-separated authorized scopes |

**Relationships:**
- `account` -> `Account` (many-to-one), via backref `oauth_tokens`
- `oauth_app` -> `OAuthApp` (many-to-one), via backref `user_tokens`

**Constraints:** UniqueConstraint(account_id, oauth_app_id) `uq_user_oauth_app`

**Enums used:** none

---

### `video_generation_jobs`
**Model:** `VideoGenerationJob` — source: `models/video_generation_job.py`
**Mixins:** TenantMixin, BaseModel
**Description:** Tracks async AI video generation jobs (kling/minimax_video providers).

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id, created_at, updated_at | — | — | — | + BaseModel fields |
| tenant_id | UUID | No | - | + TenantMixin, indexed |
| agent_id | UUID | No | - | no FK constraint declared |
| conversation_id | UUID | No | - | no FK constraint declared |
| status | Enum(VideoJobStatus, name="video_job_status") | No | PENDING | |
| provider | String(50) | No | - | kling / minimax_video |
| prompt | Text | No | - | |
| duration | Integer | No | 5 | |
| external_task_id | String(255) | Yes | - | provider's task ID |
| video_url | Text | Yes | - | S3 presigned URL when done |
| error | Text | Yes | - | |
| started_at | DateTime(tz) | Yes | - | |
| completed_at | DateTime(tz) | Yes | - | |

**Relationships:** none declared

**Enums used:**
- `VideoJobStatus` (StrEnum): PENDING (pending), RUNNING (running), COMPLETED (completed), FAILED (failed)

---

### `voice_api_keys`
**Model:** `VoiceApiKey` — source: `models/voice_api_key.py`
**Mixins:** BaseModel, TenantMixin
**Description:** Stores encrypted voice provider API keys per tenant.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id, created_at, updated_at | — | — | — | + BaseModel fields |
| tenant_id | UUID | No | - | + TenantMixin, indexed |
| provider | String(50) | No | - | openai_whisper, openai_tts, elevenlabs |
| api_key_encrypted | Text | No | - | encrypted API key |
| is_active | Boolean | No | True | |

**Relationships:** none declared

**Notes:** `to_dict()` always excludes `api_key_encrypted`.

**Enums used:**
- `VoiceProvider` (StrEnum, defined in this file — duplicate definition also exists in voice_usage.py): OPENAI_WHISPER (openai_whisper), OPENAI_TTS (openai_tts), ELEVENLABS (elevenlabs)

---

### `voice_usage`
**Model:** `VoiceUsage` — source: `models/voice_usage.py`
**Mixins:** BaseModel, TenantMixin
**Description:** Tracks voice provider usage and costs (STT/TTS operations) per agent/conversation.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id, created_at, updated_at | — | — | — | + BaseModel fields |
| tenant_id | UUID | No | - | + TenantMixin, indexed |
| agent_id | UUID | No | - | FK -> agents.id (CASCADE) |
| conversation_id | UUID | Yes | - | FK -> conversations.id (CASCADE) |
| provider | String(50) | No | - | voice provider used |
| operation_type | String(20) | No | - | stt or tts |
| input_length | Integer | Yes | - | audio duration (s) for STT, text length for TTS |
| output_length | Integer | Yes | - | text length for STT, audio duration for TTS |
| cost | Float | Yes | - | estimated cost in USD |

**Relationships:** none declared

**Enums used:**
- `VoiceProvider` (StrEnum, duplicate of the one in voice_api_key.py): OPENAI_WHISPER (openai_whisper), OPENAI_TTS (openai_tts), ELEVENLABS (elevenlabs)
- `OperationType` (StrEnum): STT (stt), TTS (tts)

---

### `whatsapp_bots`
**Model:** `WhatsAppBot` — source: `models/whatsapp_bot.py`
**Mixins:** none (inherits `Base` directly)
**Description:** WhatsApp Bot configuration for agent integration — supports Meta Cloud API and QR-scan device-link connections.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK |
| agent_id | UUID | No | - | FK -> agents.id (CASCADE) |
| tenant_id | UUID | No | - | FK -> tenants.id (CASCADE) |
| connection_type | String(20) | No | "cloud_api" | "cloud_api" (Meta Business API) or "device_link" (QR scan) |
| bot_name | String(255) | No | - | |
| phone_number_id | String(255) | Yes | - | WhatsApp Business phone number ID (cloud_api only) |
| whatsapp_business_account_id | String(255) | Yes | - | (cloud_api only) |
| access_token | Text | Yes | - | encrypted WhatsApp Business API access token (cloud_api only) |
| verify_token | String(255) | Yes | - | webhook verification token |
| session_data | Text | Yes | - | encrypted neonize session data (device_link only) |
| linked_phone_number | String(50) | Yes | - | phone number linked via QR scan (device_link only) |
| webhook_url | String(500) | Yes | - | webhook callback URL |
| created_by | UUID | Yes | - | FK -> accounts.id (SET NULL) |
| is_active | Boolean | No | True | |
| connection_status | String(50) | No | "disconnected" | connected/disconnected/error |
| last_message_at | DateTime | Yes | - | |
| created_at | DateTime | No | utcnow | |
| updated_at | DateTime | No | utcnow | onupdate utcnow |
| deleted_at | DateTime | Yes | - | manual soft delete |

**Relationships:**
- `agent` -> `Agent` (many-to-one), back_populates `whatsapp_bots`
- `tenant` -> `Tenant` (many-to-one)
- `conversations` -> `WhatsAppConversation` (one-to-many), cascade all delete-orphan, back_populates `whatsapp_bot`

**Enums used:** none

---

### `whatsapp_conversations`
**Model:** `WhatsAppConversation` — source: `models/whatsapp_bot.py`
**Mixins:** none (inherits `Base` directly)
**Description:** Mapping between WhatsApp conversations and agent conversations.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK |
| whatsapp_bot_id | UUID | No | - | FK -> whatsapp_bots.id (CASCADE) |
| conversation_id | UUID | No | - | FK -> conversations.id (CASCADE) |
| whatsapp_user_id | String(255) | No | - | WhatsApp user phone number |
| whatsapp_user_name | String(255) | Yes | - | |
| created_at | DateTime | No | utcnow | |
| updated_at | DateTime | No | utcnow | onupdate utcnow |

**Relationships:**
- `whatsapp_bot` -> `WhatsAppBot` (many-to-one), back_populates `conversations`
- `conversation` -> `Conversation` (many-to-one)

**Enums used:** none

---

### `widget_agent_routes`
**Model:** `WidgetAgentRoute` — source: `models/widget_agent_route.py`
**Mixins:** BaseModel
**Description:** Maps an external org ID to a specific agent for a given widget, for per-org routing; falls back to widget's default agent if no route found.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id, created_at, updated_at | — | — | — | + BaseModel fields |
| widget_id | UUID | No | - | FK -> agent_widgets.id (CASCADE) |
| external_org_id | String(255) | No | - | SaaS platform org ID matched on incoming chat requests |
| agent_id | UUID | No | - | FK -> agents.id (CASCADE); must belong to same tenant as widget |

**Relationships:**
- `widget` -> `AgentWidget` (many-to-one), back_populates `routes`
- `agent` -> `Agent` (many-to-one)

**Constraints:** UniqueConstraint(widget_id, external_org_id) `uq_widget_org_route`; Index `ix_widget_agent_routes_lookup` (widget_id, external_org_id)

**Enums used:** none

---

### `widget_push_subscriptions`
**Model:** `WidgetPushSubscription` — source: `models/widget_push_subscription.py`
**Mixins:** BaseModel
**Description:** Stores FCM device tokens per widget/conversation so the backend can push notifications when an agent reply completes. Deliberately has no FK constraints, so it survives widget or conversation deletion.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id, created_at, updated_at | — | — | — | + BaseModel fields |
| widget_id | UUID | No | - | no FK constraint (by design) |
| tenant_id | UUID | No | - | no FK constraint (by design) — note: NOT via TenantMixin, declared directly, not indexed |
| conversation_id | UUID | Yes | - | no FK constraint (by design) |
| fcm_token | Text | No | - | |
| platform | String(20) | No | - | 'android' \| 'ios' \| 'web' |
| external_user_id | String(255) | Yes | - | app-side user identifier for per-user topic targeting |

**Relationships:** none declared

**Enums used:** none

---

### `wiki_articles`
**Model:** `WikiArticle` — source: `models/wiki_article.py`
**Mixins:** BaseModel, TenantMixin
**Description:** Auto-generated wiki article from knowledge base documents (Knowledge Autopilot feature).

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id, created_at, updated_at | — | — | — | + BaseModel fields |
| tenant_id | UUID | No | - | + TenantMixin, indexed |
| knowledge_base_id | Integer | No | - | indexed; no FK constraint declared |
| title | String(500) | No | - | |
| slug | String(500) | No | - | indexed; URL-friendly |
| content | Text | No | "" | markdown content |
| category | String(100) | No | "general" | projects, people, decisions, processes, architecture, general |
| summary | Text | Yes | - | brief summary for index pages |
| source_documents | JSON | No | list | [{doc_id, doc_title, relevance}] |
| backlinks | JSON | No | list | article IDs that link to this article |
| forward_links | JSON | No | list | article IDs this article links to |
| auto_generated | Boolean | No | True | vs manually edited |
| last_compiled_at | DateTime(tz) | Yes | - | |
| staleness_score | Float | No | 0.0 | 0 = fresh, 1 = stale |
| status | String(50) | No | "published" | draft, published, stale, archived (note: this shadows/duplicates what StatusMixin would provide, but StatusMixin is NOT used here — this is a plain locally declared column) |

**Relationships:** none declared

**Enums used:** none (status/category are plain strings, values documented in comments)

---

### `wiki_compilation_jobs`
**Model:** `WikiCompilationJob` — source: `models/wiki_article.py`
**Mixins:** BaseModel, TenantMixin
**Description:** Tracks a wiki compilation run (batch generation/update of wiki articles from a knowledge base).

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id, created_at, updated_at | — | — | — | + BaseModel fields |
| tenant_id | UUID | No | - | + TenantMixin, indexed |
| knowledge_base_id | Integer | No | - | indexed; no FK constraint declared |
| status | String(50) | No | "running" | running, completed, failed |
| started_at | DateTime(tz) | Yes | - | |
| completed_at | DateTime(tz) | Yes | - | |
| articles_created | Integer | No | 0 | |
| articles_updated | Integer | No | 0 | |
| errors | JSON | No | list | errors during compilation |
| compilation_metadata | JSON | Yes | dict | tokens_used, documents_processed, etc. |

**Relationships:** none declared

**Enums used:** none

---

### `workflow_executions`
**Model:** `WorkflowExecution` — source: `models/workflow_execution.py`
**Mixins:** BaseModel, TenantMixin
**Description:** Persistent record of an ADK multi-agent workflow execution; tracks overall state, enables resume after interruption, provides audit trail.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id, created_at, updated_at | — | — | — | + BaseModel fields |
| tenant_id | UUID | No | - | + TenantMixin, indexed |
| parent_agent_id | UUID | No | - | FK -> agents.id (CASCADE), indexed; the workflow agent being executed |
| conversation_id | UUID | Yes | - | FK -> conversations.id (SET NULL), indexed |
| user_id | String(255) | No | - | indexed; user who initiated the workflow |
| workflow_type | String(50) | No | - | sequential, parallel, loop, custom (mirrors Agent.workflow_type) |
| initial_input | Text | No | - | initial user input that triggered the workflow |
| workflow_state | JSONB | No | dict | current workflow state dict, mirrors BaseWorkflowExecutor.state |
| status | Enum(WorkflowExecutionStatus) | No | PENDING | indexed |
| current_step_index | Integer | No | 0 | index of current/next sub-agent to execute |
| total_steps | Integer | No | 0 | |
| started_at | String(50) | Yes | - | ISO format datetime string |
| completed_at | String(50) | Yes | - | ISO format datetime string |
| execution_log | JSONB | No | list | mirrors BaseWorkflowExecutor.execution_log |
| final_result | JSONB | Yes | - | |
| error | Text | Yes | - | |

**Relationships:**
- `parent_agent` -> `Agent` (many-to-one), via `foreign_keys=[parent_agent_id]`, lazy="select"
- `conversation` -> `Conversation` (many-to-one), via `foreign_keys=[conversation_id]`, lazy="select"
- `steps` -> `WorkflowStepExecution` (one-to-many), cascade all delete-orphan, order_by step_index, back_populates `workflow_execution`

**Indexes:** `ix_workflow_executions_status_tenant` (status, tenant_id); `ix_workflow_executions_agent_status` (parent_agent_id, status)

**Enums used:**
- `WorkflowExecutionStatus` (StrEnum): PENDING (pending), RUNNING (running), PAUSED (paused), COMPLETED (completed), FAILED (failed), CANCELLED (cancelled)

---

### `workflow_step_executions`
**Model:** `WorkflowStepExecution` — source: `models/workflow_execution.py`
**Mixins:** BaseModel
**Description:** Individual sub-agent execution within a workflow — step-level audit trail and potential resume point.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id, created_at, updated_at | — | — | — | + BaseModel fields |
| workflow_execution_id | UUID | No | - | FK -> workflow_executions.id (CASCADE), indexed |
| sub_agent_id | UUID | No | - | FK -> agents.id (CASCADE); the sub-agent executed |
| step_index | Integer | No | - | order of this step in the workflow |
| agent_name | String(255) | No | - | denormalized sub-agent name |
| input_data | Text | Yes | - | input provided to the sub-agent |
| output_data | Text | Yes | - | output from the sub-agent |
| output_key | String(255) | Yes | - | state key where output was stored |
| status | Enum(WorkflowStepStatus) | No | PENDING | indexed |
| error | Text | Yes | - | |
| skip_reason | String(500) | Yes | - | reason if step was skipped |
| started_at | String(50) | Yes | - | |
| completed_at | String(50) | Yes | - | |
| execution_metadata | JSONB | Yes | - | additional execution metadata (tokens used, etc.) |

**Relationships:**
- `workflow_execution` -> `WorkflowExecution` (many-to-one), back_populates `steps`
- `sub_agent` -> `Agent` (many-to-one), via `foreign_keys=[sub_agent_id]`, lazy="select"

**Indexes:** `ix_workflow_step_workflow_index` (workflow_execution_id, step_index)

**Enums used:**
- `WorkflowStepStatus` (StrEnum): PENDING (pending), RUNNING (running), COMPLETED (completed), FAILED (failed), SKIPPED (skipped)

---

### `writing_style_profiles`
**Model:** `WritingStyleProfile` — source: `models/writing_style_profile.py`
**Mixins:** none (inherits `Base` directly; hand-declares id/timestamps — not even BaseModel/UUIDMixin/TimestampMixin, imports `Base` straight from `src.core.database`)
**Description:** Analyzed writing style characteristics for a person (tone, vocabulary, sentence structure, communication patterns) — used by ghostwriter/drafting features.

| Column | Type | Null | Default | Constraints/Notes |
|---|---|---|---|---|
| id | UUID | No | uuid4 | PK |
| tenant_id | UUID | No | - | FK -> tenants.id (no ondelete specified) |
| person_identifier | String | No | - | email or user_id |
| person_name | String | Yes | - | |
| person_role | String | Yes | - | |
| tone_characteristics | JSON | Yes | dict | formal_score, professional_score, friendly_score, enthusiasm_level |
| vocabulary_patterns | JSON | Yes | dict | common_phrases, technical_terms, jargon, greeting_patterns, closing_patterns |
| sentence_metrics | JSON | Yes | dict | avg_length, complexity_score, paragraph_style, bullet_point_usage, question_frequency |
| communication_patterns | JSON | Yes | dict | email_subject_style, opening_style, closing_style, emoji_usage, signature_style |
| sample_count | Integer | Yes | 0 | |
| confidence_score | Float | Yes | 0.0 | 0-1, based on sample count and consistency |
| last_analyzed_at | DateTime | Yes | - | |
| created_at | DateTime | Yes | utcnow | (declared without nullable=False, so technically nullable at DB level though always populated by default) |
| updated_at | DateTime | Yes | utcnow | onupdate utcnow |

**Relationships:**
- `drafts` -> `GhostwriterDraft` (one-to-many), back_populates `style_profile`

**Indexes:** `idx_writing_style_tenant_person` (tenant_id, person_identifier); `idx_writing_style_tenant` (tenant_id); `idx_writing_style_person` (person_identifier)

**Note:** Embeddings for this profile are stored in the vector database (Qdrant/Pinecone/etc.), not in PostgreSQL.

**Enums used:** none

---

## Summary of all enum classes encountered in Batch D

- `TaskStatus` (scheduled_task.py): PENDING, RUNNING, SUCCESS, FAILED, AWAITING_APPROVAL, CANCELLED
- `PlanTier` (subscription_plan.py): FREE, HOBBY, STARTER, PROFESSIONAL, ENTERPRISE
- `InvitationStatus` (team_invitation.py): PENDING, ACCEPTED, EXPIRED, REVOKED
- `TenantPlan` (tenant.py): FREE, BASIC, PRO, ENTERPRISE
- `TenantStatus` (tenant.py): ACTIVE, SUSPENDED, DELETED
- `TenantType` (tenant.py): PLATFORM, EXTERNAL
- `AccountRole` (tenant.py): OWNER, ADMIN, EDITOR, NORMAL
- `AccountStatus` (tenant.py): ACTIVE, INACTIVE, SUSPENDED, DELETED
- `BillingCycle` (tenant_subscription.py): MONTHLY, YEARLY
- `SubscriptionStatus` (tenant_subscription.py): ACTIVE, CANCELLED, EXPIRED, SUSPENDED, TRIAL
- `MetricType` (test_result.py): http_req_duration, http_req_blocked, http_req_connecting, http_req_tls_handshaking, http_req_sending, http_req_waiting, http_req_receiving, http_req_failed, http_reqs, vus, vus_max, data_received, data_sent, iterations, iteration_duration, ttft, tokens_per_sec, total_tokens, input_tokens, output_tokens, errors, error_rate, stream_chunks, stream_duration
- `PercentileType` (test_result.py): p50, p75, p90, p95, p99, avg, min, max, count, rate
- `TestRunStatus` (test_run.py): pending, initializing, running, stopping, completed, failed, cancelled
- `FileType` (upload_file.py): IMAGE, DOCUMENT, AUDIO, VIDEO, OTHER
- `FileSource` (upload_file.py): UPLOAD, URL, GENERATED
- `VideoJobStatus` (video_generation_job.py): pending, running, completed, failed
- `VoiceProvider` (voice_api_key.py AND voice_usage.py — duplicated identically in both files): openai_whisper, openai_tts, elevenlabs
- `OperationType` (voice_usage.py): stt, tts
- `WorkflowExecutionStatus` (workflow_execution.py): pending, running, paused, completed, failed, cancelled
- `WorkflowStepStatus` (workflow_execution.py): pending, running, completed, failed, skipped

---


---

# AI Engine-Owned Collections (26, unchanged from source MySQL schema)

Full field-level detail for every AI Engine table not involved in a merge above.

## 1. `users`
**File:** `app/models/user.py`

Core account row for every human operator of this platform (agents/admins), not a
customer/visitor.

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | String(36) PK | No | `uuid4()` | |
| `username` | String(100) | No | — | unique, indexed |
| `password_hash` | String(255) | No | — | |
| `role` | String(50) | No | `"agent"` | `admin`, `agent`, or custom roles |
| `email` | String(255) | Yes | — | unique |
| `account_status` | String(20) | No | `"active"` | `active`, `suspended` |
| `avatar_url` | String(500) | Yes | — | |
| `display_name` | String(100) | Yes | — | |
| `phone` | String(20) | Yes | — | unique, indexed |
| `phone_verified_at` | DateTime(tz) | Yes | — | |
| `external_provider` | String(50) | Yes | — | indexed (SSO/OAuth) |
| `external_id` | String(64) | Yes | — | indexed |
| `created_at` | DateTime(tz) | No | now() | |
| `updated_at` | DateTime(tz) | No | now() | onupdate=now() |

**Relationships (1→many, all `lazy="selectin"`):** `ai_configs`, `conversations`,
`messages`, `skills`, `knowledge_bases`, `embedding_models`, `customer_configs`,
`webhook_configs`, `channels`, `skill_schedules`, `skill_schedule_runs`,
`workflows`, `workflow_templates`, `workflow_runs`, `channel_workflow_bindings`,
`workflow_approvals` (dual FK: as requester and as `approver`).

---

## 2. `ai_configs`
**File:** `app/models/ai_config.py`

LLM provider configuration (OpenAI/Anthropic/Google/etc. credentials + model params).

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | String(36) PK | No | `uuid4()` | |
| `user_id` | String(36) FK→`users.id` | No | — | indexed |
| `name` | String(100) | No | — | |
| `provider` | String(50) | No | — | `openai`, `anthropic`, `google`, etc. |
| `model` | String(100) | No | — | |
| `api_key` | String(500) | No | — | |
| `api_base` | String(500) | Yes | — | |
| `system_prompt` | Text | Yes | `None` | |
| `temperature` | Float | No | `0.7` | |
| `max_tokens` | Integer | No | `2048` | |
| `is_default` | Boolean | No | `False` | |
| `created_at` | DateTime(tz) | No | now() | |
| `updated_at` | DateTime(tz) | No | now() | onupdate=now() |

---

## 3. `conversations` — **MERGED, see Unified Collections section**
> AI Engine's original `conversations` table has been merged with Backend's `conversations` table into a single canonical `conversations` collection, including the TRD mirror-field pattern. See [Unified Collection: conversations](#unified-collection-conversations).

---

## 4. `messages` — **MERGED, see Unified Collections section**
> AI Engine's original `messages` table has been merged with Backend's `messages` table into a single canonical `messages` collection, including the TRD mirror-field pattern. See [Unified Collection: messages](#unified-collection-messages).

---

## 5. `skills`
**File:** `app/models/skill.py`

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | String(36) PK | No | `uuid4()` | |
| `user_id` | String(36) FK→`users.id` | No | — | indexed |
| `name` | String(100) | No | — | indexed |
| `description` | Text | Yes | — | |
| `skill_type` | String(50) | No | `"tool"` | `tool`, `function`, `webhook` |
| `path` | String(500) | Yes | — | |
| `config` | JSON | Yes | — | |
| `enabled` | Boolean | No | `True` | |
| `created_at` | DateTime(tz) | No | now() | |
| `updated_at` | DateTime(tz) | No | now() | onupdate=now() |

**Relationships:** `user`, `schedules` (1→many, cascade), `workflow_steps` (1→many).

---

## 6. `embedding_models`
**File:** `app/models/embedding_model.py`

User-uploaded local embedding models.

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | String(36) PK | No | `uuid4()` | |
| `user_id` | String(36) FK→`users.id` | No | — | indexed |
| `name` | String(200) | No | — | |
| `status` | String(20) | No | `"processing"` | `processing`, `ready`, `failed` |
| `dimension` | Integer | No | `0` | |
| `file_size` | Integer | No | `0` | |
| `error_message` | Text | Yes | — | |
| `created_at` | DateTime(tz) | No | now() | |
| `updated_at` | DateTime(tz) | No | now() | onupdate=now() |

---

## 7. `knowledge_bases` — **MERGED, see Unified Collections section**
> AI Engine's original `knowledge_bases` table has been merged with Backend's `knowledge_bases` table into a single canonical `knowledge_bases` collection. See [Unified Collection: knowledge_bases](#unified-collection-knowledge_bases).

---

## 8. `documents` — **MERGED, see Unified Collections section**
> AI Engine's original `documents` table has been merged with Backend's `documents` table into a single canonical `documents` collection. See [Unified Collection: documents](#unified-collection-documents).

---

## 9. `document_chunks` — **MERGED with Backend's `document_segments`, see Unified Collections section**
**File:** `app/models/knowledge.py`

> AI Engine's `document_chunks` table has been folded together with Backend's `document_segments` table into one canonical `document_chunks` collection (same name kept), since both are child records of the now-unified `documents` collection. See [Unified Collection: document_chunks](#unified-collection-document_chunks). Original AI Engine field reference kept below for traceability.

Stored text chunks for keyword/hybrid retrieval.

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | String(36) PK | No | `uuid4()` | |
| `document_id` | String(36) FK→`documents.id` ON DELETE CASCADE | No | — | indexed |
| `knowledge_base_id` | String(36) FK→`knowledge_bases.id` ON DELETE CASCADE | No | — | indexed |
| `chunk_index` | Integer | No | `0` | |
| `content` | Text | No | — | |
| `parent_content` | Text | Yes | — | |
| `chunk_type` | String(10) | No | `"child"` | `child` or `parent` |
| `created_at` | DateTime(tz) | No | now() | |

**Relationships:** `document`, `knowledge_base`.

---

## 10. `customer_configs`
**File:** `app/models/customer.py`

**This is the "Product Config" row referenced everywhere as `product_id`.** One
row per client product/tenant. The single most feature-dense table — accumulated
fields from every phase.

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | String(36) PK | No | `uuid4()` | **= product_id** |
| `name` | String(200) | No | — | |
| `short_code` | String(32) | Yes | — | unique, indexed |
| `user_id` | String(36) FK→`users.id` | No | — | indexed |
| `ai_config_id` | String(36) FK→`ai_configs.id` | Yes | — | |
| `skill_ids` | JSON (list) | Yes | — | enabled skill ids |
| `knowledge_base_ids` | JSON (list) | Yes | — | RAG sources |
| `auto_reply_rules` | JSON (list) | Yes | — | semantic/keyword auto-send rules |
| `channel_prompt` | Text | Yes | — | per-channel system instructions, not shown to visitors |
| `welcome_message` | Text | Yes | — | |
| `offline_message` | Text | Yes | — | |
| `theme` | JSON | Yes | — | |
| `domains` | Text | Yes | — | comma-separated allowed domains |
| `position` | String(20) | No | `"right"` | `left`, `right` |
| `pre_chat_fields` | JSON (list) | Yes | — | `[{key,label,required?,type?}]` |
| `enabled` | Boolean | No | `True` | |
| `widget_session_ttl_hours` | Integer | No | `24` | |
| `plan` | String(20) | No | `"free"` | `free`, `free_trial`, `pro`, `enterprise` |
| `workspace_mode` | String(20) | Yes | — | null=auto from plan; `local`/`container` |
| `trial_ends_at` | DateTime(tz) | Yes | — | |
| `subscription_ends_at` | DateTime(tz) | Yes | — | |
| `skill_bindings` | JSON | Yes | — | per-channel secrets, e.g. `{"earth2037":{"secrets":{...}}}` |
| `template_id` | String(36) FK→`channel_templates.id` | Yes | — | indexed |
| `channel_category` | String(50) | No | `"customer_service"` | or `patent_rag`, `medical_rag`, etc. |
| `usage_messages_month` | Integer | No | `0` | |
| `usage_tokens_month` | Integer | No | `0` | |
| `usage_documents_count` | Integer | No | `0` | |
| `usage_storage_bytes` | Integer | No | `0` | |
| `usage_messages_limit` | Integer | No | `1000` | |
| `usage_tokens_limit` | Integer | No | `100000` | |
| `last_usage_reset_at` | DateTime(tz) | No | now() | |
| **Phase 1 — Product Config extension:** | | | | |
| `agent_name` | String(100) | Yes | — | |
| `business_name` | String(200) | Yes | — | |
| `tone` | String(50) | Yes | — | friendly, formal, casual |
| `response_style` | String(50) | Yes | — | concise, detailed |
| `ai_identity_script` | Text | Yes | — | |
| `out_of_context_message` | Text | Yes | — | |
| `emoji_enabled` | Boolean | No | `True` | |
| `language_default` | String(10) | No | `"en"` | |
| `language_auto_detect` | Boolean | No | `True` | |
| `session_timeout_hours` | Integer | No | `24` | |
| `debounce_window_seconds` | Integer | No | `2` | TRD Platform Standard #4 default |
| `memory_window_n` | Integer | No | `20` | |
| `price_validity_hours` | Integer | No | `24` | |
| **Phase 2:** | | | | |
| `unsupported_message_fallback` | Text | Yes | — | |
| **Phase 4:** | | | | |
| `support_keywords` | JSON (list) | Yes | — | null falls back to `DEFAULT_SUPPORT_KEYWORDS` |
| **Phase 5:** | | | | |
| `question_bank_confidence_threshold` | Float | No | `0.5` | |
| **Phase 7:** | | | | |
| `escalation_keywords` | JSON (list) | Yes | — | additive to built-in trigger lists |
| `escalation_handover_message` | Text | Yes | — | |
| `feature_voice_enabled` | Boolean | No | `False` | |
| `feature_file_reading_enabled` | Boolean | No | `False` | |
| **Phase 9:** | | | | |
| `grade_failure_threshold` | Float | Yes | — | null = not configured |
| `grade_low_threshold` | Float | Yes | — | |
| **TRD §4.1.2/§4.3.2:** | | | | |
| `chunk_size` | Integer | No | `1000` | max chars per outbound chunk |
| `created_at` | DateTime(tz) | No | now() | |
| `updated_at` | DateTime(tz) | No | now() | onupdate=now() |

**Relationships:** `user`, `template` (→`ChannelTemplate`).

---

## 11. `webhook_configs`
**File:** `app/models/customer.py`

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | String(36) PK | No | `uuid4()` | |
| `user_id` | String(36) FK→`users.id` | No | — | indexed |
| `name` | String(200) | No | — | |
| `url` | String(500) | No | — | |
| `events` | String(500) | No | — | comma-separated event names |
| `enabled` | Boolean | No | `True` | |
| `created_at` | DateTime(tz) | No | now() | |
| `updated_at` | DateTime(tz) | No | now() | onupdate=now() |

---

## 12. `settings`
**File:** `app/models/setting.py`

Key-value global configuration.

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | String(36) PK | No | `uuid4()` | |
| `key` | String(200) | No | — | unique, indexed |
| `value` | Text | No | `""` | |
| `category` | String(50) | No | `"general"` | |
| `updated_at` | DateTime(tz) | No | now() | onupdate=now() |

---

## 13. `channels`
**File:** `app/models/channel.py`

Communication channel integration configs (WhatsApp/WeChat/Telegram/widget/etc.).

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | String(36) PK | No | `uuid4()` | |
| `user_id` | String(36) FK→`users.id` | No | — | indexed |
| `name` | String(100) | No | — | |
| `channel_type` | String(50) | No | — | `web_widget`, `wechat`, `dingtalk`, `whatsapp`, `telegram`, `custom` |
| `config` | JSON | Yes | — | |
| `enabled` | Boolean | No | `False` | |
| `is_connected` | Boolean | No | `False` | |
| `created_at` | DateTime(tz) | No | now() | |
| `updated_at` | DateTime(tz) | No | now() | onupdate=now() |

**Relationships:** `user`, `workflow_bindings` (1→many, cascade, `lazy="selectin"`).

---

## 14. `channel_templates`
**File:** `app/models/channel_template.py`

Vertical RAG package templates (marketplace listing for a pre-built bot).

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | String(36) PK | No | `uuid4()` | |
| `name` | String(200) | No | — | |
| `description` | Text | Yes | — | |
| `category` | String(50) | No | `"customer_service"` | indexed |
| `icon` | String(100) | Yes | — | |
| `price_monthly_cents` | Integer | No | `0` | |
| `price_yearly_cents` | Integer | No | `0` | |
| `trial_days` | Integer | No | `14` | |
| `is_published` | Boolean | No | `False` | |
| `sort_order` | Integer | No | `0` | |
| `default_ai_config_id` | String(36) FK→`ai_configs.id` | Yes | — | |
| `default_ai_config_spec` | JSON | Yes | — | |
| `default_skill_ids` | JSON (list) | Yes | — | |
| `default_knowledge_base_ids` | JSON (list) | Yes | — | |
| `default_knowledge_base_spec` | JSON | Yes | — | |
| `default_theme` | JSON | Yes | — | |
| `default_welcome_message` | Text | Yes | — | |
| `default_offline_message` | Text | Yes | — | |
| `integration_schema` | JSON (list) | Yes | — | `[{"skill":..., "fields":[{"key","label","secret"}]}]` |
| `created_at` | DateTime(tz) | No | now() | |
| `updated_at` | DateTime(tz) | No | now() | onupdate=now() |

**Relationships:** `customer_configs` (1→many).

---

## 15. `portal_orders`
**File:** `app/models/portal_order.py`

Portal checkout orders (channel template purchase — subscription billing, distinct
from Sales/Support CRM orders in `ARCHITECTURE.md`).

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | String(36) PK | No | `uuid4()` | |
| `order_no` | String(64) | No | — | unique, indexed |
| `user_id` | String(36) | No | — | indexed (no FK constraint) |
| `template_id` | String(36) | No | — | indexed (no FK constraint) |
| `channel_name` | String(200) | Yes | — | |
| `billing_period` | String(20) | No | `"monthly"` | `monthly`, `yearly` |
| `amount_cents` | Integer | No | — | |
| `subject` | String(200) | No | — | |
| `status` | String(20) | No | `"pending"` | indexed; `pending`, `paid`, `failed`, `cancelled` |
| `payment_method` | String(20) | Yes | — | |
| `provider_trade_no` | String(64) | Yes | — | |
| `channel_id` | String(36) | Yes | — | |
| `subscription_ends_at` | DateTime(tz) | Yes | — | |
| `extra` | Text | Yes | — | |
| `paid_at` | DateTime(tz) | Yes | — | |
| `created_at` | DateTime(tz) | No | now() | |
| `updated_at` | DateTime(tz) | No | now() | onupdate=now() |

---

## 16. `retrieval_logs`
**File:** `app/models/retrieval_log.py`

RAG retrieval observability — one row per search.

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | String(36) PK | No | `uuid4()` | |
| `user_id` | String(36) | Yes | — | indexed (no FK) |
| `knowledge_base_id` | String(36) | Yes | — | indexed (no FK) |
| `conversation_id` | String(36) | Yes | — | indexed (no FK) |
| `source` | String(32) | No | `"chat"` | |
| `query` | Text | No | — | |
| `query_variant_count` | Integer | No | `1` | |
| `retrieval_mode` | String(32) | No | `"hybrid"` | |
| `hit_count` | Integer | No | `0` | |
| `zero_result` | Boolean | No | `True` | |
| `duration_ms` | Integer | No | `0` | |
| `hits_summary` | JSON (list) | Yes | — | |
| `created_at` | DateTime(tz) | No | now() | indexed |

---

## 17. `skill_schedules`
**File:** `app/models/skill_schedule.py`

Cron-based scheduling for skills or workflows.

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | String(36) PK | No | `uuid4()` | |
| `user_id` | String(36) FK→`users.id` | No | — | indexed |
| `skill_id` | String(36) FK→`skills.id` | Yes | — | indexed |
| `workflow_id` | String(36) FK→`skill_workflows.id` | Yes | — | indexed |
| `target_type` | String(20) | No | `"skill"` | `skill`, `workflow` |
| `name` | String(120) | No | — | |
| `cron_expr` | String(100) | No | — | |
| `timezone` | String(64) | No | `"UTC"` | |
| `payload` | JSON | Yes | — | |
| `enabled` | Boolean | No | `True` | |
| `last_run_at` | DateTime(tz) | Yes | — | |
| `next_run_at` | DateTime(tz) | Yes | — | |
| `created_at` | DateTime(tz) | No | now() | |
| `updated_at` | DateTime(tz) | No | now() | onupdate=now() |

**Relationships:** `user`, `skill`, `workflow`, `runs` (1→many, cascade, `lazy="selectin"`).

---

## 18. `skill_schedule_runs`
**File:** `app/models/skill_schedule.py`

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | String(36) PK | No | `uuid4()` | |
| `schedule_id` | String(36) FK→`skill_schedules.id` | Yes | — | indexed |
| `user_id` | String(36) FK→`users.id` | No | — | indexed |
| `skill_id` | String(36) FK→`skills.id` | Yes | — | indexed |
| `workflow_id` | String(36) FK→`skill_workflows.id` | Yes | — | indexed |
| `target_type` | String(20) | No | `"skill"` | |
| `target_name` | String(200) | Yes | — | |
| `trigger_type` | String(20) | No | `"cron"` | |
| `status` | String(20) | No | `"running"` | |
| `payload` | JSON | Yes | — | |
| `result` | JSON | Yes | — | |
| `error` | Text | Yes | — | |
| `duration_ms` | Integer | Yes | — | |
| `started_at` | DateTime(tz) | No | now() | indexed |
| `finished_at` | DateTime(tz) | Yes | — | |

**Relationships:** `schedule`, `user`, `skill`, `workflow`.

---

## 19. `sms_send_logs`
**File:** `app/models/sms_send_log.py`

**Only table with an auto-increment integer PK, not a UUID.**

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | Integer PK, autoincrement | No | — | |
| `user_id` | String(36) | Yes | — | indexed (no FK) |
| `phone` | String(20) | No | — | indexed |
| `provider` | String(32) | No | — | |
| `source` | String(40) | No | `"skill"` | |
| `template_code` | String(80) | Yes | — | |
| `content_preview` | String(255) | Yes | — | |
| `status` | String(20) | No | `"success"` | |
| `provider_code` | String(40) | Yes | — | |
| `error_message` | Text | Yes | — | |
| `created_at` | DateTime(tz) | No | — | **no default** — caller must set explicitly |

---

## 20. `processed_message_ids`
**File:** `app/models/dedupe.py`

Phase 2 dedupe ledger — one row per inbound channel message id already handled.

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | String(36) PK | No | `uuid4()` | |
| `product_id` | String(36) FK→`customer_configs.id` | No | — | indexed |
| `message_id` | String(128) | No | — | unique, indexed; renamed from `whatsapp_message_id` for TRD parity |
| `processed_at` | DateTime(tz) | No | now() | TTL (24h) enforced at query time against this field |
| `expires_at` | DateTime(tz) | Yes | — | TRD §4.2.4 parity; not read by `is_duplicate_message` today |

---

## 21. `unsupported_message_log`
**File:** `app/models/unsupported_message.py`

Phase 2 audit trail for inbound types the bot can't act on (stickers/GIFs/location/contacts).

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | String(36) PK | No | `uuid4()` | |
| `product_id` | String(36) FK→`customer_configs.id` | No | — | indexed |
| `conversation_id` | String(36) FK→`conversations.id` | Yes | — | indexed |
| `message_type` | String(30) | No | — | |
| `raw_payload` | JSON | Yes | — | |
| `created_at` | DateTime(tz) | No | now() | |

---

## 22. `conversation_summaries`
**File:** `app/models/conversation_summary.py`

Phase 3 rolling summary — one row per conversation, folds everything older than
`memory_window_n` raw messages.

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | String(36) PK | No | `uuid4()` | |
| `conversation_id` | String(36) FK→`conversations.id` | No | — | **unique**, indexed (1:1) |
| `product_id` | String(36) FK→`customer_configs.id` | Yes | — | indexed; mirrors `conversations.customer_id` |
| `summary` | Text | No | — | renamed from `summary_text` for TRD parity |
| `covers_up_to_message_id` | String(36) FK→`messages.id` | Yes | — | newest raw message folded in |
| `covers_message_count` | Integer | No | `0` | total raw messages spanned |
| `created_at` | DateTime(tz) | No | now() | |
| `updated_at` | DateTime(tz) | No | now() | onupdate=now() |
| `generated_at` | DateTime(tz) | No | now() | TRD §4.2.4 parity, separate from `updated_at` |

---

## 23. `question_bank_scenarios`
**File:** `app/models/question_bank.py`

Support Bot Script §4 — trigger→response→action mapping, 40 seeded scenarios per product.

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | String(36) PK | No | `uuid4()` | |
| `product_id` | String(36) FK→`customer_configs.id` | No | — | indexed |
| `scenario_number` | Integer | Yes | — | 1–40 for seeded defaults; null for admin-authored custom scenarios |
| `category` | String(100) | Yes | — | |
| `trigger_description` | Text | No | — | |
| `bot_response` | Text | No | — | exact scripted wording, never LLM-composed |
| `action_type` | String(30) | No | — | `crm_read_respond`, `crm_action_required`, `escalate_to_team_lead`, `trigger_sales_bot`, `response_only` |
| `order_id_required` | Boolean | No | `True` | TRD §4.8.2; schema-complete but not yet wired into pipeline gating |
| `confidence_threshold_override` | Float | Yes | — | overrides product-level `question_bank_confidence_threshold` |
| `sort_order` | Integer | No | `0` | presentation-only |
| `active` | Boolean | No | `True` | |
| `created_at` | DateTime(tz) | No | now() | |
| `updated_at` | DateTime(tz) | No | now() | onupdate=now() |

---

## 24. `escalation_events`
**File:** `app/models/escalation_event.py`

Phase 7 — bot-side mirror of an escalation's lifecycle (Engine Room/CRM owns source of truth).

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | String(36) PK | No | `uuid4()` | |
| `product_id` | String(36) FK→`customer_configs.id` | Yes | — | indexed |
| `conversation_id` | String(36) FK→`conversations.id` | No | — | indexed |
| `escalation_id` | String(100) | Yes | — | Engine Room's id from `POST /escalation/trigger` |
| `reason` | Text | No | — | |
| `trigger_text` | Text | Yes | — | |
| `escalated_at` | DateTime(tz) | No | now() | |
| `released_at` | DateTime(tz) | Yes | — | null = currently escalated/silenced (queried directly, not a status enum) |

---

## 25. `skill_workflows` (+ 5 sub-tables)
**File:** `app/models/workflow.py`

Workflow orchestration — chains multiple skills into a graph, with run history and
human-in-the-loop approval gates.

### 25a. `skill_workflows`
| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | String(36) PK | No | `uuid4()` | |
| `user_id` | String(36) FK→`users.id` | No | — | indexed |
| `name` | String(120) | No | — | |
| `description` | Text | Yes | — | |
| `enabled` | Boolean | No | `True` | |
| `graph_json` | JSON | Yes | — | |
| `created_at` | DateTime(tz) | No | now() | |
| `updated_at` | DateTime(tz) | No | now() | onupdate=now() |

**Relationships:** `user`, `steps` (cascade), `runs` (cascade), `schedules`, `channel_bindings` (cascade).

### 25b. `skill_workflow_steps`
| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | String(36) PK | No | `uuid4()` | |
| `workflow_id` | String(36) FK→`skill_workflows.id` | No | — | indexed |
| `step_key` | String(80) | No | — | |
| `name` | String(120) | No | — | |
| `order_index` | Integer | No | `0` | |
| `skill_id` | String(36) FK→`skills.id` | No | — | indexed |
| `payload_template` | JSON | Yes | — | |
| `on_error` | String(20) | No | `"stop"` | |
| `enabled` | Boolean | No | `True` | |
| `created_at` | DateTime(tz) | No | now() | |
| `updated_at` | DateTime(tz) | No | now() | onupdate=now() |

**Relationships:** `workflow`, `skill`, `runs` (cascade).

### 25c. `skill_workflow_runs`
| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | String(36) PK | No | `uuid4()` | |
| `workflow_id` | String(36) FK→`skill_workflows.id` | No | — | indexed |
| `user_id` | String(36) FK→`users.id` | No | — | indexed |
| `trigger_type` | String(20) | No | `"manual"` | |
| `status` | String(20) | No | `"running"` | |
| `input_payload` | JSON | Yes | — | |
| `output_payload` | JSON | Yes | — | |
| `error` | Text | Yes | — | |
| `started_at` | DateTime(tz) | No | now() | indexed |
| `finished_at` | DateTime(tz) | Yes | — | |
| `duration_ms` | Integer | Yes | — | |

**Relationships:** `workflow`, `user`, `step_runs` (cascade), `approvals` (cascade).

### 25d. `skill_workflow_step_runs`
| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | String(36) PK | No | `uuid4()` | |
| `workflow_run_id` | String(36) FK→`skill_workflow_runs.id` | No | — | indexed |
| `step_id` | String(36) FK→`skill_workflow_steps.id` | No | — | indexed |
| `skill_id` | String(36) FK→`skills.id` | No | — | indexed |
| `status` | String(20) | No | `"running"` | |
| `payload` | JSON | Yes | — | |
| `result` | JSON | Yes | — | |
| `error` | Text | Yes | — | |
| `started_at` | DateTime(tz) | No | now() | |
| `finished_at` | DateTime(tz) | Yes | — | |
| `duration_ms` | Integer | Yes | — | |

**Relationships:** `workflow_run`, `step`, `skill`.

### 25e. `channel_workflow_bindings`
| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | String(36) PK | No | `uuid4()` | |
| `user_id` | String(36) FK→`users.id` | No | — | indexed |
| `channel_id` | String(36) FK→`channels.id` | No | — | indexed |
| `workflow_id` | String(36) FK→`skill_workflows.id` | No | — | indexed |
| `enabled` | Boolean | No | `True` | |
| `priority` | Integer | No | `100` | |
| `match_type` | String(20) | No | `"all"` | `all`, `contains`, `regex` |
| `match_expr` | Text | Yes | — | |
| `created_at` | DateTime(tz) | No | now() | |
| `updated_at` | DateTime(tz) | No | now() | onupdate=now() |

**Relationships:** `user`, `channel`, `workflow`.

### 25f. `skill_workflow_templates`
Reusable saved workflow graphs (user-saved, like built-in patent-report templates).

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | String(36) PK | No | `uuid4()` | |
| `user_id` | String(36) FK→`users.id` | No | — | indexed |
| `name` | String(120) | No | — | |
| `description` | Text | Yes | — | |
| `category` | String(40) | No | `"custom"` | |
| `locale` | String(8) | Yes | — | |
| `graph_json` | JSON | No | — | |
| `source_workflow_id` | String(36) FK→`skill_workflows.id` | Yes | — | indexed |
| `created_at` | DateTime(tz) | No | now() | |
| `updated_at` | DateTime(tz) | No | now() | onupdate=now() |

**Relationships:** `user`, `source_workflow`.

### 25g. `skill_workflow_approvals`
Human-in-the-loop approval gate for a workflow run node.

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | String(36) PK | No | `uuid4()` | |
| `workflow_run_id` | String(36) FK→`skill_workflow_runs.id` | No | — | indexed |
| `workflow_id` | String(36) FK→`skill_workflows.id` | No | — | indexed |
| `user_id` | String(36) FK→`users.id` | No | — | indexed; the requester |
| `node_id` | String(80) | No | — | indexed |
| `node_name` | String(120) | Yes | — | |
| `status` | String(20) | No | `"pending"` | `pending`, `approved`, `rejected` |
| `request_payload` | JSON | Yes | — | |
| `decision_payload` | JSON | Yes | — | |
| `comment` | Text | Yes | — | |
| `created_at` | DateTime(tz) | No | now() | indexed |
| `decided_at` | DateTime(tz) | Yes | — | |
| `approved_by` | String(36) FK→`users.id` | Yes | — | indexed; the approver |

**Relationships:** `workflow_run`, `workflow`, `user` (requester), `approver` (→`User` via `approved_by`).

---

## Entity-Relationship Overview

```
users (1) ──< ai_configs
       ├──< conversations ──< messages
       │         └──< conversation_summaries (1:1)
       ├──< skills ──< skill_schedules ──< skill_schedule_runs
       │      └──< skill_workflow_steps
       ├──< knowledge_bases ──< documents ──< document_chunks
       ├──< embedding_models
       ├──< customer_configs ──< conversations (customer_id = product_id)
       │         ├──< question_bank_scenarios
       │         ├──< processed_message_ids
       │         ├──< unsupported_message_log
       │         ├──< escalation_events
       │         └──> channel_templates (many:1, template_id)
       ├──< webhook_configs
       ├──< channels ──< channel_workflow_bindings
       ├──< skill_workflows ──< skill_workflow_steps
       │         ├──< skill_workflow_runs ──< skill_workflow_step_runs
       │         │                          └──< skill_workflow_approvals
       │         ├──< skill_workflow_templates
       │         └──< channel_workflow_bindings
       └──< skill_workflow_approvals (as approver, via approved_by)

channel_templates (1) ──< customer_configs

(standalone, no FK constraints — id referenced by convention only)
portal_orders, retrieval_logs, sms_send_logs
```

---

## Multi-tenant isolation key

Every Sales/Support-specific table carries `product_id` (or `customer_id` on
`conversations`, which **is** the product id) as its tenant boundary:
`conversations.customer_id`, `conversation_summaries.product_id`,
`question_bank_scenarios.product_id`, `processed_message_ids.product_id`,
`unsupported_message_log.product_id`, `escalation_events.product_id`. Every query
touching these tables must filter by this column — verified by the multi-product
isolation test suites in Phases 1, 4, 6, and 8.

---

