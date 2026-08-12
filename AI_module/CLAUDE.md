# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this repo is

Module 1 — "Bot Engine" of a three-module Multimodal AI Sales & Support Platform
(WhatsApp/App/Web Chat). A generic, reusable multi-channel AI chatbot/RAG engine
(FastAPI + Beanie/MongoDB async) that also runs the Sales/Support-specific reply
pipeline end-to-end — mode detection, order lookup, Question Bank matching,
sales-mode negotiation relay, and escalation are wired into
`bot/engine.py::process_message` via `services/support_pipeline.py`. Pricing/
negotiation *logic* and every other CRM read/write live in Engine Room (Module 2,
separate teammate/repo) — this module only detects, routes, and relays.

Read in order before making product decisions:
1. `README.md` — module boundaries (this module vs. Engine Room vs. Admin Panel)
2. `ARCHITECTURE.md` — the API contract with Engine Room (§3.1), the Admin Panel
   contract (§3.4/§8), the config-driven product model (§4), escalation sequence
3. `STRUCTURE_ai_module.md` — reusable-vs-new breakdown of every folder
4. `PROMPTS.md` — the phased build plan (Phase 0a through Phase 9, all complete)
5. `PHASE_0B_REPORT.md` through `PHASE_9_REPORT.md` — one report per phase, the
   detailed historical record of how each phase was implemented and verified.
   **This file (`CLAUDE.md`) is the current source of truth for anything after
   Phase 9** — no `PHASE_N_REPORT.md` is written for post-Phase-9 work.
6. `Question_Bank_v2.pdf`, `DSS_Sales_Bot_Script.pdf`, `Support_Bot_Script.pdf` —
   the actual scripts and Question Bank scenarios the bot is built against
7. `SALES_BOT_IMPLEMENTATION.md` / `SUPPORT_BOT_IMPLEMENTATION.md` — the live
   clause-by-clause trackers for those two scripts. Sales is 186/186 done;
   **support is 72/101, and its open items are listed there** — the largest
   are §6 proactive milestone outreach, §8 file sharing, and five §11 Admin
   Panel settings that have no config field.

## Project status

All 9 planned phases are complete (see the phase reports for implementation
detail). Since then this has been a compliance/audit/hardening phase — no new
features, closing real gaps against the client-facing TRD and fixing bugs found
against live traffic. Current state, not a changelog:

**TRD compliance.** Audited section-by-section against
`Technical Requirement Document - Sales n Support AI Only.docx`. Real gaps
closed: error handling never leaks raw exceptions to the client (silent retry +
holding message + escalation on persistent LLM failure, see `bot/engine.py`);
chunked WhatsApp responses for long replies (`services/response_chunking.py`);
previously-missing Engine Room contract rows (`get_negotiation_state`,
`create_payment_link`, `get_payment_status`, `get_app_credentials` in
`services/crm_client.py`); conversation summary/memory/export read endpoints;
`debounce_window_seconds` default corrected to the TRD's 2s.
**Deliberate, documented deviations from the TRD** (kept as-is — renaming would
ripple through every phase's already-tested code for no functional gain):
integer PKs vs. this codebase's UUID/ObjectId strings; `Message.content`/
`content_english` — `content` is always the English backend record (Phase 3's
"Backend Always English" design), mirrored into a literal `content_english`
column rather than inverted; `question_bank_scenarios.action_type` enum
spelling; API paths have no `/api/v1/` prefix; Admin Panel reads persona/
Question Bank tables directly from the shared MongoDB database rather than over
HTTP (lower latency, already the architecture `ARCHITECTURE.md` §4 describes).

**The sales flow follows `DSS_Sales_Bot_Script_v2.pdf`, and its opening is
S1 → S2, not "task → deadline".** `SALES_BOT_IMPLEMENTATION.md` is the live
task tracker for this work (checkbox per script clause, marked as each
lands); the script PDF and `Platform_BRD_v2.1.pdf` are the authorities.
The order every new sales conversation now runs in:

1. **S1 client identification** — new vs recurring must be known *before any
   price*. `_ensure_client_type` resolves it from the CRM lookup
   `route_message` already does (phone / app login); `_handle_client_type_
   question` covers the rest ("Have you placed an order with us before?" →
   yes: ask for an Order ID; no/no answer: treat as new). Asked once.
2. **S2 information gathering** — `services/sales_intake.py` owns *what is
   still missing and what to ask next*: name + referral source (one
   question), university, degree programme, nationality. A **recurring
   client skips this entirely** (S1: "quote from pricing table immediately —
   no need to ask"). University of Europe gets one extra question
   ("Bachelors or Masters?") because it is the ONLY semester-priced
   university. Both gates only open once the client shows sales intent
   (`_has_sales_intent`) — a bare "hi" still gets a greeting, because S2's
   "Collection is conversational — not a form" is a real constraint.
3. Task → deadline gate → quote → the 13-stage ladder, as before.

**CAPTURE ALWAYS, ASK ONLY ON SALES INTENT.** `_route_sales` runs
`sales_intake.capture_from_message` (plus the region sync and the early
deadline/task capture) on **every** pre-quote turn, BEFORE the S1 client-type
question. This ordering is load-bearing and was a live bug twice over: the S1
question RETURNS immediately, so anything that ran after it never saw the
first message. A client who opened with *"Hi, I'm Ahmed from the University of
Leicester, doing a BSc, I'm Emirati. My friend referred me. I need a Business
Management Assignment by 20 August 2026."* had **every one of those facts
discarded** — name, university, degree, nationality, referral AND deadline —
and was then asked for each of them one at a time. Capture is a pure side
effect with no reply, so it is always safe to run and never costs a round
trip; only the *asking* waits for `_has_sales_intent`.

**AN INTAKE ANSWER IS NOT TASK TEXT, AND FINISHING INTAKE MUST NOT STALL THE
FUNNEL.** Live transcript: task "i have an assignment", then the S1/S2
questions; the client answered the degree question with **"bs se"** and the
bot skipped straight to *"Roughly how many words or pages is it?"* — never
asking what the assignment was about — and finally escalated the whole thing
for manual pricing. One root cause with two halves, both in `_route_sales`:
- The turn that answers the LAST intake question is the first one the intake
  gate lets through (every earlier answer returns the next question), so it
  reaches the quote block. There `topic_followup_signal` matched it — 2+
  words, not a question, task on file, no deadline yet — and merged the
  degree into the task: `"i have an assignment - bs se"`. "bs"/"se" are not
  stopwords, so `_task_text_lacks_topic` went False, which is the flag two
  separate guards read: `_ask_task_gathering_step` skipped its "what's the
  assignment about?" step, and at quote time the `pricing_not_found`
  clarify-once branch skipped too and went straight to the pricing-team
  escalation. `_answering_profile_question` is snapshotted **before**
  `capture_from_message` runs (capture is what clears `pending_intake_field`,
  so every later read sees `None` and cannot tell an answer from a remark)
  and now blocks the three paths that absorb a message into the task on no
  evidence: the topic-followup merge, the topicless-placeholder merge, and
  the last-resort opportunistic capture. The early task capture is
  deliberately NOT gated on it — that one demands a task-type noun, so *"no,
  I need a marketing assignment"* both answers S1 and names the task, and
  must still be captured.
- Closing that hole exposed the other half: the intake-completing turn
  carries no price query and no task signal of its own, so with the back door
  shut it fell through to a generic LLM reply and the funnel stopped. The
  **S2-resumption** block (just before the S3 one, same end-of-function
  placement rules) resumes the ladder explicitly: subject → length →
  deadline gate, once `client_type` is known and `next_missing_field` is
  `None`. Skipped on a question of the client's own, so a digression is
  answered and the funnel resumes next turn.

**AN ANSWER MUST ANSWER THE QUESTION THAT WAS ASKED.** The single largest
class of live bug in this funnel: a reply gets filed under whatever question
happened to be open, with nothing checking that it plausibly IS that kind of
value. Asked *"And which degree programme are you on?"* a client typed
**"Emirati"** — `_bare_answer` returned any short reply as the pending
field's value, so it was stored as the DEGREE, and one detector later
`detect_nationality` also claimed it as the nationality. One wrong answer,
two corrupted fields, intake ended a question early, and the pricing lookup
ran with a nationality in the degree column.
- `sales_intake.capture_from_message` now runs in **two passes**: every
  specific detector first (they recognise a value by its own shape and are
  the only ones allowed to claim on evidence), and only then the bare-answer
  fallback for the pending question. The old interleaved order is what let
  `degree` — checked before `nationality` — swallow "Emirati" first.
- `sales_intake._plausible_answer_for` gates that fallback. A degree must
  contain a degree/programme word (`_DEGREE_WORD_RE`, generous about the
  subject: "Bachelors in Business" passes); a nationality must be one or two
  alphabetic words and not a degree abbreviation; a university — which can be
  called anything, so there is nothing positive to test — is only rejected
  when a *different* field's detector claims the message outright. The
  asymmetry is deliberate: **rejecting a good answer costs one turn,
  accepting a bad one becomes a pricing key.**
- The same rule applies outside intake. The bot asks *"what's the
  assignment?"* when a pricing lookup misses; the client replied **"yes"**,
  that word was sent to pricing as the task, matched nothing, and — the
  clarification having been asked once already — escalated to a human. It now
  re-asks up to `_MAX_TASK_CLARIFY_REASKS` times and escalates only after
  real attempts are exhausted, never by pricing the word "yes".

**The task is captured on the S1 turn too, not only alongside a deadline.**
"I need help with a Marketing Assignment" is the message that triggers the
client-type question — and because that question RETURNS immediately, the
task it names was never stored. Five turns later the client asked for the
price and was asked what the assignment was, about the assignment they had
opened with. The early-capture block now stores it, gated on a task-type
NOUN (`_mentions_task_type_word`) rather than `_task_text_is_quotable`:
this runs on every pre-quote turn including intake answers, and "University
of Bolton" passes the quotable test. A task-type word is what makes it a
task.

**"I already told you" is a complaint, never an answer.**
`sales_intake.looks_like_already_answered` (folded into
`looks_like_non_answer`) rejects it. In the same transcript the client, having
been re-asked, replied "i already told" — and that string was stored AS the
university, with "i already told you" stored as the degree, so the pricing
lookup ran on a complaint. Matched as a PATTERN, not by membership, because
the phrasing is open-ended ("as i mentioned", "check above", "you already have
it"); a false positive costs one more turn, a miss corrupts a pricing key.

Three intake rules that are the opposite of how the deadline gate behaves,
and must stay that way: **referral source and nationality are SOFT** ("do not
insist, proceed without it") — asked once, one chance to answer, then
marked declined and the funnel moves on; **capture reads the WHOLE message**
against every missing field, so a client who volunteers four facts in one
sentence is never asked for any of them; and **nothing is ever asked twice**
(`intake_fields_asked` is a tally, not a set — it is what the re-ask cap
counts). A stated nationality outranks the phone-number region inference;
absent one, `detect_region_from_phone` still decides and the bot never asks
for a region.

**The bot does NOT ask which payment gateway, and does NOT ask full vs.
instalment.** Both questions were deleted — they contradicted the script and
cost two round trips at the point clients drop out.
- **S5 gateway**: `_issue_payment` sends `CustomerConfig.default_payment_
  method` straight away. `detect_gateway_problem` → `_offer_fallback_gateway`
  sends `fallback_payment_method` *only* when the client reports a problem
  ("this link isn't working", "any other way?"), once, for the same amount
  and plan. A gateway the client names inline is still honoured — it is
  simply never solicited.
  **The order deviates from the PDF, on business instruction: Stripe is the
  DEFAULT and Meezan is the second option.** The script's S5 says the
  opposite ("Default: Meezan Bank secure payment link sent first"); the
  business instructed the reverse after the script was written. Both values
  are config, so reverting is a two-value edit on `CustomerConfig` — never
  hardcode a gateway name at a call site, or this becomes a code change.
- **S11 plan**: full payment is the default. An instalment plan is produced
  only when `detect_instalment_request` fires (the client *asked*) or they
  volunteered the preference earlier. The instalment COUNT comes from the
  order type, never from asking: DBA month-wise ≤5 (≤1 year), DBA
  chapter-wise exactly 4, MBA monthly ≤3 with no chapter-wise option, single
  assignment exactly 2 (50/50), module bundle = one per assignment. All
  configurable on `CustomerConfig`; `negotiation_service.classify_order_type`
  falls back to `single_assignment`, the most restrictive shape, so an
  unclassified order can never unlock a longer plan than the script allows.
- **Do not re-add either question.** If a state needs a gateway or a plan and
  doesn't have one, the answer is the configured default, not a prompt.

**5% VAT + 4% transaction fee apply to the FINAL agreed price only** (S3),
computed at link-issue time by `_apply_price_breakdown`, persisted on the
conversation (`vat_amount`/`transaction_fee_amount`/`gross_amount`) and shown
broken out. Never applied to an intermediate negotiation offer — a ladder
stage quoted gross looks 9% worse than the script intends at every step.
Both percentages default to `0.0`, so a product that hasn't configured them
behaves exactly as before.

**The payment LINK is minted for the NET agreed price, never the gross.**
Live double-charge: an agreed AED 1,200 was quoted at AED 1,308 gross, the
link was minted for 1,308, and Stripe — which applies VAT and the
transaction fee itself at checkout — presented **AED 1,425.72**. The client
was shown one number and charged another, 9% higher, at the exact moment
they were trying to pay. `gross` is what the client is TOLD (and what
`payment_link_amount` records, since that is the total they agreed to);
`net` is what `create_payment_link` is called with. The instalment path has
the same split per instalment: the displayed schedule is gross, the link for
each instalment is minted off a parallel `net_schedule`, or the double-tax
repeats once per payment. With VAT/fees unconfigured the two are equal and
behaviour is unchanged.

**§1's non-negotiable rules are enforced on the way out, not just in the
prompt** (`services/outbound_guard.py`, applied in `bot/engine.py` to
scripted replies, each streamed chunk, and the final persisted text): emoji
stripping (per-product via `emoji_enabled`), and unconditional rewriting of
every banned phrase — "I'll notify my team", "Let me escalate", and any AI
self-disclosure ("as an AI", "I'm a bot"). A system-prompt instruction is a
nudge; models reach for "let me escalate" under exactly the pressure — an
annoyed client — where the rule matters most. `core_rules_prompt` carries the
composition-time half, including the **adaptive response length** rule as a
concrete sentence budget sized against the client's own message ("be concise"
is what the model already believes it is doing when it writes six sentences
in reply to "ok").

**S9 language: reply in the client's DOMINANT script, and translate the
scripted replies too.** `dominant_reply_language` used to collapse every
mixed-script message to the product's configured default — in the UAE, where
mixing is the norm rather than the exception, that meant a mostly-Arabic
message got an English reply. It now follows the actual dominant script, with
the default reduced to a tiebreak for genuinely 50/50 or letter-less text.
Separately, every scripted reply in `support_pipeline` is written in English,
so `bot/engine.py` runs `language_detector.translate_from_english` over the
forced-reply path — without it an Arabic client got English for the deadline
gate, the quote, the payment link and the escalation notice, i.e. most of the
funnel. Translation degrades to the English original on failure: an English
price is recoverable, silence is not.

**BRD §09 prompt injection: client text is fenced, not interpolated.**
`services/prompt_safety.py` wraps the client message in a per-call random
nonce fence and declares it untrusted data before it enters the sales intent
classifier's prompt. That classifier's label decides whether a message counts
as agreement (→ issue a payment link), a budget (→ move the price) or a task
change (→ reset the funnel), and the text used to be interpolated raw. This is
defence in depth, not the only defence — the break-even floor is enforced in
code, the classifier returns one label from a fixed enum, and every price and
script line comes from Engine Room, so a successful injection can mislabel one
message but can never mint a price or a link. Any NEW prompt built from client
text should use the same helper.

**S5: bank details can never leave in chat.** `outbound_guard.
redact_bank_details` runs unconditionally inside `scrub`, matching the SHAPE
of an IBAN / labelled account / sort code rather than any specific bank. It is
deliberately blunt — a false positive costs one confusing sentence, a false
negative sends money out through an unofficial channel, which is
irreversible. The value must contain a digit, or "payment on account of the
discount" matched. Payment LINKS are untouched (they are URLs).

**S7 cross-session memory: an expired session keeps the summary.**
`memory_service.load_memory_context` used to return `(None, [])` past the
session timeout, so a client returning days later met a bot with no idea they
had ever spoken — which S7 explicitly rules out ("the bot remembers the entire
previous conversation"). It now drops only the stale turn-by-turn slice and
keeps the rolling summary, which is the durable memory. Onboarding Guide
§19.2's "starts fresh" is still honoured for the raw context. The hard sales
state was never affected either way — it lives on the `Conversation`.

**S11 instalments are PROPOSED, then confirmed — nothing reaches the CRM
until the client agrees.** `_propose_instalment_schedule` shows the exact
dates and holds them on `Conversation.pending_instalment_schedule`;
`_handle_instalment_proposal_reply` then confirms (registers the plan and
issues the first link), escalates a date-change request, or falls back to
full payment. The plan and first link used to be created the instant a client
*asked* about instalments, so someone who asked "could I pay in instalments?"
and then changed their mind already had a plan registered against their order.
A date-change request goes to a human on purpose: the dates are a commitment
against a real deadline ("All instalments must be completed before the actual
deadline"), and a revised schedule is exactly the kind of number the bot must
never invent. The propose step applies however late the client asks —
including a plan switch after a full-payment link was already sent. The
COUNT is still never asked; it comes from the order type.

**S8 also escalates requests that are simply outside the script.**
`_mentions_out_of_scope_request` covers office visits (§1 forbids them
outright), jobs, partnerships, press and corporate contracts — legitimate
conversations this bot cannot transact. It escalates rather than refusing,
and the holding message offers WhatsApp or a call (§1's "guide them to
WhatsApp or phone call"). Distinct from `_ILLEGAL_REQUEST_RE`, which refuses,
and from casual small talk, which redirects.

**§1's unanswered-query fallback catches the silent turn.** Reaching the end
of `process_message` with nothing to say means no error path fired and yet
the client gets silence — invisible in the logs, because nothing failed.
`bot/engine.py` now re-triggers via `llm_recovery_service.spawn_retry`, or
escalates (`REASON_UNANSWERED_QUERY`) when there is no LLM turn to replay.
**Deliberate** silence is exempt and must stay so: an escalated conversation
is silent by design (S8), which `RouteResult.silent` marks.

**The payment link must leave EXACTLY as issued — two live-found bugs.**
Both were caught driving the real stack, not by tests:

- **`outbound_guard.repair_payment_link`** (applied in `bot/engine.py`).
  Asked to repeat the link it had just been given, the model re-typed it with
  randomised capitalisation — `.../Engine-room/payMents/EbD61181-.../open`. A
  URL path is case-sensitive, so that is a **dead link handed to a client at
  the moment they are trying to pay**. Any URL that matches the stored
  `Conversation.payment_link` case-insensitively is now rewritten to the
  stored value; a genuinely different URL is left alone (that is the
  "never state a fact you weren't given" rule's problem, not this one). The
  URL regex is IGNORECASE on the scheme too — the model mangles `https://`
  as happily as the path.
- **`detect_gateway_problem` missed contractions.** It matched "this link is
  not working" but not **"this link isn't working"** — the single commonest
  phrasing — so S5's fallback never fired and the client got a generic LLM
  reply about the broken link. The negator list now covers `isn't`/`aren't`/
  `wasn't`/`doesn't`/`won't` and their apostrophe-less forms. Separately, the
  bare symptom words (`problem`/`issue`/`trouble`) needed a negation
  lookbehind: "no problem" and "the deadline is not a problem" were matching,
  which handed a cheerfully-agreeing client a second payment link.

**S10 error handling: a failed payment link is never silence.** Both link
generators return `None` on a `CrmClientError`, and every caller used to
degrade to a plain LLM reply — the worst outcome at that exact point, because
the client has just agreed a price and the model has no idea a gateway call
failed, so it improvises something reassuring and the sale dies quietly.
`_issue_payment` now funnels every failure through
`_handle_payment_link_failure`: the script's line ("I am experiencing a brief
technical issue with the payment link…") plus a real escalation carrying the
agreed price. The 2-minute retry itself is Engine Room's (BRD §08); this
module owns the client-facing half. Related: the AI-unavailable **holding**
message ("I will be right with you.") is now separate from the escalation
**handover** message — reading the configured handover line for a model
hiccup told clients they were being transferred when the retry loop was about
to recover.

**Escalation wording and triggers follow S8.** `DEFAULT_HOLDING_MESSAGE` is
the script's verbatim line, "Let me connect you with a senior team member who
can assist you further." — which is also the approved alternative to the §1
banned "Let me escalate", and `tests/test_core_rules_guard.py` asserts it
survives the outbound guard unchanged. `mentions_payment_dispute` /
`REASON_PAYMENT_DISPUTE` is checked **before** the refund list because the two
overlap ("I want my money back, you charged me twice"); S8 routes a dispute to
sales with the Order ID while a refund is a support workflow, and the reason
string is the only thing telling the human which one they have.

**§1 duplicate-message prevention is scoped to back-to-back repeats.**
`outbound_guard.vary_if_repeated` varies a scripted reply that exactly repeats
the bot's own immediately preceding one (the re-ask ladders are what actually
repeated verbatim). Deliberately NOT whole-conversation: re-sending a payment
link on request or re-confirming a price after a digression are legitimate
repeats, and suppressing those is worse than the repetition. The reply is
varied, never suppressed — silence in reply to a real message is worse again.

**S2 manual team entry.** A sales rep who looked a task up in the portal
themselves types `Task: … | University: … | Degree: … | Nationality: …` into
the chat; `sales_intake.parse_team_entry` + `support_pipeline.
_handle_team_entry` apply it and quote immediately, and the client never sees
the prompt. Two rules: it is **role-gated** (`_TEAM_ENTRY_ROLES` — a client
typing the same string is ordinary chat, or they could pick their own pricing
band by formatting a sentence), and it **overwrites** what the bot inferred
(a rep sends one precisely because the inference was wrong). Checked before
the escalation-silence gate, since a rep usually sends it *because* the
conversation was escalated to them.

**Sales flow is an explicit stage machine, not a keyword chain.**
`support_pipeline._route_sales` used to be a chain of narrow keyword/regex
detectors terminating in an optimistic "any reply after a proceed offer counts
as agreement" catch-all — this produced a long series of live bugs (missed
objection phrasings misread as agreement, states that only recognised one
expected reply shape, deadlines/prices/preferences silently discarded). It was
restructured around an explicit, documented stage sequence — **S0 greeting →
S1 task captured → S2 deadline captured (hard gate, no price before a deadline
is known) → S3 quote → S4 negotiation (optional) → S5 price agreed → S6
gateway chosen → S7 plan chosen → S8 payment link/schedule issued → S9 payment
confirmed** — reusing existing `Conversation` fields as the actual state
(`negotiation_stage`, `payment_method`, `payment_plan`, `last_quoted_price`,
`confirmed_deadline`/`confirmed_deadline_iso`, plus `sales_reask_count` and
`payment_plan_instalment_count`). Deterministic detectors (agreement keyword,
objection, decline, stated budget, existing-order reference) still run first
as fast pre-checks; only when all of them miss does an LLM classify the reply
into a fixed enum (`agreement`/`task_change`/`unclear`) — the model only ever
picks a label, never a price/stage/link. A third unrecognised reply in a row
escalates to a human instead of looping. Backward/forward navigation is
supported for price recap ("what was the price again?") and deadline-change
requests. Unpriceable tasks (Engine Room's pricing fallback) escalate rather
than let the LLM improvise a number. **Do not re-add a blind "unrecognised
reply = agreement" catch-all when extending this flow** — extend the
stage-specific handlers or the LLM intent classifier instead. See
`services/support_pipeline.py`/`services/negotiation_service.py` for the live
implementation.

**Agreed state is protected; only deterministic evidence may discard it.**
Three invariants that a live transcript broke at once (client negotiated AED
1200 → 700, was re-quoted 1200, got instalments off 1200, and was finally
handed a fabricated payment link):
- `_fetch_and_reply_quote` takes a **required** `new_task: bool`. Only
  `new_task=True` resets the funnel (`negotiated_price`, `payment_method`,
  `payment_plan`, schedule, payment link) and it logs `sales_state_reset`
  whenever it actually discards an agreed price. It displays
  `effective_total`, so a mid-negotiation price recap answers the *negotiated*
  number. The parameter has no default on purpose — every new call site must
  decide consciously.
- The LLM may only **propose** a task change. `_is_new_task_request` requires
  deterministic corroboration (`detect_task_with_topic`/`detect_task_topic_given`/
  `mentions_new_service`) before an `INTENT_TASK_CHANGE` label is allowed to
  discard an agreed price; uncorroborated, it falls into the existing
  clarify-twice-then-escalate ladder. It returns `True` unconditionally when
  nothing is at stake, so pre-funnel behaviour is unchanged.
- **Never tell the LLM to state a fact the code hasn't stored.** The payment
  link is persisted (`Conversation.payment_link`/`payment_link_amount`) and
  surfaced in the state block; "where's the link?" is answered deterministically
  from it, and S8 never falls through to a bare LLM turn. The old note told the
  model to "remind them the link is still valid" while the URL existed nowhere
  it could read — that instruction *is* the hallucination.

Detectors that read a keyword must consider negation: `detect_payment_plan_choice`
uses a clause-bounded negation window, so "no need for installment, give me the
full amount" resolves to `full` and a lone negated mention returns `None`
(re-ask) rather than inferring the opposite. A bare discourse "no" followed by
an affirmative first-person clause is NOT a negation of the keyword — "no i go
with installment plan" is the client rejecting the *previous* offer and
choosing instalments (a live transcript: it read as a negated mention, the
plan switch fell through to the LLM, and the client was re-served — and paid —
the stale full-amount link). `_is_negated` drops such a "no" and re-checks the
remainder, so "no i don't want installments" still counts as negated.

**Upstream decision changes invalidate downstream state via one generic
mechanism, never hand-maintained reset lists.** `services/sales_state.py` is
the single authority: `WORKFLOW_GRAPH` (a DAG of decision nodes — task /
deadline → quote → negotiation → payment_method + payment_plan →
payment_schedule → payment_link) plus `NODE_FIELDS` (which `Conversation`
fields carry each node) drive `invalidate_downstream(conversation, node)` —
call sites only say *which decision changed*; the graph decides what gets
cleared (and logs `sales_state_invalidated` whenever anything was). Wired
into: both link generators (invalidate BEFORE the CRM call, so even a failed
regeneration can't leave a stale link for the LLM state block to re-serve),
`_fetch_and_reply_quote`'s `new_task=True` reset, the cancel-order branch,
`_reopen_negotiation_if_objection` (previously left the old link/schedule
stored), `_handle_deadline_change` (previously missed the link and
instalment-plan id), and the stated-budget handler. Graph shape encodes real
business rules — do not "fix" it to a straight chain: task and deadline are
siblings (a new task keeps the confirmed deadline), gateway and plan are
siblings (a gateway switch keeps the chosen plan). Deliberately NOT in the
graph: `payment_confirmed_at`/`order_id`/`confirmed_order_snapshot` (settled
facts — webhook idempotency depends on them surviving),
`preferred_payment_method`/`preferred_payment_plan` (preferences survive
re-quotes by design), client facts, and the re-ask counters. When adding a
new funnel field, add it to its node in `NODE_FIELDS` — never a manual
`conversation.x = None` cluster; when a new kind of decision change appears,
call `invalidate_downstream` with the right node instead of listing fields.
Tests: `tests/test_workflow_invalidation.py` (pure unit, includes a
field-drift guard against the Beanie document).

**Filler must never occupy `pending_order_task` or `confirmed_deadline`.**
Both fields are pricing inputs, and both were being filled by whatever the
client happened to type next. Three live transcripts, one root cause each:
- *Capture.* `_looks_like_task_description` is only a word count, so "no that
  enough" became the task (the real description had arrived as two fragments
  too far apart for debounce to fold, leaving the pipeline only the word
  "that", which is too short to capture). The opportunistic capture now also
  requires `_task_text_is_quotable` — a task-type noun (`DEFAULT_TASK_TYPE_
  KEYWORDS`) or a real subject surviving `_TASK_TOPIC_STOPWORDS`.
- *The word list is the weak part, so it is not the last line of defence.*
  When the lookup returns `pricing_not_found` and the stored text never named
  a task type, the bot asks **once** ("what's the assignment?"), clears
  `pending_order_task`, sets `Conversation.task_clarification_asked`, and
  escalates only if the answer still doesn't price. The catalogue is the
  evidence, not a guess at which words are filler. The answer to that question
  counts as `explicit_task_signal`, so it quotes immediately instead of making
  the client ask for the price a second time.
- *Deadline.* `_looks_like_deadline_dodge` only recognised specific non-answer
  shapes; everything else was stored verbatim, so "no that enough" / "show
  price" became the deadline and the job was priced against it. Storing now
  requires positive evidence from `_looks_like_deadline_answer` (explicit
  date, relative date, duration, month, year, numeric date, or an urgency
  word). A bare number deliberately passes so the existing `bare_number`
  branch can ask what it refers to. Anything else re-uses the ask-twice-then-
  escalate ladder and is never stored.

**The funnel must never stall with everything captured and no price offered.**
The quote block in `_route_sales` only fires on a message that ITSELF carries
a price query or a task signal — fine when the client states the task and then
asks for a price, but S1 and S2 both RETURN their question immediately, so the
turn carrying the task signal is spent answering "have you ordered before?".
Live transcript: a client opened with *"Hi, I'm Ahmed from the University of
Leicester, doing a BSc, I'm Emirati. My friend referred me. I need a Business
Management Assignment by 20 August 2026."* — every fact captured correctly,
deadline normalised, intake complete — and the funnel then simply stopped;
every later turn fell through to a generic LLM reply and no price was ever
offered. This is the same root cause as the capture bug above, one level
down: capture was fixed, resumption wasn't. The **S3-resumption** branch at
the end of `_route_sales` quotes when task + deadline + client type + intake
are all on file and `last_quoted_price` is still `None`. Three properties are
load-bearing: it sits at the END, so every specific handler (objection,
budget, decline, recap, escalation) has already had its chance and it can only
replace a turn that was about to become an unscripted LLM reply; it sits
BEFORE the last-resort opportunistic capture, so a task scraped off the
current message can't be priced without the client asking ("Ok let's proceed"
is not a task description); and it requires `not _task_text_lacks_topic(...)`,
not merely `_task_text_is_quotable(...)`, because the latter also accepts a
bare task-type word. Relatedly, a **topicless placeholder must not
permanently block the real description**: "I have another task" is stored
verbatim by the new-service branch and the last-resort capture only writes
into an EMPTY field, so the message that finally named the work was dropped;
it is now merged in (the same merge `_capture_task_from_deadline_message`
already did, which was unreachable once a deadline was on file). `"another"`,
`"proceed"`, `"lets"` and friends were missing from `_TASK_TOPIC_STOPWORDS`,
which is why "I have another task" counted as naming a subject.

**A stored deadline is always one specific calendar day, normalised to
`DD/MM/YYYY`, and never in the past.** A deadline is a pricing input (urgency
drives the quote and the instalment shape), so "friday" — which friday? — is
not one. `negotiation_service.detect_explicit_deadline` returns a value **only
when the text resolves to a single date**, and everything else falls to
`detect_ambiguous_deadline` and the ask-again ladder:
- *Accepted, any written shape, auto-formatted to `20/08/2026`*: `20/8/2026`,
  `2026-08-20`, `20 Aug 2026`, `Aug 20 2026`, `20th August 2026`.
- *Accepted, resolved against today*: `tomorrow`, and a **qualified** weekday —
  `next/this/coming/upcoming friday` (`_QUALIFIED_WEEKDAY_RE`).
- *Rejected as ambiguous, the bot asks again*: a bare weekday (`friday`,
  `monday`), a bare number (`24`), a span (`next week`, `end of month`), and —
  the one that looks explicit and isn't — **any date with no year** (`24 july`,
  `July 20`, `20th July`). A year-less date used to pass the "explicit date"
  regex, fail to normalise, and get stored verbatim with no ISO form.
- *Rejected as past*: `deadline_is_in_past` is checked in `_route_sales`'s
  early-capture block **before** storing, so a resolved-but-past date re-asks
  ("That date has already passed…") instead of pricing a job that is due
  yesterday.

Two traps worth keeping in mind when touching this: `detect_explicit_deadline`
normalises the **whole message**, not `_EXPLICIT_DATE_RE`'s matched span (the
span for "20 August 2026" is only "20 August", so normalising the span drops
the year and rejects a perfectly good date); and every clarification prompt
must literally say "year" plus the `20/08/2026` example, because a prompt that
just asks for "the exact date" gets "24 july" back and the loop repeats.

**`break_even` is an ABSOLUTE floor, and negotiation NEVER transfers to a
human — the AI owns it end to end.** Business policy, decided explicitly and
**superseding BOTH source documents** (DSS Script S4 stage 13 says "accept
below break-even as a last resort"; BRD §04(a) F4/§09 says accept it but only
via human-in-the-loop approval): the bot **never prices below `break_even`
and never escalates a budget disagreement**. It holds at the floor and keeps
negotiating until the client agrees at `break_even` or above. A client who
keeps pushing is held again — not given a lower number, not handed to a human.

That floor is enforced in **two** places, and both are load-bearing:
- `support_pipeline._hold_at_break_even` for the pipeline's own branches
  (stated budget below the floor, renewed objection when out of room, ladder
  exhaustion).
- `negotiation_service._enforce_offer_invariant` for prices **relayed from
  Engine Room**. This one is easy to miss: stage 13's script text is *"…Let
  me confirm [client budget] and proceed"*, and the stage-11 branch passes the
  client's budget to `/negotiation/advance` — so Engine Room can echo a
  below-floor number straight back as `current_price`, which used to be
  relayed verbatim and charged. `break_even` is now clamped **last** (so it
  beats the monotonic `lowest_offered_price` floor if they ever disagree),
  the displayed number is rewritten to match, and a below-floor price is
  charged at the floor even when the script text can't be rewritten — display
  and charge diverging is bad, charging under the floor is worse.

There is deliberately **no `pending_below_floor_*` state**: nothing is ever
accepted below the floor, so there is nothing to hold pending approval. A
regression guard in `tests/test_negotiation_offer_invariant.py` asserts those
fields never reappear. A budget disagreement is never a reason for escalation. When the negotiation is out of room
(`_negotiation_out_of_room` — negotiated price at/below `break_even`, or the
ladder at terminal stage ≥13) and the client keeps pushing or names a budget
below `break_even`, `_hold_at_break_even` runs: it sets `negotiated_price =
break_even` (the lowest authorised price AND the standing offer, always read
from the live quote — never hardcoded, never priced lower), reinforces the
value, and asks whether the client can proceed at that price. It stays in the
awaiting-agreement state, so a following "ok" goes straight to payment at
`break_even`, a fresh number is re-evaluated, another objection holds again.
`_hold_at_break_even` is wired into three places that previously escalated:
`_handle_negotiation_exhaustion` (out-of-room + still pushing back),
`_handle_stated_budget` (a budget below an already-offered floor), and the
`INTENT_OBJECTION` out-of-room branch. The `_escalate_negotiation_exhausted`
function and its `REASON_NEGOTIATION_EXHAUSTED`/`NEGOTIATION_EXHAUSTED_
HOLDING_MESSAGE` constants were DELETED — do not re-add a negotiation→human
path. (Human transfer still exists for genuinely different situations
OUTSIDE the negotiation: unpriceable task, three unparseable replies
`_escalate_unclassifiable_reply`, refund/cancellation, explicit human
request, and post-agreement renegotiation `_handle_renegotiation_attempt` —
none of these is a budget disagreement in the active ladder.)

**FULL-SCRIPT MODE IS THE OPPOSITE, DELIBERATELY: once the ladder is
exhausted and the client still will not agree, the bot ACCEPTS their stated
budget — below break-even.** The paragraph above is the LEGACY pipeline's
policy and still governs it. Full-script mode has no such override: the
tenant's script is the business policy there, and this tenant's script asks
for *"if the client is leaving and has named a budget, accept it — but only
after Break-Even has been offered and refused."* Do not "restore consistency"
by holding at the floor in both — they are two different products' rules.
The exception is code-verified in `full_script_tools.budget_rescue_amount`
(four conditions: a budget on file, genuinely below break-even, break-even
already offered — `lowest_offered_price <= break_even` — and this turn not
agreeing) and enforced by `_walk_away_budget_floor`, which every payment/
instalment tool reads its floor from. Two live transcripts shaped it:
- **The instruction has to be a FACT, not a permission.** The exception
  originally reached the model as *"you MAY accept their budget IF — and only
  if — you have ALREADY offered break-even"*. The model has no way to check
  that precondition: nothing in its context says which figure is the floor.
  Verified on the persisted document — break-even AED 1,300 offered, budget
  AED 200 on file, walk-away signal set, so `_walk_away_budget_floor` would
  have authorised AED 200 the instant a payment tool ran — the model never
  called one, held at 1,300 through four refusals, and closed with "wishing
  you all the best". The exception was fully armed and never fired. It is now
  computed in code and stated unconditionally (`[Negotiation exhausted —
  ACCEPT THE CLIENT'S BUDGET NOW]`, naming the figure and the tool call).
- **"Refused" is the absence of agreement, not a phrase list.** The gate used
  to be `client_walk_away_signal` — literal leaving words. That transcript's
  four refusals ("i can not becasue i have to take care of my family", "ok
  then we can not have a deal", "if i give you 500 ?", "sorry i can not")
  matched none of them, so the exception stayed shut until the client's final
  "ok bye", by which point the bot had already said goodbye twice.
  `Conversation.client_refused_this_turn` is now the gate: per-turn, and the
  negation of the same `_agreed_signal` the payment tools already use.
  Conditions 1–3 are what keep it narrow — requiring particular vocabulary on
  top only made it miss the ordinary way people say no.
- The `[Negotiation round]`/`[Price for this round]` ladder block **stands
  aside** when the rescue is open. Its "State exactly <floor>. Do NOT state
  any other number" is right up to the moment the exception fires and flatly
  contradictory after it; the exception IS the end of the ladder.
- `detect_counter_offer_budget` missed the client's *second, higher* counter
  ("if i give you 500 ?" — `client_budget_history` was `[200.0]` with no
  trace of it), so the bot negotiated against their lower opening figure.
  Note for anyone extending `_COUNTER_OFFER_CUE_RE`: every alternative sits
  inside a `\b(?:...)\b` wrapper, so an alternative ending in `\d` puts the
  closing boundary mid-number and can never match — require the digit with a
  lookahead instead.

**THE CLIENT'S OWN FIGURE, QUOTED BACK TO THEM, IS NOT AN OFFER THE BOT
MADE.** `track_lowest_stated_price` scans the outgoing reply for prices in
the `[break_even, opening]` band and ratchets `lowest_offered_price` to the
lowest — and it counted the CLIENT's budget, quoted back while being
*refused*, as the bot's own offer. Live, ladder `[900, 810, 800, 700, 630,
560, 550]`: the client said "i can only pay 600", the reply said *"While I
can't match AED 600 just yet, I can bring this down to AED 800"* — a refusal
of 600 and an offer of 800 — and the standing price dropped to **600**. The
next round's rung was then computed from 600 (`standing=600.0
using_ladder_rung=560.0`, logged) and the bot offered **560 to a client who
had just said they would pay 600**. Acknowledging a number must never cost
money: `client_stated_budget` is now excluded from the scan (when it is
genuinely accepted, the acceptance path calls `_note_offered_price` itself,
so nothing legitimate is lost). Belt-and-braces, `next_ladder_rung` takes a
`floor=` — the client's acceptable budget — applied at every call site
including `_resolve_next_ladder_price`'s relay of Engine Room's own figure,
so no path can descend past a number the client has already offered. This is
the same class as the display bug below (the client's figure mistaken for the
bot's price), one layer deeper: **any code that reads prices out of prose
must know whose number it is looking at.**

**NEVER OFFER LESS THAN THE CLIENT JUST ASKED FOR — but a budget sets a
floor under the negotiation, it does not end it.**
`full_script_tools.acceptable_budget_amount` returns `min(budget, standing
price)` when that is `>= break_even`, the client has not already agreed, **and
the next ladder rung would land at or below their figure**; the engine then
states it as `[The client's budget is ACCEPTABLE -- take it]`. While rungs
above their number remain, it returns `None` and the ordinary
one-rung-per-objection ladder continues — a client who says 4,000 may well
settle at 4,900 and has not been asked yet. The first revision of this rule
accepted the moment the budget cleared break-even: on `[6000, 5400, 4900,
4165, 3800]` a client who said 4,000 right after the opening quote was taken
at 4,000 on the spot, and three rungs the business was entitled to try — all
above the client's own number — were never offered. A budget BELOW the floor
leaves every rung above it, so the ladder simply runs to break-even and the
rescue above takes over there; the two rules meet at break-even with no gap
and no overlap. Live transcript, ladder `[6000, 5400, 4900, 4165, 3800]`, floor 3,800:
standing at 4,900 the client said *"i can agree on 4000 aed total"* and then
*"i can pay 4000 yes or no ?"* — 200 ABOVE the floor — and the bot descended
the ladder anyway, first quoting the floor as if it were the client's own ask
("While I can't reach AED 3,800.00 yet") and then offering 3,800 as its
"final offer". It talked the client down from their own number, gave away 200
nobody asked for, and leaked the floor doing it. The legacy pipeline has had
this rule for a long time (`min(budget, _effective_total)`); full-script mode
expressed nothing like it — the ladder hint only knew how to descend one rung
per objection, and a rung below the client's own budget is a rung nobody
needed. Two things had to change together:
- The `[Price for this round]` ladder block **stands aside** for this rule as
  well as for the rescue. Its "State exactly <rung>. Do NOT state any other
  number" is a direct contradiction, and a rung is by construction *lower*
  than the standing price — leaving it in place is what produced the 3,800.
- `_verified_charge_amount` must be given the accepted budget as its
  `minimum_floor` (both payment tools do this now). Its own "repair up to the
  standing price" protection would otherwise undo the acceptance at the
  charge: client told AED 4,000, billed AED 4,900. Exactly the ordering trap
  the walk-away exception hit, one branch over.
- **`repair_price_to_ladder` must let an ACCEPTED price through.** It snaps
  off-ladder figures down to the nearest rung to stop the model inventing
  prices — and an accepted client budget is off-ladder by nature. Live: the
  client agreed at AED 4,000, everything stored correctly (`total_amount:
  4000.0`, schedule 4 × AED 1,000), and the reply's total was rewritten to
  "AED 3,800.00" — the client saw four 1,000s under a stated total of 3,800,
  and `track_lowest_stated_price` then read that 3,800 back as the bot's own
  new standing offer, so the snap gave away the remaining 200 as well as
  misreporting the price. `_agreed_off_ladder_prices` exempts what an
  acceptance rule authorises right now, plus `accepted_below_floor_price`,
  `negotiated_price`, and a pending instalment total.
- **The client's own stated figure is never rewritten, at any stage.** The
  first attempt exempted it only once acceptance was authorised, so
  mid-ladder it still fell through to the snap: the client offered AED 4,000
  and the reply opened *"Thank you for sharing your budget of AED 3,800.00"*
  — a number they never said. This guard cannot tell "your budget of AED
  4,000" from an offer of 4,000, and altering it is wrong under either
  reading. Premature *acceptance* is blocked where it actually costs money
  instead: `acceptable_budget_amount` withholds authorisation while rungs
  remain above their figure, so `_verified_charge_amount` repairs any early
  charge back up to the standing price.
- **Ladder MEMBERSHIP is not enough — it must be the rung that is DUE.**
  `repair_price_to_ladder` snapped off-ladder figures but waved through any
  valid rung, however far ahead. Live: standing at AED 6,000, the system
  computed and handed the model the correct next rung
  (`using_ladder_rung=5400.0`, logged), and the reply announced *"a 10%
  loyalty discount ... brings the price down to AED 4,900"* — two rungs down,
  and not 10% off anything. Every guard passed it because 4,900 is a valid
  entry in that ladder. The repair target is now floored at
  `next_ladder_rung(ladder, lowest_offered_price)`, so a skipped rung is
  raised back to the one that is due. Raising a not-yet-sent figure is not an
  offer increase — the client has not seen it, and `lowest_offered_price` is
  read from what actually leaves.
- **…and that due rung cannot be re-derived from `lowest_offered_price`,
  because `advance_negotiation` has already moved it.** That tool calls
  `_note_offered_price` the instant it runs — before the model has written
  anything — so the standing price is already AT the resolved rung when the
  outgoing text is checked. The fix above therefore did not fire on the very
  transcript that motivated it: standing 6,000, the tool resolved and
  ratcheted to 5,400, the reply said "a revised rate at AED 4,900", and
  against a standing 5,400 that IS the next rung due, so every guard reported
  itself satisfied while the 5,400 rung was consumed by the state and never
  spoken. `Conversation.full_script_due_rung` (per-turn, set only by that
  tool, cleared at the top of every turn) records what the turn actually owes
  the client, and `repair_price_to_ladder` prefers it over anything derived.
  **General lesson for this module: a guard that reads state a tool has
  already advanced is measuring against the future, not the present** — check
  what the tool decided, not what the state now says.
- **Every guard must read the EFFECTIVE floor, not `break_even_cost` raw.**
  `repair_offer_out_of_bounds` read it raw, so once a below-floor concession
  was accepted and invoiced (`accepted_below_floor_price`) it kept rewriting
  later mentions back UP to break-even. Live: rescued at AED 3,300 against a
  3,800 floor with a link already minted, and the guard logged
  `floor=3800.0 ceiling=3300.0` — a floor ABOVE the ceiling, which is a
  contradiction rather than a band, resolved towards the floor and so
  producing precisely the offer increase the ceiling exists to forbid. It
  rewrote the bot's own correct "AED 3,300" in the closing message, and told
  a client who had already been invoiced 3,300 that the price was 3,800,
  repeatedly. Now uses `_walk_away_budget_floor` — the same authority the
  payment tools charge against, so display and charge cannot diverge — and
  collapses an inverted band onto the ceiling, since raising a price already
  offered is the worse of the two errors.

**A unit word that only half-matches is worse than a missing one.**
`_NUMBER_UNIT_SUFFIX_RE`'s `instal?ments?` covered "instalments" but not the
ordinary double-L "installments" (`l?` makes the FIRST l optional). So
*"brother I will pay in 5 installments chapter wise but first we have to
agree on the total price right ?"* — which carries a counter-offer cue
("agree on") — had its "5" read as money, and the bot replied *"You already
mentioned your budget is AED 5.00."* Now `install?ments?`.

**A FREE-TEXT GATEWAY NAME WEDGED A WHOLE CONVERSATION.** Engine Room
validates `provider` strictly (*"provider must be either 'stripe' or
'meezan'"*) and 422s otherwise, and both payment tools passed the model's
`payment_method` argument straight through — so "Stripe", "Direct Payment",
"card", or the Full Script's own client-facing label all failed at the
transport. The model announced a link anyway, the incomplete-reply retry
fired, and the turn ended on the "one moment" holding line — live, four
consecutive client messages got that same line while every attempt 422'd.
`_normalise_payment_method` now resolves via `detect_payment_method` (which
already understands both the internal names and the labels clients see) and
falls back to `CustomerConfig.default_payment_method`, returning an explicit
error only when nothing resolves and no default exists. **Never pass a
model-supplied enum value to a strict endpoint unnormalised** — the failure
surfaces as a stuck conversation, nowhere near the cause.

**RE-OPENING AN AGREED PRICE IS A NEW, TWO-STEP NEGOTIATION.** Once a price
is agreed the ladder is finished, so a client coming back for less cannot be
answered by walking rungs that are already spent. Live: agreed at AED 900,
the client came back with 800, then "800 is my final", then 700 — and every
reply restated 900, with no route to closing. `Conversation.
post_agreement_reduction_attempts` (counted across turns, reset whenever a
link is minted at a new figure) drives it: **one** push-back holding the
agreed figure, and if the client holds their ground, their number becomes the
agreed price and a new link is issued for it. `acceptable_budget_amount`
returns `None` at attempt 1 and the client's figure from attempt 2 —
explicitly short-circuiting the ladder rule at attempt 1, because when their
figure coincides with the next rung the ordinary rule would take it
immediately and the agreed price would never be defended at all. Break-even
still binds: a below-floor figure goes to the rescue rule, not this one.

**THE PRICE MOVES ONLY FOR AN OBJECTION TO THE PRICE.** Two things clients
routinely raise are not negotiating positions, and answering either with a
discount spends real margin on a point that was never in dispute. Both are
detected in `full_script_engine` (`_FEE_OBJECTION_RE`, `_TRUST_OBJECTION_RE`)
and, when a message carries one WITHOUT a price objection or a stated budget,
`_non_price_objection_only` holds back the negotiation-round counter **and**
clears `client_refused_this_turn` — otherwise a client sitting at break-even
with a budget on file who merely asks "why am I paying VAT?" would have that
question answered by dropping to their budget. A message doing both still
counts as a price objection; the price half is genuine.
- **VAT / transaction fee** are mandatory pass-through charges the business
  does not set and cannot waive — never removed, absorbed, split, or
  compensated for with a lower price. The scripted reply is in `fullscript.md`
  §Step 3a.
- **Trust concerns** ("is this a scam", "how do I know you'll deliver") are
  answered with evidence, never money — discounting reads as confirmation of
  exactly what they feared. The reply carries 99% Client Satisfaction, 95%
  Client Retention Rate, 100+ Pool of Experts and <https://egeeksglobal.com/>.
- **A guard that destroys a whole reply must be narrow about what triggers
  it.** `redact_fabricated_payment_link` replaces the entire message with a
  stall line, and it used to count EVERY URL that wasn't the stored payment
  link as fabricated. Adding the website to the trust answer therefore wiped
  every trust reply, the post-redaction stall retry fired, and the
  conversation jammed on "One moment — let me get that payment link ready for
  you." for every message after it (live: `bad_url_count=1`, the URL being the
  company's own site — a self-inflicted wound from the change one entry
  above). It now redacts only a URL that is payment-shaped (`_PAYMENT_URL_RE`)
  or any unknown URL in a reply that is talking about paying
  (`_PAYMENT_INTENT_RE`); ordinary links pass. **When adding scripted content
  that contains a URL, check the outbound guards first.** And when a real
  link IS on file, a wrong payment URL is now **corrected to it** rather than
  destroying the reply — it is almost always the previous link for the same
  conversation (the model repeating one it remembers after a re-negotiation
  minted a new one), and the stored link is the only valid one there is.
  Destroying the reply remains the answer only when no stored link exists.

**TWO CONCESSION RULES FIRING AT ONCE GAVE THE MODEL CONTRADICTORY ORDERS.**
Live: agreed at AED 1,000 — itself a below-floor rescue against a 1,300 floor
— and the client came back with 800. `budget_rescue_amount` said "accept 800
now", while `_walk_away_budget_floor` still authorised only the
already-accepted 1,000 (its `accepted_below_floor_price` branch was checked
first). The model was told to accept a figure the charge path would not
honour: `_verified_charge_amount` repaired 800 back up to 1,000, a redundant
link was minted, the reply quoted the older link, and the fabricated-link
guard destroyed the message — wedging the turn on the stall line. Two
corrections: `budget_rescue_amount` returns `None` at
`post_agreement_reduction_attempts == 1` (the re-open two-step owns the turn,
exactly as in `acceptable_budget_amount`), and `_walk_away_budget_floor` now
prefers a **freshly authorised** rescue over an older `accepted_below_floor_
price` — that function only returns a figure once every condition is
verified, so when it does, that IS the price now. **Whenever two rules can
authorise a price on the same turn, make one of them stand down explicitly;
the model cannot arbitrate between them, and the charge path will simply
overrule whichever it disagrees with.**
- **"Someone else is cheaper"** (`_COMPETITOR_RE`) gets the script's own Stage
  9 *Freelance Alternatives* value argument, from wherever the ladder
  currently is. Matching a competitor's number on demand teaches the client
  that the price is whatever they claim someone else said, and there is always
  a cheaper someone else. Two deliberate asymmetries with the fee/trust cases:
  it does **not** clear `client_refused_this_turn` (because "I'll get it done
  elsewhere" is also a leaving signal, and clearing it would shut off the
  walk-away rescue for exactly the client most likely to need it), and it only
  holds the ladder when NO figure of the client's own is attached
  (`_competitor_only`) — when they name what *they* can pay, the budget rules
  own the turn and this only shapes the wording. Note a competitor's figure is
  never read as the client's budget: `_COUNTER_OFFER_CUE_RE` has no cue for
  "offering me", so "someone else is offering me 700" yields no budget, while
  "800 is my final, I got another offer of 700" correctly yields 800.
  Without the explicit `_competitor_only` exclusion the ladder WOULD have
  descended, since `detect_price_objection` already matches competitor
  wording via its own `_OBJECTION_COMPETITOR_RE`.
Both rules are in `fullscript.md` as well as in code — the script is the
business policy, the code is the guarantee.

**AN ITEMISED TOTAL MUST EQUAL THE SUM OF ITS OWN PARTS.** Fixing the guard
below stopped a *correct* total being corrupted, but nothing verified the
model's arithmetic — so `repair_stated_total` now does. It reads the message's
OWN numbers (each stated component implies a net via `amount / rate`; when the
two agree there is exactly one total the sentence can mean), which makes it
self-contained and unable to invent a figure: a reply that itemises nothing,
or whose components disagree, is returned untouched. It replaces the total's
own character span rather than "the first occurrence of that number" —
**the net appears earlier in the same sentence and is frequently the identical
figure** (that IS the bug: the total was the net), so a value-based rewrite
would correct the price and leave the total wrong. Runs after
`repair_price_to_ladder`, whose exemption set already covers every legitimate
gross, so the corrected figure is not snapped away again.

**A GROSS TOTAL IS NOT AN OFF-LADDER PRICE.** `repair_price_to_ladder`'s
docstring assumed gross is structurally excluded by sitting above the opening
price; that only holds while the discount is smaller than VAT+fee. Live,
ladder `[900, 810, 800, 700, 630, 560, 550]` with 5% VAT + 4% fee: the model
correctly wrote the 810 rung's gross of 882.90 — inside the band, on no rung —
and the guard snapped it to 810, so the reply itemised "AED 40.50 VAT" and
"AED 32.40 fee" and then announced a total of **AED 810.00**, the figure
before either was added. `_agreed_off_ladder_prices` now also exempts every
rung's (and every agreed price's) gross, computed from the quote's own
`vat_percentage`/`transaction_fee_percentage`.

**One sentence can answer several questions, and full-script mode was only
hearing one of them.** Live: the client opened with *"i need help in Strategic
Management doing MBA Strategic Management from ARU"* — task, degree and
university in one line. Only the task was stored; `client_attributes` was
still `{}` several turns later, so the bot asked which university, was told
"i already told you", asked which degree, was told again, and asked a third
time. Two code fixes plus a prompt rule, because a prompt rule alone had
already been tried (the earlier "record an answer the moment you get it"
note) and this is the second recurrence:
- `full_script_tools.capture_intake_from_message` — deterministic
  last-resort capture of the two Engine-Room-fixed pricing keys
  (`university`/`degree`) from the client's own words, run every turn from
  `full_script_engine`, filling **only empty** attributes and never
  overwriting the model's own `record_client_details` (under whatever key
  names it chose). Deliberately narrow: the degree side is a closed token set
  (MBA/DBA/BSc/…) and the university side needs either a self-naming
  institution or a bare 2–6 letter caps acronym, because a degree is a
  PRICING KEY and this module's history is full of free-text capture putting
  the wrong value in one. The referral question uses the same preposition, so
  "from your website" / "from a friend" must not match — they don't.
  **Watch the case-sensitivity**: the institution branches are
  case-insensitive via scoped `(?i:...)` groups while the acronym branch
  stays case-sensitive on purpose; a flag on the whole pattern would make
  `[A-Z]{2,6}` match "at home" and "from work". The first revision had no
  flags at all, so a capitalised "University" never matched and only the
  acronym branch ever fired. The second revision then missed the *opposite*
  case — clients type lowercase, so "doing mba from **aru**" captured
  nothing and the university was asked for again. `_UNIVERSITY_ACRONYM_
  LOOSE_RE` handles any case but is reachable **only when the same message
  also names a degree**, which is exactly the client's own "doing X from Y"
  evidence, plus a small `_NOT_A_UNIVERSITY` stoplist. A longer lowercase
  name is deliberately still not captured by that branch: it would truncate
  ("cardiff met" → "CARDIFF"), and a truncated name becomes a pricing key
  that then fails the university-match guard — worse than asking once.
- `execute_pricing_lookup` now **persists** whatever `attributes` the model
  passed it. The model can price with university/degree inline and never call
  `record_client_details` — live, the quote carried `university: ARU` while
  `client_attributes` stayed `{}`, so the bot asked for facts its own pricing
  call had just used.

**"I don't know" is an ANSWER, and full-script mode had nowhere to put it.**
The legacy pipeline has `order_length_declined` and the `intake_fields_asked`
tally; full-script mode, where the model owns the field names, had neither —
so a declined answer left the field simply *absent* from the state block and
the question came back. Live: *"i do not know yet about word count"* → three
turns later *"Could you please confirm if you have any approximate word count
or page count in mind"* → *"dear i told you i have no idea about the word
count"*. `record_client_details` now takes **`unanswerable_details`** (a list
of field names), stored into the same `client_attributes` map as a real
answer with the value `"client does not know -- do not ask again"` — so it
surfaces through the existing state block every turn with no new plumbing,
and nothing has to know which fields a given business's script defines. An
existing real value always wins over a decline. Paired with a
`CORE_SYSTEM_PROMPT` rule that a decline is a complete answer and must never
be re-asked "rephrased, not 'just to confirm', not as an approximate or
'roughly' version of the same question".

**Negotiation (§4.2, 13 stages) is routed by INTENT, not wording.** The
client's intent is the decision; their phrasing never is. Three rules, each
closing a live transcript:
- `classify_sales_reply_intent` is the negotiation reasoning layer: it
  receives the negotiation **context** (`_build_negotiation_llm_context` —
  stage, quoted vs. negotiated price, task, deadline, last turns, all
  read-only from stored state) and returns one label from a fixed enum
  (`agreement`/`objection`/`pause`/`task_change`/`budget`/`unclear`). The model never
  picks a price, stage, or reply text — code maps the label to a transition
  and every stage script comes verbatim from Engine Room's
  `/negotiation/advance`, so unlimited wording is understood with nothing to
  hallucinate. **Do not extend the keyword lists to cover new client
  phrasings** — that approach was explicitly rejected; the existing
  `DEFAULT_OBJECTION_KEYWORDS` survives only as a zero-cost fast path, and
  anything it misses belongs to the classifier.
- `INTENT_OBJECTION` (any hesitation/affordability/comparison/value pushback)
  advances the ladder one stage via `_advance_negotiation_reply` — the single
  place any objection becomes a stage transition. `INTENT_PAUSE` ("let me ask
  my father") acknowledges and keeps the stage — neither an objection (don't
  burn a stage) nor unclear (don't nag). Questions still get
  answered-then-re-asked, stated budgets still hit the budget handler,
  unparseable replies still use the clarify-twice ladder.
- **`_negotiation_out_of_room` is the boundary where the bot switches from
  advancing the ladder to holding at `break_even`** (see the policy note
  above): negotiated price at/below `break_even`, or the ladder at its
  terminal stage (≥13). The old `detect_negotiation_exhaustion_signal` phrase
  list ("I'm a student"…) used to transfer UNCONDITIONALLY — a client was
  handed off on their second objection — and now only counts as a pushback
  signal that triggers the hold once already out of room. Never re-add an
  unconditional phrase-triggered transfer, and never re-add a transfer here
  at all.

**A negotiation offer NEVER increases within the same quote version.** Live
transcript: an AED 2200 operations-management quote was discounted to AED
1,980 (a "10% loyalty discount" = `extra1 × 0.9`), then the next stage came
back HIGHER at AED 2,000 (the flat `extra2`). Engine Room's six price points
(`extra1`/`extra2`/`fixed_cost`/`discount1`/`discount2`) are **not** guaranteed
monotonic, so a percentage stage can undercut a later flat stage. The AI
module enforces the invariant off the real contract fields (`current_price` +
`script_text` from `/negotiation/advance`), never any mock behaviour:
`negotiation_service._enforce_offer_invariant` (called from
`advance_negotiation_for_conversation`) clamps every offer to
`Conversation.lowest_offered_price` — the running minimum for the current
quote version — and `_rewrite_offer_in_text` rewrites the displayed number in
the script to match (preserving the backend's own currency/comma/decimal
style), so the client is never shown a figure higher than one already offered.
`lowest_offered_price` is seeded from the opening quote (`_fetch_and_reply_
quote`) and lowered at every offer site (`note_offered_price` in the ladder,
budget-accept, counter-at-floor, and hold-at-break-even). It lives in the
`negotiation` node of `services/sales_state.py`, so it resets **only** on a
new quote version (task/deadline/scope change → a higher starting price is
legitimate there), never on a plain reopen. If the backend price can't be
located in its own `script_text` (unexpected formatting), the offer is relayed
unclamped with a warning — display and charge must never diverge. The flat
test mock (`tests/mocks/engine_room.py`) returns no `current_price`, so the
invariant is a no-op there and the automated suite is unaffected; it engages
against the real Engine Room and the full negotiation mock, both of which
return `current_price`. Tests: `tests/test_negotiation_offer_invariant.py`.

**A stated budget is a business EVENT, not another objection — it outranks
the ladder.** Live transcript: "i have 1000 can you go with this" / "i pay
1000" missed the strict `detect_stated_budget` regex, word-matched an
objection, and the ladder kept discounting BELOW the client's own offer
(freelance script, then "final reduction to AED 900"). Four rules now enforce
event-driven routing (all in `_route_sales`'s S4-S5 block +
`_handle_stated_budget`):
- `_handle_stated_budget` runs BEFORE `_handle_negotiation_exhaustion`, and
  the exhaustion/hold path stands aside whenever the message carries a
  number at/above `break_even` (`detect_client_budget`) — keyword detectors
  can't tell "i pay 1000" from "i can't pay this", so they may not force a
  hold over a candidate budget offer the bot could actually accept.
- `INTENT_BUDGET`: the classifier labels ANY wording that communicates a
  concrete amount-as-money (semantic, no phrase lists — the
  `detect_stated_budget` regex survives only as the zero-cost fast path).
  Code then extracts the number deterministically (`detect_client_budget`)
  and feeds it to the SAME `_handle_stated_budget` evaluation — the LLM
  never picks the amount or outcome. A message carrying a number bypasses
  the objection/decline short-circuits into the classifier
  (`carries_number` in the S4-S5 block); a budget label without an
  extractable number degrades to `INTENT_OBJECTION`.
- Acceptance is capped at the standing offer: `min(budget,
  _effective_total)` — a client saying "i pay 1000" after the ladder came
  down to 900 gets 900 confirmed, never their higher number.
- Budget below `break_even` (whether a first lowball or below an
  already-offered floor) NEVER prices lower and NEVER transfers: a first
  lowball counters once at `break_even` ("I'm not able to go as low as X, but
  I can offer down to break_even"); after that `_handle_stated_budget` holds
  via `_hold_at_break_even`. Both keep `negotiated_price` at `break_even` and
  stay in negotiation.

**Opportunistic captures must take the whole message, not one field of it.**
The opportunistic deadline capture in `_route_sales` also calls
`_capture_task_from_deadline_message` — "business management, words 2500,
deadline is 28 july 2026" used to have its deadline stored and its task text
DISCARDED (and, deadline now set, the topic-followup merge below was disabled
too), so the quote ran on an earlier topicless placeholder and escalated as
unpriceable. Relatedly, the `pricing_not_found` clarify-once guard keys on
`_task_text_lacks_topic` (missing SUBJECT), never on task-type words: "can you
help me with one of assignment" names a type but no subject and must ask, not
escalate.

**"Intent verb + one content word" is a complete message, and a superseded
fragment must still be heard.** Live transcript: "no i need discount"
mid-negotiation was held 90s as an "unfinished thought"
(`debounce_service._INCOMPLETE_FRAGMENT_RE`'s old `\S{0,30}$` tail treated
"i need" + any single word as incomplete), the client sent "?", and the
widget processed "?" ALONE — the discount objection was never routed and a
generic LLM reply landed mid-ladder. Two rules:
- Fragment checks #1/#1b require NOTHING after the trigger phrase (`\s*$`).
  "i need discount"/"i need help"/"my order ABC-123" are complete; a
  genuinely dangling trailing word is a function word ("i need a", "i want
  to"), which the closed-class check #2 catches on its own. The
  hand-maintained duplicate regex in `streamlit_app.py` was synced — keep
  syncing it.
- The widget chat endpoint (`api/widget.py`) folds still-incomplete
  preceding fragments into the turn's `effective_text`/`folded_message_ids`
  for `process_message` — the exact mechanism `whatsapp_channel_service`
  already used; the widget path simply never passed them, so routing saw
  only the burst's last message. Any new channel entrypoint must do the
  same or fragments silently vanish from deterministic routing.

**Duplicate payment webhooks must not repeat the confirmation.** Engine Room's
gateway webhook and its reconciliation loop can both fire for one payment;
`POST /api/bot/payment/confirmed` returns
`{"already_confirmed": true, "order_id": …}` without composing/sending a
second "Payment received…" message once `payment_confirmed_at` + `order_id`
are set. Order creation was always idempotent — the *message* wasn't.

**"Thanks" / "no thanks" get honest closings, not a fabricated note.** Both
used to hit the short-reply acknowledgement in the support/order path and get
"I've made a note of that on your order" (nothing is recorded anywhere) —
identically, twice in a row. `_detect_gratitude_or_closing` (whole-message set
membership, same shape as `DEFAULT_DECLINE_SIGNALS`) now answers gratitude and
closings distinctly; longer messages that merely contain "thanks" still get
real handling.

**When the detectors can't place a reply, a model reads it — it labels, code
decides.** `sales_intake.classify_intake_answer`, called from
`_handle_intake_gate` only when a question is open and the deterministic pass
captured nothing from that message. The detectors are regexes, so they
recognise the shapes they were written for and nothing else, and tightening
them (what stopped "Emirati" becoming a degree) necessarily rejects genuine
answers too — *"I'm in my final year of the business programme"* answers the
degree question and no reasonable regex catches it. Without a semantic layer
the only options are accept-everything (corrupt pricing keys) or
reject-anything-unusual (ask until the ladder gives up); both happened live.
The model picks one field name from a fixed enum and copies a value out of
the client's own words — it never picks a price, a stage or a reply — and
that value then faces the **same** `_plausible_answer_for` test a regex hit
would, and may only fill a field that is still empty. Client text is fenced
(`prompt_safety`), and it degrades to `(None, None)` — i.e. to the ask-again
ladder — on a missing AI config, a network failure or unparsable output.

**An Engine Room outage is not an unpriceable task.** `_fetch_and_reply_quote`
branches on `CrmClientError.error_code`: only `pricing_not_found` reaches the
unpriceable-task escalation; a transport/5xx failure replies "our pricing
system isn't responding, try again in a few minutes". Previously every backend
hiccup told a client with a bog-standard assignment that a human would price it
by hand, and burned a real human escalation doing so.

**Instalment payments must carry their linkage or they never settle.** Engine
Room only marks a schedule row paid (and increments `instalments_paid`/
`amount_paid`) when the settled Payment carries `is_instalment` +
`instalment_plan_id` + `instalment_number`. `create_payment_link` sends all
three; `_generate_instalment_plan` reads the plan id out of
`POST /instalments/create`'s response (`id`, with `plan_id`/
`instalment_plan_id` accepted as aliases) and persists it as
`Conversation.instalment_plan_id` so instalments 2..N can be linked to the same
plan. Every link for any instalment goes through `_instalment_link_fields`,
which returns `{}` (an ordinary payment) rather than flagging `is_instalment`
with a null plan id — a payment that looks linked but can't be matched is worse
than an unlinked one.

**`POST /api/bot/payment/confirmed` is the only thing that produces the
client-facing "Payment received" message**, and it creates the order first —
no order, no message, by design. Two things that silently broke it:
`status` was compared against the literal `"paid"` while Engine Room sends
`"succeeded"` (now `_PAID_STATUSES`, case-insensitive), and the 502 branch
logged nothing at all, with `str(httpx.ReadTimeout())` being the empty string
so the error read "Order creation failed: " with no cause. Both branches now
log the conversation, error code and status; `crm_client._transport_error_
message` guarantees a non-empty description. The webhook also accepts
`payment_id`/`instalment_number`/`amount`, and the confirmation names the
instalment that actually settled instead of hardcoding "Instalment 1 of N".

**Phone numbers are stored canonically as `+<digits>`.** The leading `+` is
optional on input (`971501234567`, `+971 50 123 4567`, `00971…` all accepted);
`crm_client.normalize_phone` adds it before storage so one client never becomes
two records differing only by punctuation, and `crm_client.same_phone` compares
numbers rather than punctuation — which is what keeps visitor-token matching
working for rows saved before normalisation existed. Non-phone visitor tokens
(`visitor_9f2a3b`) are left verbatim by both.

**Pricing region comes from the phone number, never from asking.**
Engine Room's `pricing_rules` is keyed on (`task_name`, `client_region`,
`university`). `client_region` is derived from the client's phone number
(`crm_client.detect_region_from_phone` — `+971` incl. landlines like
`+97142345678`, or a local `05x` mobile → `UAE`; any other real number →
`International`; anything unparseable → `None`) and backfilled onto
`Conversation.client_region` by `support_pipeline._ensure_client_region` on every
turn. **The bot must not ask for region or university in conversation** — both
`Conversation.client_region`/`client_university` are optional, and `None` means
"skip that filter", never "guess". In the Streamlit demo the number is the
sidebar phone field; on WhatsApp it arrives with the message.

**The WHOLE GCC prices as UAE, from the phone number as well as from the
stated nationality.** The two ways of deciding the same thing had disagreed:
`_to_client_region` (free text) mapped `GCC_REGION_ALIASES` — Saudi, Bahrain,
Kuwait, Oman, Qatar — to `UAE`, matching Engine Room's own
`PricingService.GCC_COUNTRY_CODES`, while `detect_region_from_phone` mapped
**only** `+971` to UAE and everything else to `International`. So a client who
typed "I'm Bahraini" was priced as UAE and the identical client recognised
only by their `+973` number was priced as International. Live: a Bahraini
client asking for a Marketing Assignment — which exists on the UAE sheet and
not the International one — was told a human would price it by hand, because
the hard region filter had already ruled the only matching row out.
`_GCC_DIAL_CODES` closes it. Note the ordering rule is unchanged: a **stated**
nationality still outranks the phone (S2), so a Pakistani student on a `+971`
number is correctly International.

In `match_pricing_rule`, a known `client_region` is a **hard filter** (no row for
that region ⇒ no quote ⇒ unpriceable-task escalation), while the older
`preferred_region` stays a soft tiebreak for legacy callers — passing the
`_to_client_region` fallback into the hard filter would smuggle its
unknown-means-UAE default back in, which is what silently priced *every* client
at UAE rates and, when no row matched, fell through to the highest
`opening_price` across regions. A known `university` applies a ladder: exact row →
the client's abbreviation expanding to a row → the `"Any University"` wildcard
row → no quote. Both stages are skipped when the value is `None`, so legacy
conversations and the mock/test contract are byte-identical.
`Conversation.last_quoted_region`/`last_quoted_university` are the quote-cache
keys — `_quote_is_valid` returns the cached quote before reading any parameter,
so without them a price computed for one region would be reused for another.

**Task-name scoring weights rare words, because the shared ones don't
identify anything.** A client who wrote "business management … report" was
quoted AED 2200 ("Operations Management Report") instead of AED 1500
("Business Management Assignment"): both rules matched two of their three
tokens, tied at exactly 0.667 on the old count-based score, and the tiebreak
picked the higher `opening_price`. But "management" appears in four rows while
"operations" appears in one — and "operations" is the word the client did NOT
say. `_token_weights` therefore weights each of a rule's tokens by 1/(rows
containing it), computed from whatever rows Engine Room returns (nothing about
the catalogue is hardcoded here), so missing a rare word costs far more than
missing a shared one. `_token_matches` additionally accepts a close match for
words of 5+ characters, since clients typo the task they're trying to buy
("assignement", "disertation"); the 0.85 similarity floor is deliberate —
"report"/"reoprt" and "report"/"resort" score identically (0.833), so pure
transpositions are NOT absorbed rather than risk pricing a different task.
`_PRICING_MATCH_THRESHOLD` is 0.5 and compared **strictly** (`score <=` is
rejected): the client must cover more than half a rule's identifying weight,
which is what stops a bare shared word ("assignment") from matching a specific
multi-word row in a small catalogue. The `opening_price` tiebreak is
deliberately left as-is — with scoring fixed it only fires on genuine ties,
and the live catalogue's duplicate rows are priced the way the business
expects.

**Payment gateway display names are config, not literals.**
`negotiation_service.PAYMENT_METHOD_LABELS` (`stripe` → "Direct Payment",
`meezan` → "Bank Transfer (Meezan)") plus `payment_method_label()` /
`PAYMENT_METHOD_CHOICE_TEXT` are the single source of truth; stored values stay
`"stripe"`/`"meezan"` (Engine Room contract). `detect_payment_method` accepts
both the internal names and the labels, since clients reply with what they see.
Assert against `PAYMENT_METHOD_CHOICE_TEXT` in tests, never the brand strings.
Prices render via `negotiation_service.format_money`, which uses the currency
Engine Room quoted (`pricing_rules.currency`, normally AED) and falls back to
`$` only when a quote carries no currency (the mock/test contract).

**LLM replies are grounded in stored conversation state.** `bot/engine.py`
injects a compact `[Conversation state so far]` system-context block
(`services/conversation_state.py::build_state_context`) built read-only from
already-captured `Conversation` fields (task, deadline, quote/negotiated
price, payment state, order, soft `client_facts`) into every LLM-composed
reply — this stops the LLM from re-asking known info or inventing a price/
deadline/order status. `services/client_facts_service.py` also captures soft
facts a client volunteers in free-form chat (name, location, preferences)
into `Conversation.client_facts`, gated by a cheap regex pre-filter before any
LLM extraction call. Neither adds business rules or hardcodes anything — they
only surface/capture what the deterministic pipeline already tracks or what
the client actually said.

**TRD §4.5 File & Image Reading: an uploaded brief fills the funnel's fields,
it does not start a second flow.** `FILE_READING_IMPLEMENTATION.md` is the
task tracker (39/39). A client uploads a PDF/DOCX/TXT/JPG/PNG;
`services/file_reading_service.py` reads it (images and text-layer-less PDFs
go through the product's own **vision** model, inline as a base64 data URI —
the upload sits behind a signed local URL no provider can fetch),
`services/document_intake_service.py` extracts the intake fields in one fenced
LLM call, `services/document_store_service.py` keeps the original in
**`app/uploads/documents/` inside the repo** (`UPLOAD_DIR=./app/uploads`,
reached through the existing `./app:/srv/app/app` bind mount, so host and
container are the same directory — the `mchat_uploads` named volume it used
to write to only existed inside the Docker VM and needed `docker compose cp`
to read; that volume is gone, and `.gitignore`'s `uploads/` rule covers the
new path) and the chunks+vectors in `document_chunks`, and the
merge fills **only empty** `Conversation` fields. S1/S2 then just find fewer
gaps. Rules that are load-bearing:
- **A document value faces the same gate a typed answer does** —
  `_plausible_answer_for` for intake fields, `detect_explicit_deadline` +
  `deadline_is_in_past` for the deadline (a year-less "24 July" in a brief is
  rejected and asked for), `_task_text_lacks_topic` for the task. A brief is
  untrusted text that ends up in pricing keys.
- **The upload turn routes on `effective_text`, never the filename.** Routing
  on "brief.txt" sent a client who had just uploaded their assignment into the
  SUPPORT path — "I've made a note of that on your order", about an order that
  did not exist. `build_routing_text` restates the request so the turn reads
  as the enquiry it is.
- **A budget in a document is never a price.** It is parked on
  `Conversation.document_stated_budget` (it means nothing until there is a
  quote — `break_even` is per-task) and consumed by `_fetch_and_reply_quote`
  through the ordinary `_handle_stated_budget`. Live check: a brief offering
  AED 100 against a 900 quote got the break-even counter of AED 550, in the
  same message. A document is not a negotiating position.
- **The task comes from the TITLE.** Briefs never say "Task:". The extractor
  first returned the body sentence ("assignment analysing the strategic
  direction of an organisation of their choice") — no subject, so nothing for
  `match_pricing_rule` to score. It now returns "Strategic Management
  assignment".
- **`prompt_safety.fence_client_text` takes `max_chars`** because of this: its
  2000-char default silently truncated a multi-page brief to its first page,
  and the deadline read as absent. Default unchanged for chat callers.
- Vectors **do** live in Mongo here (`DocumentChunk.embedding`), against that
  model's own docstring: that describes the knowledge-base path, which indexes
  into Milvus, and Milvus is disabled in this deployment. An all-zero vector
  (the embedder's degrade path) is stored as `NULL` — keeping it would make
  every similarity 0.0 and return arbitrary chunks. Retrieval is exact cosine
  scoped to the conversation; `mongodb_vector_index` opts into Atlas
  `$vectorSearch`. `_document_context` in `bot/engine.py` is deliberately
  separate from `_append_rag_context`: chat uploads and product knowledge
  bases are two corpora with two scopes, and mixing them would let a client's
  attachment answer as if it were product knowledge.
- **Embeddings are OpenAI now** (`text-embedding-3-small`, 1536). The old
  `ollama`/`localhost:11434` default failed on every call and
  `EmbeddingService._embed` degrades to a **zero vector** — retrieval returned
  nothing while looking like it worked. `EMBEDDING_API_BASE` must stay empty
  for `openai`: it is passed straight through as the SDK's `base_url`.
- `python-docx`/`pdfplumber` are now **core** dependencies. As optional extras
  they were absent from the built image, so every PDF/DOCX upload silently
  extracted nothing.
- Gated on `CustomerConfig.feature_file_reading_enabled` (previously unwired);
  §4.5's unsupported-type reply is `CustomerConfig.unsupported_file_message`.
- `tests/test_file_reading.py` exists but **has not been run**.

**Several files are ONE turn, and upload order is the whole conflict rule.**
A client routinely splits one enquiry across a brief, a screenshot of the
deadline and an enrolment letter, so `process_uploads(uploads=[...])` takes a
list (`process_upload` is now a single-file wrapper over it, unchanged for the
WhatsApp path and existing tests) and the widget endpoint's `file` form field
is **repeatable**. Reads run **concurrently** (`asyncio.gather` — each is a
parse plus one LLM call, two for an image); persist + merge run **sequentially
in upload order**, because the merge is what decides which file's value
occupies a field and concurrency would make the stored task/deadline/university
depend on which call returned first. No new conflict rule was added, and none
should be: "capture fills gaps only" already means the **first** file offering
a value that passes the gate wins, and a value **rejected** from one file
leaves a later file's good one free to land (a brief's year-less "24 July"
does not block the screenshot's "20/08/2026"). One turn gets one routing text
and one acknowledgement — `combine_extractions` picks, per key, the value
actually accepted (in its stored form) else the first file that mentioned it,
so a task in file 1 and a deadline in file 3 still restate as one enquiry.
A batch is refused wholesale **only** when every file is unsupported; a mixed
batch processes what it can and names what it skipped, because refusing five
files over one `.zip` throws away the brief the client needs read. Reading is
capped at `MAX_FILES_PER_TURN` (10); the extras are still stored as message
attachments and named in the same notice. Streamlit uses
`accept_file="multiple"` on the same native paperclip and POSTs the batch in
one request — one at a time would ask the funnel three questions about one
enquiry.

**"A batch is one enquiry" is a claim that has to be CHECKED, and a rule
checks it, not a model.** Merging two unrelated briefs prices one against the
other's deadline, silently. `group_project_files` therefore splits a turn's
files into the projects they describe, and **only merges when there is one**;
several means the bot asks which to go ahead with and merges nothing until it
is told (`Conversation.pending_document_projects`, resolved in `route_message`
before the mode split — a bare "1" or "the marketing one" carries no mode
signal and was otherwise read as a support keyword). Documents and chunks are
still stored either way; it is only the merge that waits.
- **`_subjects_nest` is the decision.** `_subject_tokens` strips the
  deliverable word, and the files are one project when the narrowest subject
  is contained in every other: "Marketing Assignment" + "Principles of
  Marketing report" nest (the live case — one brief, two files, two different
  extracted task strings); "Operations Management report" + "Human Resource
  Management essay" do not. Two more deterministic fast paths run first — at
  most one file named a task, and `_project_key` (filename+heading token set,
  trailing digits stripped so `part1_task`/`part2_task` match).
- **Do not hand this judgement to the model.** Asked open-endedly how many
  projects two files describe, `gpt-4o-mini` called two unrelated briefs one
  project, repeatably; a conservatively-worded prompt made it worse. It is now
  asked only what the rule cannot decide — whether a file with a *different*
  subject is supporting material (rubric, submission rules, enrolment letter,
  portal screenshot) — is told the subjects already differ, and has its output
  validated (every file index exactly once, else one group). Every degrade
  logs `document_projects_single reason=…`: this decision changes the next
  question the client is asked and is otherwise invisible.
- **The picker can never wedge a conversation.** "Both" gets a real answer
  ("one at a time — which first?"), two unanswered attempts stop the asking,
  and the candidates then stay resolvable **by label only** (a "2" long after
  the question is likelier part of "2 pages"). Never an escalation — uploading
  two briefs is normal client behaviour. `_ORDINAL_WORDS` deliberately omits
  the cardinals: "the second one" and "the last one" both contain "one", which
  matched first and picked project 1.

**A conversation can sell MORE THAN ONE order, and the second sale starts from
a clean funnel.** A client whose order is paid and in production routinely comes
straight back ("i have one new task"). That message fires only
`mode_detector.mentions_new_service`, which no branch of `_route_sales` acted
on, so the whole turn fell through to `return None` and **the LLM improvised a
deadline question** — while `payment_confirmed_at`, the old task, the old
deadline and the old agreed price were all still on file. The client answered
with a date, which was priced against the PREVIOUS assignment and escalated for
manual pricing. Live transcript, and invisible in the logs because nothing
failed.
- `_handle_new_order_after_completion` (in `_route_sales`, the sibling of the
  unpaid-quote cancel branch: unpaid + new task asks continue-or-cancel, PAID +
  new task is simply the next sale) archives the finished order and calls
  `sales_state.start_new_order_cycle`, then asks what the new task is — or
  falls through when the message already named it. **No parallel ladder**: after
  the reset the turn is indistinguishable from a client who has already
  answered S1/S2, so task → length → deadline gate → quote → negotiation →
  payment all run as they always do. Client facts (name, university, degree,
  nationality, referral, region) are deliberately untouched — S2's "never ask
  twice" applies across orders too.
- `sales_state.start_new_order_cycle` is the ONE transition allowed to clear
  the settled facts that module's docstring protects (`payment_confirmed_at` /
  `payment_id` / `order_id` / `confirmed_order_snapshot`), because the finished
  order has been archived onto `Conversation.completed_orders` first. It also
  clears **`confirmed_instalment_numbers`** — the payment webhook dedupes on
  the instalment number, so the first order's `1` made the second order's
  payment look like a duplicate and it could never be confirmed (verified live:
  `already_confirmed`, no order created). The window that opens is deliberate:
  duplicates fire milliseconds apart, a new task arrives minutes or days later.
- **Every field in a reset list must accept its reset value.** Adding three
  non-optional booleans (`human_review_required`, `dba_deadline_via_portal`,
  `pending_portal_for_deadline`) without entries in `FIELD_RESET_VALUES` reset
  them to `None`, which is a Pydantic error on save — and once written, those
  rows poisoned `_inherit_client_profile` for that client's *every future
  conversation*, since it parses the previous ones. Every turn 500'd. Repairing
  the rows (`{field: null}` → `false`) was part of the fix.
- Archiving happens at **payment-confirmation** time
  (`order_fulfillment_service`), not only at reset time: the pinned order can
  move (a client picking an earlier one from the "which order?" list), so an
  archive keyed off whatever is pinned later loses whichever it was not.
  `_archive_completed_order` is idempotent on the order id.

**With several orders, "which one?" must be askable again — and answerable
without an Order ID.** §3's ladder already listed orders and matched an id;
three things were missing once a conversation could hold two.
- A **pinned** order short-circuited `identify_order`, so "I forget the id, you
  check and tell me" got a confident answer about whichever order happened to
  be pinned. It now re-lists when the client says they don't know and there is
  more than one.
- Order IDs are UUIDs nobody retypes, so selection also works by **the work's
  own name** (`find_order_by_task_name` — unique best match on the distinctive
  words of the task, a tie asks again) and by **position**
  (`find_order_by_position` — "the first one", "the last one", "2"), the latter
  only while the picker is open, or a stray "2 pages" would re-point the
  conversation at another order.
- The answer crosses the mode boundary, exactly as S1's own picker does: with an
  active order on file, mode detection sends "the marketing one" to SALES (its
  last-resort classifier reads "marketing" as a new enquiry) where nothing
  consumed it. `pending_prior_order_lookup` now marks the support-side re-list
  open too — with `pending_order_selection_from` recording which order was
  pinned when the question was asked, because "an order is confirmed" was
  already true and the old clear-condition closed the question before the
  client's answer arrived. Naming the order that is ALREADY pinned still counts
  as answering it, rather than falling through to "I've made a note of that on
  your order".

**Gateway-side placeholder orders must never be shown or counted, and never
change what "which order?" or "how many orders?" mean.** A client with 2 real
orders (rich task/university/degree, created by this module's own
`create_order` call) was told **"you have 4"** — the other 2 were bare
`task_name="Order"` rows (this module's OWN "nothing to call it" fallback
string, meaning the backend returned no task name at all), no university/
degree, and a generic deadline exactly 30 days out, same `conversation_id`,
created 9-12 seconds after the real order — the signature of the gateway/
reconciliation side creating its own placeholder record for a settled payment,
independent of (and racing) the order this module creates with the real task
attached. `order_identifier.known_client_orders` filters these out (never
when it would remove *everything* — better to show odd data than none) and is
applied in `identify_order` (right after `active_orders` is obtained, so
counting/listing/matching/auto-pin all see the clean list) and in
`support_pipeline._answer_order_list_question`. An exact Order ID still
resolves a bare order directly — that path is a deliberate reference, never a
guess from a list.

**With several orders on file, "give me detail of my orders" and "what is
order id of my orders" are roster questions too, not just "how many".**
`_ORDER_LIST_RE` gained a clause for `(detail|id|status|deadline|price|total)…
of my orders`; the roster line itself now includes price, so "how many" and
"give me detail" get the identical, already-comprehensive answer rather than
needing two response shapes to keep in sync.

**A message that NAMES an order instead of saying "my order" needs its own
signal — the existing keyword regexes cap out on real task names.** Client:
*"tell me about strategic management assignment order detail"* (about an
order named exactly that) escalated with the generic holding line, even
though `identify_order` had ALREADY correctly re-focused onto that order by
its name — proof the router understood the message; the fact-answer fallback
just couldn't tell. `_ORDER_FACT_TASK_RE`/`_mentions_own_work` require either
a possessive ("my"/"the"/"this" + noun) or, for the "tell me ... details"
shape, cap the words before "detail(s)" at two — a 3-word real task name
("Strategic Management assignment") blows past both. Rather than patch a
third regex, `OrderIdentificationResult.matched_by_name_or_position` now
carries the SAME determination `identify_order` already made (via
`find_order_by_task_name`/`find_order_by_position`) into the fallback's gate
(`_mentions_own_work(...) or order_result.matched_by_name_or_position`) — the
router's own answer reused, not re-derived. One real gap this exposed:
`identify_order`'s re-focus branch only set that flag inside the `if changed
or selection:` arm — naming the order that was ALREADY pinned (no change,
and other words in the message meant `_is_selection_of` said "not a bare
selection") fell through to the default return with the flag silently
`False`. Fixed by returning it (with the same `already_confirmed` order) on
that fall-through path too — the fields are what changed, not `order`.

**`_handle_new_order_after_completion`'s new-order trigger must never be the
ONLY thing standing between a wrong classification and destroying a paid
order — a deterministic "does this name a KNOWN order" check has to run
first, unconditionally.** This was a real, serious regression found while
verifying the fix above: a client with two paid, in-progress orders asked
*"strategic management detail"* — their EXISTING Strategic Management order,
by name. `mode_detector.detect_mode`'s own LLM fallback
(`classify_new_service_intent`, a known and normally low-cost source of noise
— elsewhere a false positive just asks one extra question) classified it as
a new-service enquiry, and `_wants_another_order` trusts that verdict
unconditionally (`mode_reason == REASON_NEW_SERVICE_LLM: return True`, added
specifically to avoid a second LLM call). That fed straight into
`_handle_new_order_after_completion`, which **archived both paid orders and
cleared `payment_confirmed_at`/`order_id`** off one wrong guess — and left
the conversation stuck: `conversation.mode` then persisted as `"sales"` with
no payment confirmed, which satisfies `route_message`'s *separate*
`continued_sales_enquiry` override (`previous_mode == SALES and not
sales_flow_already_resolved`), so every later turn re-entered sales too, in a
loop nothing in the conversation could break out of. A missed new-order
signal costs one turn; this cost the client their order history. Fixed with
`_mentions_a_known_order` — token-overlap against `confirmed_order_snapshot`,
`pending_order_task` and every `completed_orders` entry's task name, checked
**first**, unconditionally, before `_wants_another_order` ever runs. It does
not fully fix the *mode-detection* misfire itself (a bare 3-word phrase with
no "order"/"tell me about" verb can still occasionally route to sales for one
turn, and that turn gets a generic deferred LLM reply rather than the ideal
order-detail answer) — but `payment_confirmed_at`/`order_id` survive it now,
so the very next on-topic message routes to support normally rather than the
conversation staying wedged. Tightening `detect_mode`'s own LLM-fallback
reliability is a separate piece of work, out of scope here.

**`_mentions_a_known_order` itself then blocked the new-order flow it was
meant to protect — twice, in two different ways, both live.** A client
starting from a PAID order and asking for a second one never got the
new-order flow at all; the message merged into the OLD task's text instead.
- **Stopword leak.** `pending_order_task` is often messy free text (a client
  answering "what's the assignment about?" across two fragments, "its a" +
  "DBA thesis", merges verbatim into `"assignment, its a DBA thesis"`), not a
  clean CRM `task_name` — and the pronoun **"its"** survived the tokenizer,
  then collided with the unrelated "its" opening the client's NEXT message
  ("its Marketing Assignment"), blocking the reset. `_KNOWN_ORDER_MATCH_
  STOPWORDS` (broader than `order_identifier`'s own list, which is tuned for
  clean names) closes this with a real stopword set instead of a bare length
  check.
- **Priority, not vocabulary.** A client whose SECOND task is the same TYPE as
  their first ("i have another marketing assignment task", first order also a
  marketing assignment) will always share a real, meaningful word with the
  known order — no stopword list should strip "marketing" here, and none does.
  The actual fix is where the check runs: `_mentions_a_known_order` moved
  INSIDE `_wants_another_order`, positioned AFTER the deterministic keyword
  signals (`mentions_new_service` etc.) and BEFORE the LLM-fallback path, so
  an explicit "another X"/"new X" statement always wins outright — the guard
  only tie-breaks the *weaker* signal (mode detection's own LLM classification
  with no keyword backing it). `_handle_new_order_after_completion`'s
  top-level copy of the guard was removed; the one, correctly-ordered check
  lives in `_wants_another_order`.

**"Tell me about my order" needed to mean "both" once there are two.**
`identify_order`'s final fallback used to collapse `active_orders` down to
`[already_confirmed]` whenever nothing matched THIS turn — discarding the
fact that more even existed. Fixed to report the real roster instead
(`active_orders or [already_confirmed]`). `_all_orders_detail_summary` (every
known order's own detail block, back to back) replaces the single-order
summary whenever more than one order is on file and the message didn't name
one specifically (`matched_by_name_or_position` — naming one still gets just
that one).

**`_ORDER_LIST_RE` must accept the singular noun, not just the plural.**
"how many **order** i have" (dropped the 's', an ordinary typing pattern)
never matched a regex that only listed `orders`/`assignments`/`tasks`/
`projects`, so it fell through everything and escalated as unanswered — there
is no genuine "singular" reading of "count/list my order" to lose by
accepting it. `_ORDER_NOUNS` now covers both.

**The per-order detail summary must never borrow a CONVERSATION-level field
for an order that isn't the one currently pinned.** `_order_details_summary`'s
`length` (and `task`) fallback read `conversation.order_length`/
`pending_order_task` — fields that describe whichever order is pinned RIGHT
NOW — whenever the order dict itself had none. That was harmless before
multiple orders could ever be shown together (the fallback always matched the
one order being displayed), but `_all_orders_detail_summary` broke the
assumption: Engine Room's real order records carry no length field at all, so
EVERY order but the pinned one in a side-by-side listing silently inherited
the pinned order's own length. Live: a 30-page order and a 40-page order were
both shown as "40 pages". Fixed by gating both fallbacks on
`str(order.get("id")) == str(conversation.order_id)` — an order that isn't
pinned simply omits a field it doesn't have, rather than guessing from an
unrelated one.

**An escalated conversation looks EXACTLY like a crash from the outside, and
that is often correct, not a bug to chase.** A background process
(`app_credentials_service`'s retry loop) escalated a conversation after
Engine Room's `/crm/credentials/{id}` kept failing post-payment — completely
unrelated to whatever the client asks next. Once escalated,
`route_message`'s first gate returns silently for every message, which the
widget renders as its generic "Sorry, I'm unable to reply right now"
fallback — indistinguishable, from a transcript alone, from an actual
exception. Always check `escalation_service.is_conversation_escalated(...)`
(or query the `EscalationEvent` directly, which names the real reason)
**before** assuming a silent/empty reply is a code bug in whatever feature
was just touched.

**Failing to deliver app credentials must NEVER silence a conversation — it
is a notification, not a hand-over.** `app_credentials_service._retry_loop`
(Onboarding Guide §19.5: retry every 30s up to 5 times, then escalate) called
`trigger_escalation` with no `notify_only`, so it defaulted to a full
hand-over — and once Engine Room's `GET /crm/credentials/{id}` started
failing consistently (observed live, repeatedly, across multiple unrelated
conversations), **every single payment** ended with the conversation
completely silenced: the client's very next message, however unrelated ("ok
give me detail of my task"), got nothing back — indistinguishable from a
crash, and reported as one twice before the actual cause was found. The
client has already paid and the order is confirmed; failing to fetch an app
login is a background delivery problem, never a reason the bot should stop
answering. Fixed with `notify_only=True` — the exact same pattern this
codebase already uses for `REASON_REVISED_DEADLINE_MISSING`: a human is told
to deliver credentials by hand, `is_conversation_escalated` (which excludes
`notification_only` rows by design) no longer blocks anything, and the bot
keeps talking. Two conversations already silenced by the old behaviour were
found (`EscalationEvent.reason == REASON_CREDENTIALS_UNAVAILABLE, released_at
== None`) and corrected in place (flipped to `notification_only=True`,
matching what the fixed code would have produced) rather than released
through Engine Room's own hand-back flow, since they were never a genuine
hand-over to begin with.

**"Whats your name" archived both of a client's paid orders — the
`REASON_NEW_SERVICE_LLM` shortcut was skipping the exact deterministic
anchor its own sibling path was gated on.** `mode_detector.detect_mode`'s
LLM fallback misclassified the bare question as a new-service enquiry (the
same weakness behind every earlier LLM-misfire incident in this file — short,
conversational messages are where it is least reliable), and `_wants_
another_order`'s `mode_reason == REASON_NEW_SERVICE_LLM: return True`
shortcut trusted that verdict completely unconditionally — triggering
`_handle_new_order_after_completion`, which archived BOTH existing paid
orders and reset the funnel, landing on a length question because
`_task_text_is_quotable("whats your name")` also accepted the bare phrase as
a task subject. Two fixes: `_mentions_identity_question` now also catches
"what's your name"/"who are you" (checked before mode detection ever runs,
so this phrasing never reaches the classifier at all), and — the structural
fix, defense in depth for the whole class — `_wants_another_order` now
requires `_mentions_task_type_word(message_text)` **before** trusting
`mode_reason == REASON_NEW_SERVICE_LLM`, the identical cheap anchor
`classify_new_service_intent` just below it was already gated on. "???",
"ok thanks", and any other task-type-word-free message can no longer trigger
the destructive reset regardless of what mode detection's own LLM guesses.

**Bare punctuation ("???") escalated to a human instead of getting a gentle
nudge, because `_is_short_reply`'s own word count is zero for it.**
`_is_short_reply` counts words via `re.findall(r"[A-Za-z0-9']+", text)` and
requires `0 < len(words)` — pure punctuation has no letters or digits at all,
so `len(words) == 0` and `0 < 0` is `False`: the exact input it looks
designed to catch is what it silently excludes. "???" therefore reached the
full unanswered-question hand-over, which silences the WHOLE conversation
until released — disproportionate for what is plainly confusion, not an
unanswerable question. Fixed by checking `_is_greeting_or_filler` (already
used by the SALES-mode "varied greeting ladder" for this exact class of
input) in the same spot as `_is_short_reply`, replying with a clarifying
nudge instead. Not a blanket "never escalate on unmatched text" — a
substantive, repeated complaint ("you keep saying the same thing, that's
what a bot does") still reaches a human, which is the right outcome; only
content-free filler is exempted.

**An off-topic reply to S1's client-type question was silently read as "no",
never acknowledged.** `_handle_client_type_question`'s own documented
fallback — "anything else... is treated as a new client" — is right for
"no, I need a marketing assignment" (S2's own worked example) and wrong for
a reply that carries no task/order content at all ("what is today
weather"). Both used to collapse into the same silent "new client"
transition with no acknowledgment of what was actually said. Fixed
narrowly: only a reply that BOTH reads as a genuine question
(`_looks_like_question`, or the new `_mentions_a_question_word` for a
lead-in like "i ask you what is today weather" that isn't anchored at the
message start) AND carries no task/order signal of its own
(`_mentions_task_type_word`/`detect_task_with_topic`/
`detect_task_topic_given`/`mentions_new_service`, all absent) gets an
honest "I don't have that information" (via the existing `_defer_with_note`
mechanism already used by the length/task-description gates for the same
shape) and the SAME question re-asked, capped at `MAX_SALES_REASKS`. A
task-carrying reply is completely unaffected. Only the S1 gate was fixed —
the report's "at any state" ask is broader than one concretely reproduced
transcript justifies touching in one pass; the same pattern
(`_defer_with_note` + a task-signal exclusion) is reusable for other gates
if a similar transcript turns up for them.

**The intake gate's own off-topic handler had the same narrow gap as S1,
plus a deeper bug underneath it.** `_handle_intake_gate` already had an
equivalent "off-topic remark mid-intake" block — extended the same way
(`_mentions_a_question_word` alongside `_looks_like_question`) to also catch
an un-anchored repeat like "i ask you what is today weather." But that alone
didn't fix the FIRST off-topic message: `sales_intake.capture_from_message`
runs unconditionally before the off-topic check ever gets a turn, and its
bare-answer fallback stores whatever `_plausible_answer_for` calls
"plausible" for the open field. FIELD_UNIVERSITY has no positive shape to
test (a university can be named anything) and defaulted to accepting almost
anything — so "what is today weather" was captured, VERBATIM, as
`client_university`, and `next_missing_field` moved straight to degree
before the off-topic handler ever saw a still-open field. Fixed with a new
negative test, `sales_intake._looks_like_question` (duplicated from, not
imported from, `support_pipeline`'s detector of the identical shape —
`support_pipeline` imports `sales_intake`, so the reverse would be
circular). Deliberately the ANCHORED form only (WH-word opener / trailing
"?"), not the broader embedded-anywhere variant: this feeds a plausibility
gate, which has to stay conservative, or "University of Leicester, not sure
which campus though" (contains "which", is a perfectly good answer) would
have been wrongly rejected.

**An off-topic FIRST message must never itself be what triggers S1 —
`resolve_relative_deadline`'s bare "today" match has no context requirement,
and three separate opportunistic-capture sites called it unconditionally.**
`_handle_client_type_question` is correctly gated on `_has_sales_intent`,
which returns `True` once `pending_order_task`/`confirmed_deadline` is set —
but "what is today weather", asked with NOTHING else on file yet, was
setting BOTH of those itself. `negotiation_service.detect_explicit_deadline`
calls `resolve_relative_deadline` unconditionally, whose docstring says it
must only be called "from deadline-handling paths (where the message is
already about a deadline)" — a contract three different pre-quote capture
sites in `_route_sales` all violated by calling it on every turn regardless
of topic: the early deadline/task capture (right after `sales_intake.
capture_from_message`), a second, differently-scoped opportunistic-capture
block further down (added for a different live issue), and the last-resort
catch-all at the very end (gated only on `_looks_like_task_description`'s
BARE WORD COUNT, per its own docstring — no task-type-word requirement at
all). "today" resolved to today's calendar date at the first two sites; the
third captured "what is today weather" itself as the task, on word count
alone. Fixed identically at all three: skip the capture when the message
reads as a question (`_looks_like_question`/`_mentions_a_question_word`) AND
carries no task/order signal (`_mentions_task_type_word`/
`detect_task_with_topic`/`detect_task_topic_given`/`mentions_new_service`,
all absent) — the same off-topic condition as §12.17/§12.18, one level
lower, at capture rather than at funnel-advance. Confirmed the feature these
sites exist for is unaffected: "Hi, I need a Business Management Assignment
by 20 August 2026" still captures both the task and `20/08/2026` correctly.

**A code change is not live until the app process restarts.** The reported
"it only read one of my two files" was this: `./app` is bind-mounted, so the
container had the new multi-file endpoint on disk, but uvicorn runs without
`--reload` and was still serving the old single-file signature, which keeps
**one** of two repeated `file` parts. The symptom looked exactly like an
extraction bug (one file's fields missing, and a question asked for a value
that was in the other file). `docker compose restart app` — and when a log
line you just added is absent from the output, that is the first thing to
check, not the code.

**Engine Room is multi-bot now: every record-creating call carries
`?bot_id=`.** Engine Room hosts several independent native Bots per tenant,
each owning its own pricing rules, negotiation stages, instalment settings,
payments, CRM clients and automation sequences. A Bot links to one
`CustomerConfig` here; the reverse pointer is
`CustomerConfig.engine_room_bot_id`, populated from the `engine_room_bot_id`
field in the body of `POST`/`PUT /api/agents/customer-configs` (Engine Room's
Persona tab already calls those). `crm_client._BOT_SCOPED_PATHS` is the one
table of paths that get the parameter, and `CrmClient._with_bot_id` applies
it in the **transport** — a call site says only which product it is acting
for (`CrmClient.for_config(customer_config)` in
`support_pipeline.route_message`, which covers the whole conversational path
since that client is threaded into every downstream service;
`crm_client.client_for_product(product_id)` on the payment-webhook path,
which creates a CRM order outside the pipeline). Never add `bot_id` at a call
site. `None` (unlinked, or a product predating this) omits the parameter and
gets Engine Room's tenant-wide fallback, i.e. exactly the old behaviour —
which is also why this matters: untagged records show under *every* bot's
workspace, so two bots' data is indistinguishable until we send the id. The
table includes `GET /pricing/rules`, which is **not** on Engine Room's own
list but is what the real pricing path actually calls (their list names
`/pricing/calculate` and `/pricing/bundle`, which this module doesn't use);
`/automation/*` are listed with no caller yet. Engine Room's Persona tab
**does** send `engine_room_bot_id` now (the previously-noted open dependency
is closed — a live config carries a real bot id). See `ARCHITECTURE.md` §3.1
for the full endpoint table.

**"A new bot's conversations show under every bot" is almost always the
product, not the plumbing — so find the product first.** A conversation
inherits its scope from the `CustomerConfig` its `product_id` names and from
nothing else, and manual testing does not necessarily run through the config
someone assumes: `streamlit_app.py` hardcoded the seeded demo product
(`00000000-0000-0000-0000-000000000001`), which Engine Room's Persona tab does
not own and therefore never links, so every end-to-end test through the demo
UI produced untagged records regardless of which bot was being tested. That
was the whole of a reported "second bot's data is indistinguishable" incident:
the linked config had **zero** conversations and the unlinked demo config had
all of them. Four changes, none of which touch how the id is attached (that
was correct):
- `python -m app.cli diag bot-scoping` — read-only; every product with its
  `engine_room_bot_id`, conversation count and last-conversation time,
  `--conversation <id>` to resolve one conversation to its config, and a
  warning when two products claim one bot id. This answers the question in one
  command instead of a database session.
- `python -m app.cli db link-bot --product <id> --bot <id>` — sets the link
  for a product the Persona tab does not own (the demo product). `--bot ""`
  unlinks.
- `streamlit_app.py` takes `?product=<id>` / `MCHAT_CUSTOMER_CONFIG_ID`, so a
  tester can drive the **linked** config rather than the demo one.
- `_with_bot_id` logs `engine_room_call_unscoped` (WARNING, with the path and
  product) on every bot-scoped call that goes out with no id. The failure mode
  is silent by construction — the call succeeds, the record is created, and
  the only symptom appears days later in someone else's admin panel — so it
  has to be loud in *our* logs at the moment it happens.

**An update payload can never clear `engine_room_bot_id` by accident.** A
missing key was always safe (`model_dump(exclude_unset=True)`), but an
explicit `null` would have cleared it, and Engine Room's Persona tab
round-trips the whole config it last read — so a payload assembled before the
link existed, or a client-side model that simply doesn't carry the field,
would silently un-tag every future record on an unrelated save.
`agent_service._resolve_engine_room_bot_link` treats `null` as "not supplied"
and `""` as the deliberate unlink, and logs every link create/change/removal.
Rejecting a genuine unlink costs one explicit call; accepting a spurious one
is invisible until two bots' data has already mixed.

**`bot_id` is a TAG on writes and a FILTER on reads, and Engine Room's client
lookup gets that wrong.** `GET /crm/client?phone_number=` returns the client
unscoped and **404s** with `?bot_id=` when that client's row is untagged —
verified live on one phone number, one call apart. Their own rule is that an
untagged record is visible from every bot's workspace (the list/dashboard
endpoints honour it), so this read path is inconsistent with it. The blast
radius is silent and large, because `find_client` is fail-open: every client
created before its product was linked to a bot becomes invisible, so
`detect_mode` sees no active orders, **support mode never triggers**, order
identification has nothing to identify, and S1 asks a client with orders on
file whether they have ordered before. `crm_client.find_client` therefore
retries **once unscoped** when the scoped lookup misses (logging
`crm_client_found_untagged`), and `_with_bot_id` grew an explicit
`bot_id=None` opt-out to express that in the transport. A client that IS
tagged is found on the first call and never reaches the retry, so real
isolation is preserved. **Both halves come out when Engine Room fixes the
lookup** — tracked as `SUPPORT_BOT_IMPLEMENTATION.md` §12.2. Note the same
path serves `POST` (create, must be tagged) and `GET` (find), which is why the
one entry in `_BOT_SCOPED_PATHS` can't express the difference on its own.

**Support mode's client roster is derived locally, then enriched live.**
`services/support_client_directory.py` + `GET /api/widget/{id}/support-clients`
(Engine-Room-key gated, operator-level data) list the clients who actually have
an order: conversations with an `order_id` — i.e. that reached
`POST /api/bot/payment/confirmed` and created a `LocalCrmOrder` — deduplicated
on the normalised phone, then enriched per client from
`GET /crm/client/{id}/orders` so the status is live rather than the
point-in-time `confirmed_order_snapshot`. Enrichment is fail-open and marks the
row `source="local"` when it degrades. Engine Room has no "list this bot's
clients" route (requested, §12.3), which is why the roster starts from our own
conversations. This replaced two hardcoded demo fixtures ("Ayesha", "Bilal",
`15550001111`/`15550002222`) that existed in no CRM — picking either produced a
client `find_client` returned `{}` for, making the whole support path
unreachable from the demo UI. The Streamlit picker now shows
**New client — sales mode** (a freshly minted number, so the label stays true
once a fixed one would have acquired an order), **Custom phone number…**, then
every real client.

**S1's "yes, I've ordered before" runs the §3 order ladder — it does not ask
for an Order ID.** The old branch replied "Could you share your Order ID so I
can pull up your record?" and stopped: nothing looked the client up and
nothing consumed the answer, so a client without their ID to hand had nowhere
to go. The phone number they are messaging from already links to their CRM
record, so `_handle_prior_order_lookup` resolves it: **none** → say so and
fall back to the script's own "treat as new client" (`client_type = "new"`);
**one** → confirm it on the conversation and name it back (§3 step 2);
**2–5** → list in §3's format and ask which (we have the list, so showing it
beats demanding an ID); **>5** → ask for the ID (§3's own cap).
`support_pipeline.ORDER_ID_REQUEST` was deleted — the ask now uses
`order_identifier.ASK_ORDER_ID_MESSAGE`, §3's verbatim sentence, so there is
one such string instead of two.

**The S1 answer itself must be consumed BEFORE the mode split**, and two live
bugs proved why. A client who has orders is routed to SUPPORT, so
`_route_sales` — and with it `_handle_client_type_question` — never runs, and
their "yes" was swallowed by the generic short-reply acknowledgement ("I've
made a note of that on your order", about nothing). And `_ensure_client_type`
resolves `client_type` from the same turn's CRM lookup, so a guard reading
`client_type is None` *after* it never fires for exactly those clients —
`route_message` snapshots `_s1_answer_outstanding` **before** that call. Also:
the lookup is by **phone**, never `conversation.crm_client_id`, because that
field is populated only when the CRM lookup already succeeded, which is
precisely when S1 never asks; reading it made every "yes" answer "no orders
found".

**The reply to that list crosses the mode boundary too.** The question is asked by the SALES funnel and answered in
SUPPORT terms, so `Conversation.pending_prior_order_lookup` marks it open and
`route_message` resolves it **before** the mode split: an Order ID (or a bare
`ORD-7002`, or "I don't remember") forces SUPPORT so
`order_identifier.identify_order` handles it — §3's ladder reused, not
duplicated — while a message naming a **new task** cancels the selection and
returns to sales, because §2's "new service enquiry takes priority over
support mode, even if the client has existing orders" applies just as much to
a client who has moved on mid-selection. The flag clears the moment an order
is confirmed, so it can never wedge a conversation in support mode. Two
existing tests asserted the old dead-end reply and were updated.

**A raw `[Token]` must never reach a client.** A Question Bank `bot_response`
is sent verbatim and `resolve_placeholders` deliberately leaves an unbacked
token alone (it never invents a value), but nothing downstream caught it — so
a client asking about a delayed order was told *"Your updated file will be
ready by **[Revised Date]**."*, live, on an order with no
`revised_deadline_date`. `order_placeholders.scrub_unresolved` closes it,
sentence-scoped so the approved wording either side survives: a
**revised-deadline** token becomes §7.6's scripted line ("Our team will
confirm the revised delivery date with you shortly.") and fires the script's
team **notification** (`REASON_REVISED_DEADLINE_MISSING` — a notification, not
a handover, the same shape §9 priority marking uses, because the bot has just
promised an answer and keeps talking); **any other** unresolved token drops
its own sentence, since a sentence built around a fact we don't have is one we
can't honestly say; and if that empties the message the fallback matches what
was asked (`MISSING_DETAIL_MESSAGE`, never the delivery-date line — answering
a payment question with "we'll confirm the revised delivery date" is a
non-sequitur). Fully-resolved text is returned byte-identical. Every scrub
logs `question_bank_unresolved_placeholders`, because an unfillable token is
usually a CRM field gap that was previously invisible.

**`GET /api/chat/conversations` no longer does an N+1 query per row.**
Reported by Engine Room: their Admin Panel Conversations page (`?limit=100`)
502'd against its own 10s client timeout. Confirmed directly against this
service, no Engine Room involved: response time scaled linearly with
`limit` — 1.7s at 5, 9.6s at 50, 16.0s at 100. `chat_service.
list_conversations` already batches message counts (one aggregation) and
previews (one `In(...)` query); the loop building each `ConversationResponse`
called `_ai_capabilities_for_conversation` once PER conversation, and THAT did
up to 3 sequential round trips each (`CustomerConfig.get`, `AIConfig.get`,
and a fallback `AIConfig.find_one(is_default)`), so `limit=100` meant up to
~300 unbatched Atlas calls in one request. `_ai_capabilities_batch` resolves
a whole page in a small constant number of queries (one `CustomerConfig`
batch, one `AIConfig` batch, one default lookup) using the exact same
resolution rule (channel's `ai_config_id` → conversation's own → product-wide
default), and `_conversation_response_with_counts` takes the resulting dict
instead of querying inline when one is given. **`get_conversation` (single
conversation, no loop) is deliberately unchanged** — passing nothing keeps
its original per-conversation call, which was never the problem. Verified
against the real running stack: 1.4s → 8.9s → 16.5s before the container
picked up the fix, 0.8s → 1.0s → 1.0s after (flat, not scaling) — same
response content (`ai_capabilities`, message counts) both times.

**Admin Panel (Module 3) contract.** `ARCHITECTURE.md` §3.4/§8 is the
authoritative API contract for the Admin Panel: persona/product-config CRUD,
Question Bank CRUD (`/api/agents/customer-configs/{id}/question-bank*`), LLM
config CRUD, conversation history/summary/memory/export, and the human
hand-over endpoint (`POST /api/bot/mode/force-support`). **Known gap, flagged
not fixed**: deleting a `CustomerConfig` does not cascade-delete its Question
Bank scenarios (or conversations/messages/escalation events) — orphaned rows
survive product deletion.

Releasing a conversation back to the bot writes a `SYSTEM` marker `Message` on
that conversation (`extra_data.event == "escalation_released"`), so the
hand-back is visible where the human was working — the Admin Panel reads
conversation messages straight out of the shared database and a release
previously left no trace there at all. `SYSTEM`, never `ASSISTANT`: `sender`
derives to `"bot"` but no channel adapter ever sends it to the client.

**Every `/api/bot/*` bridge endpoint authenticates with the shared internal
key** (`Authorization: Bearer <ENGINE_ROOM_API_KEY>`, enforced only once a key
is configured), which collides with the admin JWT the test `client` fixture
sets on the same header — a fixture-authenticated call reads as a *wrong* key
and 401s. Tests must pass `headers=engine_room_headers()` (`tests/conftest.py`)
per-request on those endpoints. This silently failed a dozen tests, including
every payment-confirmation one, for as long as a real `.env` was present.

## Architecture

**Package root is `app/`, every internal import is absolute**
(`from app.core...`), never relative or unprefixed.

**Request flow for a chat message:**
1. Channel adapter (`app/channels/*_adapter.py`) or `api/chat.py` `/send`
   receives the message.
2. `services/chat_service.py::send_message()` persists the user `Message` and
   publishes a `message_created` event via `app/core/event_bus.py`
   (fire-and-forget).
3. `app/bot/handler.py::on_message_created()` is the only subscriber,
   registered by `init_bot_engine()` in `app/main.py`'s lifespan startup. Any
   new FastAPI entrypoint or test harness that bypasses `app/main.py`'s
   lifespan will persist messages but never generate replies.
4. `app/bot/engine.py::process_message()` loads conversation history
   (`services/memory_service.py`, rolling summary + last-N raw messages),
   routes through `services/support_pipeline.py::route_message()` for
   mode-detection/Question-Bank/order-ID/escalation/sales-negotiation
   short-circuits, and otherwise calls `app/bot/provider.py::create_provider()`
   (dispatches on `AIConfig.provider`) for an LLM-composed reply.
5. Response is persisted via `app/bot/reply_persist.py` and streamed over
   `app/websocket/route.py` if a client is subscribed.

**Data layer is MongoDB/Beanie only** — legacy MySQL/SQLAlchemy
(`app/models/*.py`, `app/core/database.py`, `app/core/migrations.py`) has been
fully removed. `app/mongo/documents/*.py` is the only model layer; there is no
separate migration step (`python -m app.cli db init` syncs collections/indexes
via `init_beanie()`). Adding a field to a Beanie document does not backfill
existing rows — only rows saved again after the change get it (came up twice
as a false "field missing in Atlas" report; check whether the row predates
the code change before investigating further).

**Config is `pydantic-settings` v2** (`app/core/config.py`). `list[...] | None`
fields are JSON-parsed from the env string — an empty string (`FOO=`) fails
validation; leave the var unset for the `None` default, or set real JSON.

**Security-sensitive, default-deny policy modules** — preserve deny-on-missing/
ambiguous-input behavior when touching these: `app/skill/ops_policy.py`,
`app/skill/shell_allowlist.py` (server-ops shell command gating),
`app/workspace/skill_policy.py` (tenant skill authoring/execution gating).

**Tenant workspace / skill execution sandbox** (`app/workspace/`, `app/skill/`):
skills run either on local disk or inside a per-tenant Docker sidecar
(`app/workspace/sidecar.py`, gated to pro/enterprise plans). The `docker` SDK
is optional-at-runtime — degrades cleanly if absent.

**Multi-provider LLM abstraction** (`app/bot/provider.py`): `OpenAIProvider`
is the base (also backs DeepSeek and any OpenAI-compatible endpoint including
`litellm`); `AnthropicProvider`/`GoogleProvider` lazy-import their SDKs so the
app boots without them installed if unused.

**Code authored during Phase 0a reconstruction against inferred contracts**
(no original source existed) — treat as more likely to need adjustment once
real requirements land: `app/schemas/settings.py`'s general-settings fields,
`app/schemas/workflow_entitlements.py`/`app/services/workflow_entitlements.py`'s
plan-limit numbers, `app/workspace/disk_usage.py`'s per-plan storage quotas.

**`app/customer/manager.py` is not `CustomerConfig` CRUD** — it's in-memory
live-chat agent presence/routing. The real `CustomerConfig` CRUD lives in
`api/agent.py` `/customer-configs/*` + `services/agent_service.py`.
`customer_configs.id` is the `product_id` referenced throughout
`ARCHITECTURE.md`.

## Demo tooling (no WhatsApp / no real Engine Room needed)

Since Engine Room and Admin Panel aren't live deployments and no WhatsApp
number is connected, these exercise the full reply pipeline on a real OpenAI
key:

- `python -m app.cli db seed-demo` — seeds a demo `AIConfig` from `.env`'s
  `OPENAI_API_KEY` and a demo Sales/Support `CustomerConfig` with all 40
  Question Bank scenarios. Idempotent.
- `scripts/run_mock_engine_room_full.py` (the compose `mock-engine-room`
  service's default) — one mock server serving CRM + realistic per-task
  pricing + the full 13-stage negotiation script together, pre-loaded with
  demo clients. `tests/mocks/engine_room.py`'s own flat-placeholder routes are
  untouched and still what the automated test suite runs against.
- `streamlit_app.py` — standalone chat UI hitting
  `POST /api/widget/{customer_id}/chat`, the same
  `bot/engine.py::process_message` pipeline a real WhatsApp message goes
  through. Run via `python -m streamlit run streamlit_app.py` (not bare
  `streamlit`, often missing from PATH on Windows) or inside Docker — see
  README.md's "Demo Chat (Streamlit)" section for the exact command,
  including the `streamlit==1.39.0` pin for the DOCKER option (latest needs a newer
  Starlette than this project's pin). **File upload needs Streamlit >= 1.43**
  — the paperclip is `st.chat_input(accept_file=True)`, native to the message
  box, so it is pinned at the bottom and inherits no default-white surfaces.
  Two rejected approaches, both regressions, do not re-try them: a
  `st.popover` above the input renders an unreadable white trigger (a popover
  trigger is outside `.stButton`, so none of the theme's button rules reach
  it) and drags in three more white surfaces plus Streamlit's "Limit 200MB per
  file…" caption; and moving that popover beside the input with `st.columns`
  **un-pins the input**, because `st.chat_input` only docks to the bottom when
  it has no layout container as a parent (`streamlit/elements/widgets/chat.py`
  sets `position = "bottom"` only when `ancestor_block_types` is empty). The
  1.39 Docker option can't run uploads; the script feature-detects and warns.
  **Its incomplete-fragment-detection
  regex is a hand-maintained duplicate** of
  `app/services/debounce_service.py::looks_like_incomplete_fragment` (the
  script runs standalone on the host, can't import the app package) — keep
  both in sync manually if either changes.
  Client identity lives **only** in the "New Conversation" dialog (there is no
  sidebar client picker); the chosen number is mirrored into the URL `phone`
  param immediately, because a refresh wipes `st.session_state` and the `cid`
  param only appears after the first message. The dialog opens from that
  button and nothing else — any "open it when no client is on file" rule
  re-fires on every refresh.
  The payment watcher polls on each rerun plus a `st.fragment(run_every=3)`.
  A third layer (an injected `setInterval` that reloaded the page the moment
  the confirmation landed, covering a backgrounded tab) was **removed**:
  `st.components.v1.html` is deprecated (gone after 2026-06-01) and its
  replacement `st.iframe` takes a `src` URL, not inline markup, so there is no
  supported way to run injected JS short of packaging a custom component.
  Sidebar/history GETs go through `_get_with_retry` (one immediate retry on
  timeout/connection-reset) and the conversation list keeps the last
  successfully loaded copy (`conv_list_cache`) when a refresh fails — while
  the server is busy with a long LLM turn (likelier as conversations grow to
  dozens of messages) a transient fetch failure must degrade to stale data,
  never blank the sidebar with "Could not load conversations".
- `scenario.md` — the manual test script: sales (enquiry → quote → negotiate
  → gateway → payment link), support (order lookup, Question Bank,
  mode-switching), escalation.

## Deferred test coverage (NOT written yet)

Several recent passes (Admin-panel backend-logic completion, LLM-path
structured-state grounding, soft-fact capture, the complete-sales-flow audit)
shipped without new automated tests, by explicit instruction. None of the
following exist on disk yet — add them if verifying or debugging these areas:

**Pure unit tests (no Mongo needed):**
- `tests/test_conversation_state_context.py` — `conversation_state.
  build_state_context`/`extract_known_facts`: empty when nothing substantive
  known; each captured field surfaces and forbids re-asking; malformed cached
  quote doesn't raise.
- `tests/test_client_facts_service.py` — `looks_like_stated_fact`,
  `merge_client_facts` (add/overwrite-on-change/never-delete/cap), and
  `extract_client_facts` with an injected fake provider.
- `tests/test_deadline_normalization.py` — `negotiation_service.
  normalize_deadline`: all four accepted date shapes → ISO; year-less dates →
  `None`; garbage → `None`.
- `tests/test_mimicry_config.py` — `mimicry_service.compute_typing_delay`:
  zero-arg call byte-identical to pre-config behavior; `typing_delay_enabled=
  False` → `0.0`; per-product rescale stays within the configured ceiling.

**Integration tests (need the Mongo test DB):**
- `tests/test_admin_panel_api.py` — ADD: LLM-config CRUD incl. `litellm`
  provider; persona `role` + mimicry fields + `urgent_deadline_hours`
  round-trip; conversation export endpoint (csv/json, 422/404 cases).
- `tests/test_sales_flow_stage_machine.py` — ADD: answer-future-early (task +
  deadline + gateway + plan all in one message → agreement goes straight to
  the link, never re-asking).
- `tests/test_urgent_full_payment.py` (new) — urgent deadline skips the plan
  question and forces full payment; unset `urgent_deadline_hours` is a no-op
  (regression guard that the feature is opt-in).
- `tests/test_soft_fact_capture.py` (new) — through
  `bot/engine.py::process_message` with an injected provider: a stated-fact
  turn populates `client_facts` and fills a blank `client_name`; plain chat
  triggers no extra extraction call.

**Known live-only verifications** (confirmed against the real running stack,
never given unit tests): the full 13-stage negotiation ladder against
`scripts/run_mock_engine_room_full.py`, and most of the `negotiation_service`
detector/phrasing fixes from the sales-flow hardening work above.

**The suite is `1163 passed`. ANY failure is a regression** — with one known
environment-specific exception on Windows/Python 3.14 hosts:
`test_phase1_product_config.py::test_conversations_isolated_by_product_id`
fails with `AttributeError: get_motor_collection`. That is a Beanie API
rename (`get_motor_collection` -> `get_pymongo_collection`) against a newer
Beanie than the repo pins; 17 call sites across `chat_service.py`,
`dashboard_service.py`, `channel_service.py` and `retrieval_log_service.py`
still use the old name. It is unrelated to any sales work, it passes in
Docker against the pinned dependency, and it should be fixed as its own pass
rather than piecemeal.

Count history: 713 before the DSS Sales Bot Script v2 build, then 873, 909,
1040, 1110, 1113 and now 1163 as the script sections landed. New files: `test_sales_intake.py`,
`test_sales_script_flow.py`, `test_vat_and_instalment_rules.py`,
`test_core_rules_guard.py`, `test_script_compliance_batch2.py`,
`test_prompt_safety.py`, `test_script_compliance_batch3.py`,
`test_client_identification.py`, `test_pricing_degree_filter.py`,
`test_negotiation_13_stages.py`, and — with the last 13 tasks —
`test_module_bundle_pricing.py`, `test_handover_inactivity.py`,
`test_followup_automation.py`, `test_recurring_and_post_payment.py`.
`tests/test_engine_room_bot_scoping.py` (pure unit — `?bot_id=` attachment per
path, and the update-payload link-durability rules) was added with the
multi-bot scoping diagnosis above and **has not been run**. Tests whose
subject is a stage AFTER intake pre-satisfy the S1/S2 gates via
`tests/conftest.py::satisfied_intake_fields()` — the same pattern
`_make_conversation(confirmed_deadline=...)` already used for the deadline
gate. A test whose subject IS intake must not use it.

Historically, 11 long-standing "unexplained" failures all had mundane
root causes, found and fixed in one pass:
- **8 of them** (fragment split-sentence, phase2 dedupe/batching, all three
  phase7 including the `test_force_support_release_resumes_the_bot`
  "mystery", both phase8) shared ONE cause: their `fake_process_message`
  test doubles predated `process_message`'s `effective_text`/
  `folded_message_ids` parameters, so the WhatsApp path's call raised
  `TypeError` inside the reply task and every downstream assertion failed.
  When adding a parameter to `process_message`, update every fake in
  `tests/` (they deliberately don't use `**kwargs`, so a signature drift is
  loud in exactly this way).
- **Both phase9 sales-objection tests** asserted pre-hardening behaviour: an
  objection on a conversation with NO quote used to call
  `/negotiation/advance`; the pre-quote gate (deliberate, see the
  "discount before any price shown" note in `_route_sales`) now refuses.
  Updated to establish the S4 precondition (quote + deadline on file) that
  their real subject — verbatim script relay/LLM bypass — runs behind.
- **`test_detect_price_recap_question_negative[what's the price]`**: the
  detector deliberately treats a bare, whole-message "what's the price" as
  a repeat once a quote exists (`_PRICE_RECAP_RE`'s own comment); the test
  predated that extension and was updated, not the detector.

## Commands

Local Python is often too new (3.14) for some deps — **develop and run
through Docker**, not a local venv. `app` connects straight to a real Atlas
cluster via `MONGODB_URI`/`MONGODB_DATABASE` in `.env`:

```bash
cp .env.example .env               # first time only -- fill in MONGODB_URI/MONGODB_DATABASE
docker compose up -d --build app   # builds image, installs deps, starts Redis + the API
docker compose logs -f app         # tail logs
docker compose down                # stop everything (add -v to also wipe the skill/tenant volumes; uploads are in ./app/uploads and survive)
```

App runs `uvicorn app.main:app --host 0.0.0.0 --port 3001`. Health check:
`curl http://localhost:3001/api/health` (`"database": "connected"` = Atlas
ping succeeded).

Management CLI, inside the container or a local `pip install -e .`:
```bash
python -m app.cli db init      # sync every Mongo collection + index (init_beanie)
python -m app.cli db migrate   # same as init -- no separate Mongo migration step exists
python -m app.cli db seed      # create admin/admin123 if missing
python -m app.cli run          # uvicorn, same as the Docker CMD
python -m app.cli worker       # start the independent scheduler process
```

**Test suite**: `pytest` against a shared MongoDB test database
(`tests/conftest.py`'s `_reset_schema` fixture runs `init_beanie()` once, then
clears collections before each test). Defaults to a local disposable Mongo
container:
```bash
docker run -d --name mchat-test-mongo -p 27018:27017 mongo:7   # once, leave running
docker compose run --rm -v "${PWD}/tests:/srv/app/tests" -v "${PWD}/pyproject.toml:/srv/app/pyproject.toml" app sh -c "pip install -q -e '.[test]' && python -m pytest tests/ -v"
```
Set `TEST_MONGODB_URI` to a real Atlas URI to run against it instead
(~13-14 min vs. ~1-2 min against the local container — explicit opt-in only).
The fixture auto-detects Docker (`host.docker.internal:27018`) vs. host
execution.
