# Build Prompts — AI Module ("Bot Engine")

Confidential — Internal Use Only

## How to use this file
Give the LLM one phase at a time. Before pasting a phase's Build Prompt, always paste
first: `STRUCTURE_ai_module.md`, `ARCHITECTURE.md`, and the relevant source doc (Sales
Script / Support Bot Script / Question Bank v2). At the start of every session, tell the
LLM to inspect the current repo state before writing anything — this lets you resume
mid-phase without redoing finished work. After each Build Prompt, run the matching Test
Prompt before moving to the next phase. Do not skip a phase's tests — Phase N+1 assumes
Phase N passed.

---

## Phase 0a — Reconstruct & Run the Existing Starter Code (do this before anything else)

⚠️ Important: the delivered ZIP contains only source folders `(api/, bot/, channels/, core/, models/, services/, etc.)` — it does not include a `requirements.txt/pyproject.toml, .env.example, migration history, Docker configuration, or SQL dump.` The project currently cannot be installed or started without reconstructing the missing infrastructure.

The existing codebase already uses:

SQLAlchemy 2.0 Async ORM
SQLAlchemy models under app/models
app.core.database
a custom migration hook (app.core.migrations.apply_schema_patches)
configuration loaded through core/config.py

Preserve the existing architecture. Do NOT rewrite or replace the project's design. Complete the missing infrastructure around it.

**Build Prompt:**

Scan every `.py` file under the project root and collect every third-party import (ignore Python stdlib and internal app.* imports).

Cross-reference against the existing project architecture and generate a complete dependency manifest `(pyproject.toml preferred, otherwise requirements.txt)` with compatible version pins.

Produce a `.env.example` covering every configuration value read from `core/config.py`.

Inspect whether the existing custom migration framework (app.core.migrations) is complete.

If the migration framework already exists, complete and repair it without changing the architecture.
If no usable migration framework exists, initialize Alembic from the SQLAlchemy models and generate a brand-new initial migration.

Do not overwrite existing models.

Use every SQLAlchemy model inside app/models as the single source of truth for database schema generation.

Generate the complete initial database schema for MySQL/PostgreSQL from those models.

Ensure all relationships, foreign keys, indexes, constraints, UUID fields, enums, timestamps, defaults, and nullable settings are preserved exactly as defined in the ORM models.

Complete app.core.database.init_db() so that database initialization actually creates or migrates the schema correctly while preserving the current architecture.

If Base.metadata.create_all() is appropriate for development initialization, integrate it safely without breaking the migration flow.

Generate any missing startup files required for the project to boot.

Generate missing configuration files only if they are absent.

Do not modify any business logic.

Do not redesign APIs.

Do not rename models or folders.

Preserve the existing reusable AI platform architecture.

Get the application running successfully against a local MySQL/PostgreSQL database and Redis before writing any new business logic.

**Test Prompt:**
Confirm:

`uv sync` (or `pip install -e `.) completes without missing dependencies.
Configuration loads successfully.
Database connection succeeds.
Initial schema creation or migration completes successfully.
Every SQLAlchemy model results in a database table.
Foreign keys and indexes are created correctly.
Redis connection succeeds.
The application starts successfully with Uvicorn.
/health returns HTTP 200.
No startup exceptions occur.

Do not proceed to Phase 0b until all tests pass.

---

## Phase 0b — Environment & Skeleton Check

**Build Prompt:**

Now that the existing starter code runs successfully, inspect the repository and produce an implementation report.

List every folder and every major component already implemented.

Compare the existing implementation against `STRUCTURE_ai_module.md`.

Report:
Existing APIs
Existing database models
Existing channels
Existing RAG implementation
Existing conversation engine
Existing memory implementation
Existing customer configuration
Existing AI provider implementation
Existing knowledge base
Existing worker/background services
Existing authentication
Existing middleware
Existing migrations

Then identify every missing component.

Do not implement business logic yet.

Only verify the current project structure and environment.

**Test Prompt:**

Execute the following verification tests:

`/health` returns HTTP 200.
Database session opens successfully.
Confirm every expected table exists.
Confirm conversations, messages, customer_configs, and all other SQLAlchemy models exist in the database.
Confirm foreign-key relationships are valid.
Send a test request through the existing chat entry point (or WhatsApp adapter if available).
Verify the request is stored in the messages table.
Verify AI configuration loads correctly from the `ai_configs` table.
Verify the configured LLM provider initializes successfully.
Report pass/fail for every verification.

