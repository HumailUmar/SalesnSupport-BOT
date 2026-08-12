# ARCHITECTURE — Multimodal AI Sales & Support Platform

Confidential — Internal Use Only
Shared reference for: AI Module (Bot Engine) teammate + Backend Module (Engine Room) teammate
Source docs: Developer Onboarding Guide, Sales & Support Agent Script, Support Bot Script, Question Bank v2,
**DSS Sales Bot Script v2**, **Platform BRD v2.1**

> ### 👉 Engine Room teammate: start at [§3.1a](#31a-engine-room-work-required-by-the-dss-sales-bot-script-v2-build)
>
> §3.1a is the complete list of what Engine Room needs to build for the DSS
> Sales Bot Script v2, written to be implemented from directly. Bot Engine's
> half of every item is already merged and tested — it detects, routes and
> relays, and is waiting on these endpoints and fields.
>
> Read it alongside **`SALES_BOT_IMPLEMENTATION.md`**, which tracks the script
> clause by clause and tags each task with its owning module (`🔧 ENGINE ROOM`
> / `🤝 SHARED` / `🖥 ADMIN PANEL`). §0.5 of that file lists your 51 tasks
> grouped and one-lined; §0.6 explains the module boundary.
>
> **Four decisions block most of this — §3.1a-12. D-3 (where the pricing Excel
> lives) unblocks the largest share, so settle that first.**

**Status note (Bot Engine / Module 1 side):** as of `PHASE_9_REPORT.md`, everything
this document describes as "Bot Engine's job" in §2's diagram and §3.1's contract table
is actually wired into a live reply, not just built as standalone services — mode
detection, order lookup, Question Bank matching, sales-mode negotiation-objection
relay, and escalation all run from `bot/engine.py::process_message` via
`services/support_pipeline.py`. Every §3.1 row this module calls and every §3.2 row it
exposes exists in code, tested against `tests/mocks/engine_room.py`. See
`PHASE_9_REPORT.md` §1 for the short list of things still explicitly out of scope
(per-task multi-order negotiation needs a contract extension Engine Room would need to
agree to first; real Meta WhatsApp template approval is an infra step, not code).
A later TRD compliance pass (`CLAUDE.md`'s "TRD Compliance Pass (post-Phase 9)"
section — no separate report file, per standing instruction) added three more §3.1
rows this module's `crm_client.py` can call (`get_negotiation_state`,
`create_payment_link`, `get_payment_status`), implemented and tested against the mock.
A follow-up demo-tooling request then wired `create_payment_link` into
`support_pipeline._route_sales`: a price query fetches a quote (`GET /pricing/quote`);
a client agreeing to that still-cached quote (with or without an objection/negotiation
round trip in between) is asked which payment gateway they want — **Stripe or
Meezan**, the two gateways `ARCHITECTURE.md` §1 already lists as Engine Room's
job — and naming one (either right away, e.g. "let's proceed with stripe", or in a
follow-up reply to the question) calls `POST /payment/link` with that
`payment_method` and relays the result verbatim. See `scenario.md` §2 for the exact
flow and its own honest limitations (the "price agreed" signal is a simple
demo-scoped keyword detector, `services/negotiation_service.py::
detect_price_agreement`/`detect_payment_method`, not something Engine Room's contract
formally defines). A second follow-up then closed the remaining gap this section used
to flag as open: **`POST /bot/payment/confirmed`** (new §3.2 row) is the webhook Engine
Room calls once its own Stripe/Meezan integration confirms payment, and Bot Engine
responds by creating the CRM client (if new) and the order (`services/
order_fulfillment_service.py`) — see §3.2 below for the full sequence. A third
follow-up wired the `POST /instalments/create` row (line 117 below), also already
implemented in `crm_client.py`/the mock since the first TRD pass but never called from
the reply flow: once a gateway is chosen, `_route_sales` now asks "pay in full, or set
up an instalment plan?" before generating any link (`negotiation_service::
detect_payment_plan_choice`) — "full" is the unchanged single-link flow; "instalment"
splits the total into an even schedule (`negotiation_service::build_instalment_schedule`,
2 instalments 30 days apart by default — a demo-scoped convention, same caveat as
`compute_total_price`'s own docstring, since Engine Room owns the real instalment
terms), registers it via `POST /instalments/create`, and links only the first
instalment (there's no "generate every instalment's link up front" signal in the
contract). A fourth follow-up (see CLAUDE.md's "Sales-flow robustness pass") added an
"unpaid order on file" safeguard: starting a new task while a previous quote's
payment link was generated but never confirmed paid (`Conversation.
payment_confirmed_at`, set on a real `POST /bot/payment/confirmed` call) now asks
whether to continue that one or cancel it, instead of silently overwriting it — plus
fixes for two related sales-flow gaps the same pass surfaced (non-exact price
agreement phrasing, mode detection flipping back to support mid-sales-conversation).
Full per-task multi-order negotiation remains out of scope, same reasoning as above.
A fifth follow-up (live-issue triage, see `CLAUDE.md`'s "Live-issue fixes" section)
closed two more gaps in the same objection/negotiation path: `negotiation_service::
detect_price_objection` was missing the "reduce/lower/decrease/drop/cut ... price/
cost/rate/amount/quote" phrasing family (a client typing "please reduce price" fell
through every keyword and got silently misread by `_route_sales`'s own "any reply
after a proceed offer counts as agreement" catch-all as agreeing to pay); and TRD
§4.2.1's stages 11-13 (client states a budget, accepted at/above break-even or as a
last resort below it) went from a documented-but-unbuilt gap to actually wired up --
new `negotiation_service::detect_client_budget` reads a number out of the client's
reply once `Conversation.negotiation_stage == 11`, and `POST /negotiation/advance`
now forwards it as the `client_budget` field this section's own contract table
already listed as optional. Verified live against all three stage-11 branches (no
budget parsed -> stage stays 11 and re-asks; budget at/above break-even -> stage 12;
below -> stage 13) plus the full 264-test suite, zero regressions.
A sixth follow-up closed the deeper root cause behind a related complaint (the
final payment link always charging the opening quote, never whatever price
negotiation actually settled on): `negotiation_service::
advance_negotiation_for_conversation` had never forwarded this conversation's own
quoted price to `POST /negotiation/advance` at all, so the negotiation ladder was
always running on a disconnected generic default (~$1200), not the real per-task
number — the payment-link gap was a symptom, not the root issue. Now forwards
`task_name`/the six TRD §4.1 price fields on every call (Engine Room only applies
them the first time it sees a `conversation_id`, so this is safe to send always);
the mock returns a new `current_price` field tracking whatever the ladder actually
settled on, persisted to new `Conversation.negotiated_price` and preferred over
the opening-quote total by payment-link/instalment generation. See §3.1's
contract table row above for the field-level detail. Verified live: a real $680
quote negotiated down through all 10 discount stages with every number correctly
derived from that $680 (not ~$1200), a $1580 quote's 10%-discount stage landing
on exactly $1422.00 with the Stripe link and the instalment schedule both
charging that instead of $1580, plus the full 264-test suite, zero regressions.
A seventh follow-up (full detail in `CLAUDE.md`'s "Live-issue fixes" section, kept
brief here) closed the remaining instances of the same recurring bug shape --
a real client signal not matching any keyword/regex, silently misread by
`_route_sales`'s own "any reply after a proceed offer counts as agreement"
catch-all -- via three successive audits rather than waiting for each phrasing
gap to be reported one at a time: (1) a broad objection-phrasing audit (afford/
budget/competitor/intensifier/flexibility/expectation/discount-amount families,
plus a terse "still not satisfied" insistence family -- "still more", "not
enough", "do better"); (2) an audit of the *other* side of that same catch-all,
checking whether the broadened objection regexes had started swallowing genuine
agreement replies (three real collisions found and fixed, e.g. bare "very"
matching "very much" in "I appreciate this very much, let's go ahead") plus a
real structural gap where `_handle_stated_budget`'s counter-offer branch never
touched `negotiation_stage`, so an "ok fine" agreeing to a countered price could
fall through to the plain LLM with no idea a price had been negotiated; (3) the
same audit applied to `detect_decline_reply` (previously required the *whole*
message to exactly equal one of a dozen fixed phrases -- "wait a sec"/"let me
think about it" fell through entirely) and `mode_detector::
mentions_existing_order_reference` (only matched bare "order", not "ordered" or
the task/assignment/report/project/request synonyms this codebase already treats
interchangeably elsewhere). A final follow-up in the same pass added five
conversational-quality improvements explicitly scoped to *not* touch pricing
logic or the 13-stage ladder: casual small talk ("all good?", typo-tolerant)
answered warmly instead of reaching the LLM with no context that it wasn't a
business question; an ambiguous relative deadline ("Friday", "next week")
confirmed once (new `Conversation.confirmed_deadline`/`pending_deadline_
clarification`) and never re-asked; delivery questions answered from that stored
deadline instead of falling into the same agreement catch-all; and a new
negotiation-exhaustion escalation (`negotiation_service::detect_negotiation_
exhaustion_signal` -- "I'm a student", "make an exception", "can't arrange
that" -- or a continued objection once already at the floor price) that hands
off to a human via the exact same mechanism the renegotiation-after-agreement
escalation above already established, rather than a new one. Verified live
end-to-end across all of it, full test suite (532 tests as of this pass), zero
regressions throughout.
An eighth follow-up (full detail in `CLAUDE.md`'s "Sales conversation flow:
explicit stage machine" section, kept brief here) rebuilt the sales flow
around an explicit S0-S9 stage sequence instead of patching yet another
missing keyword: a hard gate requiring a known deadline before any price is
quoted (§4.1's own "no price before this" rule — previously absent entirely);
an unpriceable task (`GET /pricing/quote` erroring, or the mock's own
documented `"fallback": true` band) now escalates to a human instead of
falling through to an LLM-hallucinated price; the payment-gateway/plan states
now store an early or combined answer instead of discarding it (the exact
reported bug: "I want to pay in installment" while "Stripe or Meezan?" was
open used to re-ask the same gateway question, throwing the plan answer
away); and the "any reply after a proceed offer counts as agreement"
catch-all is deleted, replaced by a constrained LLM classifier used only as a
last-resort fallback once every deterministic detector has already missed —
the model only ever picks a label (`agreement`/`task_change`/`unclear`),
every actual state transition stays fully deterministic. Also fixed along the
way: `order_fulfillment_service` was creating the CRM order at the plain
opening-quote price even after a negotiated discount (now uses the same
`negotiation_service.effective_total` the payment link itself already used),
and `POST /bot/payment/confirmed` never actually told the client what was
paid or delivered their app credentials on this path (both now fire). No
contract change to §3.1/§3.2 below — the one open question (a genuine
"task not priceable" signal distinct from the mock's `fallback` convention)
is flagged in CLAUDE.md as a proposed-not-implemented extension, not assumed.
Verified live end-to-end (the exact reported transcript, replayed against the
real running stack) and via the full test suite (574 tests), zero regressions.

**Status note (MongoDB cutover):** Bot Engine's own storage layer has since fully
migrated off MySQL/SQLAlchemy onto MongoDB Atlas (Motor + Beanie), per CLAUDE.md's
migration notes — every model referenced implicitly throughout this document
(`Conversation`, `Message`, `CustomerConfig`, `QuestionBankScenario`, etc.) is now a
Beanie document under `app/mongo/documents/`, not a SQLAlchemy model. This closes
§4's "whoever's database physically hosts this table" question concretely: it's the
same MongoDB Atlas cluster/database (`sales_bot`) for both modules — the 5
jointly-owned collections this section's contract implies sharing (conversations,
messages, documents, knowledge_bases, document_chunks) already exist there, created
by this module first since Engine Room hadn't gotten to them yet as of the cutover.
Every endpoint, request/response field, and the contract tables in §3.1/§3.2 below
are unaffected — this was a storage-layer migration only, no API surface changed.

---

## 1. The Three Modules (who owns what)

| Module | Owner | Responsibility |
|---|---|---|
| **Module 1 — Bot Engine** | AI teammate | Conversation handling, persona, memory, mode detection (sales/support), question-bank intent matching, voice transcription, file reading, language detection, mimicry, channel adapters (WhatsApp/App/Web) |
| **Module 2 — Engine Room** | Backend teammate | Pricing engine, negotiation state machine, instalment plans, payments (Stripe + Meezan), automated follow-ups, CRM bridge (all CI3 reads/writes) |
| **Module 3 — Admin Panel** | Third freelancer (out of scope for you two, but you must expose clean APIs it can call) | Frontend UI for config, question-bank manager, analytics, live conversations, add-on marketplace |

You two only build Modules 1 and 2. Module 3 consumes both of your APIs — build them
API-first and documented, even though nobody is building the UI yet.

---

## 2. High-Level Data Flow

```
                         ┌─────────────────────────┐
   WhatsApp / App /  ──▶ │   BOT ENGINE (Module 1) │
   Web Chat message      │  - channel adapter       │
                         │  - dedupe / debounce      │
                         │  - mode detection          │
                         │  - conversation memory      │
                         └──────────┬──────────────────┘
                                    │
                     ┌──────────────┴───────────────┐
                     │                               │
             SUPPORT MODE                       SALES MODE
                     │                               │
                     ▼                               ▼
        ┌─────────────────────────┐      ┌──────────────────────────┐
        │ Question Bank Service    │      │ Pricing + Negotiation     │
        │ (Bot Engine)              │      │ Engine (Engine Room)       │
        │ - intent match             │      │ - pricing table lookup      │
        │ - action_type dispatch       │      │ - 13-stage negotiation        │
        └──────────┬──────────────────┘      │ - instalment plans              │
                   │                          └──────────┬───────────────────────┘
                   ▼                                     ▼
        ┌─────────────────────────────────────────────────────────────┐
        │                    CRM BRIDGE (Engine Room)                   │
        │   thin CI3 controller endpoints — create/read orders,          │
        │   client profiles, lead status, comments, instalments,           │
        │   module schedule, app credentials                                │
        └──────────────────────────┬──────────────────────────────────────┘
                                    ▼
                         ┌───────────────────────┐
                         │  Existing CodeIgniter   │
                         │  3.1 CRM (untouched)      │
                         └───────────────────────┘
