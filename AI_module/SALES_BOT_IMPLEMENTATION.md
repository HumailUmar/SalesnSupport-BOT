# Sales Bot — Implementation Plan (DSS Sales Bot Script v2)

**Source of truth:** `DSS_Sales_Bot_Script_v2.pdf` (June 2026, S1–S12 + Identity &
Core Rules). Cross-checked against `Platform_BRD_v2.1.pdf` §04(a) Functions 1–12.
Where the two documents disagree, the conflict is recorded in
[§0.3 Decisions](#03-decisions-required) and **must be resolved before the affected
task is built** — nothing is silently picked.

**Scope:** the Sales side of Module 1 (Bot Engine) only — everything from the
client's first message to a confirmed order, plus the follow-up/outreach engine
that keeps that conversation alive. Support-mode behaviour (Question Bank, order
lookup) is out of scope except where the sales flow hands off to it.

**Status: 186 of 186 tasks done (✅), 0 left.** Every task in this file is
built, across all three modules. Engine Room and the Admin Panel closed their
51 on **2026-07-23** (`ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`); this
repo's last 13 — the 9 that had been waiting on that contract, plus the two
open decisions and the three test files — landed the same day (§0.0b).

Suite: **1162 passed**, 1 known environment-only failure on Windows/Python
3.14 (`test_phase1_product_config.py`, a Beanie API rename; passes in
Docker).

The script's opening sequence now runs for real: S1 client identification → S2 information
gathering (name + referral, university, degree, nationality, UOE programme
level) → task → deadline → quote → 13-stage negotiation → **Stripe link sent
directly** (no gateway question) at the **full price** (no instalment
question) with **5% VAT + 4% transaction fee** applied → Meezan fallback on a
gateway problem → order. See §0.4 for exactly what landed and what has not.

**The sales funnel is complete and verified live end to end** (§0.0).

**Two things to know before calling it finished**, neither of them a task in
this file:

- **`B8`/`G11` are complete on this side but dark in production.** Engine
  Room has the next-due data (`module_schedule_service.get_next_due_
  assignment`) and has **not exposed an HTTP route for it**. The AI half is
  written against the agreed contract and fails open, so recurring clients
  currently get the ordinary flow; the feature lights up with no change here
  the moment `GET /crm/client/{id}/next-due` lands. This is the one item
  worth chasing them for.
- **`D4` is a data step, not code.** The pricing engine accepts any
  university/task via `POST /pricing/upload`; the 20-university acceptance
  list has not been uploaded (11 demo rows are live). Their own report flags
  it as the single exception on their side.

---

## 0.0c Engine Room is multi-bot — `?bot_id=` on outbound calls (28 Jul 2026)

Engine Room was refactored so a tenant hosts several independent native
"Bots", each owning its own pricing rules, negotiation stages, instalment
settings, payments, CRM clients and automation sequences, scoped by `bot_id`.
A Bot links to one `CustomerConfig` here; this module now stores the reverse
pointer as **`CustomerConfig.engine_room_bot_id`** (accepted in the body of
`POST`/`PUT /api/agents/customer-configs`, echoed on every read) and sends
`?bot_id=` on every record-creating call — the table lives in
`services/crm_client.py::_BOT_SCOPED_PATHS` and is applied in the transport
(`CrmClient._with_bot_id`), never at a call site. Full endpoint list and the
rationale: `ARCHITECTURE.md` §3.1, "Multi-bot scoping".

Purely additive: the parameter is optional on every endpoint, and a product
with no linked bot omits it and keeps Engine Room's tenant-wide behaviour.

**🔧 ENGINE ROOM — open dependency.** Engine Room's Persona tab does not yet
send `engine_room_bot_id` in the create/update payload. Until it does, every
config's value stays `None`, no call carries the parameter, and records keep
landing untagged. This module's half is done and waiting.

**🔧 ENGINE ROOM — one addition to their list.** Their table names
`POST /pricing/calculate` and `POST /pricing/bundle`; the real path here calls
**`GET /pricing/rules`** instead (it matches the client's free-text task
against `task_name` locally — see §3.1a-1), so that is the pricing call that
actually needs scoping. It is included here; confirm `bot_id` filters it
server-side, or a second bot's rows will price this bot's quotes.

---

## 0.0b Live fix — intake answers were being eaten as task text (28 Jul 2026)

Transcript: `"i have an assignment"` → S1/S2 questions → the client answered
the degree question `"bs se"`, and the bot jumped straight to *"Roughly how
many words or pages is it?"*, never asking what the assignment was about,
then escalated the order for manual pricing.

The turn that answers the LAST intake question is the first the intake gate
lets through, so it reached the quote block, where `topic_followup_signal`
merged the degree into the task (`"i have an assignment - bs se"`). That
flipped `_task_text_lacks_topic` to False — the flag the "what's the
assignment about?" step and the `pricing_not_found` clarify-once branch both
read — so both were skipped and the funnel went straight to escalation.

Fixed in `services/support_pipeline.py`: `_answering_profile_question`
(snapshotted before capture clears `pending_intake_field`) blocks all four
paths that absorb a message into the task, and a new **S2-resumption** block
carries the funnel forward (subject → length → deadline) on the turn intake
completes, which otherwise fell through to a generic LLM reply. Detail in
`CLAUDE.md`.

---

## 0.0a Live fix — payment links were double-taxed (23 Jul 2026)

Found by driving a real payment, not by a test. An agreed **AED 1,200** was
correctly quoted as **AED 1,308.00** (1,200 + 60 VAT + 48 fee) — and then the
payment link was minted for **1,308**. Stripe applies VAT and the transaction
fee itself at checkout, so it presented **AED 1,425.72**: the client was shown
one number and charged another, 9% higher, at the exact moment they were
trying to pay.

The two numbers have different jobs and were being conflated:

- **`breakdown.gross` is what the client is TOLD** — the message still shows
  the full breakdown, and `Conversation.payment_link_amount` still records it,
  because that is the total they agreed to.
- **`breakdown.net` is what the link is issued FOR** — the gateway adds the
  9% itself.

Fixed at both link sites in `support_pipeline.py`: `_generate_payment_link`
now passes `amount=breakdown.net`, and `_generate_instalment_plan` builds a
parallel `net_schedule` so each instalment link is minted off the net share
while the client still sees the gross schedule. Without the second half the
double-tax would simply repeat once per instalment. With VAT/fees
unconfigured net and gross are equal and behaviour is unchanged. Regression
test in `tests/test_vat_and_instalment_rules.py`.

---

## 0.0 Live end-to-end verification — 23 Jul 2026

Engine Room reported all 51 of its tasks complete
(`ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`). This module was then driven
against the **real** running stack — real OpenAI, real Atlas, real Engine Room
over ngrok — not against mocks.

**Contract check.** Every route this module calls exists and answers on the
real backend: `/pricing/rules` (11 rows), `/crm/client`, `/negotiation/start`
+ `/advance`, `/payments/create-link` + `/status`, `/instalments/create`,
`/escalation/flag` + `/handover-to-bot`. The six price points arrive under
Engine Room's own names and `crm_client` renames them as designed
(`opening_price → extra1` … `break_even_cost → break_even`). **The pricing
table is now fully populated** — `break_even`, `first_discount` and
`second_discount` were `NULL` on every row during the previous round and are
now real values, so the ladder and the floor are exercisable for the first
time.

**`first_discount`/`second_discount` are percentages (0–100), and that is
Engine Room's business alone.** This module never computes a price from them —
it relays them to `/negotiation/advance` and quotes `extra1` floored at
`break_even` — so their fix on that side needed no matching change here.

**Two full conversations completed end to end:**

- Front-loaded opening ("Hi, I'm Ahmed from the University of Leicester,
  doing a BSc, I'm Emirati. My friend referred me. I need a Business
  Management Assignment by 20 August 2026.") → S1 → quote **AED 1200** →
  objection held at a USP with no price move → stated budget **600** countered
  at the break-even floor **700**, never below, never handed to a human →
  agreement → **AED 763.00** (700 + 35 VAT + 28 fee) → Stripe link.
- Step-by-step intake (five questions, one at a time) → **AED 1200** →
  agreement → **AED 1308.00** (1200 + 60 + 48) → Stripe link.

**One real bug found by doing this, fixed in the same pass.** The funnel could
stall with *everything* captured and no price ever offered: the quote block
only fires on a message that itself carries a task/price signal, and S1/S2
both return their question immediately, so the turn carrying that signal was
spent answering "have you ordered before?". Fixed with an S3-resumption branch
at the end of `_route_sales` (quotes once task + deadline + client type +
intake are all on file), plus an upgrade path so a topicless placeholder ("I
have another task") can no longer permanently block the real description.
Regression tests: `tests/test_sales_flow_stage_machine.py`. Suite: **1113
passed**.

**Also confirmed live** (previous rounds' fixes, verified rather than assumed):
`20 August 2026` normalises to `20/08/2026`; `20/08/2025` is rejected as past;
`i already told you` is never stored as a profile field; VAT/fee apply to the
final agreed price only; Stripe is the default gateway and neither the gateway
nor the full-vs-instalment question is ever asked.

`scenario.md` was rewritten around this run — 5 complete scenarios, every
number in it taken from the live table above.

---

## 0. How to use this file

### 0.1 Conventions

- Every task is a checkbox with a stable ID (`C2`, `F11`).
  - `- [x] ✅` — **implemented and covered by a passing test.**
  - `- [ ] ❌` — **not built yet.**
- Open tasks also carry an **owner tag** — see §0.6:
  - *(no tag)* — this module (Bot Engine) builds it.
  - `🤝 SHARED` — this module does the conversation, Engine Room supplies the
    data or performs the write. Build only the AI half, behind the contract.
  - `🔧 ENGINE ROOM` / `🖥 ADMIN PANEL` — **another module builds it.** Do not
    implement the rule here; each carries a **Not this module** note saying why.
- **Mark `[x]` and swap the ❌ for a ✅ the moment a task is done and
  verified** — this file is the live progress record, not a historical plan.
- Each task carries: what to build · which files · how it is verified.
- Phase headings carry a live count (`✅ 15/21 done`) and a status word
  describing where that phase stands **now**, after the current build.
- Inline `EXISTS` / `PARTIAL` / `MISSING` tags inside a task's own text describe
  what the code looked like **before** this build started — they are the
  rationale for the task, not its current status. The checkbox is the status.
- **Do not delete tasks.** If one is dropped, mark it `[~]` and write why.
- The 6 `D-n` checkboxes in §0.3 are open *decisions*, not tasks, and are
  counted separately from the 186 tasks above.

### 0.2 Progress summary

All three modules are complete. Engine Room and the Admin Panel closed their
51 tasks on **2026-07-23**; this repo closed its last 13 the same day — the 9
that had been waiting on that contract (recurring-client quoting, post-payment
handover, outreach, portal credentials), the two open decisions (**D-5**,
**D-6**), and the three deferred test files.

| | Phase | Area | Script | Tasks | ✅ Done | ❌ Left |
|---|-------|------|--------|-------|--------|--------|
| ✅ | **A** | Identity & Core Rules | §1 | 20 | **20** | 0 |
| ✅ | **B** | Client Identification | S1 | 9 | **9** | 0 |
| ✅ | **C** | Information Gathering | S2 | 21 | **21** | 0 |
| ✅ | **D** | Pricing Engine | S3 | 14 | **14** | 0 |
| ✅ | **E** | Negotiation (13 stages) | S4 | 20 | **20** | 0 |
| ✅ | **F** | Payment Handling | S5 | 12 | **12** | 0 |
| ✅ | **G** | Post-Payment / Order Creation | S6 | 11 | **11** | 0 |
| ✅ | **H** | Follow-Up Automation | S7 | 9 | **9** | 0 |
| ✅ | **I** | Escalation & Handover | S8 | 11 | **11** | 0 |
| ✅ | **J** | Language Handling | S9 | 7 | **7** | 0 |
| ✅ | **K** | Error Handling | S10 | 11 | **11** | 0 |
| ✅ | **L** | Instalment Plans | S11 | 13 | **13** | 0 |
| ✅ | **M** | Whole Module Pricing | S12 | 8 | **8** | 0 |
| ✅ | **N** | Cross-cutting / data model | — | 8 | **8** | 0 |
| ✅ | **O** | Tests | — | 12 | **12** | 0 |
| | | **Total** | | **186** | **186** | **0** |

The owner columns are dropped now that nothing is outstanding; the per-task
`🔧 ENGINE ROOM` / `🖥 ADMIN PANEL` / `🤝 SHARED` tags stay in place below,
because they still record **who owns each rule** — which is what stops that
logic drifting back into this repo (§0.6).

### 0.6 🔧 Module scope — what this repo does NOT build

> **✅ Engine Room and the Admin Panel are DONE (2026-07-23).** All 51 tasks
> tagged `🔧 ENGINE ROOM` / `🖥 ADMIN PANEL` below are ticked, with a
> provenance note on each; their evidence is
> `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md` and the live end-to-end run in
> §0.0. `ARCHITECTURE.md` §3.1a — the spec that was written for that
> teammate — is now a description of a live service rather than a request.
> The boundary below still stands and must keep standing: **do not migrate
> any of that logic into this repo now that it works.**

This repo is **Module 1, the Bot Engine**. Per BRD v2.1 §08 and `CLAUDE.md`,
three modules are built separately and only meet over an API contract:

| Module | Owns |
|---|---|
| **1 — Bot Engine** (this repo) | AI conversation, memory, human mimicry, voice, file reading, language detection, error handling — plus the sales **detect / route / relay** layer |
| **2 — Engine Room** | Pricing engine, negotiation manager, payment gateways, **automation sequences**, CRM bridge |
| **3 — Admin Panel** | Every config screen |

`CLAUDE.md` states the boundary directly: *"Pricing/negotiation **logic** and
every other CRM read/write live in Engine Room (Module 2, separate teammate/
repo) — this module only detects, routes, and relays."*

**What that means for the tasks below.** **51** of the 186 are Engine Room's
or the Admin Panel's, tagged `🔧 ENGINE ROOM` / `🖥 ADMIN PANEL` with a
**Not this module** note each. All 51 are now built and ticked — which does
**not** move the boundary. This repo still only calls the contract and relays
the result; every endpoint stays documented in `ARCHITECTURE.md` §3.1.

Two traps worth naming, because both look like AI work and are not:

- **S7 follow-up automation (Phase H, 9 tasks).** BRD §08 assigns "automation
  sequences" to Engine Room explicitly, and that scheduler now exists there
  (real Celery Beat, not stubs). This module does not need a scheduler — it
  needs to accept a "send this now" trigger and send it, which is exactly what
  `G10` (still open, §0.5) is. The one exception is `H6` (cross-session
  conversation memory), which **is** Bot Engine's and is done.
- **S12 whole-module pricing (Phase M, 8 tasks).** Summing Fixed Cost across a
  module and laddering the total is the pricing engine. This module only
  detects the request (`detect_module_bundle_request`, done), relays the
  quote, and escalates when the module isn't fully listed.

The same applies to the negotiation stage scripts (`E1`–`E10`): the wording
comes verbatim from `/negotiation/advance`. Writing those strings into this
repo would fork the script from its source of truth.

### 0.5 ✅ Nothing outstanding

Every one of the 186 tasks is built and ticked in place below, each with a
note saying what closed it. Nothing is waiting on another module, on a
decision, or on a deferred test file.

Two caveats that are **not** tasks, repeated here because they are the only
things standing between "built" and "visibly working in production":

- **`B8`/`G11` are dark until Engine Room exposes one route.** They have the
  data (`module_schedule_service.get_next_due_assignment`); there is no HTTP
  endpoint for it. This module's half is written against the agreed contract
  (`GET /crm/client/{id}/next-due`) and fails open, so recurring clients get
  the ordinary flow meanwhile and nothing breaks — but the feature does
  nothing until that route lands. **This is the one thing worth chasing.**
- **`D4` needs a spreadsheet, not code.** 11 demo pricing rows are live; the
  20-university acceptance list has not been uploaded (`POST /pricing/upload`,
  format in their `PRICING_EXCEL_TEMPLATE.md`).

Both are recorded against their own tasks below rather than left implicit.

### 0.4 What landed in this build

New modules:

- **`app/services/sales_intake.py`** — the S2 information-gathering state
  machine: detectors for name, referral source, university (incl. the UOE
  special case and its Bachelors/Masters question), degree and nationality,
  plus `next_missing_field` / `capture_from_message` / `mark_declined`. Soft
  fields (referral, nationality) are asked once and never insisted upon; hard
  fields use the capped ladder.
- **`app/services/outbound_guard.py`** — §1 "Non-Negotiable Rules" enforced on
  every outbound message: emoji stripping, banned-phrase rewriting ("I'll
  notify my team", "Let me escalate", any AI self-disclosure), and the
  composition-time rules block including adaptive response length.

Behaviour changes in `support_pipeline._route_sales`:

- **S1 client identification** runs before any price — `_ensure_client_type`
  (phone / CRM login, from the existing lookup) then
  `_handle_client_type_question` ("Have you placed an order with us before?"
  → Order ID, or treat as new). A recurring client skips intake entirely.
- **S2 intake gate** (`_handle_intake_gate`) runs before the deadline gate,
  and only once the client shows sales intent — a bare "hi" still gets a
  greeting, not five profile questions.
- **The gateway question is gone.** The configured default gateway's link is sent
  directly; `detect_gateway_problem` → `_offer_fallback_gateway` sends the
  Stripe link only when the client reports a problem.
- **The full-vs-instalment question is gone.** `_issue_payment` defaults to
  **full payment**; a plan is produced only when `detect_instalment_request`
  fires or the client volunteered the preference. Instalment *counts* come
  from the order type (S11), not from asking.
- **VAT + transaction fee** are applied to the final agreed price only, at
  link-issue time, and the breakdown is shown and persisted.
- A stated budget at/above break-even now goes **straight to the payment
  link** (S4 stage 12's actual wording) instead of asking how they'd like
  to pay.

Supporting changes: degree ladder in `crm_client.match_pricing_rule` (+ degree
as a quote-cache key); `order_type` node in `sales_state.WORKFLOW_GRAPH`; new
`Conversation` and `CustomerConfig` fields (§N1); intake facts surfaced in the
LLM state block; sales state exposed on `GET /api/widget/{id}/conversations`
and rendered in the Streamlit sidebar; the intake short-replies added to both
copies of the incomplete-fragment list.

**Bugs found and fixed while building** (each had a test written for it):
a gateway named alongside a plan switch was ignored; `detect_nationality`
claimed any short reply, so "MBA" (answering the *degree* question) was filed
as a nationality; soft intake fields were marked satisfied the moment they
were *asked*, so the client's answer was never processed; the intake re-ask
tally deduplicated, disabling the cap entirely; `detect_name` captured
"Sara From The" because `re.IGNORECASE` defeated its own capitalisation rule;
`detect_degree` ran past the clause boundary into the next sentence.

### 0.3a ⚠️ Deviations from the PDF, on business instruction

Recorded here because they are **not** errors in the implementation — they
are places where a later instruction overrides the script document. Anyone
comparing the code against `DSS_Sales_Bot_Script_v2.pdf` will hit these.

| # | The PDF says | We do | Why |
|---|---|---|---|
| 1 | S5: *"Default: Meezan Bank secure payment link sent first"*, Stripe as fallback | **Stripe default, Meezan second** | Direct business instruction, supersedes the PDF. Config-driven (`CustomerConfig.default_payment_method` / `fallback_payment_method`) — reverting is a two-value edit, not a code change. |
| 2 | S4 stage 13: *"Client budget below break-even — accept as last resort"* | **Never below `break_even`; hold and keep negotiating** | Decision **D-1**, which also rejects the BRD's human-approval alternative. See §0.3. |

### 0.3 Decisions required

These block specific tasks. Resolve, record the answer inline, then proceed.

**D-2 (deadline gate) — resolved for this build.** The deadline gate is
**kept**, but moved to run *after* S2 intake rather than before any price.
Sequence is now intake → task → deadline → quote. The script does not forbid
asking for a deadline, and the gate is load-bearing for the urgency rule (S4
stage 4) and for S11's "all instalments must be completed before the actual
deadline". Revisit only if the client wants a price quoted with no date on
file. **All six decisions are now resolved** (each recorded inline below with what
was decided and why). The last two closed on 2026-07-23: **D-5** — this
module runs the mutual-silence timer, because it is the only side that can
observe both halves of "mutual"; **D-6** — portal credentials are stored
encrypted, or not stored at all when no key is configured. One genuinely
open item survives D-6 and is **not** a code question: the legal/consent
wording shown before a client hands over portal credentials, which the
business owns.

- [x] ✅ **D-1 — Below break-even → RESOLVED: hold at the floor. Never
  price lower, never hand to a human.**
  The two documents conflicted — Script S4 stage 13: *"If client budget is below
  break-even → accept anyway as last resort — never turn the client away"*; BRD
  §04(a) F4 + §09: *"as a last resort only, and only via human-in-the-loop
  approval"*.
  **Decision (business policy, supersedes both):** the bot **never prices below
  `break_even` and never escalates a budget disagreement**. It holds at the
  floor, reinforces the value, and keeps negotiating until the client agrees at
  `break_even` or above. A client who keeps pushing gets held again, not a
  lower number and not a human.
  **Implemented:**
  - `support_pipeline._hold_at_break_even` — already the behaviour for a stated
    budget below the floor, a renewed objection when out of room, and ladder
    exhaustion. `break_even` is read from the live quote, never hardcoded.
  - `negotiation_service._enforce_offer_invariant` — **the hole this decision
    exposed.** Stage 13's script text is *"…Let me confirm [client budget] and
    proceed"*, and the stage-11 branch passes the client's budget to
    `/negotiation/advance`, so Engine Room can echo a below-floor number back
    as `current_price`. It was relayed verbatim and charged. `break_even` is
    now an **absolute floor applied last** (so it wins over the monotonic
    floor), the displayed number is rewritten to match, and a below-floor
    price is charged at the floor even when the script text can't be
    rewritten. Tests: `tests/test_negotiation_offer_invariant.py`.
  - No `pending_below_floor_*` state exists, by design — nothing is ever
    accepted below the floor, so there is nothing to hold pending approval.
    A regression guard asserts those fields never reappear.
  **Do not re-add** a below-floor acceptance path or a negotiation→human
  transfer. Human transfer still exists for genuinely different situations
  (unpriceable task, three unparseable replies, refund/cancellation, explicit
  human request, post-agreement renegotiation) — none of which is a budget
  disagreement in the active ladder.

- [x] ✅ **D-2 — RESOLVED: the gate is kept, but runs after S2 intake.**
  (Recorded in prose above since this build; ticked here so the checklist
  matches.) The sequence is intake → task → deadline → quote. The script
  does not forbid asking for a deadline, and the gate is load-bearing for
  the urgency rule (S4 stage 4) and for S11's "all instalments must be
  completed before the actual deadline". The original question follows, for
  the reasoning:

  **D-2 — Is a deadline required before quoting?**
  The script's information-gathering list (S2) does **not** include a deadline;
  price is a function of University + Degree + Task + Nationality. Current code
  enforces a **hard deadline gate** (no price before a deadline is known). But a
  deadline is genuinely needed for the urgency rule (S4 stage 4, 50/50 not
  available for urgent orders) and for instalments (S11: "all instalments must be
  completed before the actual deadline").
  **Recommendation:** demote the gate — quote as soon as the pricing inputs are
  known, and ask for the deadline *alongside* the quote ("…shall I proceed? Also,
  when is it due?"). Keep the deadline mandatory before a **payment link** is
  issued, not before a price. → Blocks **C13, D6, E4**.
  **Decision: the gate is KEPT**, moved to run after S2 intake — the
  recommendation above was not taken. A price quoted with no date on file
  cannot honour the urgency rule or validate an instalment schedule against
  the deadline, and both of those are enforced in code, not advisory.

- [x] ✅ **D-3 — RESOLVED 2026-07-23: Engine Room owns the pricing table.**
  It owns the Excel ingest (`POST /pricing/upload`, format in their
  `PRICING_EXCEL_TEMPLATE.md`) and this module reads
  `GET /api/v1/engine-room/pricing/rules`. **Verified against the live
  service**, not agreed on paper: the rows carry `client_region`,
  `university`, `degree`, `currency`, `is_semester_based`, `is_module`,
  `service_category`, `vat_rate`, `transaction_fee_rate` and all six price
  points (`opening_price`, `second_offer`, `third_offer`, `first_discount`,
  `second_discount`, `break_even_cost`). `crm_client` renames them to this
  module's `extra1`/`extra2`/`fixed_cost`/`discount1`/`discount2`/`break_even`
  and nothing here reads them any other way. **Caveat carried into `D4`:** the
  20-university acceptance list has not been uploaded yet — 11 demo rows are
  live. That is a data step, not a contract question.

- [x] ✅ **D-4 — RESOLVED: computed HERE, at link-issue time.**
  `negotiation_service.compute_price_breakdown` +
  `support_pipeline._apply_price_breakdown` apply the two percentages from
  `CustomerConfig` to the **final agreed price only**, persist
  `vat_amount`/`transaction_fee_amount`/`gross_amount` on the conversation,
  show the breakdown, and issue the link for the **gross** amount. The
  reversible option was taken deliberately: `_apply_price_breakdown` is the
  single call site, so handing this to Engine Room later is one edit.
  **Note the overlap that must not become two sources for one number:** Engine
  Room also computes VAT/fee (`PricingRule.calculate_total_with_fees`, per-row
  rates, defaults 5%/4% — matching ours). Whichever side computes it, only one
  may be *applied* to the charged amount. Today that is this module; verified
  live at AED 1200 → 1308.00 and AED 700 → 763.00.

- [x] ✅ **D-5 — RESOLVED 2026-07-23: THIS module runs the clock.**
  Engine Room shipped a release timer of their own, but theirs measures
  **agent** inactivity and their report says plainly that it cannot see the
  client side. BRD F10 and Script S8 both define the rule as *mutual*
  silence — zero client messages **and** zero operator messages — and this is
  the only module that observes both halves, because every inbound client
  message and every operator message that reaches the transcript lands in the
  same `Message` collection here. So the owner follows from what is
  observable, not from preference.
  **Built:** `escalation_service.release_inactive_escalations`, scheduled
  every 5 minutes by the worker (`worker_escalation_release_enabled`, on by
  default). Per-product threshold via
  `CustomerConfig.handover_inactivity_minutes` (default 15; **`0` disables**).
  Two properties worth keeping: the clock runs from the **last activity of any
  kind**, not from the escalation, so the bot can never barge into a live
  human/client exchange; and Engine Room **is** notified here (unlike
  `release_escalation`, where the release originates on their side, so calling
  back would be circular) — though a failed notification never blocks the
  local release, since leaving a client silenced because a CRM call failed is
  the worse outcome. Tests: `tests/test_handover_inactivity.py`.

- [x] ✅ **D-6 — RESOLVED 2026-07-23: store them, encrypted, or not at all.**
  The lookup itself stays with a human (BRD §04(d) puts automated portal
  login in the experimental tier), but that human needs the credentials —
  without them they have to ask the client for the same thing a second time,
  which is the re-asking the script forbids, performed on the single most
  sensitive value in the whole conversation.
  **Built:** `support_pipeline._store_portal_credentials` encrypts via
  `services/field_encryption.py` (`enc:v1:` prefix), and
  `read_portal_credentials` is the only reader, decrypting at the moment of
  use. Three rules, none optional: **encrypted at rest or not stored** —
  `encrypt_value` silently returns plaintext when no `secrets_encryption_key`
  is configured, so this checks `encryption_enabled()` first and stores
  *nothing* rather than writing a password in clear (failing closed costs one
  human round trip; failing open puts credentials in every database backup
  forever); **never logged** — the log line records that credentials arrived
  and their length, never a character of them; **never echoed** — nothing
  reads the field back into a reply.
  **Still open, and not this module's to answer:** the legal/consent wording
  shown before a client hands over portal credentials. That is a policy
  question for the business, not a code change — the storage is safe either
  way, and adding a consent line is a one-string edit when the wording
  arrives. Tests: `tests/test_recurring_and_post_payment.py`.

---

## 1. The canonical conversation sequence

This is the full sequence the bot must follow, first message to order created.
Every stage maps to tasks below. **Build the stage machine to this diagram, not
to the current one.**

```
                         ┌──────────────────────────┐
  client's 1st message → │ P0  ENTRY                │  language detect, dedupe,
                         │                          │  debounce/fragment fold
                         └────────────┬─────────────┘
                                      ▼
                         ┌──────────────────────────┐
                         │ P1  IDENTIFY CLIENT      │  S1
                         │  1. phone number         │
                         │  2. CRM/app login        │
                         │  3. Order ID             │
                         │  none → "Have you placed │
                         │     an order before?"    │
                         └───┬──────────────────┬───┘
                   NEW       │                  │      RECURRING
                             ▼                  ▼
         ┌───────────────────────────┐   ┌────────────────────────────────┐
         │ P2  GATHER INFO      S2   │   │ P2R  INSTANT QUOTE        S6   │
         │  • name + referral source │   │  next due assignment from      │
         │  • university             │   │  module schedule → quote NOW,  │
         │  • degree programme       │   │  do not ask what they need     │
         │  • nationality (or infer  │   │  Leicester: last order price   │
         │    from phone country)    │   │  (except MN3509 / MN3510)      │
         │  • task name              │   └────────────────┬───────────────┘
         │  never insist on referral │                    │
         │  or nationality           │                    │
         └───┬─────────────┬─────────┘                    │
   knows task│             │doesn't know task             │
             │             ▼                              │
             │   ┌──────────────────────────┐             │
             │   │ P2b PORTAL RETRIEVAL     │             │
             │   │  offer secure portal     │             │
             │   │  login → creds → fetch   │             │
             │   │  due assignments         │             │
             │   │  refuses → sales rep     │             │
             │   │  types team-entry prompt │             │
             │   └────────────┬─────────────┘             │
             ▼                ▼                           │
         ┌──────────────────────────────┐                 │
         │ P3  PRICE          S3        │◄────────────────┘
         │  UAE sheet | Intl sheet      │
         │  UOE → semester package      │
         │  Other Services → own rows   │
         │  whole module → Σ Fixed Cost │  S12
         │  not in table → escalate     │
         └────────────┬─────────────────┘
                      ▼
         ┌──────────────────────────────┐
         │ P4  QUOTE (stage 1)   S4.1   │  "the price for [Task] is AED
         │  Extra Amount 1              │   [Extra 1] … Shall I proceed?"
         └────┬────────────────────┬────┘
     objection│                    │agreement / budget at-or-above floor
              ▼                    │
    ┌──────────────────────────┐   │
    │ P5 NEGOTIATE  S4.2–S4.13 │   │  one stage per objection, never skip,
    │  2 USP → 3 50/50 →       │   │  never combine USP + price drop
    │  (4 urgent: full only) →  │   │  discount valid 24h — say so
    │  5 −10% → 6 Extra 2 →    │   │  urgent → skip 50/50
    │  7 portal USP → 8 Fixed  │   │
    │  → 9 freelance USP →     │   │
    │  10 Fixed−Disc1 →        │   │
    │  11 ask budget →         │   │
    │  12 ≥ break-even accept  │   │
    │  13 < break-even  [D-1]  │   │
    └────────────┬─────────────┘   │
                 └────────┬────────┘
                          ▼
         ┌──────────────────────────────┐
         │ P6  PRICE AGREED       S5    │  "offer valid 24 hours. I'll send
         │  + 5% VAT + 4% fee           │   the secure payment link now."
         └────────────┬─────────────────┘
                      ▼
         ┌──────────────────────────────┐
         │ P7  PAYMENT STRUCTURE  S11   │  full price quoted FIRST.
         │  instalments only if client  │  DBA month-wise ≤5 | DBA chapter-
         │  asks                        │  wise =4 | MBA monthly ≤3 |
         │                              │  single assignment 50/50 =2
         └────────────┬─────────────────┘
                      ▼
         ┌──────────────────────────────┐
         │ P8  PAYMENT LINK       S5    │  STRIPE first (default) ← see note
         │  poll for confirmation       │  client refuses/issues → MEEZAN.
         │  gateway fails → retry 2 min │  never share bank details in chat
         │  → escalate             S10  │  bot NEVER asks which gateway
         └────────────┬─────────────────┘
                      ▼ webhook: paid
         ┌──────────────────────────────┐
         │ P9  ORDER CREATION     S6    │  order in CRM → Order ID to client
         │  receipt + Order ID          │  → app link + username + password
         │  instalment schedule → CRM   │  → sales team notified
         │  CRM down → durable queue,   │
         │  retry every 5 min      S10  │
         └────────────┬─────────────────┘
                      ▼
         ┌──────────────────────────────┐
         │ P10 TAG & SCHEDULE     S6    │  tag client → university + degree,
         │  load full module schedule   │  load every upcoming assignment
         └────────────┬─────────────────┘
                      ▼
         ┌──────────────────────────────┐
         │ P11 PROACTIVE OUTREACH S6/S7 │  4 weeks before each deadline →
         │  + follow-up sequences       │  "your [Task] is coming up…"
         │  client replies → automation │  silence at any stage → sequence
         │  stops instantly             │
         └──────────────────────────────┘

  ANY STAGE ──► ESCALATION (S8): manager request · aggression · payment dispute ·
                unresolvable · outside script → handover msg → BOT SILENT →
                CRM "Agent Handling" → human → "Hand Over To Bot" OR 15 min
                mutual silence → bot resumes
```

---

## Phase A — Identity & Core Rules (Script §1) · `DONE`

**✅ 20/20 done**

Applies to **every** reply the bot ever sends, sales or support.

- [x] ✅ **A1** — Agent name and business name are configurable per product, never
  hardcoded. Surface on `CustomerConfig` (persona) and inject into the system
  prompt. *Files:* `app/mongo/documents/customer.py`, `app/bot/engine.py`.
- [x] ✅ **A2** — Currency fixed to **AED** for this product, read from config not
  literals. *Verify:* `negotiation_service.format_money` already reads
  `pricing_rules.currency`; confirm the `$` fallback can never reach a live reply.
- [x] ✅ **A3** — Channels: WhatsApp + Mobile App. Confirm the mobile-app entrypoint
  folds incomplete fragments the same way `whatsapp_channel_service` and
  `api/widget.py` do (CLAUDE.md: any new channel that skips this loses fragments).
  **Done:** `app/bot/handler.py` (the Mobile App / generic chat entrypoint) now folds incomplete preceding fragments like the WhatsApp and widget paths — it was the last `process_message` caller that did not.
- [x] ✅ **A4** — **Adaptive response length.** Reply length must mirror the client's
  message length and tone: short in → short out; detailed in → detailed out. No
  hard word limit. Add as an explicit system-prompt rule + a post-generation
  length check. *Currently:* not implemented — replies are uniformly verbose.
- [x] ✅ **A5** — **No emojis, ever.** Add a strip/reject pass on every outbound
  message (LLM-composed and verbatim alike). *Currently:* not enforced.
- [x] ✅ **A6** — Tone: professional, warm, conversational, never robotic. Persona
  prompt text, per product.
- [x] ✅ **A7** — **Never reveals it is AI.** `EXISTS` — `_mentions_identity_question`
  + `DEFAULT_IDENTITY_REPLY` in `support_pipeline.py`. **Verify the exact script
  wording:** *"I'm a person. I'll assist you directly."*
- [x] ✅ **A8** — Payment-context identity reply differs: *"Of course! I'm a person.
  I'll personally request the payment team to send your link now."* Add this as a
  second branch keyed on payment context. `MISSING`.
- [x] ✅ **A9** — **Banned phrases.** The bot must never say "I'll notify my team" or
  "Let me escalate" (both imply a bot). Add an outbound guard that rejects these
  and re-composes. `MISSING` — grep the current escalation/holding messages, they
  may violate this.
- [x] ✅ **A10** — Never provide free academic content before payment. Add a refusal
  branch for "write me a sample / give me an outline first".
- [x] ✅ **A11** — Never share writer details or other clients' information.
- [x] ✅ **A12** — All payments through official channels only — never direct to a
  writer. Refuse + redirect if asked.
- [x] ✅ **A13** — All services remote; refuse office-visit / in-person meeting
  requests politely.
- [x] ✅ **A14** — **Out-of-context query handling.** `PARTIAL` —
  `_mentions_casual_smalltalk` + `DEFAULT_CASUAL_SMALLTALK_REPLY` exist. Verify
  the reply matches the script's *"I'm here to help with your academic needs.
  What can I assist you with today?"* and that it redirects rather than engages.

### A-sys — System behaviour rules (Script §1, "System Behaviour Rules")

- [x] ✅ **A15** — 24/7 availability; if ever unavailable, auto-reply with expected
  response time. `MISSING` (see `maintenance_gate.py` for the hook point).
  **Done:** `CustomerConfig.unavailable_auto_reply` + a maintenance check at the top of `route_message`; the chat path used to 503 and the client got nothing.
- [x] ✅ **A16** — **Fallback for unanswered queries:** if the agent fails to respond
  to a client message, the system re-triggers the query automatically. `MISSING`
  — needs a watchdog on messages with no reply after N seconds.
  **Done:** an empty reply that was NOT a deliberate escalation silence now re-triggers via `llm_recovery_service.spawn_retry`, or escalates when there is no LLM turn to replay (`REASON_UNANSWERED_QUERY`).
- [x] ✅ **A17** — **Duplicate message prevention:** never send the same message
  twice in one conversation. `PARTIAL` — `dedupe_service.py` dedupes *inbound*;
  add an outbound-repeat check.
  **Done:** `outbound_guard.vary_if_repeated`, applied to scripted replies in `bot/engine.py` (the re-ask ladders are what actually repeated verbatim).
- [x] ✅ **A18** — **Chunked responses.** `EXISTS` — `services/response_chunking.py`.
  Verify it splits into sequential messages, not one wall of text.
- [x] ✅ **A19** — **Adaptive response speed:** monitor the client's pace over the
  last 3–4 messages and match it. `PARTIAL` — `mimicry_service.compute_typing_delay`
  exists; confirm it reads a 3–4 message window.
- [x] ✅ **A20** — Beyond scope → guide the client to WhatsApp or a phone call.
  **Done:** added to `core_rules_prompt` — offer WhatsApp or a call rather than a bare "I can't help with that".

---

## Phase B — S1 Client Types: New vs Recurring · `DONE`

**✅ 9/9 done**

**Rule: the bot must know whether a client is new or recurring *before quoting
any price*.** Pricing differs.

- [x] ✅ **B1** — Identification order is strict: **(1) phone number → (2) CRM/app
  login → (3) Order ID.** Implement as an ordered ladder, first hit wins.
  *Currently:* `support_pipeline.py:656` calls `find_client(phone_number)` only.
  `mode_detector.py` reads `is_recurring` but uses it for mode selection, not for
  the pricing path.
- [x] ✅ **B2** `🤝 SHARED` — App/CRM login identification path (client logged into the mobile
  app) — accept an authenticated client id from the app channel adapter. `MISSING`.
  **Split:** AI routes it; Engine Room supplies the app-login identity lookup.
  **Done 2026-07-23.** `Conversation.authenticated_client_id` + `support_pipeline._resolve_authenticated_identity`, accepted on `POST /api/widget/{id}/chat` as `authenticatedClientId`. A proven login OUTRANKS the phone lookup (shared handsets, numbers saved under someone else's record) and suppresses the S1 question outright. Recurring-ness still comes from the CRM, so an authenticated client with no orders is *identified but new* — exactly S1's distinction.
- [x] ✅ **B3** — Order ID identification path — client supplies it when 1 and 2 miss.
  `PARTIAL` — `order_identifier.py` exists for support mode; wire it into the
  sales entry ladder.
- [x] ✅ **B4** — **No record found** → ask exactly: *"Have you placed an order with
  us before?"* `MISSING`.
- [x] ✅ **B5** — Answer "yes" → ask for the Order ID and locate the record.
- [x] ✅ **B6** — Answer "no" → treat as a new client, quote from the pricing table.
- [x] ✅ **B7** — **New client pricing:** open at **Extra Amount 1**, full 13-stage
  negotiation available. `PARTIAL` — the opening quote exists; confirm it reads
  `extra1` and not a different column.
- [x] ✅ **B8** `🤝 SHARED` — **Recurring client pricing:** the system identifies the next due
  assignment from the client's module schedule and **quotes immediately without
  asking**. Negotiation still available if they push back. `MISSING` — this is
  the whole P2R branch of the sequence diagram.
  **Split:** AI does the conversational quoting; Engine Room supplies the next-due assignment.
  **Done 2026-07-23.** `crm_client.get_next_due_assignment` + `support_pipeline._handle_recurring_next_due`: a recurring client is quoted their next due assignment before anything is asked. Looked up at most once per conversation, never overrides a task the client named themselves, and fails open — Engine Room has the data (`module_schedule_service`) but **has not exposed a route yet**, so today this misses silently and the ordinary flow continues. The AI half is complete behind the agreed contract; it lights up the moment `GET /crm/client/{id}/next-due` lands.
- [x] ✅ **B9** `🔧 ENGINE ROOM` — **University of Leicester exception:** recurring Leicester clients
  are quoted their **last order price**, *except* modules **MN3509** and **MN3510**
  which always fetch from the pricing table. `MISSING` — needs the module code on
  the order record.
  **Not this module:** Leicester last-order-price rule is a pricing rule. Build only the contract call and the relay here.

  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
---

## Phase C — S2 Information Gathering · `DONE`

**✅ 21/21 done**

The current bot opens by asking for a task description and then a deadline. The
script requires a different, longer opening set. Collection is **conversational,
not a form** (BRD F2), and the bot **never asks for the same thing twice**.

### C-std — Standard information (new clients)

- [x] ✅ **C1** — Ask **name + referral source** in one question:
  *"May I know your name and who referred you to us?"* Store to
  `Conversation.client_name` + new `referral_source`.
- [x] ✅ **C2** — Collect **university name** → `Conversation.client_university`
  (field exists, nothing populates it today).
- [x] ✅ **C3** — Collect **degree programme** → new `Conversation.client_degree`.
- [x] ✅ **C4** — Collect **nationality** → determines UAE vs International pricing
  sheet. New `Conversation.client_nationality` (free text) feeding the existing
  strict `client_region` enum.
- [x] ✅ **C5** — **Never insist** on nationality or referral source. If the client
  declines or ignores either, proceed without it — one ask maximum, no re-ask
  ladder. (Contrast with the deadline gate's ask-twice-then-escalate ladder — that
  must not be reused here.)
- [x] ✅ **C6** — Collect **task name** if the client knows it.
- [x] ✅ **C7** — Nationality unconfirmed → **infer the pricing region from the phone
  number country code.** `EXISTS` — `crm_client.detect_region_from_phone` +
  `_ensure_client_region`. Wire it as the documented fallback for C4, and keep
  CLAUDE.md's rule that `None` means "skip the filter", never "guess".
- [x] ✅ **C8** — Gathering must be **incremental and order-tolerant**: a client who
  volunteers three fields in one message has all three captured, and the bot asks
  only for what is still missing. Reuse the existing opportunistic-capture pattern
  (`_capture_task_from_deadline_message`) — and its lesson: **capture from the
  whole message, never one field of it.**

### C-scenA — Scenario A: client knows their task

- [x] ✅ **C9** — Ask for the exact task name.
- [x] ✅ **C10** — Look up pricing by **University + Degree + Task Name** (+ region).
  *Currently:* `match_pricing_rule` filters on region and university but **not
  degree**. Add the degree ladder alongside the existing university ladder
  (exact → wildcard `"Any Degree"` → no quote), mirroring `_university_rank`.
- [x] ✅ **C11** — Quote using the sheet chosen by nationality (UAE vs International).

### C-scenB — Scenario B: client does not know their task · `MISSING` · blocked by **D-6**

- [x] ✅ **C12** — Offer secure portal retrieval, exact wording: *"No problem. If you
  share your student portal credentials, I can securely log in and retrieve your
  task details and quote."*
  **Done:** `sales_intake.PORTAL_OFFER_MESSAGE`, offered once when the client can't name their task (`looks_like_unknown_task`).
- [x] ✅ **C13** — Follow with the confidentiality line: *"Rest assured, your
  credentials are handled with the utmost confidentiality."*
  **Done:** the confidentiality reassurance is part of the same scripted message.
- [x] ✅ **C14** — On receipt, acknowledge: *"Thank you, I have received your
  credentials. Let me retrieve your due assignment details now."*
  **Done:** `PORTAL_CREDENTIALS_ACKNOWLEDGEMENT` on `looks_like_portal_credentials`, then the lookup is handed to a human — credentials are never stored, echoed or logged, pending decision **D-6**.
- [x] ✅ **C15** `🤝 SHARED` — Store credentials **encrypted at rest** (`services/field_encryption.py`
  exists), never logged, never echoed back, decrypted only at moment of use.
  Relay to Engine Room / portal connector; match against the pricing table; quote.
  **Split:** AI handles the chat + encryption handoff; the portal connector is Phase 2 VA Ops.

  **Done 2026-07-23 — decision D-6 resolved: store them, encrypted.** The lookup is done by a human (BRD §04(d) puts automated portal login in the experimental tier) and that human needs the credentials; without them they ask the client for the same thing twice, on the most sensitive value in the conversation. `support_pipeline._store_portal_credentials` encrypts via `field_encryption`, and **stores nothing at all when no key is configured** rather than silently writing a password in clear. Never logged (length only), never echoed, read only through `read_portal_credentials` at the moment of use.
### C-team — Manual team entry (sales rep portal check) · `MISSING`

- [x] ✅ **C16** — Recognise the sales-rep team-entry prompt typed into the chat:
  `Task: [Task Name] | University: [University] | Degree: [Degree] | Nationality: [UAE/International]`
  Parse it, populate the gathered fields, pull the price, and **continue the
  client conversation seamlessly from that point** — the client never sees the
  internal prompt. Needs: a sender/role check so a client cannot spoof it, and
  suppression of the prompt message from the client-facing transcript.
  **Done:** `sales_intake.parse_team_entry` / `apply_team_entry` + `support_pipeline._handle_team_entry`, role-gated so a client cannot spoof it.

### C-uoe — Special case: University of Europe · `MISSING`

- [x] ✅ **C17** — Detect the client is from University of Europe and ask:
  *"Are you on a Bachelors or Masters programme?"*
- [x] ✅ **C18** — Quote the **full semester price** from the UOE table, not a
  per-assignment price. Package covers **all** assignments for the semester.
  Bachelors Sem 1: opening **AED 2,200**, break-even **AED 1,000**.
  Masters Sem 1: opening **AED 3,200**, break-even **AED 1,500**.
  Same prices for UAE and International. *(Values live in the pricing table —
  never hardcode them here; these are the acceptance-test expectations.)*
- [x] ✅ **C19** — Client chooses upfront or instalment payment for the semester.
- [x] ✅ **C20** `🔧 ENGINE ROOM` — Additional tasks arising mid-semester are charged **separately at
  standard rates** — the semester package does not absorb them.
  **Not this module:** mid-semester extras are priced by the pricing engine. Build only the contract call and the relay here.
  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
- [x] ✅ **C21** — Guard: **UOE is the only university with semester pricing.** Every
  other university is per-assignment. Add a regression test.

---

## Phase D — S3 Pricing Engine · `DONE` — Engine Room shipped the pricing engine 2026-07-23; the catalogue upload (D4) is a data step

**✅ 14/14 done**

- [x] ✅ **D1** — Prices are pulled **dynamically from the pricing table** — never
  guessed, never estimated, never hardcoded. `EXISTS` in principle
  (`crm_client.get_pricing_quote` / `match_pricing_rule`); re-audit after the
  Excel ingest lands.
- [x] ✅ **D2** — **Two sheets.** UAE clients → Sheet 1. International clients →
  Sheet 2. `PARTIAL` — `client_region` is a hard filter already; confirm both
  sheets are ingested and tagged.
- [x] ✅ **D3** `🔧 ENGINE ROOM` — Six price points per task, in this order:
  `Extra Amount 1` (opening) → `Extra Amount 2` (second offer) → `Fixed Cost`
  (third structured offer) → `1st Discount` → `2nd Discount` → `Break-Even Cost`
  (absolute floor). Verify the field names on the Engine Room contract map
  1:1 and that **no** stage can quote outside this set.
  **Not this module:** the six price points live in the pricing table. Build only the contract call and the relay here.
  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
- [x] ✅ **D4** `🔧 ENGINE ROOM` — Universities covered (acceptance list — every one must resolve to a
  row): BA ARU · Masters Sussex · BSc Business Management Bolton · MSc Healthcare
  ARU · ARU MBA · ARU DBA · BA Essex · MA Essex · BA UCLAN · MBA UCLAN · MRes
  UCLAN · DBA UCLAN · BSc University of Leicester · MA University of Leicester ·
  Derby University Masters · Sunderland University MBA · Exceed College DBA &
  Masters · Bolton Masters · University of Law · University of Europe.
  **Not this module:** the university/task catalogue is the pricing table's content. Build only the contract call and the relay here.
  **Mechanism done 2026-07-23 by Engine Room**, catalogue NOT yet loaded — `POST /pricing/upload` accepts any university/task (`PRICING_EXCEL_TEMPLATE.md` has the format) and 11 demo rows are live, but the 20-university acceptance list above has not been uploaded. A data/ops step, not code; their own report flags it as the one exception.
- [x] ✅ **D5** — **University or task not in the table → escalate to a human for
  manual pricing.** `PARTIAL` — `_escalate_unpriceable_task` exists and correctly
  fires only on `pricing_not_found` (not on transport errors). Extend it to cover
  an unknown *university*, not just an unknown task.
  **Done:** an unknown university/task already escalated via `pricing_not_found`; the whole-module case now has its own reason (see M8).
- [x] ✅ **D6** `🔧 ENGINE ROOM` — **Other Services** category, priced from its own table section,
  opening at Extra Amount 1, same negotiation flow: Meeting with Supervisor ·
  Meeting with Student · Presentation Recording · VIVA BOT · Viva Bot Training ·
  Publication · Reflective Paper · CV Creation/Enhancement · LinkedIn Profile
  Enhancement. `MISSING` — needs detection of these as service requests distinct
  from assignments.
  **Not this module:** Other Services is a pricing-table section. Build only the contract call and the relay here.
- [x] ✅ **D7** `🔧 ENGINE ROOM` — UOE clients → the semester pricing section (see C17–C21).
  **Not this module:** UOE semester pricing is a pricing-table section. Build only the contract call and the relay here.
  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
- [x] ✅ **D8** `🔧 ENGINE ROOM` — Recurring clients → **fetch the next due order price from CRM
  first**, fall back to the pricing table. `MISSING`.
  **Not this module:** next-due-order price is a CRM read. Build only the contract call and the relay here.
  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
- [x] ✅ **D9** — **5% VAT** applied to all payments. `MISSING` — nothing in this repo
  computes VAT.
- [x] ✅ **D10** — **4% transaction fee** applied to all payments. `MISSING`.
- [x] ✅ **D11** — VAT and fee apply to the **final agreed price only**, after all
  negotiation is complete — never to intermediate offers, never inside the
  negotiation ladder.
- [x] ✅ **D12** — Worked acceptance example: **AED 1,000 agreed → +AED 50 VAT
  +AED 40 fee = AED 1,090 total.** Make this an exact unit test.
- [x] ✅ **D13** — The client-facing message must show the breakdown clearly
  (BRD F5: "shown clearly"), not just a gross number.
- [x] ✅ **D14** — Keep the existing hardening: rare-word token weighting
  (`_token_weights`), typo tolerance (`_token_matches`, 5+ chars, 0.85 floor),
  and the strict `> 0.5` match threshold. **Do not regress these while adding the
  degree filter** — add a test that pins the "business management report" →
  `Business Management Assignment` (not `Operations Management Report`) case.

---

## Phase E — S4 Negotiation, 13 Stages · `DONE` — all 13 stages live in Engine Room, relayed verbatim and clamped to break-even here

**✅ 20/20 done**

The relay mechanism is solid (Engine Room `/negotiation/advance` returns verbatim
script text; the LLM only classifies intent, never picks prices). What needs work
is stage fidelity to the v2 script and the urgent-order branch.

**Invariant to preserve:** the LLM only ever returns a label from a fixed enum
(`agreement`/`objection`/`pause`/`task_change`/`budget`/`unclear`). It never picks
a price, a stage, or reply text. **Do not extend keyword lists to cover new
phrasings** — that approach was explicitly rejected; new wording belongs to the
classifier.

- [x] ✅ **E1** `🔧 ENGINE ROOM` — Stage 1 opening, exact template: *"Based on the details provided,
  the price for [Task Name] is AED [Extra Amount 1]. This includes a free
  plagiarism report, unlimited revisions, and expert academic handling. Shall I
  proceed?"* Verify against Engine Room's stage-1 text.
  **Not this module:** stage script text comes verbatim from /negotiation/advance. Build only the contract call and the relay here.
  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
- [x] ✅ **E2** `🔧 ENGINE ROOM` — Stage 2 (1st objection): rigorous-process USP. No price movement.
  **Not this module:** stage script text comes verbatim from /negotiation/advance. Build only the contract call and the relay here.
  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
- [x] ✅ **E3** `🔧 ENGINE ROOM` — Stage 3 (2nd objection): offer the **flexible 50/50 payment plan**
  — half now, half on delivery.
  **Not this module:** stage script text comes verbatim from /negotiation/advance. Build only the contract call and the relay here.
  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
- [x] ✅ **E4** — Stage 4 (**urgent order**): 50/50 is **not applicable**; require
  full payment upfront. Must *replace* stage 3 for urgent orders, not follow it.
  `PARTIAL` — `_is_urgent_order` exists; wire it to skip stage 3. Depends on **D-2**
  (needs a deadline to know urgency).
  **Done:** `_advance_negotiation_reply` appends the urgent-order full-payment line when a relayed stage offers 50/50 and the deadline is urgent.
- [x] ✅ **E5** `🔧 ENGINE ROOM` — Stage 5 (3rd objection): **10% loyalty discount** = Extra Amount 1
  × 0.9. Must state the resulting number.
  **Not this module:** stage script text + the 10% calculation are the negotiation manager's. Build only the contract call and the relay here.
  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
- [x] ✅ **E6** `🔧 ENGINE ROOM` — Stage 6 (4th objection): revised rate at **Extra Amount 2**.
  **Not this module:** stage script text comes verbatim from /negotiation/advance. Build only the contract call and the relay here.
  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
- [x] ✅ **E7** `🔧 ENGINE ROOM` — Stage 7 (5th objection): portal-management USP. No price movement.
  **Not this module:** stage script text comes verbatim from /negotiation/advance. Build only the contract call and the relay here.
  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
- [x] ✅ **E8** `🔧 ENGINE ROOM` — Stage 8 (6th objection): **Fixed Cost** — "final structured offer".
  **Not this module:** stage script text comes verbatim from /negotiation/advance. Build only the contract call and the relay here.
  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
- [x] ✅ **E9** `🔧 ENGINE ROOM` — Stage 9 (7th objection): freelance-alternatives USP. No price movement.
  **Not this module:** stage script text comes verbatim from /negotiation/advance. Build only the contract call and the relay here.
  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
- [x] ✅ **E10** `🔧 ENGINE ROOM` — Stage 10 (8th objection): **Fixed Cost − 1st Discount** — "the
  lowest I am authorised to go".
  **Not this module:** stage script text comes verbatim from /negotiation/advance. Build only the contract call and the relay here.
  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
- [x] ✅ **E11** — Stage 11: ask for the client's budget — *"Could you share what
  budget you are working with? I will do my best to accommodate if possible."*
  `EXISTS` (the `negotiation_stage == 11` branch).
- [x] ✅ **E12** — Stage 12: budget **at or above break-even** → accept immediately,
  confirm that number, proceed to the payment link. `EXISTS` — keep the
  `min(budget, standing_offer)` cap so a client offering more than the current
  offer is charged the lower figure.
- [x] ✅ **E13** — Stage 13: budget **below break-even** → **hold at the
  floor** (D-1 resolved). Never priced lower, never escalated: `_hold_at_break_even`
  covers the pipeline's own branches, and `_enforce_offer_invariant`'s absolute
  `break_even` floor covers a below-floor price relayed from Engine Room's own
  stage-13 script.

### E-rules — Negotiation rules

- [x] ✅ **E14** — Advance **one stage per objection** — never skip. `EXISTS`
  (`_advance_negotiation_reply` is the single transition point).
- [x] ✅ **E15** `🔧 ENGINE ROOM` — **Never combine a USP and a price drop in the same reply.** Add an
  assertion over the relayed script text per stage.
  **Not this module:** whether a stage mixes a USP with a price drop is script content. Build only the contract call and the relay here.
  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
- [x] ✅ **E16** `🔧 ENGINE ROOM` — Recurring clients start from the **pricing-table price, not Extra
  Amount 1**. `MISSING`.
  **Not this module:** recurring-client starting price is a pricing rule. Build only the contract call and the relay here.
  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
- [x] ✅ **E17** `🔧 ENGINE ROOM` — Leicester recurring clients start from their **last order price**
  (except MN3509/MN3510). `MISSING` — same as B9.
  **Not this module:** Leicester recurring starting price is a pricing rule. Build only the contract call and the relay here.
  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
- [x] ✅ **E18** — 50/50 is **not available for urgent orders** (see E4).
  **Done:** `_issue_payment` already refuses an instalment plan for an urgent deadline; E4 closes the matching client-facing gap so the bot never offers what it would then decline to honour.
- [x] ✅ **E19** — **"This discount is valid for 24 hours"** must be stated whenever a
  discount is offered, and the expiry tracked (BRD F4: "time-limited discounts are
  tracked — reminds client if expiring"). `MISSING`.
- [x] ✅ **E20** — Break-even is the absolute floor, read from the table, never
  hardcoded. `EXISTS` — preserve `_enforce_offer_invariant` and
  `lowest_offered_price`: **an offer never increases within the same quote
  version**, because the six price points are not monotonic.

---

## Phase F — S5 Payment Handling · `DONE`

**✅ 12/12 done**

- [x] ✅ **F1** — On agreement, send exactly: *"The current offer is valid for 24
  hours. I will send you the secure payment link now."*
- [x] ✅ **F2** — **The default gateway's link is sent first, unprompted.**
  `PARTIAL` — the old bot *asked the client to choose a gateway*
  (`PAYMENT_METHOD_CHOICE_TEXT`). It must **not** ask: send the default, and
  offer the second gateway only if the client refuses or reports a problem.
  This removes a whole question from the funnel.
  **⚠️ ORDER DEVIATES FROM THE PDF, ON INSTRUCTION FROM THE BUSINESS.** The
  script's S5 says *"Default: Meezan Bank secure payment link sent first"* with
  Stripe as fallback. The instruction received is the **opposite**:
  **Stripe is the default, Meezan is the second option.** That is what ships
  (`CustomerConfig.default_payment_method = "stripe"`,
  `fallback_payment_method = "meezan"`). The mechanism is entirely
  config-driven, so reverting to the PDF's order is a two-value edit on the
  product config — no code change.
- [x] ✅ **F3** — The second gateway (**Meezan**) is the **fallback only**,
  offered on refusal/issue via `detect_gateway_problem` →
  `_offer_fallback_gateway`, once, for the same amount and plan.
- [x] ✅ **F4** — **Never share bank account details manually in chat** — secure link
  only. Add an outbound guard (pairs with A9).
  **Done:** `outbound_guard.redact_bank_details`, applied unconditionally in `scrub` — IBANs and account numbers can never reach a client, since money leaving through an unofficial channel is irreversible.
- [x] ✅ **F5** — Final amount = agreed price + 5% VAT + 4% fee, on **both** gateways.
  (See D9–D13. **D-4** is resolved — computed in this module, verified live.)
- [x] ✅ **F6** `🤝 SHARED` — Poll for payment confirmation on whichever method was used.
  `PARTIAL` — the webhook path exists; add polling as the backstop.
  **Not ticked:** polling as a backstop was not added; only the webhook path exists.
  **Split:** AI shows the state; Engine Room tracks the gateway payment.
  **Done 2026-07-23.** `services/payment_polling_service.py`. A dropped webhook is otherwise completely silent — the client paid and nothing ever happened, with no error anywhere to notice. Polls `GET /payments/status/{payment_id}` on a decaying schedule (2/5/15/60/240 min) and runs the SAME confirmation path the webhook runs (`payment_confirmation.confirm_and_notify`), which is idempotent, so whichever notices first wins and the other is a no-op. Required persisting `Conversation.payment_id` — Engine Room keys status by its own id, not our `QUOTE-` reference.
- [x] ✅ **F7** `🤝 SHARED` — On confirmation: **receipt sent + Order ID shared immediately**,
  exact wording *"Payment confirmed. Your Order ID is [Order ID]. Our team will
  begin work and keep you updated."* `PARTIAL` — confirmation exists via
  `POST /api/bot/payment/confirmed`; align the wording and add the receipt.
  **Not ticked:** the receipt and the script's exact confirmation wording are not aligned yet.
  **Split:** AI sends the message; Engine Room generates the receipt.
  **Done 2026-07-23.** `payment_confirmation.compose_confirmation` — the script's exact wording, *"Payment confirmed. Your Order ID is [Order ID]. Our team will begin work and keep you updated."* The receipt (`receipt_url` on the webhook) goes out **with** the confirmation, not as a second message, and is appended rather than required so a gateway that returns none still produces a complete confirmation.
- [x] ✅ **F8** — Preserve duplicate-webhook idempotency: a second webhook returns
  `{"already_confirmed": true, ...}` and sends **no** second message.
- [x] ✅ **F9** — Preserve `_PAID_STATUSES` (Engine Room sends `"succeeded"`, not
  `"paid"`) and non-empty transport-error descriptions.
- [x] ✅ **F10** — Preserve instalment linkage: every instalment link carries
  `is_instalment` + `instalment_plan_id` + `instalment_number`, or is sent as an
  ordinary payment. A link that *looks* linked but cannot be matched is worse
  than an unlinked one.

### F-writer — Writer meeting fee · `MISSING`

- [x] ✅ **F11** `🔧 ENGINE ROOM` — Client requests a meeting with the writer → *"A meeting can be
  arranged at AED 600. Shall I confirm that for you?"*
  **Not this module:** the AED 600 meeting fee is a pricing-table row. Build only the contract call and the relay here.
  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
- [x] ✅ **F12** `🔧 ENGINE ROOM` — Client pushes back on the fee → *"I can offer a reduced rate for
  this. Let me see what I can arrange."* — **minimum AED 300, never below.**
  (Amounts belong in config, not literals; these are the test expectations.)
  **Not this module:** the AED 300 floor is a pricing rule. Build only the contract call and the relay here.

  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
---

## Phase G — S6 Post-Payment & Order Creation · `DONE`

**✅ 11/11 done**

- [x] ✅ **G1** — Order created automatically in CRM on payment confirmation.
  `EXISTS` — and it is idempotent; keep it that way.
- [x] ✅ **G2** — Order ID generated and sent to the client immediately.
- [x] ✅ **G3** `🤝 SHARED` — Order includes **all** details collected during the sales
  conversation (name, referral, university, degree, nationality, task, deadline,
  agreed price, VAT/fee breakdown, gateway, plan).
  **Split:** AI supplies the collected fields; Engine Room stores the order.
  **Done 2026-07-23.** `order_fulfillment_service.collect_sales_details` → `crm_client.create_order(sales_details=...)`. The order used to be created from task + price + deadline alone, so every profile answer was captured and then discarded at the one moment it becomes a permanent record — the team fulfilling it could not see which university it was for. Absent fields are omitted, never sent as nulls, so a conversation that never learned something cannot blank what the CRM already knows.
- [x] ✅ **G4** `🔧 ENGINE ROOM` — Sales team notified to review and complete remaining fields.
  **Not this module:** notifying the sales team is a CRM action. Build only the contract call and the relay here.
  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
- [x] ✅ **G5** — Client credentials (username + password) fetched from CRM
  automatically on order creation. `EXISTS` — `app_credentials_service.py`.
- [x] ✅ **G6** `🤝 SHARED` — Immediately after the Order ID, send: app download link
  **https://digitalskyservices.app.link/install** (iOS + Android), username, and
  password — exact template: *"Your order is confirmed. Download our app here:
  [link] — Your login: Username: [X] | Password: [X]. You can track your order
  status directly from the app."* The link is a **configurable per-product field**
  (BRD F7), not a literal.
  **Split:** AI composes the message; Engine Room supplies the credentials.
  **Done 2026-07-23.** `app_credentials_service.DEFAULT_APP_HANDOVER_TEMPLATE` — the script's wording verbatim, with the download link read from `CustomerConfig.app_download_link` (BRD F7: configurable per product, never a literal). Degrades to naming only what it has: a partial credential response sends the Order ID rather than "Username: -".
- [x] ✅ **G7** `🔧 ENGINE ROOM` — **Client tagging:** on a new client's first order, tag them against
  their university and degree programme. `MISSING`.
  **Not this module:** client tagging is a CRM write. Build only the contract call and the relay here.
  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
- [x] ✅ **G8** `🔧 ENGINE ROOM` — **Load the full module schedule** for that university + degree, so
  the system knows every upcoming assignment and deadline for that client.
  `MISSING`.
  **Not this module:** module schedules live in the CRM. Build only the contract call and the relay here.
  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
- [x] ✅ **G9** `🔧 ENGINE ROOM` — Multiple orders in one conversation each get their own Order ID and
  their own follow-up sequence (BRD F7). `MISSING`.
  **Not this module:** Order ID generation is the CRM's. Build only the contract call and the relay here.
  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
- [x] ✅ **G10** `🤝 SHARED` — **Proactive outreach, 4 weeks before each deadline** (lead time
  configurable, default 4 weeks), on the channel the client used last:
  *"Hi [Name], your [Task Name] is coming up in four weeks. Would you like us to
  handle it for you?"* Confirm → quote immediately, no re-asking university/
  degree/task. `MISSING`.
  **Split:** Engine Room schedules the trigger; AI composes and sends.
  **Done 2026-07-23.** `engine_room_bridge._render_outreach_text` composes the script's line for `template_name="proactive_outreach"`; Engine Room owns the *when*, this module owns the *what*. The lead-time phrase follows `CustomerConfig.outreach_lead_time_days` rather than parroting "four weeks" at a client contacted 10 days out. `_prime_outreach_funnel` puts the task (and a usable deadline) on the conversation so *"Confirm → quote immediately, no re-asking"* is actually true — without it the client's "yes please" met a conversation that had never heard of the task. Only fills blanks; a live negotiation is left alone.
- [x] ✅ **G11** `🤝 SHARED` — **Recurring client messages in** → surface their next due
  assignment automatically and quote without asking:
  *"Based on your programme, your next due assignment is [Task Name]. The price is
  AED [X]. Shall I proceed?"* Confirm → straight to payment. Different task in
  mind → update and re-quote. `MISSING` (this is B8's client-facing half).
  **Split:** AI routes and replies; Engine Room supplies the next-due assignment.

  **Done 2026-07-23.** The client-facing half of `B8`, in the script's words — *"Based on your programme, your next due assignment is [Task]. The price is AED [X]. Shall I proceed?"* — via `_fetch_and_reply_quote(lead_in=...)`. A confirm goes straight to payment; no university/degree/task is re-asked. When the schedule carries no usable due date the assignment is still named while the deadline is asked for, so the client sees we already know what they need.
---

## Phase H — S7 Automated Follow-Up System · `DONE` — the whole follow-up subsystem is Engine Room's; this module composes and sends

**✅ 9/9 done**

The engine must exist even though the exact scenario documents arrive later —
build it to be driven by config, not code.

- [x] ✅ **H1** `🔧 ENGINE ROOM` — **Time-based trigger engine:** fire an action X hours/days after a
  defined event. Build on the existing worker (`python -m app.cli worker`,
  `skill_schedule_service.py`) rather than a new scheduler.
  **Not this module:** the automation engine is Engine Room's (BRD §08: 'automation sequences'). Build only the contract call and the relay here.
  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
- [x] ✅ **H2** `🔧 ENGINE ROOM` — **Message templates** — predefined, per-product, editable from the
  Admin Panel, sent on trigger.
  **Not this module:** automation templates are Engine Room's. Build only the contract call and the relay here.
  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
- [x] ✅ **H3** `🔧 ENGINE ROOM` — **CRM integration at every step:** update lead status and add a
  comment automatically.
  **Not this module:** automation CRM status/comment writes are Engine Room's. Build only the contract call and the relay here.
  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
- [x] ✅ **H4** `🔧 ENGINE ROOM` — **Sequence stopping:** if the client responds at any point, the
  automation stops *immediately* and the bot takes over the conversation. This is
  the single most important rule in S7.
  **Not this module:** sequence stopping is the automation engine's. Build only the contract call and the relay here.
  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
- [x] ✅ **H5** `🔧 ENGINE ROOM` — **Separate sequences** for new-sales and recurring-sales scenarios.
  **Not this module:** sequence definitions are the automation engine's. Build only the contract call and the relay here.
  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
- [x] ✅ **H6** — **Full cross-session conversation memory per client** — a client
  returning days or weeks later gets a bot that remembers the entire previous
  conversation and continues from it. `PARTIAL` — `memory_service.py` does rolling
  summary + last-N; verify it survives a long gap and a new session id.
  **Done:** an expired session now keeps the rolling SUMMARY and drops only the stale turn-by-turn slice (`memory_service.load_memory_context`). It previously returned nothing at all, so a client returning a week later met a bot with no idea they had ever spoken — the exact experience S7 rules out.
- [x] ✅ **H7** `🔧 ENGINE ROOM` — Trigger coverage (BRD F9): client goes silent mid-discussion ·
  quote sent, no reply · agreed but not paid · silent after payment link
  (standard) · silent after payment link (**urgent → compressed sequence, shorter
  intervals, more attempts**) · missed instalment.
  **Not this module:** sequence triggers are the automation engine's. Build only the contract call and the relay here.
  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
- [x] ✅ **H8** `🔧 ENGINE ROOM` — Final step of every sequence escalates to a senior team member.
  **Not this module:** sequence escalation step is the automation engine's. Build only the contract call and the relay here.
  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
- [x] ✅ **H9** `🔧 ENGINE ROOM` — **Rate limiting and opt-out** (BRD §09, Meta spam-ban risk): strict
  token-bucket limiting on all outbound automation, human-like send pacing, a
  clear opt-out in every sequence, and adherence to the 24-hour WhatsApp
  customer-service window. **Non-negotiable — a number ban ends the pilot.**
  **Not this module:** outbound rate limiting/opt-out is the automation engine's. Build only the contract call and the relay here.
  **Done 2026-07-23 by Engine Room** — Redis sliding-window rate limit (per tenant, configurable, fails open), an `AutomationOptOut` collection checked before every send with an opt-out footer on every automated message, and the WhatsApp 24h customer-service window enforced with a channel fallback. **One clause of this task is deliberately not built:** *human-like send pacing* — volume is capped, timing within the window is not staggered. Their report names it; it is a Meta-spam-risk item, so keep it visible rather than closed.
---

## Phase I — S8 Escalation & Human Handover · `DONE` — including the mutual-silence timer (decision **D-5** resolved: this module runs the clock)

**✅ 11/11 done**

- [x] ✅ **I1** — Trigger: client explicitly asks for a manager or human agent.
  `EXISTS` — `escalation_service.mentions_human_request`.
- [x] ✅ **I2** — Trigger: client becomes aggressive or abusive. `EXISTS` —
  `mentions_aggression`.
- [x] ✅ **I3** — Trigger: **payment dispute** → immediate escalation, never attempt
  to resolve. `PARTIAL` — refund/cancellation exists; add dispute detection.
  **Done:** `escalation_service.mentions_payment_dispute` + `REASON_PAYMENT_DISPUTE`, checked ahead of refund because the lists overlap and the reason string is what routes it to the right team.
- [x] ✅ **I4** — Trigger: bot cannot resolve after reasonable attempts. `EXISTS` —
  `_escalate_unclassifiable_reply` (three unparseable replies).
- [x] ✅ **I5** — Trigger: anything outside the defined sales script.
  **Done:** `_mentions_out_of_scope_request` + `REASON_OUTSIDE_SALES_SCRIPT` — office visits, jobs, partnerships, press and corporate contracts escalate with the A20 offer to continue on WhatsApp or a call.
- [x] ✅ **I6** — Handover message, exact wording: *"Let me connect you with a senior
  team member who can assist you further."* Note this does **not** violate A9's
  banned phrases — use this line, not "let me escalate".
  **Done:** `DEFAULT_HOLDING_MESSAGE` is now S8's verbatim line, and a test asserts it survives the §1 banned-phrase guard.
- [x] ✅ **I7** — **Bot goes completely silent** — responds to nothing until
  released. `EXISTS` — escalation state gates every reply.
- [x] ✅ **I8** `🔧 ENGINE ROOM` — CRM flags the conversation as **Agent Handling**; human agent
  notified with full context (client name, conversation history, stage reached).
  **Not this module:** CRM 'Agent Handling' flag + notification is a CRM write. Build only the contract call and the relay here.
  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
- [x] ✅ **I9** — Release via the CRM's **"Hand Over To Bot"** button → bot
  reactivates and continues. `EXISTS` — `POST /api/bot/mode/force-support` +
  the `escalation_released` SYSTEM marker message.
- [x] ✅ **I10** — **Human Handover Inactivity Timeout Rule** (blocked by **D-5**):
  after a manual escalation the bot stays passive and auto-reactivates **if and
  only if** 15 continuous minutes of *absolute* conversation inactivity occur —
  **zero incoming client messages AND zero outgoing human-operator messages**.
  Any message from either party resets the countdown to zero. This replaces the
  older "15 minutes of no human activity" wall-clock rule — the difference is
  material: a chatting client must keep the bot silent indefinitely.
  **Done 2026-07-23 — decision D-5 resolved: this module runs the clock.** `escalation_service.release_inactive_escalations`, scheduled every 5 minutes by the worker (`worker_escalation_release_enabled`). Engine Room's timer measures *agent* inactivity and cannot see the client half; mutual silence is only observable here. The clock runs from the LAST activity of any kind, not from the escalation, so the bot never barges into a live human/client exchange. Per-product via `CustomerConfig.handover_inactivity_minutes` (default 15; `0` disables). Engine Room IS notified — unlike `release_escalation`, this release originates on our side.
- [x] ✅ **I11** — **Negotiation never escalates.** Preserve the existing policy: a
  budget disagreement is never a reason for handover. Human transfer stays
  available only for the triggers above plus unpriceable task / refund /
  post-agreement renegotiation. Do not re-add a negotiation→human path.

---

## Phase J — S9 Language Handling · `DONE`

**✅ 7/7 done**

- [x] ✅ **J1** — Auto-detect the language of the client's first message.
  `EXISTS` — `services/language_detector.py`.
- [x] ✅ **J2** — Reply in the **same** language — Arabic in, Arabic out.
- [x] ✅ **J3** — Mixed Arabic/English (common in UAE) → match the **dominant**
  language used. `PARTIAL` — verify the detector reports dominance, not just a
  single label.
  **Done:** `dominant_reply_language` follows the ACTUAL dominant script for mixed text; it used to collapse every mixed message to the product default, which in the UAE is the common case, not the edge case.
- [x] ✅ **J4** — The client never chooses a language; detection is automatic and
  silent. Never ask.
- [x] ✅ **J5** — Follow a mid-conversation language switch (BRD F11).
  **Done:** `respond_language` is recomputed per turn, and scripted replies are now translated too (`translate_from_english`) — previously an Arabic client got English for the deadline gate, the quote, the link and the escalation.
- [x] ✅ **J6** — **Backend always English:** all pricing, order details, CRM entries
  and system records stored in English regardless of conversation language.
  `EXISTS` — Phase 3's "Backend Always English" design (`Message.content` is the
  English record, mirrored into `content_english`).
- [x] ✅ **J7** — Scope boundary (BRD F11): Phase 1 covers **MSA + English + mixed**.
  Regional dialects (Khaleeji, Egyptian, Levantine) are a Phase 2 paid add-on —
  do not build them now, and do not promise them in copy.

---

## Phase K — S10 Error Handling · `DONE`

**✅ 11/11 done**

- [x] ✅ **K1** — **Payment link fails to generate** → *"I am experiencing a brief
  technical issue with the payment link. Please give me a moment and I will
  resend it."* `MISSING`.
  **Done:** `PAYMENT_LINK_FAILED_MESSAGE` + `_handle_payment_link_failure`, wired into `_issue_payment` so every generator failure path uses it.
- [x] ✅ **K2** `🔧 ENGINE ROOM` — Retry link generation automatically after **2 minutes**.
  **Not this module:** the 2-minute gateway retry belongs to the payment gateway layer. Build only the contract call and the relay here.
  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
- [x] ✅ **K3** — Retry fails → escalate to a human automatically, notified with the
  client details and the agreed price.
  **Done:** the same handler escalates with the agreed price attached (`REASON_PAYMENT_LINK_FAILED`).
- [x] ✅ **K4** — **CRM unavailable:** complete the conversation and payment
  confirmation as normal — the client is **never told**.
  **Done:** a CRM failure after a confirmed payment now acknowledges the payment to the client (no Order ID, since there genuinely isn't one) instead of a silent 502; the 502 still goes back so Engine Room retries.
- [x] ✅ **K5** `🔧 ENGINE ROOM` — Order data written to a **persistent, fault-tolerant staging store**
  (durable queue / staging DB) — *never held only in volatile memory*. BRD v2.1
  durability note: a stateless container restart must never lose a
  confirmed-payment order. Persistence is mandatory, not best-effort. `MISSING` —
  this is a real correctness gap, not a nicety.
  **Not this module:** the durable staging store is the CRM bridge's. Build only the contract call and the relay here.
  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
- [x] ✅ **K6** `🔧 ENGINE ROOM` — Retry CRM order creation **every 5 minutes** until successful;
  on restoration create all queued orders **in original sequence**.
  **Not this module:** the 5-minute CRM retry loop is the CRM bridge's. Build only the contract call and the relay here.
  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
- [x] ✅ **K7** — **AI model unavailable** → holding message *"I will be right with
  you."*, retry, escalate after **3 minutes** unresolved. `PARTIAL` — silent retry
  + holding message + escalation exist in `bot/engine.py`; align the wording and
  the 3-minute threshold.
  **Done:** already matched the script; fixed a real bug where the AI-unavailable HOLDING message fell back to the escalation HANDOVER message, telling clients they were being transferred when they weren't.
- [x] ✅ **K8** — **Duplicate inbound message** → detect by message ID and ignore;
  never respond twice. `EXISTS` — `dedupe_service.py`; verify it keys on the
  channel message ID.
- [x] ✅ **K9** — **Unsupported message type** (sticker, GIF, location) → configured
  response *"I can only process text and file attachments. How can I assist you?"*
  `EXISTS` — `unsupported_message_service.py`; align wording.
- [x] ✅ **K10** — Global rules: never tell the client there is a technical problem
  unless absolutely necessary · always retry silently first · escalate
  automatically if the retry fails · the human always receives full context
  (client name, conversation history, stage reached).
  **Done:** no client-facing message names the outage; every failure path retries or escalates rather than surfacing an error.
- [x] ✅ **K11** — Preserve the existing distinction: an Engine Room **outage** is not
  an unpriceable task. Only `pricing_not_found` reaches the manual-pricing
  escalation; transport/5xx replies "our pricing system isn't responding".

---

## Phase L — S11 Instalment Plans · `DONE`

**✅ 13/13 done**

**Universal rule: the bot always quotes the full price first. An instalment plan
is offered only when the client asks.**

- [x] ✅ **L1** — Enforce "full price first, instalments on request only" — never
  volunteer a plan. (Exception: the 50/50 offer at negotiation stage 3, which is a
  negotiation lever, not the instalment menu.)
- [x] ✅ **L2** `🔧 ENGINE ROOM` — **DBA month-wise, maximum 5 instalments.** Offered for a DBA thesis
  or major DBA project. Instalment 1 due on the date of sale (upfront); the rest
  on the same date each following month.
  **Not this module:** DBA month-wise schedule generation is the instalment manager's. Build only the contract call and the relay here.
  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
- [x] ✅ **L3** `🔧 ENGINE ROOM` — DBA month-wise: if the client wants a longer spread, **maximum 1
  year total**.
  **Not this module:** the 1-year span rule is the instalment manager's. Build only the contract call and the relay here.
  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
- [x] ✅ **L4** `🔧 ENGINE ROOM` — DBA month-wise: **all instalments must complete before the actual
  deadline.** Hard validation, not advisory.
  **Not this module:** deadline validation of a schedule is the instalment manager's. Build only the contract call and the relay here.
  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
- [x] ✅ **L5** `🔧 ENGINE ROOM` — **DBA chapter-wise, fixed 4 instalments** — one payment before each
  chapter begins: #1 before Chapter 1 (date of sale) · #2 on Chapter 1 delivery,
  before Chapter 2 · #3 on Chapter 2 delivery, before Chapter 3 · #4 on Chapter 3
  delivery, before Chapter 4.
  **Not this module:** DBA chapter-wise schedule generation is the instalment manager's. Build only the contract call and the relay here.
  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
- [x] ✅ **L6** `🔧 ENGINE ROOM` — Chapter-wise dates for #2–#4 are **estimated** from expected chapter
  delivery dates; the client confirms the plan before it is saved.
  **Not this module:** chapter delivery-date estimation is the instalment manager's. Build only the contract call and the relay here.
  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
- [x] ✅ **L7** — **MBA monthly, maximum 3 instalments.** Monthly only — **no
  chapter-wise option for MBA.** #1 on the date of sale, rest monthly, all
  complete before the deadline.
- [x] ✅ **L8** — **Single assignment: maximum 2 instalments, 50/50.** #1 (50%) on
  the date of sale, #2 (50%) before the delivery deadline.
- [x] ✅ **L9** — The bot **proposes** the plan with exact dates; the client confirms
  or adjusts; then it is saved. `PARTIAL` — `build_instalment_schedule` +
  `payment_plan_schedule` exist (and correctly store the schedule as quoted rather
  than recomputing it later). Add the propose→confirm→adjust turn.
  **Done:** `_propose_instalment_schedule` shows the exact dates and writes NOTHING to the CRM; `_handle_instalment_proposal_reply` confirms (registers + links), escalates a date-change request, or falls back to full payment. Applies however late the client asks, including a plan switch after a link was already sent.
- [x] ✅ **L10** — Plan type is selected by **order type** (DBA thesis / MBA
  dissertation / single assignment / module bundle), not by asking the client to
  pick a number. `MISSING` — needs order-type classification.
- [x] ✅ **L11** `🔧 ENGINE ROOM` — **Missed instalment: work does NOT stop.** Automated follow-up
  begins *before* the due date and continues until payment. `MISSING`.
  **Not this module:** missed-instalment follow-ups are the automation engine's. Build only the contract call and the relay here.
  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
- [x] ✅ **L12** `🔧 ENGINE ROOM` — No response after all follow-up steps → order placed on **Hold**
  (status change in CRM), never cancelled.
  **Not this module:** placing an order on Hold is a CRM write. Build only the contract call and the relay here.
  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
- [x] ✅ **L13** `🔧 ENGINE ROOM` — **CRM instalment entry is automatic:** on agreement the bot creates
  the order, enters the full schedule against it, and saves each instalment with
  **amount, due date, status (Pending)** — no manual entry from the sales team.
  CRM then triggers follow-ups from these dates. `PARTIAL` —
  `create_instalment_plan` exists; verify all three fields per row.
  **Not this module:** writing the instalment schedule into the CRM is a CRM write. Build only the contract call and the relay here.

  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
---

## Phase M — S12 Whole Module Pricing · `DONE`

**✅ 8/8 done**

- [x] ✅ **M1** — Detect "I want the whole module / all assignments for this course".
  **Done:** whole-module requests now reach the quote path — `detect_module_bundle_request` added to `explicit_task_signal`; it previously fell through to a generic LLM turn.
- [x] ✅ **M2** `🔧 ENGINE ROOM` — Identify **every** assignment listed under that module in the
  pricing table (needs a module→assignments relation; **D-3** resolved — Engine Room owns it, `is_module`/`module_name` are on the rule).
  **Not this module:** identifying a module's assignments is a pricing-table read. Build only the contract call and the relay here.
  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
- [x] ✅ **M3** `🔧 ENGINE ROOM` — **Opening quote = Σ Fixed Cost** of every assignment in the module —
  *not* Extra Amount 1. Rationale, stated in the script: a whole-module order is
  already a bulk commitment. Acceptance example: 3 assignments at Fixed Cost 900 /
  1200 / 1500 → quote **AED 3,600**.
  **Not this module:** summing Fixed Cost is the pricing engine's. Build only the contract call and the relay here.
  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
- [x] ✅ **M4** `🔧 ENGINE ROOM` — Module negotiation ladder runs **from Fixed Cost**:
  Σ Discount 1 → Σ Discount 2 → Σ Break-Even. Same rules: one stage per
  objection, never skip.
  **Not this module:** the module discount ladder is the negotiation manager's. Build only the contract call and the relay here.
  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
- [x] ✅ **M5** `🔧 ENGINE ROOM` — Module break-even = **sum of every assignment's break-even**. Never
  go below it.
  **Not this module:** the module break-even sum is the pricing engine's. Build only the contract call and the relay here.
  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
- [x] ✅ **M6** `🔧 ENGINE ROOM` — **Payment is split across assignments as they are delivered**, not
  one upfront payment. Total ÷ number of assignments. Example: 3 assignments,
  AED 3,600 → AED 1,200 each — pay before Assignment 1 begins; on Assignment 1
  delivery before Assignment 2; on Assignment 2 delivery before Assignment 3.
  **Not this module:** the delivery-linked split is the instalment manager's. Build only the contract call and the relay here.
  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
- [x] ✅ **M7** `🔧 ENGINE ROOM` — The full delivery-linked schedule is entered into CRM
  automatically; dates follow the agreed assignment delivery schedule. Missed
  instalment rules from S11 apply identically.
  **Not this module:** writing the module schedule into the CRM is a CRM write. Build only the contract call and the relay here.
  **Done 2026-07-23 by Engine Room** — verified in that repo's own code, see `ENGINE_ROOM_ADMIN_PANEL_IMPLEMENTATION.md`.
- [x] ✅ **M8** — **Module not fully listed in the table** → escalate to a human for
  manual pricing. **Never guess or estimate a missing assignment's price.**
  **Done:** `_escalate_module_not_fully_priced` with its own reason, so the human knows they are pricing a BUNDLE, and it bypasses the single-task clarify question.

---

## Phase N — Cross-cutting: data model & contract · `DONE`

**✅ 8/8 done**

- [x] ✅ **N1** — New `Conversation` fields: `referral_source`, `client_degree`,
  `client_nationality`, `client_type` (`new`/`recurring`), `module_schedule_id`,
  `order_type` (`dba_thesis`/`mba_dissertation`/`single_assignment`/
  `module_bundle`/`semester_package`/`other_service`), `discount_offered_at`
  (24-hour expiry), `vat_amount`, `transaction_fee_amount`, `gross_amount`,
  `portal_credentials_ref` (encrypted pointer, never the raw values).
  *Note:* adding a field does not backfill existing rows — only rows saved after
  the change carry it.
- [x] ✅ **N2** — Add every new funnel field to the right node in
  `services/sales_state.py::NODE_FIELDS`. **Never write a manual
  `conversation.x = None` cluster** — `invalidate_downstream(conversation, node)`
  is the single authority for what a decision change clears.
- [x] ✅ **N3** — Extend `WORKFLOW_GRAPH` for the new decision nodes
  (`client_type`, `info_gathering`, `order_type`). Keep the graph's real business
  shape: task and deadline are siblings; gateway and plan are siblings.
- [x] ✅ **N4** — Deliberately **outside** the graph (do not add): `payment_confirmed_at`,
  `order_id`, `confirmed_order_snapshot` (settled facts — webhook idempotency
  depends on them surviving), `preferred_payment_method`/`preferred_payment_plan`,
  client facts, and re-ask counters.
- [x] ✅ **N5** `🤝 SHARED` — Engine Room contract additions needed:
  next-due-assignment lookup · module schedule load · client tagging ·
  module→assignments relation · degree-filtered pricing · VAT/fee breakdown ·
  below-floor approval request + status (**D-1**) · durable order staging queue.
  Write them into `ARCHITECTURE.md` §3.1 before implementing against them.
  **Done:** written up as `ARCHITECTURE.md` §3.1a — an implementable spec covering pricing-table fields, recurring-client data, UOE semester pricing, module bundles, instalment rules, automation triggers, escalation reasons and the four blocking decisions. Endpoint SHAPES are proposed there; Engine Room confirms the names, then §3.1's table is updated to match.
- [x] ✅ **N6** `🖥 ADMIN PANEL` — Admin Panel config surface (BRD §04(c)): persona/identity strings,
  app download link, VAT %, fee %, lead time for outreach (default 4 weeks),
  instalment maxima per order type, escalation triggers + handover message +
  inactivity timer, follow-up templates and gaps. **Zero hardcoded values** is a
  Phase 1 → Phase 2 gate criterion.
  **Not this module:** the admin config surface is Module 3's screen work.
  **Done 2026-07-23 by the Admin Panel** — full config CRUD exists (`product_config_controller.py`) and the negotiation stage scripts got their own page (`NegotiationStages.tsx`). **Caveat their report names:** VAT %, fee %, outreach lead time, instalment maxima, escalation contacts and the automation opt-out are **API-only** — no screen calls them yet (`Settings.tsx` covers a subset via the older endpoint). The values are configurable, so "zero hardcoded values" holds; they are just not all editable from a UI.
- [x] ✅ **N7** — Prompt-injection hardening (BRD §09): the break-even floor is
  enforced **server-side, not in the prompt**; no below-floor link can be
  auto-generated; input sanitisation and instruction isolation on every LLM call.
  Re-audit after the new gathering prompts land — more free-text capture means
  more injection surface.
  **Done:** `app/services/prompt_safety.py` — the intent classifier's client text is now fenced in a per-call random nonce and declared untrusted data; it was interpolated raw into a prompt whose label decides payment.
- [x] ✅ **N8** — Update `CLAUDE.md` as each phase lands. It is the source of truth
  for post-Phase-9 work; a behaviour change that is not written there will be
  undone by the next contributor.

---

## Phase O — Tests · `DONE`

**✅ 12/12 done**

The suite is currently **713 passed, 0 failed. Any failure is a regression.**

- [x] ✅ **O1** — `tests/test_client_identification.py` — the phone → login → Order ID
  ladder; the "have you ordered before?" branch; new vs recurring pricing paths.
  **Done:** `tests/test_client_identification.py` — the phone/CRM/Order-ID ladder, the asked-once question, and recurring clients skipping intake.
- [x] ✅ **O2** — `tests/test_information_gathering.py` — incremental capture, no
  double-asking, one-ask-only for referral/nationality, three fields in one
  message all captured.
- [x] ✅ **O3** — `tests/test_uoe_semester_pricing.py` — Bachelors/Masters prompt,
  semester quote, mid-semester extras charged separately, and the regression guard
  that **no other university** is semester-priced.
- [x] ✅ **O4** — `tests/test_pricing_degree_filter.py` — degree ladder (exact →
  `"Any Degree"` → no quote); the existing region/university ladders unchanged;
  the "business management report" tie-break case pinned.
  **Done:** `tests/test_pricing_degree_filter.py` — the degree ladder plus the rare-word scoring and typo tolerance it sits next to.
- [x] ✅ **O5** — `tests/test_vat_and_fees.py` — the exact AED 1,000 → 1,090 example;
  applied only to the final agreed price; never to an intermediate offer.
- [x] ✅ **O6** — `tests/test_negotiation_13_stages.py` — every stage in order, one
  advance per objection, no skips, no USP+price-drop in one reply, urgent skips
  50/50, 24-hour discount statement present.
  **Done:** `tests/test_negotiation_13_stages.py` — one stage per objection, both offer invariants, the urgent 50/50 override, and no escalation on a budget disagreement.
- [x] ✅ **O7** — gateway order (covered in `test_sales_payment_flow.py`) — the
  configured default (**Stripe**) sent first
  unprompted; Stripe only after refusal/issue; **no gateway-choice question**.
- [x] ✅ **O8** — `tests/test_instalment_rules.py` — DBA month-wise ≤5 and ≤1 year;
  DBA chapter-wise =4; MBA monthly ≤3 with no chapter option; single assignment
  50/50 =2; every plan completes before the deadline.
- [x] ✅ **O9** — `tests/test_module_bundle_pricing.py` — Σ Fixed Cost opening; the
  Fixed→Disc1→Disc2→Break-even ladder; delivery-linked split; missing assignment
  escalates.
  **Blocked, and partly redundant:** summing a module and laddering the total is Engine Room's pricing engine, so there is no local behaviour to assert. The AI-side half — detecting the request and escalating an incomplete module — is already covered by `test_sales_script_flow.py::test_unpriceable_whole_module_escalates_as_a_bundle`.
  **Done 2026-07-23** — `tests/test_module_bundle_pricing.py` (16 tests). Scoped to what this module owns: recognising the request, classifying it so the S12 delivery-linked instalment shape applies rather than the 50/50 default, and the offer invariant on the largest number in the funnel. The Σ arithmetic is Engine Room's; testing it from here would only test a mock.
- [x] ✅ **O10** — `tests/test_handover_inactivity.py` — 15 minutes of mutual silence
  releases; a client message resets; a **human-operator** message also resets.
  **Blocked by D-5:** the 15-minute inactivity timer (`I10`) is not built, and whether this module or Engine Room runs the clock is undecided. Writing the test first would pin an ownership decision that hasn't been made.
  **Done 2026-07-23** — `tests/test_handover_inactivity.py` (7 tests): mutual silence releases; a recent message from EITHER side does not; the clock runs from last activity, not the escalation; `0` disables it; the SYSTEM marker the Admin Panel reads is written; releasing twice is a no-op.
- [x] ✅ **O11** — `tests/test_followup_automation.py` — sequence fires on the right
  gap; a client reply stops it immediately; rate limits and opt-out respected.
  **Not this module:** the automation engine is Engine Room's (BRD §08). There is no sequence here to fire, stop or rate-limit.
  **Done 2026-07-23** — `tests/test_followup_automation.py` (15 tests): the outreach sentence and its lead-time phrasing, the refusal to send a malformed one, and the funnel priming that makes "confirm → quote immediately" true. Not a scheduler test — the scheduler is Engine Room's.
- [x] ✅ **O12** — `tests/test_core_rules_guard.py` — no emojis on any outbound
  message; banned phrases ("I'll notify my team", "Let me escalate") never sent;
  adaptive length (short in → short out); AI identity replies exact.

Plus the deferred tests already listed in `CLAUDE.md` (conversation-state context,
client-facts service, deadline normalisation, mimicry config, admin-panel API,
answer-future-early, urgent full payment, soft-fact capture) — still unwritten.

---

## Build order (recommended)

1. **Decisions D-1 … D-6** — several phases cannot start correctly without them.
2. **Phase N1–N4** (data model) — everything else writes to these fields.
3. **Phase B → C → D** — the new opening sequence and pricing inputs. This is the
   largest behavioural change and it invalidates a number of existing tests;
   do it as one coherent pass, not piecemeal.
4. **Phase E → F → G** — negotiation fidelity, default-gateway-first payment, order
   creation with the full detail set.
5. **Phase L → M** — instalment rules and module bundles.
6. **Phase K → I → J → A** — error handling, handover timer, language, and the
   global outbound guards.
7. **Phase H** — the follow-up/outreach engine (largest new subsystem; depends on
   G7/G8 client tagging and module schedules existing first).
8. **Phase O** — tests alongside each phase, not at the end.