Do not begin Phase 1 until every environment and infrastructure check passes.

---

## Phase 1 — Product Config Extension + Multi-Product Isolation

**Build Prompt:**
"Extend `customer_configs` (or add a `product_config_extensions` table, your choice —
document which) with all fields listed in `STRUCTURE_ai_module.md` Section 3.1: persona
settings, language setting, session_timeout_hours, debounce_window_seconds,
memory_window_n, price_validity_hours. Every other table you build from this point
forward must include a `product_id` foreign key. Build a simple CRUD API for product
config so it can be tested independently of the Admin Panel."

**Test Prompt:**
"Create two test products with different persona settings. Write a test that fetches
product config for each and asserts they never leak into each other's response. Write
a test that attempts to query conversations for product A using product B's `product_id`
filter and asserts zero results returned."

---

## Phase 2 — Message Ingestion Pipeline: Dedupe, Debounce, Unsupported Types

**Build Prompt:**
"Build `services/dedupe_service.py` using a `processed_message_ids` table (WhatsApp
message ID, 24h TTL) — before any message reaches the bot engine, check and discard
duplicates silently. Build the debounce/rate-limit logic per product
(`debounce_window_seconds`) so duplicate rapid messages are batched, not answered twice.
Build unsupported-message-type handling (stickers, GIFs, location pins, contact cards) —
detect type, respond with the per-product configurable fallback message, log to
`unsupported_message_log`, never crash. Wire all three into `channels/whatsapp_adapter.py`
ahead of `bot/engine.py`."

**Test Prompt:**
"Send the same WhatsApp message ID twice through the pipeline and assert only one reply
is generated. Send 10 messages within 5 seconds and assert they are batched into one
response cycle, not 10. Send a sticker payload and assert the configured fallback message
is returned and logged, with no exception raised."

---

## Phase 3 — Conversation Memory + Language Detection + Mimicry

**Build Prompt:**
"Build conversation memory management: only the last `memory_window_n` messages go to
the LLM per request; for older history, generate and store a summary in
`conversation_summaries`, regenerated periodically. Build `services/language_detector.py`
for Arabic/English/mixed detection, matching the dominant language of the client's
message, while ensuring `bot/reply_persist.py` always stores English internally per the
'Backend Always in English' standard. Build `services/mimicry_service.py`: typing-delay
simulation and adaptive response speed based on the client's last 3-4 messages' pace."

**Test Prompt:**
"Simulate a 50-message conversation and assert only the last N raw messages plus one
summary are sent to the LLM call (mock the LLM call and inspect the payload). Send an
Arabic message and assert the reply is in Arabic while the DB-stored record is in
English. Send messages at a fast pace and assert the simulated typing delay shortens
compared to a slow-paced conversation."

---

## Phase 4 — Mode Detection (Sales vs. Support)

**Build Prompt:**
"Build `services/mode_detector.py` per Support Bot Script Section 2: default to support
if an active order exists, switch to support if an Order ID or a configured support
keyword appears, default to sales for a client with no active orders, and always let a
new-service enquiry open a sales flow even if support-mode context exists. Mode is
evaluated per message, not locked for the conversation. Call Engine Room's
`/crm/client/find` (against the mock server for now) to check active orders."

**Test Prompt:**
"Feed the mode detector a scripted sequence of messages covering every trigger in
Support Bot Script Section 2 (existing order, Order ID mention, support keyword, new
client, new-service enquiry while active orders exist) and assert the detected mode
matches the expected mode for each, against the mock Engine Room server."

---

## Phase 5 — Question Bank Service (Support Mode)

**Build Prompt:**
"Build `question_bank_scenarios` table and `services/question_bank_service.py`. Load
all 40 scenarios from Question Bank v2 as seed data (trigger description, bot response,
action_type: crm_read_respond / crm_action_required / escalate_to_team_lead /
trigger_sales_bot / response_only). Use the LLM for intent matching against trigger
descriptions (not exact keyword match), with a configurable confidence threshold. Below
threshold → unanswered-question flow (holding message, escalate, CRM flag
'Unrecognised query — human review required', per Support Bot Script Section 5). The bot
must never generate an answer outside the matched scenario in support mode."

**Test Prompt:**
"Run all 40 Question Bank scenarios through the service using paraphrased (not verbatim)
client messages for each, and assert every one matches its correct scenario and
action_type. Then send five genuinely unmatched/off-script queries and assert every one
falls into the unanswered-question escalation flow, never a freelanced answer."