```

Both modules also write to:
- **Automation Engine** (Engine Room) — fires WhatsApp template follow-ups on a schedule, stops the moment the client replies (Bot Engine emits a "client responded" event the automation engine subscribes to).
- **Escalation / Hand-Over-To-Bot** (Engine Room, triggered by Bot Engine) — CRM flag + Team Lead notification + 15-minute auto-release timer.

**Reply grounding (Bot Engine internal, no contract impact).** Every reply Bot Engine
produces is grounded in the *complete* conversation, never just the last message. The
scripted branches (Question Bank, negotiation, deadline/payment stages) already read the
conversation's full structured state (task, deadline, quote, negotiated price, negotiation
stage, payment method/plan, order id, escalation state) before deciding anything and relay
a verbatim reply. For the remaining LLM-composed turns (general sales/support chat, or a
deferred digression), that same structured state — plus the rolling summary and the last-N
raw messages — is injected into the model's context (`services/conversation_state.py`), so
the LLM never re-asks for information the client already gave and never invents a
price/order/payment value it wasn't given. Softer facts a client volunteers in free chat
(name, location, institution, contact/language preference, "please remember ..."
instructions) that the scripted pipeline has no dedicated field for are captured into
`conversations.client_facts` (`services/client_facts_service.py`, LLM-extracted, cheaply
pre-filtered) and surfaced back the same way on later turns. Deadlines are normalised to a
canonical `YYYY-MM-DD` (`conversations.confirmed_deadline_iso`, alongside the verbatim
`confirmed_deadline`), and a payment gateway/plan the client volunteers *before* the
payment stage ("...deadline 26 July, Stripe, instalments okay") is captured
(`conversations.preferred_payment_*`) and consumed at the payment stage instead of being
re-asked. This is purely internal to Module 1's reply generation; it changes no endpoint,
request/response field, or contract table below. (`conversations.client_facts` is a Bot-Engine-owned column on the shared
conversations collection, same as the other AI-Engine pipeline caches noted in
`app/mongo/documents/conversation.py` — not part of any cross-module contract.)

---

## 3. The Contract Between the Modules

This is the part that must be nailed down **before either of you writes business logic**,
because it's the only thing standing between "works together on day 1" and "two months of
rework." Build a mock server against this contract immediately (Postman Mock Server or
`json-server` is enough).

### 3.1 Bot Engine → Engine Room (Bot Engine is the caller)

| Endpoint (Engine Room exposes) | Called when | Key request fields | Key response fields |
|---|---|---|---|
| `POST /crm/client/find` | Every inbound message | phone_number | client_id, is_recurring, active_orders[] |
| `POST /crm/client/create` | New client, first order | name, phone, nationality, university, degree | client_id |
| `GET /crm/orders?client_id=` | Support-mode order lookup | client_id | orders[] (id, status, deadline_date, revised_deadline_date) |
| `POST /crm/orders/create` | Sales-mode payment confirmed | client_id, task, price, product_id | order_id |
| `POST /crm/orders/{id}/comment` | Any CRM note/log action from Question Bank | text | ok |
| `POST /crm/orders/{id}/status` | Feedback/Priority/Revision updates | status, reason | ok |
| `GET /pricing/quote` | Sales-mode price lookup (legacy/mock shape) | product_id, university, degree, task, nationality | extra1, extra2, fixed_cost, discount1, discount2, break_even, currency |
| `GET /pricing/rules` | **What the real path actually calls.** Bot Engine matches the client's free-text task against `task_name` itself rather than requiring an exact string -- see §3.1a-1 for every field it reads | (none; returns the tenant's whole table) | rows[] -- see §3.1a-1 |
| `POST /negotiation/advance` | Client objects during sales flow | conversation_id, current_stage, client_budget (optional -- only once the client has stated one, TRD §4.2.1 stages 11-13), task_name + extra1/extra2/fixed_cost/discount1/discount2/break_even (optional -- this conversation's own `GET /pricing/quote` result, forwarded every call so the negotiation ladder operates on the price this client was actually quoted; Engine Room applies these only the first time it sees a given conversation_id) | next_stage, script_text, current_price (optional -- the raw number this stage's script_text quotes, so callers can charge what was actually negotiated instead of recomputing the opening quote) |
| `GET /negotiation/state/{conversation_id}` | Resume negotiation (TRD §7.1) | conversation_id (path) | current_stage, script_text |
| `GET /settings` | Read per-tenant, admin-editable settings. Fetched by Bot Engine before offering any instalment plan, to read **`urgent_deadline_days`** (the urgent-order gate). Fail-open: if unreachable, Bot Engine falls back to the product-level `urgent_deadline_hours` and Engine Room's own server-side gate (below) still holds | (none) | **`urgent_deadline_days`** (integer), plus other tenant settings |
| `POST /instalments/calculate` | **PREVIEW** the real, server-computed instalment schedule (exact due dates) WITHOUT persisting -- called FIRST, before `/instalments/create`, so the bot shows Engine Room's own dates instead of inventing them (DSS Script S11) | order_id, order_type, plan_type, total_amount, order_deadline, client_id | schedule[] (`{amount, due_date}`). **Urgent-order gate:** returns **400** ("... deadline is only N day(s) away, inside the X-day urgent-order threshold — instalment plans are not available for urgent orders, full payment only.") when the deadline is inside `urgent_deadline_days`; Bot Engine catches this and offers full payment only, never showing the raw error |
| `POST /instalments/create` | Client CONFIRMS a proposed instalment schedule (DSS Script S11 -- the bot proposes dates first, via `/instalments/calculate`, and calls this only once the client agrees) | order_id, plan_type, schedule[] (`{amount, due_date}`), client_id | **`id`** (the InstalmentPlan id -- REQUIRED: every later payment link for instalments 2..N must carry it, or Engine Room cannot mark the schedule row paid. `plan_id`/`instalment_plan_id` accepted as aliases). **Enforces the same urgent-order 400** as `/instalments/calculate` -- the server-side safety net if Bot Engine's own check was stale |
| `POST /escalation/trigger` | Bot detects an escalation trigger | conversation_id, reason | escalation_id |
| `POST /escalation/release` | Human clicks "Hand Over To Bot" (CRM→here) OR 15-min auto-release | escalation_id | ok |
| `GET /crm/client/{id}/app-credentials` | Order ID + app credentials delivery on payment confirmation (Onboarding Guide §19.5) | client_id (path) | username, password, app_link |
| `POST /payment/link` | Price agreed. **The bot no longer asks which gateway** (DSS Script S5): it sends `CustomerConfig.default_payment_method` and only switches on a client-reported problem | order_id, **amount (GROSS -- agreed price + VAT + transaction fee, see §3.1a-3)**, payment_method (`"stripe"` \| `"meezan"`), client_id, client_name, client_phone, and for an instalment: `is_instalment`, `instalment_plan_id`, `instalment_number` (all three together or none) | payment_link |
| `GET /payment/status/{order_id}` | After payment (TRD §7.1) | order_id (path) | status |

**Urgent-order gate (instalment plans).** Once a deadline is confirmed, Bot
Engine reads `urgent_deadline_days` from `GET /settings` and computes
`days_until_deadline = (confirmed_deadline_date − today).days`. If
`days_until_deadline < urgent_deadline_days` the order is URGENT: the bot
quotes and requires **full payment upfront only** and does **not** offer
month-wise, chapter-wise, 50/50 or per-assignment instalments **even if the
client asks**, explaining politely that orders due this soon are full payment
only. Otherwise it offers the applicable instalment options (only when the
client asks), calling `POST /instalments/calculate` **first** for the real due
dates and `POST /instalments/create` only after the client confirms. The
threshold is never hardcoded — it is read live from `/settings` each time
(admin-editable, per tenant). Engine Room enforces the identical threshold
server-side on both `/instalments/calculate` and `/instalments/create` (a
`400`); Bot Engine catches that specific rejection and falls back to full
payment, so the gate holds even if its own check is stale. Implemented in
`services/support_pipeline.py` (`_order_is_urgent`, `_urgent_full_payment_only`)
and `services/crm_client.py` (`get_engine_room_settings`,
`calculate_instalment_plan`).

**Multi-bot scoping — `?bot_id=` on every record-creating call.** Engine Room
hosts several independent native "Bots" per tenant, each owning its own
pricing rules, negotiation stages, instalment settings, payments, CRM clients
and automation sequences. A native Bot links to one `CustomerConfig` here via
its own `ai_customer_config_id`; Bot Engine stores the reverse pointer as
**`CustomerConfig.engine_room_bot_id`**, populated from the
`engine_room_bot_id` field in the body of `POST /api/agents/customer-configs`
/ `PUT /api/agents/customer-configs/{id}` (the same endpoints Engine Room's
Persona tab already calls). Every outbound call listed in
`services/crm_client.py::_BOT_SCOPED_PATHS` then carries `?bot_id=<that id>`
as a **query** parameter, whatever the HTTP method:

| Purpose | Method & path |
|---|---|
| Get price for a task | `POST /api/v1/engine-room/pricing/calculate` |
| Get price for a module/bundle | `POST /api/v1/engine-room/pricing/bundle` |
| Read the pricing table | `GET /api/v1/engine-room/pricing/rules` — **not on Engine Room's own list, but this is the call the real path actually makes** (see §3.1a-1); it needs the same scoping or a second bot's rows enter this bot's quotes |
| Start a negotiation | `POST /api/v1/engine-room/negotiation/start` |
| Calculate instalment schedule | `POST /api/v1/engine-room/instalments/calculate` |
| Create instalment plan | `POST /api/v1/engine-room/instalments/create` |
| Create a payment link | `POST /api/v1/engine-room/payments/create-link` |
| Find a CRM client by phone | `GET /api/v1/engine-room/crm/client` |
| Create a CRM client | `POST /api/v1/engine-room/crm/client` |
| Create a CRM order | `POST /api/v1/engine-room/crm/order` |
| Trigger an automation sequence | `POST /api/v1/engine-room/automation/trigger` |
| Opt a client out of automation | `POST /api/v1/engine-room/automation/opt-out` |

Endpoints deliberately excluded — `/negotiation/advance`,
`/negotiation/status/{conversation_id}`, `/instalments/{plan_id}/schedule`,
`/payments/status/{payment_id}`, and the per-client/per-order CRM reads — find
their row by an id that already identifies it uniquely.

The parameter is **optional everywhere**: Engine Room accepts these calls
without it and falls back to tenant-wide behaviour, so a product created
before this existed (or never linked to a bot) has `engine_room_bot_id: None`,
omits the parameter, and behaves exactly as it did. That fallback is also why
this matters: untagged records show up under *every* bot's workspace, so two
bots' conversations cannot be told apart until Bot Engine sends the id.

Scoping is applied in the transport (`CrmClient._with_bot_id`), never at a
call site — a call site says only *which product* it is acting for, via
`CrmClient.for_config(customer_config)` (the conversational path, from
`support_pipeline.route_message`) or `crm_client.client_for_product(product_id)`
(the payment-webhook path, which creates a CRM order outside the pipeline).

**Which product handled a conversation is the whole diagnosis when records
land untagged**, because a conversation inherits its scope from the
`CustomerConfig` its `product_id` names and nothing else. `python -m app.cli
diag bot-scoping` (read-only) lists every product with its `engine_room_bot_id`
and its conversation count, `--conversation <id>` resolves a single
conversation to the config that handled it, and it flags two products sharing
one bot id. `python -m app.cli db link-bot --product <id> --bot <id>` sets the
link for a product Engine Room's Persona tab does not own — above all the
seeded demo product `streamlit_app.py` drives, which otherwise tags nothing,
so a manual end-to-end test produces exactly the untagged records this section
warns about. `streamlit_app.py` itself takes `?product=<id>` or
`MCHAT_CUSTOMER_CONFIG_ID` so a tester can drive the linked config directly.

Two safeguards keep the link from being lost silently:

- **Unscoped record-creating calls are logged.** `_with_bot_id` emits
  `engine_room_call_unscoped` (WARNING, naming the path and product) whenever a
  bot-scoped call goes out with no id, and `engine_room_call_scoped` (DEBUG)
  when it carries one. The failure is otherwise invisible — the call succeeds
  and the record exists; only its visibility in Engine Room is wrong.
- **An update payload can never clear the link by accident.** A missing key
  leaves it alone (`exclude_unset=True`), and so does an explicit `null` —
  Engine Room's Persona tab round-trips the whole config it last read, so a
  payload assembled before the link existed would otherwise un-tag every future
  record on an unrelated save. `""` is the deliberate unlink. Link changes are
  logged (`engine_room_bot_link_created`/`_changed`/`_removed`/
  `_clear_ignored`). See `services/agent_service.py::_resolve_engine_room_bot_link`.

### 3.1a Engine Room work required by the DSS Sales Bot Script v2 build

**Read this with `SALES_BOT_IMPLEMENTATION.md`.** That file tracks the script
clause by clause and tags every open task with its owning module; the 51 rows
tagged `🔧 ENGINE ROOM` / `🖥 ADMIN PANEL` are the work below. Bot Engine's
side of each is already built and merged — it detects, routes and relays, and
waits on these endpoints/fields to finish the job.

Two standing rules that shape everything here:

- **Bot Engine never computes a price.** It relays what this module returns.
  If a number is missing it escalates to a human rather than improvising, so
  an absent field degrades to a hand-off, never to a guess.
- **Every negotiation stage's wording comes from `script_text` verbatim.**
  Bot Engine does not compose, rephrase or re-order stage copy. Changing the
  ladder is a change here, not there.

---

#### 3.1a-1 `GET /pricing/rules` — the fields Bot Engine reads

The real path calls this rather than `POST /pricing/calculate`, because
`calculate` demands a university and the sales flow cannot always supply one.
Bot Engine matches the client's free-text description against `task_name`
itself (`crm_client.match_pricing_rule`).

| Field | Required | Used for |
|---|---|---|
| `task_name` | ✅ | The full task, subject + type ("Business Management Assignment"). Matching is token-based and typo-tolerant, so this should be the catalogue's real name, not an abbreviation. |
| `client_region` | ✅ | `"UAE"` \| `"International"` — the script's two sheets. A **hard filter**: no row for the client's region means no quote. |
| `university` | ✅ | Exact row, else the client's abbreviation expanding to it, else the literal `"Any University"` wildcard row. |
| `degree` | ✅ | Same ladder, with the literal `"Any Degree"` wildcard. **New key** — S2 Scenario A prices on University + Degree + Task. |
| `opening_price` | ✅ | Extra Amount 1 — the opening quote. |
| `second_offer` | ✅ | Extra Amount 2. |
| `third_offer` | ✅ | Fixed Cost. |
| `discount1`, `discount2` | ✅ | 1st / 2nd Discount. |
| `break_even` | ✅ | **The absolute floor.** See §3.1a-6 — this is load-bearing. |
| `currency` | ✅ | Normally `"AED"`. Bot Engine renders every price in it; a missing currency falls back to `$`, which is the mock contract, not something a live product should hit. |
| `is_active` | ✅ | `false` rows are skipped. |
| `is_semester_based` | ⬜ new | Marks the UOE semester rows (§3.1a-4). |
| `is_module` / `module_name` | ⬜ new | Groups the assignments belonging to one module (§3.1a-5). |

**Wildcards are literal strings, not SQL `NULL`** — `"Any University"`,
`"Any Degree"`. A `NULL` reads as "unknown" and is skipped, not matched.

**Universities the table must cover** (S3): BA ARU · Masters Sussex · BSc
Business Management Bolton · MSc Healthcare ARU · ARU MBA · ARU DBA · BA
Essex · MA Essex · BA UCLAN · MBA UCLAN · MRes UCLAN · DBA UCLAN · BSc
University of Leicester · MA University of Leicester · Derby University
Masters · Sunderland University MBA · Exceed College DBA & Masters · Bolton
Masters · University of Law · University of Europe.

---

#### 3.1a-2 "Other Services" — their own pricing rows

S3 lists nine services priced separately from assignments: Meeting with
Supervisor · Meeting with Student · Presentation Recording · VIVA BOT · Viva
Bot Training · Publication · Reflective Paper · CV Creation/Enhancement ·
LinkedIn Profile Enhancement. Plus the **writer meeting fee**: AED 600
opening, **AED 300 hard floor** (S5).

Bot Engine already detects a request for any of these and routes it to the
quote path. They just need rows in the table, with the same six price points,
so the standard ladder applies unchanged.

---

#### 3.1a-3 VAT and the transaction fee — **decision D-4, currently ours**

S3: 5% VAT + 4% transaction fee, **on the final agreed price only**, never on
an intermediate negotiation offer. Worked example: AED 1,000 agreed → +50 VAT
+40 fee = **AED 1,090**.

Bot Engine computes this today from `CustomerConfig.vat_percent` /
`transaction_fee_percent` and sends the **gross** to `POST /payment/link`. It
is the reversible option, not a claim on ownership. **If Engine Room takes it
over** (the recommendation — the money should be computed where it is
charged), return a breakdown from `/payment/link` and Bot Engine will display
rather than compute. `support_pipeline._apply_price_breakdown` is the single
call site to change.

---

#### 3.1a-4 University of Europe — semester pricing

**UOE is the only semester-priced university**; every other one is per
assignment. Bot Engine detects a UOE client, asks the one extra question
("Bachelors or Masters?") and sends the answer as the degree.

| | Opening | Break-even |
|---|---|---|
| Bachelors Semester 1 | AED 2,200 | AED 1,000 |
| Masters Semester 1 | AED 3,200 | AED 1,500 |

Same prices for UAE and International. The package covers **all** assignments
for the semester; anything arising mid-semester is charged separately at
standard rates, so a mid-semester task must still price normally.

---

#### 3.1a-5 Whole-module bundles (S12)

Bot Engine detects "I want the whole module / all assignments" and sets
`order_type = "module_bundle"`. It cannot price one — that is this module's:

1. Identify every assignment under that module.
2. **Opening quote = Σ `third_offer` (Fixed Cost)** — *not* Σ opening price.
   The script's reason: a whole module is already a bulk commitment.
3. Ladder from there: Σ discount1 → Σ discount2 → Σ break_even.
4. **Never below the combined break-even.**
5. Payment splits **per delivery**, one instalment per assignment
   (total ÷ assignment count), each due as its assignment is delivered.

**If any assignment in the module is missing from the table, return the
`pricing_not_found` error** rather than a partial sum. Bot Engine escalates it
to a human with a bundle-specific reason. Do not estimate the missing rows.

---

#### 3.1a-6 `break_even` is an absolute floor — **business policy, D-1**

This supersedes **both** source documents. DSS Script S4 stage 13 says accept
below break-even as a last resort; BRD §04(a) F4/§09 says accept it but only
via human approval. **Neither is implemented.** The rule is:

> The bot never prices below `break_even` and never escalates a budget
> disagreement. It holds at the floor and keeps negotiating until the client
> agrees at `break_even` or above.

What this means for `/negotiation/advance`: **stage 13's script may still
quote the client's own budget, and Bot Engine will clamp it.** The stage-11
branch forwards `client_budget`, so a stage that echoes it back as
`current_price` below the floor gets rewritten to `break_even` — displayed
number included — before the client ever sees it. That clamp is deliberate
defence in depth (BRD §09: "the break-even floor is enforced server-side, not
in the prompt"), but the ladder is easier to reason about if this module
doesn't emit below-floor prices in the first place.

Also enforced on our side: **an offer never increases within one quote
version.** The six price points are not guaranteed monotonic — a percentage
stage ("10% loyalty discount" = `opening_price × 0.9`) can undercut a later
flat stage (`second_offer`). Bot Engine clamps to the running minimum and
rewrites the displayed number to match.

---

#### 3.1a-7 Recurring clients (S1, S6) — the biggest missing capability

The script's whole recurring-client flow depends on data only this module
has. Bot Engine already knows *whether* a client is recurring (from
`is_recurring` on `/crm/client/find`); it cannot act on it yet.

| Needed | Why |
|---|---|
| **Next due assignment** for a client | S6: the bot quotes immediately without asking — "Based on your programme, your next due assignment is [Task]. The price is AED [X]." |
| **Module schedule** loaded on first order | S6: tags the client to their university + degree so every upcoming deadline is known. |
| **Last order price** per client | S4: Leicester recurring clients are quoted their last order price — **except modules MN3509 and MN3510**, which always fetch from the table. Needs the module code on the order. |
| **Recurring starting price** | S4: recurring clients start from the pricing-table price, *not* Extra Amount 1. |

Suggested shape (name it as you prefer, then update §3.1):
`GET /crm/client/{id}/next-due` → `{ task_name, module_code, deadline_date, university, degree, last_order_price }`.

---

#### 3.1a-8 Proactive outreach + the automation engine (S7, S6)

BRD §08 assigns **automation sequences** to Engine Room. Bot Engine does not
need a scheduler — it needs to be *told* to send. The mechanism already
exists: **`POST /bot/message/send`** (§3.2), which resolves the client's last
active channel and sends.

What this module owns:

- **4 weeks before each deadline** (lead time configurable, default 28 days),
  fire outreach: *"Hi [Name], your [Task Name] is coming up in four weeks.
  Would you like us to handle it for you?"*
- **Follow-up sequences** for: client goes silent mid-discussion · quote sent
  with no reply · agreed but not paid · silent after a payment link (with a
  **compressed** variant for urgent orders) · missed instalment.
- **Stop the sequence the moment the client replies.** Bot Engine takes the
  conversation back automatically; nothing needs to be signalled to it.
- **Rate limiting and opt-out** (BRD §09, Meta spam-ban risk) — token bucket
  on all outbound automation, human-like pacing, a clear opt-out in every
  sequence, and the 24-hour WhatsApp customer-service window.

---

#### 3.1a-9 Instalment plans (S11) — rules by order type

Bot Engine decides the plan SHAPE (it classifies the order type and proposes
exact dates), then calls `POST /instalments/create` only once the client
confirms. This module stores the schedule and drives the follow-ups.

| Order type | Instalments | Notes |
|---|---|---|
| DBA thesis, month-wise | ≤ 5 | #1 on sale date, then monthly. Max 1 year total. |
| DBA thesis, chapter-wise | exactly 4 | One before each chapter begins; #2–#4 estimated from expected delivery dates. |
| MBA dissertation | ≤ 3, monthly | **No chapter-wise option.** |
| Single assignment | exactly 2 | 50/50 — half on sale date, half before delivery. |
| Module bundle | one per assignment | Delivery-linked (§3.1a-5). |

All instalments must complete **before the actual deadline**. Urgent orders
are full-payment only — Bot Engine already refuses to build a plan for one.

**Missed instalment:** work does NOT stop. Follow-ups begin *before* the due
date and continue until paid; if the client never responds the order goes on
**Hold** (never cancelled).

---

#### 3.1a-10 Payment, receipts and order creation

- **`GET /payment/status/{order_id}`** — Bot Engine polls this as a backstop
  to the webhook. Please keep it cheap.
- **Receipt on confirmation** (S5) — Bot Engine sends the "Payment received…
  Your Order ID is X" message; the receipt document itself is yours.
- **`POST /crm/orders/create`** should accept everything gathered in the
  conversation: name, referral source, university, degree, nationality, task,
  deadline, agreed price, VAT/fee breakdown, gateway, plan.
- **CRM unavailable** (S10) — Bot Engine already acknowledges the payment to
  the client *without* an Order ID and returns `502` so you retry. The
  **durable staging store** is yours: BRD v2.1 is explicit that "a stateless
  container restart must never lose a confirmed-payment order. Persistence is
  mandatory, not best-effort." Retry every 5 minutes; the client is never
  told.
- **Multiple orders in one conversation** each need their own Order ID and
  their own follow-up sequence.

---

#### 3.1a-11 Escalation reasons Bot Engine now sends

All go to `POST /escalation/trigger` as free-text `reason`. Listed so the CRM
can route them to the right queue:

| Reason | Route to |
|---|---|
| `Payment dispute raised` | Sales, with the Order ID (S8: never auto-resolved) |
| `Refund or cancellation request` | Support / Team Lead |
| `Payment link could not be generated -- client is waiting to pay` | **Urgent** — the client has agreed a price and cannot pay |
| `Whole-module request -- not all assignments are in the pricing table` | Pricing |
| `Task not priceable -- manual pricing required` | Pricing |
| `Client shared portal credentials -- manual portal lookup required` | Ops (credentials are **not** stored by Bot Engine — see D-6) |
| `Client asked to adjust the proposed instalment dates` | Sales |
| `Request falls outside the defined sales script` | Senior team |
| `Client aggression detected` / `Explicit human agent request` | Senior team |
| `Client message received no reply` | Engineering — a bot turn produced silence |

**Not in this list, by design:** a budget disagreement. See §3.1a-6.

---

#### 3.1a-12 Open decisions blocking this work

| | Question | Blocks |
|---|---|---|
| **D-3** | Where does the pricing Excel live? Confirm Engine Room owns the ingest and exposes §3.1a-1's fields. | Most of §3.1a — **resolve this first** |
| **D-4** | Who computes VAT + fees? (§3.1a-3) | The payment amount's source of truth |
| **D-5** | Who runs the 15-minute mutual-silence handover timer? Bot Engine's `escalation_service` currently documents it as yours. Note it is **mutual** silence — zero client messages **and** zero human-operator messages; any message from either party resets it. | Bot Engine's `I10` |
| **D-6** | May Bot Engine store portal credentials at all, or only relay them? BRD §04(d) requires encryption at rest, never logged, never displayed. | S2 Scenario B's lookup |

### 3.2 Engine Room → Bot Engine (Engine Room is the caller)

| Endpoint (Bot Engine exposes) | Called when | Key fields |
|---|---|---|
| `POST /bot/message/send` | Automation engine needs to push a proactive/follow-up WhatsApp message | conversation_id or phone_number, template_name, variables |
| `POST /bot/mode/force-support` | Engine Room wants to hand a conversation back into support context after an escalation resolves | conversation_id |
| `POST /bot/payment/confirmed` | Engine Room's own Stripe/Meezan integration confirms a client's payment succeeded | conversation_id or order_id (the `POST /payment/link` reference), status (default `"paid"`) |

**`POST /bot/message/send` + `template_name == "order_confirmation"`**: Engine Room does
not have to wait for `GET /crm/client/{id}/app-credentials` (§3.1) to be ready before
calling this — if `variables` doesn't already include `username`/`password`, Bot Engine
fetches them itself, retrying up to 5 times at 30-second intervals before escalating to
the team (Onboarding Guide §19.5). Pass `variables: { client_id, order_id }` at minimum
for this template name; every other `template_name` is sent as-is via the resolved
channel's adapter.

**`POST /bot/payment/confirmed`**: closes the sales-flow loop — Bot Engine's own
`POST /payment/link` call (§3.1) never creates a CRM order on its own, since Engine
Room hasn't actually been paid at that point. Once Engine Room's gateway integration
confirms payment, it calls this with either the `conversation_id` directly or the
`order_id` reference Bot Engine generated when it called `/payment/link`
(`"QUOTE-<conversation_id>"`, so no separate lookup table is needed on either side).
Bot Engine then calls `POST /crm/client/create` (§3.1, only if the client wasn't
already known — a brand-new sales enquiry that went straight to a quote) followed by
`POST /crm/orders/create`, and persists the resulting `order_id` on the conversation.
A `status` other than `"paid"` (e.g. a failed/cancelled payment) is accepted but does
not create an order. See `services/order_fulfillment_service.py`.

### 3.3 Non-negotiable standards for every endpoint (per Onboarding Guide §03.1 and §14)
- REST + JSON only, consistent naming (`snake_case` fields, plural resource names)
- Every endpoint documented in the shared Postman/OpenAPI collection on Day 1
- Every endpoint authenticated (a single shared internal API key or JWT between the two
  modules is enough for Phase 1 — do not over-engineer this)
- Every error returns `{ "error_code": "...", "message": "..." }` — agree the code list before building
- Nothing hardcoded — product_id always present, all copy/pricing config-driven

### 3.4 Bot Engine → Admin Panel (Module 3 is the caller)

**Status: implemented and live**, verified end-to-end against the running stack as of
this section's own writing. This closes the TRD §7.2 "Integration with Freelancer 3
(Admin Panel)" table — every row it lists has a real, working endpoint below, plus the
extra CRUD Admin Panel actually needs to be usable (§7.2 only ever specced reads +
one reactivate call; a real Admin Panel also needs to *create/edit/delete* products and
Question Bank scenarios, listed here too). Base URL is this module's own deployed host
(same origin as every other `/api/...` route in this codebase — there is no separate
"Admin API" server).

**Two different auth mechanisms are in play — use the right one per group:**

| Group | Auth | How to obtain it |
|---|---|---|
| Persona/product config, Question Bank, conversation history (everything below except "Hand Over To Bot") | JWT — `Authorization: Bearer <token>` | `POST /api/auth/login` with `{"username", "password"}` → `{"access_token", "token_type": "bearer", "user": {...}}`. Admin Panel needs its own admin user — either the bootstrap admin (`db seed`, default `admin`/`admin123`, change it) or `POST /api/auth/register`. |
| "Hand Over To Bot" (`POST /api/bot/mode/force-support`) | Shared internal secret — `Authorization: Bearer <ENGINE_ROOM_API_KEY>` | The **same** `ENGINE_ROOM_API_KEY` env var Engine Room already uses for its own §3.2 calls (`app/api/engine_room_bridge.py::verify_engine_room_api_key`) — no separate Admin Panel secret to provision. Unset in dev (no auth required); set a real value before either module goes to a shared/production environment. |

**Persona / product config — full CRUD, not just the TRD's single `GET`:**

| TRD §7.2 call | Real endpoint | Method | Notes |
|---|---|---|---|
| *("create bot" — not in the TRD's own §7.2 list, but required for Admin Panel to be usable at all)* | `/api/agents/customer-configs` | `POST` | Creates a new product/"bot" — body is every persona/language/timing/escalation/pricing-validity field (`agent_name`, `role`, `business_name`, `tone`, `response_style`, `ai_identity_script`, `out_of_context_message`, `emoji_enabled`, `language_default`, `language_auto_detect`, `session_timeout_hours`, `debounce_window_seconds`, `memory_window_n`, `price_validity_hours`, `typing_delay_enabled`, `typing_speed_min_ms`, `typing_speed_max_ms`, `response_delay_min_ms`, `response_delay_max_ms`, `chunk_size`, `support_keywords[]`, `question_bank_confidence_threshold`, `escalation_keywords[]`, `escalation_handover_message`, `feature_voice_enabled`, `feature_file_reading_enabled`, `grade_failure_threshold`, `grade_low_threshold`, `escalate_on_unpriceable_quote`, `urgent_deadline_hours`, plus the base widget fields `name`, `welcome_message`, `theme`, etc. — see `app/schemas/agent.py::CustomerConfigCreate` for the exhaustive, always-current list). Returns the created row including its `id` — that `id` **is** `product_id` everywhere else in this contract (§3.1's `product_id`, §4 below). |
| `GET /api/v1/persona/{product_id}` | `/api/agents/customer-configs/{config_id}` | `GET` | Same full field set back. |
| *(list, for the Admin Panel's product picker)* | `/api/agents/customer-configs` | `GET` | All products owned by the authenticated admin user. |
| *(edit persona/settings from Admin Panel)* | `/api/agents/customer-configs/{config_id}` | `PUT` | Partial-update semantics (`exclude_unset`) — send only the fields being changed. |
| *(delete a product)* | `/api/agents/customer-configs/{config_id}` | `DELETE` | |

**LLM configuration — full CRUD (TRD §4.1.3, "must support multiple LLM providers,
switchable via configuration"; a product picks one via its `ai_config_id`, set through
the persona/product CRUD above):**

| TRD §4.1.3 field | Real endpoint | Method | Notes |
|---|---|---|---|
| *(create)* | `/api/agents/ai-configs` | `POST` | Body: `name`, `provider` (`openai`\|`anthropic`\|`google`\|`litellm`\|`groq`\|`ollama`\|`deepseek`\|`openai-compatible`\|…), `model`, `api_key`, `api_base`, `system_prompt`, `temperature` (0.0–1.0), `max_tokens`, `is_default`. Returns the created row's `id` — that's the `ai_config_id` a product's persona CRUD body points at. |
| `llm_provider`/`llm_model`/`llm_temperature`/`llm_max_tokens` | `/api/agents/ai-configs/{id}` | `GET` | Read one config back. |
| *(list, for the provider picker)* | `/api/agents/ai-configs` | `GET` | All configs owned by the authenticated admin. |
| *(edit)* | `/api/agents/ai-configs/{id}` | `PUT` | Partial update — omit/blank `api_key` to keep the existing stored key unchanged. |
| *(delete)* | `/api/agents/ai-configs/{id}` | `DELETE` | |
| *(verify credentials before saving)* | `/api/agents/ai-configs/test` | `POST` | Sends one minimal chat request with the given (or an existing config's) credentials; returns `{"ok": bool, "message": str}` — the Admin Panel's "Test Connection" button. |
| *(populate a model dropdown)* | `/api/agents/ai-configs/models` | `POST` | Calls the provider's own model-list API; returns `{"models": [...]}`. |

`llm_api_key` (TRD §4.1.3: "Environment variable, never stored in DB") — **documented
deviation, not fixed**: this is a general-purpose, multi-tenant platform where each admin
supplies their own provider credentials (there is no single operator-wide key to source
from an env var), so `api_key` is a real, encrypted-at-rest-by-MongoDB-Atlas column on
`ai_configs`, editable via the CRUD above. What the TRD's underlying concern (a key should
never need to be silently guessed or leak into a repo) already gets: `services/
llm_credentials.py::resolve_api_key` falls back to a provider-specific environment
variable (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GOOGLE_API_KEY`, `GROQ_API_KEY`) whenever
a config's stored key is missing or looks like a placeholder (`is_usable_api_key`) — so an
operator-wide fallback key **is** supported via env vars, just not as the only allowed
source. Flipping the priority (env-first, DB only as an override) or removing DB storage
entirely would break every existing product's already-configured credentials for a
single-tenant assumption this platform doesn't make; left as-is per this document's own
"don't change other functionality" instruction for this pass.

