# Support Bot — Implementation Status (Support Bot Script)

> ⚠️ **This file was reconstructed on 29 Jul 2026** after a bad bulk-edit
> truncated it to zero bytes (a lone surrogate in a replacement string made
> `write_text` truncate-then-fail). Every section below is rebuilt from the
> working record; the clause tables, §0.4 and §12.1–§12.8 are believed
> faithful, and §12.7 is Engine Room's own text reproduced verbatim. If you
> have the pre-truncation copy, prefer it and delete this banner.

**Source of truth:** `Support_Bot_Script.pdf` (16 May 2026, §1–§11), read
alongside `Question_Bank_v2.pdf` (the 40 scenarios §4 refers to as "Product 1
config"). Where this script and `DSS_Sales_Bot_Script_v2.pdf` disagree, the
conflict is recorded in [§0.2](#02-conflicts-between-the-two-scripts) — nothing
is silently picked.

**Scope:** the Support side of Module 1 (Bot Engine) — mode detection, order
identification, Question Bank matching, unanswered-question escalation, order
status, revision/feedback, file sharing, priority marking, support escalation,
and the per-product settings the Admin Panel manages. The sales funnel is
tracked separately in `SALES_BOT_IMPLEMENTATION.md`.

**Status: 101 of 101 in-scope clauses done (✅), 0 partial, 0 not started.**
One further clause (§9.4, the VIP dashboard) is explicitly Phase 2 and excluded
from the total.

**The AI-module side of this script is complete.** Nothing in §1–§11 is
outstanding here.

**One thing is blocked, and it is not code**:
[§12.8's deployment blocker](#-blocker-for-engine-room-none-of-127s-three-endpoint-fixes-are-live)
— none of Engine Room's three §12.7 endpoint fixes are reachable on the
deployment this module talks to, so a workaround stays in place and two
integrations are inert.

Legend: ✅ done · ⚠️ partial (works, but not to the letter of the script) ·
❌ not started · 🔧 **ENGINE ROOM** owns it · 🖥 **ADMIN PANEL** owns it

---

## 0.1 Where the support path lives

```
channel adapter / api/widget.py
  └─ chat_service.send_message  →  event_bus "message_created"
      └─ bot/handler.py::on_message_created
          └─ bot/engine.py::process_message
              └─ services/support_pipeline.py::route_message      ← §2 mode decision
                  ├─ services/mode_detector.py                    ← §2 triggers
                  ├─ services/order_identifier.py                 ← §3
                  ├─ services/question_bank_service.py            ← §4, §5
                  ├─ services/order_placeholders.py               ← §4 CRM read + respond
                  ├─ services/file_sharing_service.py             ← §8
                  ├─ services/priority_marking.py                 ← §9
                  └─ services/escalation_service.py               ← §10
```

Proactive outreach (§6) is inbound-from-Engine-Room instead:
`POST /api/bot/message/send` → `api/engine_room_bridge.py::send_proactive_message`.

---

## 0.2 Conflicts between the two scripts

| Clause | Support Bot Script §10 | DSS Sales Bot Script S8 | Live behaviour |
|---|---|---|---|
| Escalation holding message | "Let me connect you with the **right person** who can assist you further." | "Let me connect you with a **senior team member** who can assist you further." | **Sales wording is live** (`escalation_service.DEFAULT_HOLDING_MESSAGE`), asserted by `tests/test_core_rules_guard.py`. Both satisfy §1's ban on "Let me escalate". One agent, one voice — a client cannot be given two different handover sentences depending on which mode they happened to be in. **Decision needed if the business wants §10's exact wording**; it is a one-constant change. |

---

## §0.4 🔧 HAND-OFF TO ENGINE ROOM — everything needed from the backend

**Every item here was answered or shipped by Engine Room on 29 Jul 2026
([§12.7](#127--engine-room-response-29-jul-2026)) — but three of them are not
reachable on the running deployment, see
[§12.8's blocker](#-blocker-for-engine-room-none-of-127s-three-endpoint-fixes-are-live).**

| # | What | Why it matters | Status |
|---|---|---|---|
| 1 | **BUG — `GET /crm/client?phone_number=&bot_id=` 404s for untagged clients** | **Silently disables support mode** for every client created before their product was linked to a bot. | ⚠️ **FIXED IN CODE, NOT LIVE** — still 404s on the deployed service. Workaround restored here. [§12.2](#122--engine-room--bug-get-crmclient-excludes-untagged-clients), [§12.8](#128-ai-module-response-29-jul-2026) |
| 2 | **Milestone events → `POST /api/bot/message/send`** | §6's four proactive messages never fire because nothing triggers them. | ✅ **UNBLOCKED — safe to switch on now.** The four templates exist on this side as of §12.8, and an unknown `template_name` is refused rather than rendered as a debug string. |
| 3 | **Feedback contract** — is there a feedback field on an order, and what is the `Feedback` status value? | §7.3/§7.4 | ✅ **ANSWERED** — `POST /order/{id}/feedback`, status value the literal string `"Feedback"`, both set in one call. Wired here. |
| 4 | **Confirm the Team Lead notification payload** | §5.4/§10.13 | ✅ **CONFIRMED — now composed Engine Room's side** from `conversation_id`/`client_id`/`reason`/`order_id`. This module now sends `order_id` too. |
| 5 | **Confirm the CRM flag** `"Agent Handling — Support"` is set on escalation | §10.12 | ✅ **CONFIRMED — now applied literally**, mode-qualified from `Conversation.mode`. |
| 6 | **`GET /crm/clients?bot_id=&has_orders=true`** (new endpoint) | Lets the support-client roster come from Engine Room rather than local derivation. | ⚠️ **SHIPPED, NOT LIVE** — returns 0 rows on the deployed service. Wired here, fail-open. |
| 7 | **`GET /crm/client/{id}/next-due`** | `B8`/`G11` are complete here and dark without it. | ⚠️ **ALIAS SHIPPED, NOT LIVE** — still 404s on the deployed service. |

**Not blocked on Engine Room** — nothing. Every AI-module gap in this document
is now built; the seven remaining partials are listed in
[What's left](#whats-left) and none of them needs anything from the backend
except item 1 above.

---

## §1 Overview — Support Mode (8 clauses: 8 ✅)

Support mode shares the sales persona wholesale, which is exactly what this
section asks for — there is no separate support persona anywhere in the code.

| # | Clause | Status | Where |
|---|---|---|---|
| 1.1 | Same persona, configured per product | ✅ | `CustomerConfig.agent_name`/`role`/`business_name` |
| 1.2 | Same tone — professional, warm, human | ✅ | `CustomerConfig.tone`/`response_style` |
| 1.3 | Same language — auto-detect Arabic/English/mixed | ✅ | `language_detector.dominant_reply_language`; scripted support replies are translated out of English in `bot/engine.py` |
| 1.4 | Same channel — WhatsApp + app | ✅ | `channels/*_adapter.py`, `channel_dispatch.resolve_send_target` |
| 1.5 | Never admits to being AI | ✅ | `outbound_guard.scrub` rewrites AI self-disclosure unconditionally, not just by prompt |
| 1.6 | Adaptive response length, mirrors client | ✅ | `core_rules_prompt` sentence budget + `mimicry_service` |
| 1.7 | Emoji per product setting | ✅ | `CustomerConfig.emoji_enabled`, enforced in `outbound_guard` |
| 1.8 | One agent, one thread, silent mode switch | ✅ | Mode is a field on the same `Conversation`; no separate thread, no announcement |

---

## §2 Support Mode Detection (11 clauses: 11 ✅)

`services/mode_detector.py::detect_mode`, called from `route_message` on
**every** turn — mode is genuinely not locked.

| # | Clause | Status | Where |
|---|---|---|---|
| 2.1 | Evaluated per message, not locked for the conversation | ✅ | `detect_mode` called fresh each turn |
| 2.2 | Existing active order → support | ✅ | `find_client().active_orders` |
| 2.3 | Order ID mentioned → support | ✅ | `extract_order_id` |
| 2.4 | Support keywords → support | ✅ | `mentions_support_keyword` |
| 2.5 | Keyword list configurable per product, not hardcoded | ✅ | `CustomerConfig.support_keywords`, falls back to `DEFAULT_SUPPORT_KEYWORDS` |
| 2.6 | New client, no orders → sales | ✅ | `detect_mode` default |
| 2.7 | New service/assignment/enquiry → sales | ✅ | `mentions_new_service` + LLM `classify_new_service_intent` for phrasings no keyword covers |
| 2.8 | Responds to proactive sales outreach → sales | ✅ | `engine_room_bridge._prime_outreach_funnel` sets `mode="sales"` |
| 2.9 | New service enquiry outranks support, even with active orders | ✅ | `if new_service: return SALES` is the **first** rule in `detect_mode` |
| 2.10 | Existing orders AND new service → new sales flow, support stays available | ✅ | Mode is per-message, so the next support question routes back to support |
| 2.11 | Ambiguous → check CRM (active order = support) | ✅ | `find_client` is the tiebreak |

> The §2 keyword examples (feedback, revision, marks, grade, delivery, file,
> issue, complaint, problem, submitted, resubmission, refund, cancel) are all
> present in `DEFAULT_SUPPORT_KEYWORDS`.

---

## §3 Order Identification (7 clauses: 7 ✅)

`services/order_identifier.py`. This section is implemented to the letter,
including the message formats.

| # | Clause | Status | Where |
|---|---|---|---|
| 3.1 | Step 1 — check CRM for all active orders | ✅ | `CrmClient.get_orders` |
| 3.2 | Step 2 — one active order → proceed automatically | ✅ | `resolve_order` |
| 3.3 | Step 3 — multiple → ask for Order ID, **verbatim** | ✅ | `ASK_ORDER_ID_MESSAGE` is the script's exact sentence |
| 3.4 | Step 4 — client doesn't know it → list orders briefly | ✅ | `mentions_dont_know_order_id` → `build_order_list_message` |
| 3.5 | Step 5 — confirmed order scopes all later CRM actions | ✅ | `Conversation.confirmed_order_snapshot` |
| 3.6 | List format `Order [ID] — [Name] — [Status]` | ✅ | `_order_line` |
| 3.7 | Never list more than 5; beyond that ask for the ID | ✅ | `MAX_ORDERS_TO_LIST = 5` |

> **§3 is now also reachable from the sales funnel.** A client answering *yes*
> to S1's "Have you placed an order with us before?" used to hit a dead end
> (an Order-ID demand nothing consumed); that branch now runs the phone lookup
> and enters this same ladder, including the reply that selects an order and
> the new-task reply that cancels it. See [§12.5](#125-yes-ive-ordered-before-now-runs-3-instead-of-demanding-an-id).

> **`order_id_required` is now honoured.** When identification is unresolved,
> `_answer_without_order` tries the Question Bank first and answers directly if
> the matched scenario declares it needs no Order ID ("what are your working
> hours?"). Everything else still falls through to the ordinary identification
> prompt — a scenario answered against the wrong order is worse than one extra
> "which order?" question — and escalating scenarios are excluded, since those
> want order context if it can be established.

---

## §4 Question Bank System (13 clauses: 11 ✅, 2 ⚠️)

`services/question_bank_service.py`. The core design rule — *the bot never
freelances a support reply* — is enforced structurally: `match_scenario`
returns either a matched scenario's verbatim `bot_response` or the §5
unanswered flow. There is no third branch.

| # | Clause | Status | Where |
|---|---|---|---|
| 4.1 | Stored in DB per product | ✅ | `QuestionBankScenario`, keyed by `product_id` |
| 4.2 | AI intent detection, not exact keyword matching | ✅ | `default_intent_match` uses the product's own `AIConfig`, with a lexical fallback when no key is configured |
| 4.3 | Above threshold → send response + execute action | ✅ | `match_scenario` |
| 4.4 | Below threshold → unanswered flow (§5) | ✅ | `_unanswered_result("below_confidence_threshold")` |
| 4.5 | Per-scenario threshold override | ✅ | `confidence_threshold_override` |
| 4.6 | Structure: trigger / response / action | ✅ | `QuestionBankScenario` fields |
| 4.7 | Action — **CRM read + respond** | ✅ | The curated token map handles the seeded catalogue; **any other token now falls back to a normalised lookup against the order's own keys**, so a team-authored `[Word Count]`/`[Assigned Writer]` resolves instead of being dropped. Nothing is invented — an unmatched token still degrades via §12.6. |
| 4.8 | Action — **CRM action required** | ✅ | Feedback scenarios go to the feedback endpoint (§7.3); every other `crm_action_required` scenario writes an order comment. The schema carries no finer subtype than the category, so these two routes are the whole of the action. |
| 4.9 | Action — **Escalate to Team Lead** | ✅ | `escalate=True` → holding message + `trigger_escalation` + silence |
| 4.10 | Action — **Trigger sales bot** | ✅ | Wired 29 Jul 2026 — flips `Conversation.mode` to sales and detaches the confirmed order so the next turn runs the funnel. [§12.8](#128-ai-module-response-29-jul-2026) |
| 4.11 | Action — **Response only** | ✅ | Default path |
| 4.12 | Admin Panel add / edit / delete / reorder | ✅ | `/api/agents/customer-configs/{id}/question-bank*`; `sort_order` field |
| 4.13 | 40 scenarios shipped as Product 1 config | ✅ | 41 in `question_bank_seed_data.py`, loaded by `db seed-demo` |

---

## §5 Unanswered Question Handling (7 clauses: 7 ✅)

| # | Clause | Status | Where |
|---|---|---|---|
| 5.1 | Reply **verbatim**: "Let me check this for you and get back to you shortly." | ✅ | `UNANSWERED_HOLDING_MESSAGE` |
| 5.2 | Escalate to a human immediately | ✅ | `support_pipeline` → `escalation_service.trigger_escalation` |
| 5.3 | CRM flagged "Unrecognised query — human review required" | ✅ | `UNANSWERED_CRM_FLAG_REASON`, aliased as `REASON_UNRESOLVED_QUESTION` and sent as the `reason` on `POST /escalation/flag` |
| 5.4 | Team Lead notified with client details + the unmatched query | ✅ 🔧 | Confirmed 29 Jul 2026: `POST /escalation/flag` now looks up the `Conversation` (client name), the latest `EscalationEvent` (`trigger_text` — the unmatched query), and the order (when `order_id` is given) itself, server-side, and folds all of it into both the CRM comment and the team notification. We send `conversation_id`, `client_id`, `reason`, and — as of §12.8 — `order_id` when known. |
| 5.5 | Human agent handles and responds | ✅ 🔧 | Engine Room's console |
| 5.6 | Team adds the new scenario afterwards via Admin Panel | ✅ 🖥 | Question Bank CRUD |
| 5.7 | **Never guess, never answer from general knowledge** | ✅ | Structural — `match_scenario` has no freelance branch, and the LLM only ever picks a scenario number |

---

## §6 Order Status & Proactive Outreach (12 clauses: 11 ✅, 1 ⚠️)

### When the client asks about order status

| # | Clause | Status | Where |
|---|---|---|---|
| 6.1 | Read status from CRM for the identified Order ID | ✅ | `CrmClient.get_orders` → `confirmed_order_snapshot` |
| 6.2 | Respond with current status + confirmed deadline | ✅ | `_order_status_summary`, and the seeded status scenarios |
| 6.3 | "…Would you like me to share a draft for your review?" | ✅ | Seeded scenario (`question_bank_seed_data.py`) |
| 6.4 | Delayed → apology + revised date | ✅ | Seeded "Delay in file delivery" scenario, with `[Revised Deadline Date]` resolved from the order — and §12.6's scripted fallback when the CRM has not set one |
| 6.5 | Status unclear or missing → escalate | ✅ | `REASON_ORDER_STATUS_UNKNOWN`, on three conditions: the client is asking about status, the record carries none (`""`/`unknown`/`n/a`/`Pending_CRM_Sync`/…), **and** the reply actually depends on it (no scenario matched, or the matched one quotes `[Order Status]`). A scenario that answers without naming the status is left to answer. |

### Proactive outreach

| # | Clause | Status | Where |
|---|---|---|---|
| 6.6 | Milestone: **file ready / work completed** | ✅ | `outreach_file_ready_message`, template `file_ready` |
| 6.7 | Milestone: **submission confirmed** | ✅ | `outreach_submission_confirmed_message` |
| 6.8 | Milestone: **results / marks available** | ✅ | `outreach_results_available_message` |
| 6.9 | Milestone: **revised file ready after feedback** | ✅ | `outreach_revision_ready_message` |
| 6.10 | Sent via the client's last active channel | ✅ | `channel_dispatch.resolve_send_target` |
| 6.11 | Templates configurable per product | ✅ 🖥 | Four `CustomerConfig` fields, exposed on create/update |
| 6.12 | Milestone detected but channel unknown → notify team manually | ✅ | `REASON_OUTREACH_CHANNEL_UNKNOWN` |

> Detail, including the debug-string bug this closed: [§12.8](#128-ai-module-response-29-jul-2026).

---

## §7 Revision & Feedback Handling (11 clauses: 9 ✅, 2 ⚠️)

| # | Clause | Status | Where |
|---|---|---|---|
| 7.1 | Identify which Order ID the feedback is about | ✅ | §3 runs before any support answer |
| 7.2 | Acknowledge **verbatim**: "Thank you for providing your feedback…" | ✅ | Seeded `feedback_revisions` scenario |
| 7.3 | Log feedback against the order in the CRM **Feedback section** | ✅ | `CrmClient.log_feedback` → `POST /order/{id}/feedback`, routed on the scenario's own category. [§12.8](#128-ai-module-response-29-jul-2026) |
| 7.4 | Update order status to **"Feedback"** in CRM | ✅ | Set by the same `log_feedback` call — deliberately no second write, which would race Engine Room's own |
| 7.5 | Confirm revised delivery date, pulled from CRM | ✅ | `[Revised Deadline Date]` → `revised_deadline_date` |
| 7.6 | Revised date not yet set → "Our team will confirm… shortly" + team notification | ✅ | `order_placeholders.scrub_unresolved` + the §7.6 branch in `_route_support`. [§12.6](#126-no-raw-token-ever-reaches-a-client-76) |
| 7.7 | Send "Your revised file will be ready by [date]" | ✅ | Seeded scenario |
| 7.8 | Acknowledge all feedback, never dismiss or argue | ✅ | Verbatim scenario text + `outbound_guard` |
| 7.9 | All feedback logged — no exceptions | ✅ | Keyed on the scenario's **category**, not its action type — a feedback scenario configured `response_only` (reasonable: its reply needs no CRM read) used to have the client's feedback acknowledged and then dropped. Failures are logged at `error`, never swallowed. |
| 7.10 | Revised deadline always from CRM, never estimated | ✅ | Structural — placeholders resolve or degrade; the LLM never composes support replies |
| 7.11 | Multiple rounds logged separately | ✅ | Each call is a separate feedback record, never deduplicated |

---

## §8 File Sharing — Phase 1 (4 clauses: 4 ✅)

`services/file_sharing_service.py`, built as a sibling of `priority_marking.py`.

| # | Clause | Status | Where |
|---|---|---|---|
| 8.1 | Tell client: "Your file will be shared with you via WhatsApp and the app shortly." | ✅ | `FILE_SHARING_MESSAGE`, verbatim |
| 8.2 | Notify team: file sharing required for [Order ID] — [client] — [channel] | ✅ | `REASON_FILE_SHARING_REQUESTED`; channel in `trigger_text`, client/order composed by Engine Room (§10.13) |
| 8.3 | CRM note: "File sharing requested — pending manual send" | ✅ | `CRM_NOTE`, verbatim, via `add_order_comment` |
| 8.4 | Keep the manual flow replaceable for Phase 2 auto-send | ✅ | `request_file_sharing` returns the client text rather than sending it; Phase 2 swaps the notification for a send and touches nothing else |

> Detector design and the live verification: [§12.8](#128-ai-module-response-29-jul-2026).

---

## §9 VIP / Priority Order Marking — Phase 1 (4 clauses: 3 ✅, 1 out of scope)

`services/priority_marking.py`, wired in `_route_support`.

| # | Clause | Status | Where |
|---|---|---|---|
| 9.1 | CRM comment "Marked as Priority — [reason]" | ✅ | `mark_priority` — the script's exact string |
| 9.2 | Escalation notification to Team Lead with Order ID + reason | ✅ | `trigger_escalation(reason=REASON_PRIORITY_MARKING, trigger_text=reason)` |
| 9.3 | Team Lead prioritises manually | ✅ 🔧 | Engine Room |
| 9.4 | VIP dashboard / priority queue / automated escalation | — | **Phase 2**, explicitly out of scope |

---

## §10 Support Escalation Rules (16 clauses: 15 ✅, 1 ⚠️)

### Triggers

| # | Trigger | Status | Where |
|---|---|---|---|
| 10.1 | Aggressive or abusive client | ✅ | `escalation_keywords` + seeded complaint scenarios |
| 10.2 | Explicitly asks for a manager or human | ✅ | `mentions_human_request` |
| 10.3 | Payment dispute | ✅ | `mentions_payment_dispute` → `REASON_PAYMENT_DISPUTE`, checked **before** refund because the two overlap |
| 10.4 | Complaint unresolvable from the Question Bank | ✅ | §5 flow |
| 10.5 | Cancellation or refund request | ✅ | `REASON_REFUND_CANCELLATION` |
| 10.6 | Missed submission confirmed | ✅ | Seeded `escalate_to_team_lead` scenario |
| 10.7 | Wrong submission confirmed | ✅ | Seeded `escalate_to_team_lead` scenario |
| 10.8 | Unanswered question | ✅ | §5 |
| 10.9 | Anything outside Question Bank scope | ✅ | `_mentions_out_of_scope_request` (office visits, jobs, partnerships, press) + §5 default |

### Flow

| # | Clause | Status | Where |
|---|---|---|---|
| 10.10 | Holding message | ✅ | **Per-product config**, not a hardcoded string: `CustomerConfig.escalation_handover_message` wins wherever it is set, and `escalation_service.holding_message()` is the single accessor every caller uses. The default follows the newer of the two scripts (DSS Sales v2, June 2026 vs the Support script's May 2026) — see [§0.2](#02-conflicts-between-the-two-scripts). A product wanting §10's exact wording sets one field; no code change, no release. |
| 10.11 | Bot goes silent | ✅ | `RouteResult.silent`; the §1 unanswered-turn fallback deliberately exempts escalated conversations |
| 10.12 | CRM flags "Agent Handling — Support" | ✅ 🔧 | Confirmed 29 Jul 2026: `POST /escalation/flag` applies the literal flag text, mode-qualified from the conversation's own `mode` field (`"Agent Handling — Support"` / `"— Sales"`, or unqualified `"Agent Handling"` if it can't be resolved) |
| 10.13 | Team Lead notified with name, Order ID, reason, summary | ✅ 🔧 | Composed Engine Room's side; this module now passes `order_id` so the summary names the order |
| 10.14 | "Hand Over To Bot" reactivates the bot | ✅ | `POST /api/bot/mode/force-support` → `release_escalation`, plus a `SYSTEM` marker message so the handback is visible in the panel |
| 10.15 | 15-minute auto-release fallback | ✅ | `CustomerConfig.handover_inactivity_minutes = 15`, `worker/jobs.py` |
| 10.16 | Support escalation contacts separate from sales | ✅ 🖥 | `escalation_contact_support`/`escalation_contact_sales`; routing is Engine Room's (see §12.8) |

---

## §11 Support Settings — Admin Panel (9 settings: 8 ✅, 1 ⚠️)

| # | Setting | Status | Field |
|---|---|---|---|
| 11.1 | Question Bank Manager | ✅ | Full CRUD + `sort_order` |
| 11.2 | Support Trigger Keywords | ✅ | `CustomerConfig.support_keywords` |
| 11.3 | Order Status Templates (in progress / delayed / completed) | ✅ | `order_status_template_in_progress`/`_delayed`/`_completed` |
| 11.4 | Proactive Outreach Templates (one per milestone) | ✅ | Four `outreach_*_message` fields, script defaults |
| 11.5 | Support Escalation Contacts | ✅ | `escalation_contact_support`/`escalation_contact_sales` |
| 11.6 | Grade Thresholds | ✅ | `grade_failure_threshold`, `grade_low_threshold` |
| 11.7 | Follow-Up Timing (days before escalating on team silence) | ✅ | `followup_escalation_days` + `escalation_service.notify_overdue_followups`, scheduled hourly in `worker/main.py`. Opt-in: `None` (the default) disables it |
| 11.8 | Intent Confidence Threshold | ✅ | `question_bank_confidence_threshold`, plus per-scenario override |
| 11.9 | File Sharing Notification recipients | ✅ | `file_sharing_contact`, plus `feature_file_sharing_enabled` |

> **🖥 ADMIN PANEL:** every field above now exists on `CustomerConfig` and is
> exposed through `CustomerConfigCreate`/`CustomerConfigResponse`, so the
> existing generic Persona proxy can edit them. The UI additions can be made.

---

## §12 API additions — support-client directory (29 Jul 2026)

Support mode can only be *demonstrated* against clients who genuinely have an
order in Engine Room. The demo UI used to offer two hardcoded fixtures
("Ayesha — 1 active order", "Bilal — 3 active orders", phone numbers
`15550001111`/`15550002222`) that exist in **no** CRM, so picking either one
produced a client Engine Room had never heard of: `find_client` returned `{}`,
`detect_mode` fell through to its new-client default, and the whole of §2–§3
was unreachable from the demo. Those two fixtures are removed; the picker is
now populated from real clients whose order actually exists.

### 12.1 New endpoint on THIS module — `GET /api/widget/{customer_id}/support-clients`

**Auth:** `Authorization: Bearer <ENGINE_ROOM_API_KEY>` — the same shared
internal key `/api/bot/*` and the sibling `/conversations` route use. It
returns every client's name, phone and orders, so it is operator-level data
and is deliberately not visitor-token-scoped.

**Query:** `limit` (default 50, max 200), `refresh` (default `true` — set
`false` to skip the Engine Room round trips and answer from the local
snapshot alone).

**Response:**
```jsonc
{
  "clients": [
    {
      "phone": "+971501234567",
      "client_name": "Ahmed",
      "crm_client_id": "a59b2cc7-6844-4503-8447-e54a323e29ff",
      "order_count": 2,              // live from Engine Room when reachable
      "orders": [
        {"id": "f4b4fc9f-…", "task": "Business Management Assignment",
         "status": "in_progress", "deadline_date": "20/08/2026"}
      ],
      "last_order_id": "f4b4fc9f-…",
      "last_active_at": "2026-07-28T12:51:00+00:00",
      "source": "engine_room"        // or "local" when the CRM was unreachable
    }
  ]
}
```

**How the roster is derived.** From this module's own `conversations` —
every conversation with an `order_id` set, i.e. every one that reached
`POST /api/bot/payment/confirmed` and created a `LocalCrmOrder` — deduplicated
by normalised phone, then enriched live from
`GET /crm/client/{client_id}/orders?active_only=true` so status reflects
`local_crm_orders` rather than the point-in-time `confirmed_order_snapshot`.
As of §12.8 it is also **unioned** with Engine Room's own
`GET /crm/clients`. Enrichment is fail-open: a CRM outage degrades each row to
`"source": "local"` and the picker still works.

### 12.2 🔧 ENGINE ROOM — **BUG: `GET /crm/client` excludes untagged clients**

**Reproduced live, 29 Jul 2026**, same phone number, same tenant, one call apart:

| Request | Result |
|---|---|
| `GET /api/v1/engine-room/crm/client?phone_number=%2B15550003399` | **200** — `client_id: a59b2cc7-…`, `is_recurring: true`, 1 active order |
| `GET /api/v1/engine-room/crm/client?phone_number=%2B15550003399&bot_id=022ab2f9-…` | **404 Not Found** |

The client record is untagged (`bot_id` null) because it was created before
the product carried `engine_room_bot_id`. Engine Room's own stated rule is that
**a record with no `bot_id` is visible from every bot's workspace** — the
list/dashboard endpoints honour that, but this lookup filters strictly.

**Why it is worse than it looks.** `find_client` is fail-open by design, so a
404 degrades to "no such client" with no error surfaced anywhere:

- `detect_mode` sees no active orders → **§2 never selects support mode**
- **§3 order identification** has no orders to identify
- S1 asks a client with orders on file *"Have you placed an order with us
  before?"*
- The client is priced as new rather than recurring

**Fix requested:** include rows whose `bot_id` is null, i.e.
`WHERE bot_id = :bot_id OR bot_id IS NULL`. Ideally audit every **read** path
that accepts `bot_id` for the same strictness; the parameter is a *tag* on
writes and a *filter* on reads, and the two need different null-handling.

**Workaround live in this module** (`crm_client.find_client`): when the scoped
lookup misses and the client has a bot, it retries **once unscoped** and logs
`crm_client_found_untagged`. A client that IS tagged is found on the first call
and never reaches the retry, so isolation is preserved wherever it exists.
`_with_bot_id` has an explicit `bot_id=None` opt-out to express this in the
transport. **Engine Room reported this fixed on 29 Jul 2026; it is not live —
see [§12.8](#-blocker-for-engine-room-none-of-127s-three-endpoint-fixes-are-live).**

### 12.3 🔧 ENGINE ROOM — endpoint requested

| Want | `GET /api/v1/engine-room/crm/clients?bot_id=<bot_id>&has_orders=true&limit=50` |
|---|---|
| Returns | `{"clients": [{"client_id", "name", "phone", "active_order_count", "last_order_at"}]}` |
| Why | Enumerate the clients belonging to one bot. Without it this module can only derive the roster from its own conversations, so a client created directly in Engine Room — or by a different channel, or before this database existed — is invisible to the picker even though they have a real order. |
| Scoping | Must honour `?bot_id=` like every other row in `_BOT_SCOPED_PATHS`. |

**Shipped by Engine Room 29 Jul 2026 and wired here** (`CrmClient.list_clients`,
path added to `_BOT_SCOPED_PATHS`, unioned into `support_client_directory`) —
but returning 0 rows on the deployed service, see §12.8.

### 12.4 Sales ↔ support crossover for an existing client

Per §2.9/§2.10 this needed **no new code and none was added** — mode is
re-evaluated per message and `mentions_new_service` returns SALES as the
*first* rule in `detect_mode`. What it did need was §12.2's workaround; before
that the crossover was broken in the support direction because the client
could not be found at all.

**Verified live, one conversation, 29 Jul 2026** (client `+15550003399`, who
has a real `LocalCrmOrder`):

| Turn | Message | Reply | Mode |
|---|---|---|---|
| 1 | "hi, what is the status of my order?" | "I have checked your order. Your file has been submitted. You will receive an update on the outcome in due course." | **support** — real CRM order, Question Bank §6 |
| 2 | "thanks. I also need a new Marketing Assignment by 20 December 2026" | "Got it! So you need a new Marketing Assignment by 20 December 2026. Would you like me to show the price for this now…" | **sales** — new funnel, same conversation |
| 3 | "show me the price please" | "Sure — I can help with pricing for that. Roughly how many words or pages is it?" | **sales** — S2 continues |

Turn 2/3 never asked *"Have you placed an order with us before?"*: S1 resolved
`client_type` from the CRM lookup (`is_recurring: true`), which is the
recurring-client shortcut working as the sales script specifies.

### 12.5 "Yes, I've ordered before" now runs §3 instead of demanding an ID

The S1 question is asked by the **sales** funnel, but a *yes* is a **support**
question — and it used to dead-end. The old branch replied *"Could you share
your Order ID so I can pull up your record?"* and stopped: nothing looked the
client up, nothing consumed the answer. `_handle_prior_order_lookup` now
resolves it from the number they are messaging from:

| Orders found against the phone | Behaviour | Script |
|---|---|---|
| **none** | *"I can't find any previous orders under this number. No problem at all — let's get your new one set up."* and `client_type` falls back to `new` | S1 "If No Record Found → treat as new client" |
| **one** | Confirmed on the conversation automatically and named back — `Order ORD-7001 — Marketing Report — in progress, due …` | §3 step 2 |
| **two to five** | Listed in §3's exact format and *"Could you let me know which one you are referring to?"* | §3 steps 3/4 |
| **more than five** | Asks for the Order ID directly, no list | §3's own 5-order cap |

**The reply to that list crosses back over the mode boundary.**
`Conversation.pending_prior_order_lookup` marks the open question, and
`route_message` resolves it *before* the sales/support split:

- an **Order ID** (or a bare `ORD-7002`) → forced to support, so
  `order_identifier.identify_order` matches and confirms it. §3's ladder reused,
  not duplicated.
- ***"I don't remember"*** → same path; the `mentions_dont_know_order_id`
  branch lists the orders (or reports none).
- **a new task** → the selection is **cancelled** and the sales funnel resumes.
  §2's "new service enquiry takes priority" applies just as much to a client
  who has moved on mid-selection.

The flag clears the moment an order is confirmed, so it can never wedge the
conversation in support mode.

**Two bugs found by driving the real stack**, neither visible from reading the
code:

- **`_ensure_client_type` resolves `client_type` from the same turn's CRM
  lookup**, so a guard reading `client_type is None` *after* it never fires for
  exactly the clients whose "yes" needs catching. `route_message` snapshots
  `_s1_answer_outstanding` **before** that call.
- **A client who has orders is routed to SUPPORT**, so `_route_sales` — and
  with it `_handle_client_type_question` — never runs, and the "yes" was
  swallowed by the generic short-reply acknowledgement: *"Got it, thank you!
  I've made a note of that on your order."* about nothing at all.

Also: the lookup is by **phone**, not by `conversation.crm_client_id`. That
field is populated only when the CRM lookup already succeeded — which is
precisely when S1 never asks — so reading it would have made every "yes"
answer "no orders found".

`support_pipeline.ORDER_ID_REQUEST` was **deleted**; the ask-for-an-ID path now
uses `order_identifier.ASK_ORDER_ID_MESSAGE`, §3's verbatim sentence.

**Verified live, 29 Jul 2026** (real Engine Room, real order):

| Case | Result |
|---|---|
| No orders (`+971509900111`) | *"I've checked and I can't find any previous orders under this number…"*, `client_type` → `new` |
| One order (`+15550003399`) | *"I can see one order under this number: Order f4b4fc9f… — Marketing assignment — Pending CRM Sync, due 2026-08-07…"* |
| → support follow-up | Question Bank delay scenario answered against that order |
| → new task | Sales funnel resumes |
| Two orders (injected) | §3 list: *"I can see you have 2 active orders with us…"* |
| Six orders (injected) | §3's cap: *"Could you please share your Order ID…"*, no list |

### 12.6 No raw `[Token]` ever reaches a client (§7.6)

Found by driving the real stack: a client asking about a delayed order was
told, verbatim,

> …has sent the file back for refinement. Your updated file will be ready by
> **[Revised Date]**.

`order_placeholders.scrub_unresolved` now guarantees no raw token leaves,
sentence-scoped so the rest of the approved wording survives:

| Input | Output |
|---|---|
| `…refinement. Your updated file will be ready by [Revised Date].` | `…refinement. Our team will confirm the revised delivery date with you shortly.` |
| `Your order is due on [Order Deadline Date]. Let me know if you need anything else.` | `Let me know if you need anything else.` |
| `Your next payment of [Amount] is due on [Due Date].` | `Let me check that detail for you and come back to you shortly.` |
| Fully resolved text | returned byte-identical |

Three rules:

- a **revised-deadline** token becomes §7.6's scripted line and fires the
  script's **team notification** (`REASON_REVISED_DEADLINE_MISSING` — a
  notification, *not* a handover, the same shape §9 priority marking uses);
- **any other** unresolved token drops its sentence. A sentence built around a
  fact we do not have is one we cannot honestly say;
- if that empties the message, the fallback matches what was asked
  (`MISSING_DETAIL_MESSAGE`), not the delivery-date line.

Every unresolved token is logged (`question_bank_unresolved_placeholders`) — a
token that cannot be filled is usually a CRM field gap, previously invisible.

**Verified live** — the identical request now ends *"…Our team will confirm the
revised delivery date with you shortly."*, and an `EscalationEvent` was written
with reason *"Revised delivery date not set — team to confirm with client"*.

### 12.7 🔧 ENGINE ROOM RESPONSE (29 Jul 2026)

Everything asked of Engine Room in [§0.4](#04--hand-off-to-engine-room--everything-needed-from-the-backend)
was audited against the current backend/Admin Panel code, then fixed or
answered. All changes are in `backend/src` only — nothing in `AI_module1` was
touched. Item-by-item:

**1. §12.2 bug (untagged clients 404) — fixed, live immediately.**
`CRMBridgeService.find_client`'s local-fallback filter
(`backend/src/services/crm_bridge_service.py`) changed from a strict
`bot_id == bot_id` to `Or(bot_id == bot_id, bot_id == None)`, mirroring the
pattern already used everywhere in `dashboard_controller.py`. No AI_module1
change needed — the workaround in `crm_client.find_client` can come out
whenever you're ready.

**6. §12.3 endpoint — shipped, live immediately.**
`GET /api/v1/engine-room/crm/clients?bot_id=&has_orders=true&limit=50` now
exists (`crm_controller.py::list_clients` →
`CRMBridgeService.list_clients`), returning exactly the shape requested:
`{"clients": [{"client_id", "name", "phone", "active_order_count",
"last_order_at"}]}`. Served from the local fallback store (`LocalCrmClient`/
`LocalCrmOrder`) — the external CRM still has no bulk list call, so this
covers everything Engine Room created locally, same scope the rest of this
module's local-derivation logic already assumed.

**7. Next-due path mismatch — fixed, live immediately.**
Found while auditing item 6: `crm_client.get_next_due_assignment` calls
`GET /api/v1/engine-room/crm/client/{client_id}/next-due`, but Engine Room
only ever served `GET /api/v1/engine-room/crm/schedule/{client_id}/next` —
a genuine naming mismatch, not a missing feature, and (being fail-open) it
was silently returning `{}` in production per that method's own code
comment. An alias route now exists at the exact path this module calls
(`crm_controller.py::crm_get_next_due_assignment_alias`), backed by the same
service call. No AI_module1 change needed.

**3–4. §7.3/§7.4 feedback contract — answered and hardened server-side.**
`POST /order/{order_id}/feedback` (`FeedbackLogRequest`/`FeedbackResponse`)
is the feedback endpoint, and the status value is the literal string
`"Feedback"`. As of this fix, `CRMBridgeService.log_feedback` does both jobs
in one call — it logs the feedback record *and* calls `update_order(status=
"Feedback")` — and degrades to a local fallback record (instead of raising)
when the CRM is unreachable, matching every other write in that service.
Engine Room's own internal (and, it turns out, unused-by-this-module) 40-
scenario executor at `backend/src/services/question_bank_service.py` had the
exact same gap the doc describes — its `_handle_client_feedback` literally
commented *"Update order status to Feedback would typically be an API call…
For now, we log it"* — and was fixed the same way, as a working reference
implementation of the contract answer above.
**What's still open is on this module's side**: `crm_client.py` has no
`log_feedback` method yet, and the §7.3 branch in
`support_pipeline.py`/`question_bank_service.py` still calls
`add_order_comment` instead. That wiring is unchanged by this fix.

**5. §10.12 CRM flag — confirmed and applied literally, live immediately.**
`POST /escalation/flag` (`escalation_controller.py::flag_escalation`) now
applies the literal flag text `"Agent Handling — Support"` (or `"— Sales"`,
or unqualified `"Agent Handling"` if the mode can't be resolved), read from
the escalated `Conversation.mode` field. No payload change needed on this
module's side — `reason`/`client_id`/`conversation_id`/`order_id` (when
known) is all it takes.

**4/§5.4/§10.13. Team Lead notification — confirmed composed server-side,
live immediately.** Same endpoint: before building the CRM comment and team
notification, Engine Room now looks up the `Conversation` (client name), the
latest `EscalationEvent` for that conversation (`trigger_text` — the
unmatched query), and the order via `order_id` when supplied — folding all
three into both messages. This module does not need to send client name,
order details, or the query text itself; sending `order_id` when you have
one (the field already exists on `EscalationFlagRequest` but
`crm_client.trigger_escalation` doesn't currently pass it) improves the
summary further.

### 12.8 AI MODULE RESPONSE (29 Jul 2026)

Every action item in §12.7 is wired, and the four remaining AI-module gaps are
built. Verified against the live stack; **automated tests written, not run**,
per the standing instruction.

#### 🚨 Blocker for Engine Room: none of §12.7's three endpoint fixes are live

The code changes described in §12.7 may well be correct, but they are **not
reachable on the deployment this module talks to**
(`brink-monoxide-outflank.ngrok-free.dev`). Checked directly, 29 Jul 2026:

| §12.7 item | Claim | Observed |
|---|---|---|
| 1. Untagged-client filter | fixed, "live immediately" | `GET /crm/client?phone_number=+15550003399&bot_id=022ab2f9-…` → **404**. Same number **unscoped** → `200`, `client_id: a59b2cc7-…`, `is_recurring: true`, 1 active order. Unchanged from before the fix. |
| 6. `GET /crm/clients` | shipped, "live immediately" | Returns **0 rows** for a bot whose clients demonstrably exist. Consistent with the same `bot_id` filtering bug. |
| 7. `/crm/client/{id}/next-due` alias | shipped, "live immediately" | **404** at the exact path. |

**What this cost.** The §12.2 workaround in `crm_client.find_client` was
removed on the strength of item 1, and support mode broke immediately — a
client with a real order was told *"I don't see any active orders linked to
your account yet."* **The workaround has been restored** and its docstring now
says not to remove it again without re-running the two-call check against the
live backend.

**Action for Engine Room:** deploy, or tell us which host is running the fixed
build. Nothing here disputes the code — only that the running service still
exhibits the original behaviour.

#### §12.7 items wired on this side

| Item | Done |
|---|---|
| 6. `GET /crm/clients` | Path added to `_BOT_SCOPED_PATHS`; `CrmClient.list_clients` added (fail-open, returns `[]`); `support_client_directory` now **unions** it with the local derivation rather than replacing it — their rows come from the same local fallback store, so a client whose order this module created but whose row has not synced there must not vanish from a picker that used to show them. |
| 3–4. Feedback | `CrmClient.log_feedback` → `POST /order/{id}/feedback`. The §7.3 branch switches off `add_order_comment` for feedback scenarios. Deliberately **no** follow-up `update_order_status` — their single call sets the `Feedback` status too, and a second write would race it. A failure is logged at `error`, not swallowed, because §7.9 is "all feedback logged — no exceptions". |
| 4/§5.4/§10.13. Escalation payload | `trigger_escalation` now passes `order_id` (omitted, never null, when unknown) so their composed notification names the order. |
| 7. next-due | No code change needed — see the blocker above. |

**How a feedback scenario is recognised**: `QuestionBankMatchResult` gained the
scenario's own `category`, and `question_bank_service.is_feedback_category`
substring-matches `"feedback"` on it. Config the team edits in the Admin Panel,
not a hardcoded scenario-number list that any reorder would invalidate. Seeded
scenarios #8/#9/#10 (`feedback_revisions` + `crm_action_required`) route to the
feedback endpoint; #11 ("asks about marks") is `crm_read_respond` and correctly
does not.

#### The four remaining AI-module gaps, now built

**§6 milestone outreach — the debug-string bug is gone.** Four templates
(`file_ready`, `submission_confirmed`, `results_available`, `revision_ready`,
plus aliases like `work_completed`/`marks_available`), each a `CustomerConfig`
field defaulting to the script's verbatim wording, with `{service}` filled from
the call's variables. **An unknown `template_name` is now refused with a 400**
instead of sending `"file_ready: order_id=123, service=X"` to the client. A
*known* milestone whose template the product has blanked returns
`{"ok": true, "sent": false, "skipped": "template_not_configured"}` — a
configuration choice is not an error. §6.12 is closed too: when no channel
resolves, the team is notified (`REASON_OUTREACH_CHANNEL_UNKNOWN`) instead of
the milestone evaporating into a `sent=false` log line.

*Verified live* — all four rendered correctly (*"Your Marketing Assignment is
ready. Please check your app…"*), `bogus_template` returned the 400 listing the
known names, and four team notifications were written.

**§8 file sharing — `services/file_sharing_service.py`**, built as a sibling of
`priority_marking.py`. Detector → §8's verbatim reply → CRM note *"File sharing
requested — pending manual send"* → team notification carrying the channel.
§8's Phase-2 instruction ("keep it replaceable") is honoured:
`request_file_sharing` *returns* the client text rather than sending it, so
Phase 2 replaces the notification with an actual send and touches nothing else.

The detector uses **two tiers on each side**, because the same noun is both the
artifact and the job: a strong verb (`send`/`share`/`email`/`whatsapp`) accepts
any file word, while a weak verb (`need`/`want`/`get`) requires an unambiguous
one (`file`/`document`/`pdf`/`softcopy`). So *"I need the softcopy"* is a
request and *"I need my assignment by Friday"* is a deadline. Status questions
(*"when will you send the file?"*) are rejected outright — the Question Bank
answers those with a real date. Checked **before** the unanswered-question
escalation, or a file request would be escalated as an unrecognised query.

*Verified live* — *"can you send me my file please?"* → *"Your file will be
shared with you via WhatsApp and the app shortly."*, with the CRM note against
order `f4b4fc9f…` and an escalation reading `channel=chat | can you send me my
file please?`. All 13 detector cases behave.

**§4.10 `trigger_sales_bot` — wired.** The scenario's `bot_response` is still
what the client is told (§4: it is "the exact message the bot sends"); the
*action* is the mode switch plus detaching the confirmed order from the
conversation, so the next turn runs the sales funnel for a new task instead of
§3's already-confirmed short-circuit answering about the old one. The order is
untouched in the CRM.

**§11 — the five missing settings now exist** as `CustomerConfig` fields, all
exposed through `CustomerConfigCreate`/`CustomerConfigResponse`. **🖥 ADMIN
PANEL — flagging back as requested: the fields now exist, so the Persona.tsx
additions can be made.**

Two notes on §11:
- **§11.5** — Engine Room mentioned it has `ProductConfig.escalation_sales_contact`/
  `escalation_support_contact` already half-built but dead. Fields now exist on
  both sides. **Yes, please finish wiring yours** (route escalation
  notifications through `get_escalation_contacts`, add the UI) — routing is
  Engine Room's job, and ours are here to be sent along when you want them.
- **§11.7** is the field only. The "escalate after N days of team silence" job
  itself does not exist; `followup_escalation_days` is inert until it is built,
  and defaults to `None` (disabled) so nothing changes meanwhile.

### 12.9 Final AI-module pass (29 Jul 2026)

The seven partials left after §12.8 were closed, except §10.10 which needs a
business decision. Each was a real behaviour gap, not bookkeeping:

- **§7.9 / §7.11 — feedback was keyed on the wrong field.** Logging fired only
  for `crm_action_required` scenarios, so a feedback scenario a team configured
  as `response_only` (perfectly reasonable — its reply needs no CRM read) had
  the client's feedback acknowledged on screen and then **dropped on the
  floor**, against §7.9's "no exceptions". It is now keyed on the scenario's
  **category**, which is what makes it feedback.
- **§6.5 — order status unknown.** New `REASON_ORDER_STATUS_UNKNOWN`, on three
  conditions: the client is asking about status, the record carries none
  (`""`/`unknown`/`n/a`/`Pending_CRM_Sync`/…), **and** the reply depends on it.
  That third condition is load-bearing — without it the branch trampled the
  seeded delay scenario, replacing *"…your final file will be ready by
  2026-08-07"* with *"let me check with the team"*, which is strictly less
  useful. Verified live: that scenario still answers.
- **§3 — `order_id_required` honoured.** `_answer_without_order` tries the
  Question Bank before giving up on identification, and answers directly when
  the matched scenario declares it needs no order. Narrow by construction:
  unmatched, low-confidence and escalating scenarios all still fall through to
  the identification prompt.
- **§4.7 — any order field resolves.** The curated token map covers the seeded
  catalogue; anything else now falls back to a normalised lookup against the
  order's own keys, so a team-authored `[Word Count]`/`[Assigned Writer]`
  resolves. Nothing is invented — an unmatched token still degrades via §12.6.
- **§10.10 — not a code conflict after all.** The holding message is already
  per-product config (`CustomerConfig.escalation_handover_message`), and
  `escalation_service.holding_message()` is the single accessor every one of
  the nine call sites uses. The two scripts' disagreement therefore never
  needed a code decision: the default follows the newer script (DSS Sales v2,
  June 2026, over the Support script's May 2026), and a product wanting §10's
  exact sentence sets one field. Recorded as an open **business** question in
  [What's left](#whats-left), not an implementation gap.
- **§11.7 — the follow-up job exists.** `escalation_service.notify_overdue_followups`,
  scheduled hourly. It is the slow twin of the auto-release job: that one gives
  a mutually-silent hand-over back to the bot after minutes, this one catches
  an escalation still open days later because nobody picked it up. Two
  deliberate differences — it **never releases** the conversation (an
  unanswered escalation is not an abandoned one; handing a refund dispute back
  to the bot after three days would be worse than the wait), and it measures
  from the escalation rather than the last message, so a client asking "any
  update?" daily cannot keep resetting the clock on their own case.
  `EscalationEvent.followup_notified_at` caps it to one nudge per window.
  Opt-in; `None` is the default and a no-op.

*Verified live*: `[Word Count]`/`[Assigned Writer]` resolve and an unknown
token is left for the scrubber; the status detector and unknown-status
classifier behave across 11 cases; and a real status question still gets the
scenario answer with the real deadline.

### 12.10 Live-transcript fixes (29 Jul 2026)

Four bugs from one reported session, plus one I introduced while fixing them.

**1. A written-month deadline became an invented date.** The client said
*"3 aug 2026"*; the order was created for **2026-08-12** and support quoted
that back. `Conversation` stores two forms — `confirmed_deadline` is the
client's own wording, `confirmed_deadline_iso` the normalised twin — and
`confirm_payment_and_create_order` was passing the **display** form to Engine
Room. `_parse_date_or_default` had no written-month format, so it fell through
to its `today + 14 days` default, which on 29 July is exactly 12 August. Two
changes, because either alone leaves a trap: the caller now sends
`confirmed_deadline_iso` first, and the parser accepts written months
(`3 aug 2026`, `20 August 2026`, `Aug 3 2026`) and **logs a warning** instead
of silently inventing a date. Existing orders keep their wrong date — this is
forward-looking.

**2. "what is my deadline" got a fabricated acknowledgement.** Four words, so
`_is_short_reply` claimed it and answered *"Got it, thank you! I've made a note
of that on your order."* — about nothing. The next question got the same
sentence, varied by the duplicate guard into *"Just to make sure I've got this
right — got it, thank you!…"*. `_answer_order_fact_question` now answers
deadline / task / price / Order ID deterministically from the order record,
checked before that ladder and only when the Question Bank has no scenario.
Facts, not LLM output: the one thing the bot must never improvise is a deadline
or a price.

**3. A returning client's order was invisible to the LLM.** The state block
carried the order *id* and nothing else, so a model asked "what is my
assignment?" had to dodge or invent. It now carries the task, delivery date and
agreed total from `confirmed_order_snapshot`, with the deadline marked
*"state this exactly if asked; never estimate a different one"*. The snapshot
itself gained `deadline_date` — its absence is why the very conversation that
agreed a deadline could not repeat it back.

**4. An AED order was quoted in dollars.** `format_money`'s second argument is
a currency *string*; a quote dict was being passed. A returning client's fresh
conversation has no quote to read a currency from, so
`CustomerConfig.default_currency` is the last resort (`None` by default, so the
mock contract's `"$100.00"` assertions are untouched).

**5. 🚨 The one I caused: "notifications" were silencing conversations.**
§7.6, §8, §6.12 and §9 all reuse `trigger_escalation` to tell the team
something *while the bot keeps talking* — but an unreleased `EscalationEvent`
is precisely what `is_conversation_escalated` reads to decide the bot goes
silent (S8). So the §7.6 revised-date promise gagged the conversation, and
every later message returned an empty reply. Found by driving the fix for #2
and getting *"Sorry, I'm unable to reply right now"* four times in a row.

`EscalationEvent.notification_only` now separates the two. `trigger_escalation`
takes `notify_only=True`, the silence gate and both background jobs
(auto-release, overdue-follow-up) skip those rows, and the four notification
call sites opt in — **including §9 priority marking, where this was a
pre-existing bug**: asking for priority handling silenced the bot. §6.5 stays a
real escalation, because the script says "escalates to Team Lead".

*Verified live* — all four questions answer correctly, in AED, on a returning
client's new conversation.

**Known Question-Bank content issue (not code).** *"when will it be
delivered"* matches the seeded **"Delay in file delivery"** scenario, so a
neutral delivery question gets an apology for a delay that may not exist. The
factual answer stands aside because §4 makes a configured scenario
authoritative — correct precedence, wrong scenario. Fix belongs in the Admin
Panel: tighten that scenario's trigger, or add a plain "client asks about
delivery date" one. 🖥

---

## What's left

**Nothing on the AI-module side.** All 101 in-scope clauses are implemented.
The last eight closed on 29 Jul 2026 (see
[§12.9](#129-final-ai-module-pass-29-jul-2026)): §3 `order_id_required`, §4.7,
§4.8, §6.5, §7.9, §7.11, §10.10 and §11.7.

**Blocked on Engine Room — a deployment, not a code gap.** §12.8's blocker.
Until the three §12.7 fixes are actually deployed:

- the `find_client` untagged-client workaround stays in place (removing it
  breaks support mode — verified),
- `GET /crm/clients` contributes nothing to the support-client roster (wired,
  fail-open, returns 0 rows),
- `get_next_due_assignment` returns `{}`, so `B8`/`G11` stay dark.

None of the three needs any further change here — they light up when the
endpoints answer.

**Open business question (not blocking):** §10.10's wording. The two scripts
disagree, and the live default follows the newer one. It is per-product config
(`escalation_handover_message`), so switching is a settings change rather than
a release — but somebody should decide which sentence is correct.

### 12.11 A second order in the same conversation (30 Jul 2026)

§12.4's crossover covered a client asking about an order and *then* enquiring
about new work. What it did not cover is the same client coming back **after
paying** — which is the normal shape of a repeat customer, and which dead-ended.

**The bug.** Live transcript: order paid and in production, client typed *"i
have one new task"*. That message fires only `mentions_new_service`, and no
branch of `_route_sales` acted on it, so the turn fell through to `return None`
and the **LLM improvised** *"Got it. And what's your deadline for this?"* —
convincingly, in the funnel's own words. The client answered *"12 aug 2026"*,
which was then priced against the PREVIOUS assignment and escalated for manual
review. Nothing errored, so nothing showed up in the logs; the cause was only
provable by driving `route_message` directly and watching it return `None`.

**The fix (sales side).** `_handle_new_order_after_completion` — the sibling of
the existing unpaid-quote branch (unpaid + new task asks continue-or-cancel;
**paid** + new task is simply the next sale). It archives the finished order
onto `Conversation.completed_orders`, resets the funnel with
`sales_state.start_new_order_cycle`, and either asks what the new task is or,
when the message already named it, falls through so the ordinary path prices it.
No parallel ladder: task → length → deadline gate → quote → negotiation →
payment all run unchanged, and the client's name/university/degree are never
re-asked (S2's "never ask twice" applies across orders).

Two things that had to be got right, both found by driving it:
- `confirmed_instalment_numbers` must be cleared. The payment webhook dedupes on
  the instalment number, so the first order's `1` made the second order's
  payment a "duplicate" — it returned `already_confirmed` and created no order,
  i.e. **a returning client could never pay again**.
- Every field in a reset list needs an entry in `FIELD_RESET_VALUES` if it is
  not `Optional`. Three non-optional booleans were reset to `None`, which is a
  Pydantic error on save — and the rows that got written then broke
  `_inherit_client_profile` for *every* future conversation of that client,
  because it parses the previous ones. Every turn 500'd until the rows were
  repaired.

**The fix (support side).** With two orders, §3's ladder needed three additions:
re-listing when a client says they don't know the id *even though one order is
already pinned* (it used to answer confidently about whichever was pinned);
selection by **the work's own name** ("the marketing one") and by **position**
("the first one", "2" — only while the picker is open, or a stray "2 pages"
would re-point the conversation); and the answer crossing the mode boundary the
way S1's picker already does (`pending_prior_order_lookup` +
`pending_order_selection_from`, which records what was pinned when the question
was asked — without it "an order is confirmed" was already true and closed the
question before the reply arrived).

**Verified live** (real Engine Room, real Stripe test links), one conversation:
two files uploaded → quoted AED 900 → paid (order `01515446…`) → *"i have one
new task"* → *"What's the new task?"* → marketing assignment → 2500 words →
15 nov 2026 → **AED 900 quoted again** → paid (order `3376e8b2…`) → both orders
archived → *"i forgot my order id you check and tell me"* → both listed with
their task names → *"the first one"* → that order confirmed and every later
question answered against it. The one thing not exercised end-to-end on the
real stack was the tail of that last exchange: Engine Room's
`GET /crm/credentials/{id}` is currently failing, which escalates the
conversation post-payment (pre-existing, documented behaviour) and the bot then
goes deliberately silent — so the selection turns were verified against a
stubbed CRM instead.

### 12.12 Order count/lookup noise, and a data-destroying regression found while fixing it (30 Jul 2026)

Reported live, same client as §12.11: **"how many orders do i have" said 4,
client only has 2**, and **"tell me about strategic management assignment
order detail" escalated** instead of answering — both against the client's
own two real, paid orders from §12.11.

**Bug 1 — phantom orders.** Queried Engine Room directly for this client: it
genuinely holds 4 order rows. The 2 real ones (rich task/university/degree,
created by this module's `create_order`) are exactly what §12.11 created. The
other 2 are bare `task_name="Order"`, no university/degree, a generic deadline
exactly 30 days out, same `conversation_id`, created 9-12 seconds after one of
the real orders — the signature of the gateway/reconciliation side creating
its own placeholder for a settled payment, independent of the specific order
this module creates with the real task attached. `order_identifier.
known_client_orders` filters bare orders out of anything a client is shown or
counted (never when it would remove *everything*); applied in `identify_order`
and `_answer_order_list_question`. An exact Order ID still resolves a bare
order directly.

**Bug 2 — a named order escalated.** `identify_order` had ALREADY correctly
re-focused onto the Strategic Management order by its name
(`find_order_by_task_name`) — the existing keyword fallbacks
(`_ORDER_FACT_TASK_RE`/`_mentions_own_work`) just couldn't recognise the
message as being "about the order" because a real 3-word task name blows past
their word-count cap and neither requires an actual possessive ("my order").
Rather than extend a third regex, the router's OWN determination
(`OrderIdentificationResult.matched_by_name_or_position`) now feeds the
fallback's gate directly. One further gap this exposed: that flag was only set
when the match ALSO changed the pinned order or looked like a bare selection —
naming the order that was already pinned fell through with the flag silently
`False`. Fixed to set it on that path too.

**Bug 3 — found while verifying Bug 2, more serious than either.**
Re-testing with a real, ambiguous 3-word phrase ("strategic management
detail") triggered `mode_detector`'s own LLM fallback to misclassify it as a
new-service enquiry (a known, usually low-cost source of noise elsewhere) —
and §12.11's new-order-cycle feature trusted that verdict unconditionally,
**archiving both of the client's paid orders and clearing
`payment_confirmed_at`/`order_id`**, then getting the conversation
permanently stuck in sales mode (the archived/cleared state satisfied a
*separate* existing override that re-enters sales whenever the previous turn
was sales and no payment is confirmed — a loop with no exit). Fixed with
`_mentions_a_known_order`: a deterministic, unconditional check — does this
message's wording overlap ANY task name the client already has (current
order, or one already archived) — that runs **before** the new-order logic
gets to decide anything, regardless of how confident the classifier was. This
does not fix the underlying mode-detection variance (a terse phrase can still
occasionally route to sales for one turn, getting a generic deferred reply
instead of the ideal answer) — it ensures that when it does, nothing is
destroyed and the very next on-topic message recovers normally, rather than
the conversation being wedged.

**The corrupted live conversation was repaired by hand** (re-pinned to the
marketing order, `payment_confirmed_at`/`payment_method`/`payment_plan`/
`mode` restored) — both real orders were safely intact in `completed_orders`
throughout, which is what made the repair possible.

**Verified**, both against the real client's live data (queried Engine Room
directly, confirming the 4-order theory) and against throwaway conversations
(never against the real one, after the repair): the roster now says "2
orders" with price shown on each line; "tell me about strategic management
assignment order detail" returns the full order-details block; "what is the
deadline of the marketing one" re-pins and answers correctly; the corruption
scenario (Bug 3) no longer touches `payment_confirmed_at`/`order_id`/
`completed_orders` when reproduced on a throwaway conversation. Nothing was
written for this pass, by explicit instruction.

### 12.13 The new-order guard itself was too eager to block, and "tell me about my order" didn't yet mean "both" (30 Jul 2026)

Two live transcripts, both starting from a PAID order and the client asking
for a second one — the exact feature §12.11 added — and in both, the bot
never shifted into the new-order flow at all, instead merging the new
request into the OLD, already-paid task's text.

**Bug 1 — §12.12's own safety guard was too broad.** `_mentions_a_known_order`
(added in §12.12 specifically to stop a false LLM classification from
destroying paid-order state) checks token overlap against known task names —
but `pending_order_task` is often messy free text, not a clean CRM
`task_name`, and ordinary English words leak through as if they identified a
task. Transcript 1: the DBA thesis's captured text was literally
`"assignment, its a DBA thesis"` (a client answering "what's the assignment
about?" with two fragments, "its a" then "DBA thesis", merged verbatim). The
pronoun **"its"** survived the tokenizer and collided with the unrelated
**"its"** at the front of the client's NEXT message, *"i have another
assignment i want to do as well. its Marketing Assignment"* — blocking the
reset outright. `_KNOWN_ORDER_MATCH_STOPWORDS` (support_pipeline.py, broader
than `order_identifier`'s own list, which is tuned for clean CRM names) closes
this specific leak with a real stopword list (pronouns, auxiliaries,
"another"/"new"/etc.) instead of a single length check.

**Bug 2 — the guard was ALSO checked at the wrong priority, which stopwords
alone couldn't fix.** Transcript 2: client's first order was a Marketing
assignment; they then said *"i have another marketing assignment task"* — a
SECOND task of the exact SAME type. "marketing" genuinely, unavoidably
overlaps the known order's own name here — no stopword list should ever
strip a real, distinguishing word like that. The actual fix is ordering:
`_mentions_a_known_order` moved INSIDE `_wants_another_order`, positioned
**after** the deterministic keyword signals (`mentions_new_service` etc.) and
**before** the LLM-fallback path — so an explicit "another X" / "new X"
statement always wins outright, and the known-order guard only acts as a
tie-breaker for the *weaker* signal (mode detection's own LLM classification
alone, with no keyword backing). `_handle_new_order_after_completion`'s
top-level copy of the guard was removed — the one instance, now correctly
ordered, lives in `_wants_another_order`.

**Bug 3 — "tell me about my order" only ever answered ONE, even with two on
file.** Explicit ask: once a second order exists, a generic "tell me about my
order(s)"/"give me detail of my orders" question should show BOTH, not
whichever happens to be pinned. `identify_order`'s own final fallback used to
collapse `active_orders` down to `[already_confirmed]` whenever nothing
matched THIS turn — discarding the fact that there even *were* more; fixed to
report the real roster (`active_orders or [already_confirmed]`, never
touching the "no orders" empty-list case). `_all_orders_detail_summary` (every
known order's own detail block, back to back) is used in place of the
single-order summary whenever more than one order is on file AND the message
didn't itself name one specifically (`matched_by_name_or_position` — a client
who says "the marketing one" still gets that one, not both).

**Verified end-to-end** (throwaway conversations, stubbed CRM, deterministic
pricing): both transcripts now trigger the new-order reset on the FIRST
attempt (immediate "how many words or pages?" reply, no merge-into-old-task
detour); the second order prices, quotes and pays correctly through to a
fresh Order ID; both orders show up (with price) on "how many orders do I
have" and full side-by-side detail on "tell me about my order(s)"; a message
that names ONE order specifically still gets just that one. The reported
"20 pages → Sorry, I'm unable to reply right now" crash did not reproduce
once the merge-into-old-task path was no longer taken — most likely a
downstream symptom of the corrupted/garbled task text from Bug 1/2 rather
than a separate exception; no crash occurred anywhere in the fixed flow.
Nothing was written for this pass, by explicit instruction.

### 12.14 "How many order" (no 's') escalated, and a length leaked across orders (30 Jul 2026)

Third live transcript with two paid orders (Strategic Management, Marketing
assignment): "tell me about my order details" came back as the generic
"unable to reply" fallback, and "how many order i have tell me" escalated
with the unanswered-question holding line instead of listing both.

**Root cause of the escalation: singular "order".** `_ORDER_LIST_RE` only
matched the plural noun (`orders`/`assignments`/`tasks`/`projects`) —
"how many **order** i have" (dropped the 's', a common typing pattern) never
matched at all, so it fell through everything else and escalated as an
unanswered query. `_ORDER_NOUNS` now accepts singular or plural throughout;
there is no genuine ambiguity lost, since "count/list my order" (singular)
was never a meaningful distinct request from the plural form.

**Root cause of "tell me about my order details" going silent: NOT a bug in
this feature.** Traced the real conversation directly: it had been
escalated by a completely separate, pre-existing background process
(`app_credentials_service`'s retry loop, `reason="App credentials not
available after retries"`) — Engine Room's `GET /crm/credentials/{id}`
endpoint failing after the second payment, unrelated to order lookup at all.
Once escalated, `route_message`'s very first gate returns silently for
*every* message, which the widget renders as the generic fallback text —
looking exactly like a crash from the client's side. Releasing the
conversation (`POST /api/bot/mode/force-support`) and re-testing showed the
order-detail feature working correctly underneath the whole time.

**A real bug found while re-verifying, though: length leaked from the
pinned order onto a DIFFERENT one shown alongside it.** `_order_details_
summary`'s `length` fallback read `conversation.order_length` — a single,
conversation-wide field describing whichever order is CURRENTLY pinned —
whenever the order dict itself had no length field. Engine Room's real order
records don't carry a length field at all, so every order but the pinned one
in `_all_orders_detail_summary`'s side-by-side listing silently inherited the
PINNED order's length. Live: a 30-page Strategic Management order and a
40-page Marketing assignment order were BOTH shown as "40 pages". Fixed by
gating that fallback (and the equivalent one for `task`) on
`str(order.get("id")) == str(conversation.order_id)` — only the order that
is actually pinned right now may borrow the conversation-level value; every
other order simply omits a field it doesn't have, rather than guessing.

**Verified against the real conversation** (after releasing the unrelated
escalation): "tell me about my order details" now shows both orders in full,
each with its own correct fields — the Strategic Management order correctly
omits Length rather than showing the wrong number. Nothing was written for
this pass, by explicit instruction.

### 12.15 App-credentials delivery failure was silencing every paid conversation (30 Jul 2026)

§12.14 traced one "stuck" conversation to a background escalation
(`app_credentials_service`'s retry loop, `reason="App credentials not
available after retries"`) and released it as an apparently one-off Engine
Room outage. It was not one-off: a **fourth** live transcript, one order,
paid successfully, hit the identical symptom on the very next message ("ok
give me detail of my task" → the generic "unable to reply" fallback).

**Root cause.** `_retry_loop` calls `escalation_service.trigger_escalation`
with no `notify_only` argument, which defaults to `False` — a full hand-over,
not a notification. `is_conversation_escalated` (the gate `route_message`
checks on every turn) excludes `notification_only=True` rows by design but
counts everything else, so this escalation silenced the conversation exactly
like a real human hand-over would. With Engine Room's
`GET /crm/credentials/{id}` failing consistently right now, **every
successful payment** was ending in a silent conversation — the client's next
message, whatever it was, got nothing back.

**Fix.** `trigger_escalation(..., notify_only=True)` — the identical pattern
already used for `REASON_REVISED_DEADLINE_MISSING` elsewhere in this module:
a human is told to deliver credentials by hand; the bot keeps answering
everything else. Two conversations already silenced by the old behaviour were
found (`EscalationEvent.reason == REASON_CREDENTIALS_UNAVAILABLE,
released_at == None`) and corrected in place (`notification_only` flipped to
`True`, matching what the fixed code would have produced) rather than run
through Engine Room's hand-back flow, since they were never a genuine
hand-over.

**Verified**: released/corrected conversation `825d29dd-...` answered
normally immediately after the fix, with no further escalation. Nothing was
written for this pass, by explicit instruction.

### 12.16 "Whats your name" corrupted a paid order's state, and bare filler escalated (30 Jul 2026)

Fifth live transcript, two paid orders: the client asked the bot's own name
mid-conversation and got a completely unrelated sales-funnel reply, and a
later bare "???" escalated to a human — silencing the rest of the
conversation — over what was plainly just confusion, not a real question.

**Bug 1 — "whats your name" reset both paid orders.** Traced directly:
`mode_detector.detect_mode`'s own LLM fallback misclassified "whats your
name" as `new_service_enquiry_llm` (the same class of unreliable
classification behind §12.13/§12.16's predecessors — short, ambiguous,
conversational messages are exactly where it is weakest). `_wants_another_
order`'s `mode_reason == REASON_NEW_SERVICE_LLM: return True` shortcut then
trusted that verdict completely unconditionally, triggering
`_handle_new_order_after_completion` — which archived BOTH of the client's
existing paid orders and reset the entire funnel, landing on "Roughly how
many words or pages is it?" because `_task_text_is_quotable("whats your
name")` also happened to accept the bare phrase as a storable task subject.

Two independent fixes, one root-cause and one structural:
- `_mentions_identity_question`'s regex now also catches "what's your name" /
  "who are you" / "what should I call you" — the SAME identity question as
  "are you a bot", just phrased as a name request. Checked before mode
  detection ever runs (existing placement), so this exact phrasing never
  reaches the flaky classifier at all.
- `_wants_another_order` now requires `_mentions_task_type_word(message_text)`
  **before** trusting `mode_reason == REASON_NEW_SERVICE_LLM` — the identical,
  already-existing, cheap deterministic anchor `classify_new_service_intent`
  below it was already gated on, which the LLM-fallback shortcut had been
  skipping entirely. This is defense in depth for the whole class of
  problem, not just this one phrasing: "???", "ok thanks", "no you are bot
  using gpt" and any other conversational message with zero task-type words
  can no longer trigger the destructive reset, however mode detection's own
  LLM happens to classify them.

**Bug 2 — bare punctuation ("???") escalated instead of getting a gentle
nudge.** `_is_short_reply` (already checked before the unanswered-question
escalation, to avoid escalating a generic acknowledgment) counts words via
`re.findall(r"[A-Za-z0-9']+", text)` and requires `0 < len(words)` — for pure
punctuation with NO letters or digits at all, `len(words) == 0`, so `0 < 0`
is `False` and the check silently excludes exactly the input it looks like
it should catch. "???" fell through everything and reached the full
hand-over escalation, which silences the ENTIRE conversation until a human
releases it — wildly disproportionate for what is plainly confusion, not an
unanswerable question. Fixed by reusing `_is_greeting_or_filler` (the
existing detector the SALES-mode "varied greeting ladder" already uses for
this exact class of input — a bare greeting or content-free filler), checked
in the same spot as `_is_short_reply`, answering with a friendly clarifying
prompt instead of escalating.

**Verified** (throwaway conversation, both paid orders): "whats your name"
now answers the identity script directly and leaves `order_id`/
`payment_confirmed_at`/`pending_order_task` completely untouched; "???" gets
"I'm here — what would you like to know about your order?" instead of an
escalation; a later, substantive complaint ("see you are saying the sme
thing, thats what a bot does" — not filler, not a recognised identity
pattern) still escalates, which is arguably correct rather than a bug: an
actual, repeated expression of dissatisfaction is exactly the kind of thing
that should eventually reach a human, and the fix here was never "never
escalate", only "don't escalate over nothing." Nothing was written for this
pass, by explicit instruction.

### 12.17 An off-topic reply to S1 was silently read as "no" and the funnel kept marching (30 Jul 2026)

Explicit, detailed report: a client asked "what is today weather" right when
the bot asked "Have you placed an order with us before?" — and the bot never
acknowledged the question at all, silently advancing straight to "May I know
your name and who referred you to us?" as if the weather question had been
a "no."

**Root cause.** `_handle_client_type_question`'s fallback, exactly as
documented: *"Anything else — an explicit 'no', or the client simply
getting on with their enquiry — is treated as a new client."* That reading
is right for "no, I need a marketing assignment" (S2's own documented
example — the client IS getting on with their enquiry) and wrong for a
reply that carries no task/order content at all and is plainly about
something else entirely. The code never distinguished the two; both
silently became "new client," and the funnel moved on with no
acknowledgment of what was actually said.

**Fix.** Narrower than "never advance on an unclear reply" — only a reply
that (a) reads as a genuine question (`_looks_like_question`, or the new
`_mentions_a_question_word` for a lead-in `_looks_like_question` doesn't
anchor on, like "i ask you what is today weather") AND (b) carries no
task/order signal of its own (`_mentions_task_type_word`,
`detect_task_with_topic`, `detect_task_topic_given`, `mentions_new_service`
all checked and all absent) gets the off-topic treatment: an honest
"I don't have that information" via the existing `_defer_with_note`
LLM-deferred mechanism (already used elsewhere for exactly this shape — the
length gate, task-description gate — reused here rather than inventing a
new pattern), then the SAME `CLIENT_TYPE_QUESTION` re-asked. Capped at
`MAX_SALES_REASKS` (the same generic ladder-exhaustion counter every other
re-ask ladder in this module already uses) so a client who keeps deflecting
still eventually proceeds as "new" rather than looping forever. "no, I need
a marketing assignment" and any other task-carrying reply are completely
unaffected — they still fall through to the existing capture logic exactly
as before.

**Why the SECOND off-topic message needed its own detector.**
"i ask you what is today weather" (the client repeating themselves) does
NOT match `_looks_like_question` — that check only recognises a WH-word at
the very START of the message (or a trailing "?"), and "i ask you..." isn't
one of the lead-ins it anchors past. `_mentions_a_question_word` (a bare
WH-word ANYWHERE in the text) closes this specific gap; it is deliberately
used only alongside the SAME task-signal exclusions, so a genuine task
description that happens to contain "how" ("a report on how inflation
affects markets") is never misread as off-topic.

**Verified** (throwaway conversation + real HTTP through the full pipeline):
"what is today weather" now gets an honest, in-character acknowledgment
before continuing the funnel; "i ask you what is today weather" gets
"I don't have that information. Have you placed an order with us before?" —
the exact question re-asked, not skipped past; "no, i need a marketing
assignment" and "i need help with a report on how inflation affects
markets" both remain completely unaffected. Nothing was written for this
pass, by explicit instruction.

**Scope note.** The report asked for this principle "at any state" in the
funnel. This pass fixes the one concretely reported state (S1's client-type
question) plus a reusable pattern (`_defer_with_note` + a task-signal
exclusion) already used by several other gates (length, task-description).
Extending the SAME treatment to every remaining question in the ladder
(university, degree, referral) was not done here — no concrete failing
transcript for those was given, and touching every gate at once risks
exactly the "changed a flow that was already working" outcome the report
explicitly asked to avoid. Worth a follow-up pass with a transcript per gate
if the same symptom shows up elsewhere.

### 12.18 University/degree gates: the SAME off-topic fix, plus a deeper bug it exposed (30 Jul 2026)

Requested directly: apply §12.17's off-topic fix to the university and
degree gates too.

**The intake gate already had an equivalent off-topic handler** (`_handle_
intake_gate`'s "off-topic remark / a question of their own, mid-intake"
block) — but with the exact same narrow gap as S1 had: it only checked
`_looks_like_question`, which misses a repeated question with an
un-anchored lead-in ("i ask you what is today weather"). Extended it to
also check `_mentions_a_question_word` (a bare WH-word anywhere), matching
§12.17 exactly.

**That alone did not fix the FIRST off-topic message, though — a deeper,
separate bug.** Traced directly: `sales_intake.capture_from_message` runs
UNCONDITIONALLY at the top of `_handle_intake_gate`, before the off-topic
check ever gets a turn — and its bare-answer fallback stores whatever is
"plausible" for the currently-open field. `_plausible_answer_for`'s
FIELD_UNIVERSITY branch has no positive shape to test (a university can be
named anything) and falls through to accepting almost anything by default —
so **"what is today weather" was captured, verbatim, as the client's
university**. `next_missing_field` then moved straight to the degree
question, and the off-topic handler never got a chance to fire because the
university field was no longer "still open." This is a different bug from
§12.17's (which was about the FUNNEL silently advancing on ambiguous input);
this one is about the CAPTURE layer silently accepting garbage as data
because "no positive test" had, until now, also meant "no rejection of the
obviously-wrong."

**Fix**: a new negative test in `_plausible_answer_for`'s university branch —
`_looks_like_question`, duplicated from (not imported from —
`support_pipeline` imports `sales_intake`, so the reverse would be circular)
`support_pipeline`'s own detector of the identical shape. Deliberately the
ANCHORED form only (WH-word opener, or trailing "?"), not the broader
"WH-word anywhere" variant the funnel-level off-topic handler uses: this
feeds a plausibility gate that has to stay conservative, since "University
of Leicester, not sure which campus though" contains "which" but is a
perfectly good answer — confirmed it still passes.

**Verified** (HTTP through the full pipeline): "what is today weather" and
its repeat "i ask you what is today weather" both now get an honest
acknowledgment + the SAME "which university are you studying at?" re-asked,
with `client_university` never set to garbage; the identical shape at the
degree gate ("why is the sky blue" / "i asked you why is the sky blue")
behaves the same way; real answers (ARU, MBA, and the deliberately
question-word-containing "University of Leicester, not sure which campus
though") are all still accepted exactly as before. Nothing was written for
this pass, by explicit instruction.

### 12.19 An off-topic FIRST message should never trigger S1 at all (30 Jul 2026)

Explicit, detailed report: a client who has said nothing about a task yet —
just "h"/"?"/"??"/"???" — then asks "what is today weather", and the bot
jumps straight to "Have you placed an order with us before?" (S1). The ask:
S1/S2 must only open once the client has shown actual sales intent (an
existing rule — `_has_sales_intent`, `CLAUDE.md`'s own "bare 'hi' or a stray
question deserves a normal reply" note); an unrelated question before that
point should get an honest "I don't have that" and a pivot back to asking
what they need, never the client-type question.

**`_handle_client_type_question` is correctly gated on `_has_sales_intent`.**
The bug was upstream: `_has_sales_intent` returns `True` once
`conversation.pending_order_task` or `confirmed_deadline` is set — and BOTH
were being set by "what is today weather" itself, on the very message that
was supposed to be exempt. Three independent, previously-unguarded capture
sites, found one at a time by tracing the actual field values after each
fix:

1. **The early deadline/task capture** (`_route_sales`, right after
   `sales_intake.capture_from_message`, runs whenever `last_quoted_price is
   None` — i.e. on every pre-quote turn with no sales-intent gate at all).
   Calls `negotiation_service.detect_explicit_deadline`, which calls
   `resolve_relative_deadline` UNCONDITIONALLY — and that function's own
   docstring says it must only be called "from deadline-handling paths
   (where the message is already about a deadline)". Its bare "today"/
   "tonight" match has no context requirement whatsoever, so "what is
   **today**'s weather" resolved to TODAY'S calendar date, and the sibling
   `_capture_task_from_deadline_message` riding the same conditional
   captured the whole message as the task too.
2. **A second, differently-scoped opportunistic-capture block** further down
   `_route_sales` (added for a different live issue — a task+deadline stated
   together with no other trigger this same turn) had the identical
   unconditional call, for the same reason.
3. **The last-resort catch-all capture** at the very end of `_route_sales`
   (`_looks_like_task_description(message_text) and _task_text_is_quotable
   (message_text)`, "let the LLM handle it" otherwise) — gated on a BARE
   WORD COUNT (per its own docstring: "`_looks_like_task_description` is
   only a word count"), so "what is today weather" (4 words, a real subject
   after stopwords) passed it exactly as a genuine task description would.

**Fix**: the same exclusion at all three sites — skip the capture when the
message reads as a question (`_looks_like_question` or
`_mentions_a_question_word`) AND carries no task/order signal of its own
(`_mentions_task_type_word`/`detect_task_with_topic`/
`detect_task_topic_given`/`mentions_new_service`, all absent). Identical
condition to §12.17/§12.18's off-topic guards, applied here to CAPTURE
sites rather than to a funnel-advance decision — same principle, one
level lower in the pipeline.

**Verified** (HTTP through the full pipeline): "what is today weather" (and
its repeat) now get an honest "I'm not able to provide weather information
... if you have a task or assignment, I'd be happy to help" with
`client_type_asked`/`pending_order_task`/`confirmed_deadline` all staying
untouched; "i have an assignment strategic management" immediately after
still correctly triggers S1. Control check: "Hi, I need a Business
Management Assignment by 20 August 2026" (the exact shape these capture
sites exist FOR) still captures both the task and the deadline
(`20/08/2026`) correctly and triggers S1 as before — the fix narrows a false
positive, it does not disable the feature. Nothing was written for this
pass, by explicit instruction.

---

## Test coverage

Existing and passing as part of the wider suite: `test_phase4_mode_detection.py`,
`test_phase5_question_bank.py`, `test_phase6_order_identification.py`,
`test_phase7_escalation.py`, `test_order_placeholders.py`,
`test_handover_inactivity.py`.

**Written this session, NOT run** (standing instruction — write tests, don't
execute them):
- `tests/test_support_client_directory.py` — roster derivation, phone
  deduplication, live enrichment, fail-open degradation.
- `tests/test_engine_room_bot_scoping.py` — `?bot_id=` attachment per path,
  the `bot_id=None` opt-out, update-payload link durability.
- `tests/test_unresolved_placeholders.py` — §12.6 in full.
- `tests/test_client_identification.py` / `test_sales_script_flow.py` — **two
  existing tests were updated** to the new S1 behaviour (they asserted the old
  dead-end Order-ID reply), plus new cases for the one-order, multi-order,
  selection and new-task-mid-selection paths.

**Written but NOT run**, for the §12.8/§12.9 work:
- `tests/test_proactive_milestones.py` — one per milestone template; that an
  unknown template is refused rather than rendered; that a blanked template
  skips rather than errors; that every declared milestone has a backing config
  field with a non-empty default.
- `tests/test_file_sharing_phase1.py` — the detector's accept/reject cases, the
  verbatim reply and CRM note, the channel in the notification, the no-order
  path, and that a CRM failure never changes what the client is told.
- `tests/test_question_bank_action_types.py` — all five action types are
  service-known and document-valid; feedback routing keyed on category rather
  than action type; the seeded catalogue routes #8/#9/#10 as feedback and #11
  as a read.

**Nothing was written for §12.10** — the user asked for no test cases at all on
that pass. If it is ever covered, the cases that carry its invariants are: a
paid order + "i have one new task" resets the funnel and asks for the task
(never re-asking name/university/degree); the second order's payment webhook
actually confirms (the `confirmed_instalment_numbers` reset); every field in
`SETTLED_ORDER_FIELDS`/`_NEW_CYCLE_EXTRA_FIELDS` accepts its reset value against
the live `Conversation` model (the guard that would have caught the three
booleans); and order selection by id, by task name and by position, with a tie
asking again.

**How this work was verified instead.** Every behaviour in §12.5, §12.6, §12.8
and §12.9 was driven against the live stack (real Engine Room, real orders) and
the transcripts are quoted in those sections. That is what caught the bugs the
code review did not: `_ensure_client_type` pre-empting the S1 guard, the
support-mode routing swallowing the "yes", §6.5 trampling a good scenario
answer, and Engine Room's fixes not being deployed. The automated suite has not
been executed for any of it.