---

## Phase 6 — Order Identification + CRM Bridge Client

**Build Prompt:**
"Build `services/order_identifier.py` per Support Bot Script Section 3: single active
order → proceed automatically; multiple → ask for Order ID; client doesn't know it →
list up to 5 orders and ask which one; once confirmed, all further CRM actions in that
conversation reference that order. Build `services/crm_client.py` as the HTTP client for
every Engine Room endpoint listed in `ARCHITECTURE.md` Section 3.1, pointed at the mock
server for now."

**Test Prompt:**
"Mock a client with one active order and assert the flow proceeds without asking. Mock
a client with three active orders and assert the bot asks for the Order ID, then correctly
scopes all subsequent actions to the one confirmed. Assert every `crm_client.py` method
has a passing test against the mock Engine Room server responses."

---

## Phase 7 — Escalation Handling + Voice/File Reading Wiring

**Build Prompt:**
"Wire escalation triggers (refund/cancellation keywords, aggression, explicit human
request, unresolved question) to call Engine Room's `/escalation/trigger`. On trigger,
send the holding message and go silent for that conversation until
`/bot/mode/force-support` (release) is received. Wire the existing `stt_service.py` into
the message pipeline for voice notes, and the existing knowledge/RAG pipeline for shared
files/images, gated behind each product's `feature_flags.voice` /
`feature_flags.file_reading`."

**Test Prompt:**
"Send a message containing a refund keyword and assert escalation is triggered and the
bot goes silent afterward. Simulate a release call and assert the bot resumes. Send a
voice note to a product with `voice` flag off and assert it's rejected gracefully; with
the flag on, assert transcription runs and feeds into the bot's response."

---

## Phase 8 — Full Integration Test Pass

**Build Prompt:**
"No new features. Run the full Question Bank (40 scenarios), the full mode-detection
matrix, the escalation flow, and the dedupe/debounce/unsupported-message standards
together in one end-to-end suite, against the real (not mock) Engine Room deployment
once available. Fix any regressions found."

**Test Prompt:**
"Produce a signed-off test report: each of the 40 Question Bank scenarios, each mode
transition, escalation trigger/release, dedupe, debounce, unsupported message handling,
and multi-product isolation — pass/fail for each, with no failing rows before this phase
is considered complete."

---

## Phase 9 — Reply-Pipeline Assembly + Platform-Standards Completion

**Build Prompt:**
"Wire mode detection, order identification, the Question Bank, and escalation into
`bot/engine.py::process_message` itself so a live conversation actually gets the
scripted Support Bot Script / Question Bank behavior instead of a generic LLM reply —
Question Bank / negotiation-script replies must be relayed verbatim, never
LLM-composed, and the LLM path must never be reached when one of these routes fires.
Wire a sales-mode price-objection detector to Engine Room's `/negotiation/advance` and
persist the returned stage per conversation. Build the remaining Phase-1-platform-
standard gaps: real image/vision content (not just a filename fold) for vision-capable
models; Order ID + app-credential delivery with a fetch-then-retry-then-escalate loop
against a new `GET /crm/client/{id}/app-credentials` endpoint; the
`POST /bot/message/send` endpoint Engine Room calls to push proactive/follow-up
messages, plus WhatsApp template-message sending; session-timeout-based conversation
reset; price-quote validity caching; VIP/priority order marking; and grade-threshold
classification. Anything that would require inventing an Engine Room contract Engine
Room doesn't expose (per-task multi-order negotiation) or real infrastructure (Meta
template approval) is out of scope — flag it instead of faking it."

**Test Prompt:**
"Feed a live `process_message()` call a Question Bank paraphrase in support mode and
assert the exact configured `bot_response` comes back verbatim with no LLM call ever
made; feed it a sales-mode price objection and assert Engine Room's `script_text` comes
back verbatim and `negotiation_stage` persists; assert an already-escalated conversation
stays completely silent through the same entry point. Exercise app-credentials delivery
on first try, after N retries, and after retries are exhausted (escalates). Hit
`POST /api/bot/message/send` for a normal proactive template and for `order_confirmation`
with credentials not yet ready. Unit-test grade classification, placeholder resolution,
priority-keyword detection, and vision content-block building per provider. Re-run the
full existing suite and fix any regressions before this phase is considered complete."