**Question Bank scenarios — full CRUD (net new; the TRD's own §4.8.4 step 6 "Team adds
new scenario to question bank via Admin Panel" had no endpoint to do this with before):**

| TRD §7.2 call | Real endpoint | Method | Notes |
|---|---|---|---|
| `GET /api/v1/question-bank/{product_id}` | `/api/agents/customer-configs/{config_id}/question-bank` | `GET` | `?active_only=true` to filter out disabled scenarios; default returns everything so the Admin Panel's editor can see/toggle inactive rows too. |
| *(add a scenario)* | `/api/agents/customer-configs/{config_id}/question-bank` | `POST` | Body: `trigger_description`, `bot_response`, `action_type` (one of `crm_read_respond`/`crm_action_required`/`escalate_to_team_lead`/`trigger_sales_bot`/`response_only`, TRD §4.8.3 — rejected with `422` otherwise), `order_id_required`, `confidence_threshold_override`, `sort_order`, `active`, `category`, `scenario_number`. |
| *(get one)* | `/api/agents/customer-configs/{config_id}/question-bank/{scenario_id}` | `GET` | |
| *(edit a scenario)* | `/api/agents/customer-configs/{config_id}/question-bank/{scenario_id}` | `PATCH` | Partial update — only send changed fields. |
| *(delete a scenario)* | `/api/agents/customer-configs/{config_id}/question-bank/{scenario_id}` | `DELETE` | |
| *(reset to the 40 shipped defaults)* | `/api/agents/customer-configs/{config_id}/question-bank/reseed-defaults` | `POST` | Idempotent no-op if the product already has any scenario rows — this is how a freshly-created product ("create bot") gets its starting catalog without hand-typing all 40. |

**Conversation history — the TRD's single `GET` plus what "Admin viewing chat" actually needs:**

| TRD §7.2 call | Real endpoint | Method | Notes |
|---|---|---|---|
| *(list conversations, for the Admin Panel's inbox view)* | `/api/chat/conversations` | `GET` | `?skip=&limit=&status_filter=&search=&customer_id=` — `customer_id` is `product_id`. |
| `GET /api/v1/conversation/{conversation_id}` | `/api/chat/conversations/{conversation_id}` | `GET` | Conversation + its messages. |
| *(rolling summary)* | `/api/chat/conversations/{conversation_id}/summary` | `GET` | TRD §5.1's `GET /api/v1/conversation/{client_id}/summary`. |
| *(memory/session state)* | `/api/chat/conversations/{conversation_id}/memory` | `GET` | TRD §5.1's `GET /api/v1/memory/{client_id}` — window size, session-expiry state. |
| *(export a conversation)* | `/api/chat/conversations/{conversation_id}/export` | `GET` | TRD §4.2.3 "full history available for Admin Panel review and export". `?format=csv` (default) downloads a transcript (one row per message: timestamp, sender, role, message_type, language, content, content_english); `?format=json` downloads the same payload as the plain `GET` above, with a `Content-Disposition: attachment` header. |
| *(close a conversation)* | `/api/chat/conversations/{conversation_id}/close` | `POST` | |

**Hand-over — bot ↔ human, both directions:**

| Direction | TRD call | Real endpoint | Notes |
|---|---|---|---|
| Bot → human | *(not an Admin Panel call — the bot detects this itself, §6 below)* | — | Escalation is always bot-triggered (refund/aggression/human-request/unresolved-question/negotiation-exhaustion keywords, `services/escalation_service.py`) or Engine-Room-relayed (§3.1 `POST /escalation/trigger`), never an action the Admin Panel initiates directly today — the TRD's own §7.2 table doesn't list one either, only the reverse direction below. The Admin Panel's role on this side is purely observational: `EscalationEvent` rows are visible via the conversation/message history endpoints above, so "this conversation is currently escalated" is derivable without a dedicated call — a real "human panel proactively takes over" endpoint is a documented open item if Admin Panel ends up needing one (would be a new, genuinely additive `POST /api/bot/mode/force-human` alongside the existing `force-support`, not a change to it). |
| Human → bot ("Hand Over To Bot" button) | `POST /api/v1/conversation/reactivate` | `POST /api/bot/mode/force-support` | Body: `{"conversation_id": "..."}`. Releases every unreleased `EscalationEvent` for that conversation; the bot resumes on the client's very next message with all prior state (task, deadline, negotiation stage, payment progress) intact — nothing is reset. Shared-secret auth (table above), same call Engine Room's own 15-minute auto-release timer uses (§6 below) — Admin Panel's manual button and Engine Room's timer are just two different callers of the identical endpoint. |

---

## 4. Config-Driven Product Model (both modules read the same source of truth)

One row per client product. Bot Engine reads persona/language/escalation-keyword fields;
Engine Room reads pricing/payment/negotiation fields. Whoever's database physically hosts
this table, the other module reads it via API — **do not let both modules maintain their
own copy of product config**, that's exactly the kind of divergence that causes "two months
of rework" the Onboarding Guide warns about. **As-built**: Bot Engine's own slice of this
table is `customer_configs` in the shared MongoDB Atlas cluster (`sales_bot` database,
`app/mongo/documents/customer.py`) — Admin Panel manages it (create/read/update/delete a
product, i.e. "create a bot") via the real HTTP CRUD API in §3.4 above, not direct DB
access, so Admin Panel doesn't need this codebase's own Beanie/Pydantic model shapes or
Mongo driver to integrate.

```
product
├── persona: { agent_name, role, business_name, tone, response_style, ai_identity_script,
│              out_of_context_message, emoji_enabled }
├── language: { default, auto_detect }
├── mimicry: { typing_delay_enabled, typing_speed_min_ms, typing_speed_max_ms,
│              response_delay_min_ms, response_delay_max_ms, chunk_size }
├── memory: { memory_window_n, session_timeout_hours }
├── mode_switching: { support_keywords[], escalation_keywords[] }
├── question_bank: { question_bank_confidence_threshold }
├── pricing: { currency, vat_percent, transaction_fee_percent, pricing_table_ref }
├── negotiation: { discount_validity_hours, fifty_fifty_enabled, priority_detection_enabled }
├── payments: { meezan_enabled, stripe_enabled, method_order }
├── channels: { whatsapp_enabled, app_enabled, web_chat_enabled, instagram_enabled }
├── escalation: { keywords[], notification_contacts[], handover_message, auto_release_minutes }
├── automation: { new_sale_sequence_id, recurring_sale_sequence_id, proactive_outreach_templates }
└── feature_flags: { voice, file_reading, arabic_pack, support_bot, web_chat, advanced_analytics,
                     ab_testing, white_label, byok_ai, gdpr_pack }
```

**TRD §4.1.1 persona field name → this schema's actual field name** (the TRD table and this
diagram used different names for the same setting; the persona logic and every value below
already exist and are fully Admin-Panel-editable via §3.4/§8's `CustomerConfig` CRUD —
this is a naming map, not a functional gap, except `role`, which was genuinely missing and
has now been added as its own field rather than folded into `tone`):

| TRD §4.1.1 field | This schema's field | Note |
|---|---|---|
| `agent_name` | `agent_name` | same name |
| `role` | `role` | added by this pass — was missing entirely; kept distinct from `tone`/`response_style` |
| `business_name` | `business_name` | same name |
| `tone` | `tone` | same name |
| `response_style` | `response_style` | same name |
| `language` | `language_default` (+ `language_auto_detect`) | TRD's one field covers both "default language" and "auto-detect"; this schema already split them into two, more precise, booleans/strings |
| `emoji_enabled` | `emoji_enabled` | same name |
| `identity_script` | `ai_identity_script` | renamed during Phase 1 (predates this audit) — kept as documented deviation, see CLAUDE.md, since renaming now would touch every phase's already-tested prompt-building code for a naming-only change |
| `out_of_context_redirect` | `out_of_context_message` | same reasoning as `ai_identity_script` above |

---

## 5. Multi-Product Isolation Rule

Every table (collection, on Bot Engine's Mongo side) in both modules must carry
`product_id`. Every query must filter by it.
No code path may read or write a row belonging to a different `product_id`. This is
tested explicitly in the Integration Testing Suite (Onboarding Guide, Standard #11) —
build a test from day one that creates two products and asserts neither can see the
other's conversations, orders, or pricing.

---

## 6. Escalation / Hand-Over Sequence (both modules involved)

1. Bot Engine detects trigger (refund keyword, abuse, unresolved question, explicit "human" request)
2. Bot Engine sends holding message to client, then calls `POST /escalation/trigger` on Engine Room
3. Engine Room writes to CRM: conversation flagged "Agent Handling," starts 15-minute timer, notifies configured contacts
4. Bot Engine goes silent for that conversation
5a. Human clicks "Hand Over To Bot" in CRM → CRM (via Engine Room's CRM bridge, or a CRM-side webhook into Engine Room) calls `POST /escalation/release` → Bot Engine reactivates
5b. OR 15 minutes elapse with no human activity → Engine Room auto-releases → same reactivation call

---

## 7. What "Integration" Actually Means at Week 11 (per Onboarding Guide timeline)

For your two-person team specifically, integration is:
1. Both of you point at the same mock server until both modules individually pass their tests against it
2. Swap the mock server URL for each other's real deployed URL
3. Run the shared Question Bank scenarios end-to-end (Question Bank v2, all 40 scenarios) against both modules together
4. Run the shared Sales Script negotiation flow (13 stages) end-to-end against both modules together — Bot Engine's side of this hook (`services/negotiation_service.py`: objection detection incl. the "reduce/lower/decrease" phrasing family, budget extraction for stages 11-13, `/negotiation/advance` relay, stage persistence) is built and tested against the mock as of Phase 9 plus the live-issue follow-up above; all 13 stages (including the budget-based 11→12/13 branch) have now been walked end-to-end against `scripts/run_mock_engine_room_full.py`'s realistic pricing + full 13-stage negotiation mock (see `CLAUDE.md`), but the script content itself still lives entirely in Engine Room and hasn't been exercised against a real deployment yet
5. Confirm multi-product isolation with two test products
6. Sign off against the Phase 1 Go-Live Checklist (Onboarding Guide §22) for the pieces that are yours (CRM integration, order creation, instalments, escalation, language detection) — Admin Panel / final business sign-off is not your responsibility

---

## 8. Admin Panel — Complete API Reference (clean summary)

Everything Module 3 (Admin Panel) needs to build its UI against, in one place. This is a
summary index of §3.4 above — same endpoints, no new routes — reorganized into short,
scannable tables grouped by the TRD §7.2 feature area they implement. Base URL is this
module's own deployed host; there is no separate "Admin API" server.

### 8.1 Authentication

| Auth | Header | Used by |
|---|---|---|
| JWT | `Authorization: Bearer <token>` — obtained via `POST /api/auth/login` (`{"username","password"}` → `{"access_token","token_type","user"}`) | Every table below except "Hand-Over: Human → Bot" |
| Shared internal secret | `Authorization: Bearer <ENGINE_ROOM_API_KEY>` | "Hand-Over: Human → Bot" only — same env var Engine Room's own §3.2 calls use |

### 8.2 Product / Bot — create, list, edit, delete

| Action | Endpoint | Method |
|---|---|---|
| Create a new product ("create bot") | `/api/agents/customer-configs` | `POST` |
| List all products (product picker) | `/api/agents/customer-configs` | `GET` |
| Get one product | `/api/agents/customer-configs/{config_id}` | `GET` |
| Edit a product (partial update) | `/api/agents/customer-configs/{config_id}` | `PUT` |
| Delete a product | `/api/agents/customer-configs/{config_id}` | `DELETE` |
| Enable/disable a bot | same `PUT` above, body `{"enabled": false}` | `PUT` |

**Request/response body field groups** (all on the one `CustomerConfig` resource above —
see §4's field-mapping table for the TRD §4.1.1 persona name mapping):

| Group | Fields |
|---|---|
| Identity / persona (TRD §4.1.1) | `name`, `agent_name`, `role`, `business_name`, `tone`, `response_style`, `ai_identity_script`, `out_of_context_message`, `emoji_enabled` |
| Language (TRD §4.6) | `language_default`, `language_auto_detect` |
| LLM link (TRD §4.1.3) | `ai_config_id` — points at an `/api/agents/ai-configs` row, §8.3 below |
| Memory (TRD §4.2) | `memory_window_n` (default 20), `session_timeout_hours` (default 24) |
| Human mimicry (TRD §4.3) | `typing_delay_enabled`, `typing_speed_min_ms` (default 20), `typing_speed_max_ms` (default 80), `response_delay_min_ms` (default 500), `response_delay_max_ms` (default 3000), `chunk_size` (default 1000) |
| Mode switching (TRD §4.7) | `support_keywords[]` |
| Question Bank (TRD §4.8) | `question_bank_confidence_threshold` (default 0.5) |
| Escalation / hand-off (TRD §4.9, §9) | `escalation_keywords[]`, `escalation_handover_message`, `escalate_on_unpriceable_quote` |
| Payment / sales flow | `urgent_deadline_hours` (opt-in: when set, a confirmed deadline within this many hours forces full upfront payment instead of offering instalments; `null`/omitted = feature off) |
| Voice / file reading (TRD §4.4, §4.5) | `feature_voice_enabled`, `feature_file_reading_enabled` |
| Pricing/session extras | `price_validity_hours`, `debounce_window_seconds`, `grade_failure_threshold`, `grade_low_threshold` |
| Widget/base | `short_code`, `welcome_message`, `offline_message`, `theme`, `domains`, `position`, `widget_session_ttl_hours` |
| Engine Room link | `engine_room_bot_id` — the id of the native Engine Room Bot this product is linked to, sent by Engine Room's Persona tab on create/update. Echoed back on every read. Optional; `null` means "not linked", and every outbound Engine Room call then omits `?bot_id=` and gets tenant-wide behaviour (§3.1) |

### 8.3 LLM Configuration (TRD §4.1.3)

| Action | Endpoint | Method |
|---|---|---|
| Create | `/api/agents/ai-configs` | `POST` |
| List | `/api/agents/ai-configs` | `GET` |
| Get one | `/api/agents/ai-configs/{id}` | `GET` |
| Edit | `/api/agents/ai-configs/{id}` | `PUT` |
| Delete | `/api/agents/ai-configs/{id}` | `DELETE` |
| Test connection | `/api/agents/ai-configs/test` | `POST` |
| Fetch model list | `/api/agents/ai-configs/models` | `POST` |

Fields: `provider` (`openai`\|`anthropic`\|`google`\|`litellm`\|`groq`\|`ollama`\|`deepseek`\|
`openai-compatible`), `model`, `api_key`, `api_base`, `system_prompt`, `temperature`
(0.0–1.0), `max_tokens`, `is_default`. See §3.4's "LLM configuration" table above for the
`api_key`-storage deviation note (env-var fallback exists, DB storage is not disabled).

### 8.4 Question Bank (TRD §4.8)

| Action | Endpoint | Method |
|---|---|---|
| List scenarios (`?active_only=true` to filter) | `/api/agents/customer-configs/{config_id}/question-bank` | `GET` |
| Add a scenario | `/api/agents/customer-configs/{config_id}/question-bank` | `POST` |
| Get one scenario | `/api/agents/customer-configs/{config_id}/question-bank/{scenario_id}` | `GET` |
| Edit a scenario (partial update) | `/api/agents/customer-configs/{config_id}/question-bank/{scenario_id}` | `PATCH` |
| Delete a scenario | `/api/agents/customer-configs/{config_id}/question-bank/{scenario_id}` | `DELETE` |
| Reset to the 40 shipped defaults | `/api/agents/customer-configs/{config_id}/question-bank/reseed-defaults` | `POST` |

Fields: `scenario_number`, `category`, `trigger_description`, `bot_response`, `action_type`
(one of `crm_read_respond` \| `crm_action_required` \| `escalate_to_team_lead` \|
`trigger_sales_bot` \| `response_only` — TRD §4.8.3; a `422` rejects anything else),
`order_id_required`, `confidence_threshold_override`, `sort_order`, `active`.

### 8.5 Conversation History, Summary, Memory, Export (TRD §4.2, §5.1)

| Action | Endpoint | Method |
|---|---|---|
| List conversations (inbox view, `?skip=&limit=&status_filter=&search=&customer_id=`) | `/api/chat/conversations` | `GET` |
| Get one conversation + all its messages | `/api/chat/conversations/{conversation_id}` | `GET` |
| Get rolling summary | `/api/chat/conversations/{conversation_id}/summary` | `GET` |
| Get memory/session state | `/api/chat/conversations/{conversation_id}/memory` | `GET` |
| Export a conversation (`?format=csv`\|`json`) | `/api/chat/conversations/{conversation_id}/export` | `GET` |
| Close a conversation | `/api/chat/conversations/{conversation_id}/close` | `POST` |
| Aggregate stats (total/active/closed) | `/api/chat/conversations/stats` | `GET` |

**Per-conversation review fields** (TRD §4.10 "Conversation Review"): `client_id`,
`product_id`, `mode` (sales/support, evaluated per-message, this is a display cache),
`order_id`, `started_at`/`last_activity_at`, `session_timeout`, `status`/`is_active`,
`confirmed_deadline` (client's original wording) + `confirmed_deadline_iso` (canonical
`YYYY-MM-DD`), and `client_facts` (soft facts the client volunteered — name, location,
preferences). Each
message additionally carries `language` (detected), `message_type`
(text/voice/file/image), `sender`, `content` (always-English backend record) and
`content_english` (a literal mirror of `content`, kept for TRD §4.2.4 schema-name parity).

### 8.6 Hand-Over — Bot ↔ Human (TRD §4.9, §9, §7.2)

| Direction | Endpoint | Method | Notes |
|---|---|---|---|
| Bot → Human (escalate) | *(not an Admin Panel call — bot-triggered or Engine-Room-relayed; visible via §8.5's conversation/message endpoints once it happens)* | — | Reasons: refund/cancellation keyword, aggression, explicit human request, unresolved Question Bank query, negotiation exhaustion, renegotiation after agreement, 3x unclassifiable reply, AI model unavailable |
| Human → Bot ("Hand Over To Bot" button) | `/api/bot/mode/force-support` | `POST` | Body `{"conversation_id": "..."}`; shared-secret auth (§8.1); releases every unreleased escalation and resumes the bot with all prior state intact (task, deadline, negotiation stage, payment progress — nothing is reset) |

### 8.7 Mode Switching & Escalation Keywords (TRD §4.7, §9 Platform Standard #8)

Not separate endpoints — both are plain fields on the Product resource (§8.2), read fresh
on every inbound message (never cached/locked for a conversation, per TRD §4.7.2):

| Field | Purpose | Default keywords if left unset |
|---|---|---|
| `support_keywords[]` | Words/phrases that route a message into Support mode | feedback, revision, marks, grade, delivery, file, issue, complaint, problem, submitted, resubmission, refund, cancel (`app/services/mode_detector.py::DEFAULT_SUPPORT_KEYWORDS`) |
| `escalation_keywords[]` | Extra words/phrases that trigger a hand-off to a human, **additive** to the built-in refund/aggression/human-request triggers, not a replacement | (none — built-in triggers always apply regardless of this field) |

### 8.8 Not Yet Built — Flagged, Not Guessed At

| Item | Status |
|---|---|
| `POST /api/bot/mode/force-human` (Admin-Panel-initiated proactive bot→human takeover) | No TRD/architecture section asks for this today; every escalation in this codebase is bot-detected or Engine-Room-relayed. Would be additive and symmetric to `force-support` if Admin Panel ends up needing it — not built speculatively. |
| Cascade-delete of a product's Question Bank scenarios (and conversations/messages/escalation events) on `DELETE /api/agents/customer-configs/{id}` | Deleting a product currently leaves orphaned rows scoped to the now-nonexistent `product_id` — a real gap, flagged in CLAUDE.md, not fixed here since it wasn't part of this pass's scope. |
| `provider: "litellm"` routing | Now resolves via the same OpenAI-compatible client as `openai-compatible` (point `api_base` at your LiteLLM proxy) — closes the TRD §4.1.3 naming gap with a one-line addition, not a new LiteLLM SDK integration. |
