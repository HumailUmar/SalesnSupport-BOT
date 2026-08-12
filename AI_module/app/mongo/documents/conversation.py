"""Beanie document for the unified `conversations` collection.

This is the **merged** shape from UNIFIED_DATABASE_SCHEMA.md's "Unified
Collection: conversations" section — Backend's Postgres `conversations` +
this module's MySQL `conversations`, reconciled field-by-field. It replaces
`app.models.conversation.Conversation` entirely now that the full cutover is
underway; that SQLAlchemy model (and its `_sync_trd_mirror_fields` event
listener pair) is retired.

**Deviation from the unified doc**: this field is named `user_id`, not the
unified doc's suggested `ai_user_id` -- discovered live while converting this
codebase's own call sites (`services/chat_service.py` and, not yet converted,
every API router doing ownership/auth scoping via `Conversation.user_id`)
that reference `conversation.user_id` pervasively as "which admin/agent user
owns this conversation." Same reasoning as `messages.extra_data` below:
this codebase has vastly more existing references to `user_id` than to
Backend's `account_id`, so this name wins.

Two genuinely derived/mirror fields remain (everything else the old AI-only
TRD-mirror pattern covered — `client_id`/`product_id`/`started_at`/
`last_activity_at` — collapsed into single canonical fields during the merge,
so there is nothing left to keep in sync for those):
  - `is_active`: derived from `status == "ACTIVE"`, synced by the
    `@before_event` hook below (Mongo has no `before_insert`/`before_update`
    listener equivalent — this is that mechanism's replacement, see
    app/mongo/documents/base.py's docstring).
  - `mode`: audit/display cache only, never read back by `services.
    mode_detector` — set by `support_pipeline.route_message` every turn.

`negotiation_stage`/`negotiated_price`/`last_quoted_price`/`payment_method`/
`payment_plan`/`payment_confirmed_at`/`crm_client_id` are documented denormalized caches —
Backend's `negotiation_states`/`payments` collections are the source of truth
for that data once both sides are live; this module treats these fields as a
fast-read cache exactly as before.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import Field, field_validator
from pymongo import ASCENDING, IndexModel

from beanie import Insert, Replace, Save, before_event

from app.mongo.documents.base import UUIDDocument, utcnow

STATUS_VALUES = {"ACTIVE", "ARCHIVED", "DELETED", "ESCALATED", "CLOSED"}


class Conversation(UUIDDocument):
    tenant_id: str | None = None
    title: str | None = None
    status: str = "ACTIVE"
    is_active: bool = True  # derived mirror of status == "ACTIVE"; see hook below
    source: str = "web"
    app_id: str | None = None
    agent_id: str | None = None
    account_id: str | None = None
    user_id: str | None = None  # this codebase's admin/agent owner reference
    ai_config_id: str | None = None
    product_id: str | None = None  # was customer_id; this IS the product/tenant config id
    client_id: str | None = None  # canonical end-customer reference (was visitor_id)
    client_org_id: str | None = None
    client_name: str | None = None
    client_email: str | None = None
    client_phone: str | None = None
    client_ip: str | None = None
    contact_info: str | None = None
    session_id: str | None = None
    summary: str | None = None
    context_summary: str | None = None
    summary_updated_at: datetime | None = None
    summary_message_count: int = 0
    total_tokens_estimated: int = 0
    message_count: int = 0
    closed_at: datetime | None = None
    last_activity_at: datetime | None = Field(default_factory=utcnow)
    handoff_status: str = "none"
    handoff_at: datetime | None = None
    handoff_summary: str | None = None

    # AI Engine sales/support pipeline fields (unchanged from the pre-merge shape)
    mode: str | None = None  # audit-only cache, never read back by mode_detector
    order_id: str | None = None
    confirmed_order_snapshot: dict | None = None
    negotiation_stage: int = 1
    negotiated_price: float | None = None
    # Whether Engine Room's own negotiation state machine
    # (``POST /negotiation/start``) is believed open for this conversation,
    # set by full-script mode's pricing lookup. Read by that mode's
    # ``advance_negotiation`` tool purely as a diagnostic hint -- the tool
    # calls ``/negotiation/advance`` regardless, since that endpoint
    # lazily opens a negotiation itself on a 404. Never a gate: a stale
    # ``False`` here (a transient outage when the quote was issued) must
    # not be able to block the ladder for the rest of the conversation.
    negotiation_started: bool = False
    # The lowest price ever OFFERED to the client in the current quote version
    # (opening quote + every negotiation stage relayed so far). Enforces the
    # negotiation invariant "an offer never increases within the same
    # quotation": Engine Room's six price points (extra1/extra2/fixed_cost/
    # discount1/discount2) are NOT guaranteed monotonic, so a percentage stage
    # ("10% loyalty discount" = extra1*0.9) can undercut a later flat stage
    # (extra2), producing a HIGHER next offer. negotiation_service clamps every
    # relayed offer to this floor (and rewrites the displayed number to match).
    # Reset with the rest of the negotiation node whenever a NEW quote is
    # generated (task/deadline/scope change -> a new quote version, where a
    # higher starting price is legitimate); see services/sales_state.py.
    lowest_offered_price: float | None = None
    last_quoted_price: dict | None = None
    last_quoted_at: datetime | None = None
    # The (region, university) the cached quote above was priced FOR. Without
    # these, negotiation_service._quote_is_valid returns the cached quote
    # before looking at any parameter, so a quote priced for one region would
    # be reused verbatim after the client states a different one.
    last_quoted_region: str | None = None
    last_quoted_university: str | None = None
    # Third pricing key (DSS Script S2 Scenario A: "University + Degree +
    # Task Name"). Same cache-key role as the two above: a quote priced
    # before the client's degree was known must not be reused verbatim once
    # it is, because the degree can select a different pricing row.
    last_quoted_degree: str | None = None
    payment_method: str | None = None
    payment_plan: str | None = None
    payment_confirmed_at: datetime | None = None
    # "Answer future questions early" (complete-sales-flow spec): a payment
    # gateway/plan the client volunteers *before* the payment stage (e.g.
    # "Hi, need a DBA assignment, deadline 26 July, Stripe, instalments okay")
    # is stashed here so the payment stage consumes it instead of re-asking.
    # Distinct from payment_method/payment_plan, which track the *live*
    # payment stage's own resolved state (and get reset on a fresh quote);
    # these preferences survive a re-quote since a client's gateway/plan
    # preference doesn't change just because the task/price did.
    preferred_payment_method: str | None = None
    preferred_payment_plan: str | None = None
    crm_client_id: str | None = None
    # S1 step 2/`B2`: the client is signed in to the mobile app, so the
    # channel adapter hands us a CRM client id it has already authenticated.
    # Kept SEPARATE from `crm_client_id` (which is whatever the phone lookup
    # happened to resolve) because the two carry different trust: this one
    # was proven by a login, so it outranks a phone-number match and must
    # never be overwritten by one.
    authenticated_client_id: str | None = None
    # `F6`: Engine Room's own id for the payment behind the current
    # link. Its status endpoint is keyed on this, not on our
    # ``QUOTE-<conversation_id>`` reference, so polling as a backstop to
    # the webhook is impossible without keeping it.
    payment_id: str | None = None
    # S2 Scenario B / `C15`: portal credentials the client shared so the
    # team can look up their own assignment list. **Always stored
    # encrypted** (``field_encryption.encrypt_value``, `enc:v1:` prefix)
    # and never written in plaintext -- when no encryption key is
    # configured nothing is stored at all, which is the deny-by-default
    # behaviour every security-sensitive path in this codebase keeps.
    # Read only through ``support_pipeline.read_portal_credentials``,
    # never logged, never echoed back to the client.
    portal_credentials_encrypted: str | None = None
    pending_order_task: str | None = None
    # Full-script mode only: the FIRST task string the client ever gave for
    # the CURRENT order cycle, set once and never overwritten by a later,
    # more specific refinement (unlike `pending_order_task`, which a
    # follow-up "confirm the exact topic" question legitimately replaces
    # with something narrower). A live transcript showed pricing succeed
    # for "marketing assignment" but fail for "social media impact on
    # marketing" -- the topic the client gave when asked to be more
    # specific -- because the pricing catalogue is keyed on the task TYPE,
    # not the client's specific subject. `execute_pricing_lookup` retries a
    # failed lookup against this value, so the broader type the client
    # opened with is never lost just because a later answer got more
    # specific. Cleared alongside `pending_order_task` at the start of a
    # new order cycle (`_reset_settled_order_state_for_new_cycle`).
    first_stated_task: str | None = None
    # Full-script mode only: consecutive turns where the model, needing a
    # price for the current task, called NO tool at all -- just replied
    # with something like "let me check and get back to you" and never
    # actually did. A live transcript showed this repeat verbatim for FIVE
    # consecutive client turns with zero pricing-tool calls in the logs the
    # entire time -- an indefinite stall the client experiences as the bot
    # being broken, with no error and nothing to retry. Reset to 0 the
    # moment any tool call happens; past a small threshold
    # (`full_script_engine.py`'s own check) the turn is escalated to a
    # human instead of promising to check again.
    full_script_stall_count: int = 0
    pending_support_query: str | None = None
    pending_cancel_choice: str | None = None
    pending_new_task_text: str | None = None
    confirmed_deadline: str | None = None
    # Canonical ISO ("2026-07-26") normalisation of confirmed_deadline
    # (complete-sales-flow spec: "Normalize every accepted date into one
    # canonical internal format. Store normalized value while preserving
    # original display format if needed."). confirmed_deadline keeps the
    # client's original wording for display/backward-compat; this holds the
    # machine-comparable form (None when the date couldn't be parsed to ISO,
    # e.g. a year-less "20th July" -- same "trust as given, don't guess the
    # year" convention negotiation_service.parse_deadline_date already uses).
    confirmed_deadline_iso: str | None = None
    pending_deadline_clarification: str | None = None
    # ── Client pricing profile (optional) ────────────────────────────────
    # Engine Room's pricing_rules table is keyed on (task_name, client_region,
    # university). Both are OPTIONAL and the bot never asks for them in
    # conversation: region is derived automatically from the client's phone
    # number (services/crm_client.py::detect_region_from_phone -- a +971
    # number is UAE, anything else International), which is free on WhatsApp
    # and comes from the sidebar phone field in the Streamlit demo.
    #
    # client_region holds the backend's strict "UAE"|"International" enum,
    # never free text. None means genuinely unknown (an unparseable/absent
    # number), in which case the pricing matcher simply skips the region
    # filter rather than guessing -- the old _to_client_region default of
    # "UAE"-when-unknown is what silently priced every client at UAE rates.
    client_region: str | None = None
    # Free text if it ever becomes known (not currently collected). The
    # pricing matcher resolves it against real rows and the "Any University"
    # wildcard row when set, and ignores university entirely when None.
    client_university: str | None = None
    # Softer, free-form facts the client states during general LLM-path chat
    # that the deterministic sales/support pipeline has no dedicated field for
    # (name, country/institution, contact/channel/language preference, special
    # instructions, anything they ask to be remembered). Populated by
    # services/client_facts_service.py, surfaced back to the LLM on later
    # turns via services/conversation_state.py so the bot never re-asks for
    # something the client already volunteered. A flat {snake_case_key: str}
    # map -- never holds the hard sales-state facts above (task/price/
    # deadline/payment/order), which remain the pipeline's own fields.
    client_facts: dict | None = None
    # Reused across whichever single sales-flow question is currently open
    # (deadline gate, payment gateway, payment plan) -- these never overlap
    # within one conversation, so one counter suffices without a second
    # parallel state concept. Reset to 0 on every successful capture;
    # incremented each time that state's re-ask fires; a 3rd unrecognised
    # reply in a row escalates instead of re-asking again (support_pipeline.py).
    sales_reask_count: int = 0
    # How many greeting/filler-only turns ("hi", "?", "??") have been answered
    # back-to-back with no substantive message in between. Drives the varied,
    # escalating greeting replies in support_pipeline._route_sales; reset to 0
    # the moment the client says something substantive.
    greeting_reply_count: int = 0
    # Set by support_pipeline._generate_instalment_plan so the payment-
    # confirmation reply (engine_room_bridge.py) can say "instalment 1 of N"
    # without recomputing/guessing the schedule length later.
    payment_plan_instalment_count: int | None = None
    # The instalment schedule exactly as it was quoted to the client
    # (``[{"amount": float, "due_date": "YYYY-MM-DD"}, ...]``). Stored rather
    # than recomputed because negotiation_service.build_instalment_schedule
    # anchors instalment 1 on *today* -- recomputing it days later would
    # silently shift every due date, so "when is my next instalment due?"
    # could never be answered from the real schedule the client was given.
    payment_plan_schedule: list[dict] | None = None
    # Engine Room's InstalmentPlan id (POST /instalments/create -> "id"), set
    # by support_pipeline._generate_instalment_plan. Every payment link for an
    # instalment must carry it (with is_instalment + the 1-based instalment
    # number) or Engine Room cannot mark that schedule row paid -- so it is
    # persisted here for any later instalment (#2..N), not just the first one
    # generated in the same turn as the plan itself.
    instalment_plan_id: str | None = None
    # Which instalment numbers have already had a "payment confirmed" message
    # sent, so a webhook for instalment 2..N is confirmed (and messaged) while a
    # true DUPLICATE webhook for the same instalment is still deduped. Without
    # this, the order-level idempotency guard (payment_confirmed_at + order_id,
    # set by instalment 1) silently swallowed every later instalment's
    # confirmation.
    confirmed_instalment_numbers: list[int] | None = None
    # Set once the bot has asked "what's the assignment?" because a pricing
    # lookup found no matching rule for what it had on file (support_pipeline
    # ._fetch_and_reply_quote). One ask, then a still-unmatched task escalates
    # to a human -- so a genuinely off-catalogue task can't loop forever.
    task_clarification_asked: bool = False
    # The payment link exactly as issued to the client, plus the amount it was
    # issued FOR (for an instalment plan that's the first instalment, not the
    # total). Persisted because the LLM was previously instructed to "remind
    # them the payment link already sent is still valid" while the URL lived
    # nowhere it could read -- so it invented one, with an amount that appears
    # nowhere in the system. Cleared whenever the funnel resets.
    payment_link: str | None = None
    payment_link_amount: float | None = None
    payment_link_issued_at: datetime | None = None
    session_timeout: int | None = None

    # ══ DSS Sales Bot Script v2 ═════════════════════════════════════════
    # Fields below back S1 (client types), S2 (information gathering), S3
    # (VAT/fees), S4 (24h discount validity) and S11/S12 (order-type-driven
    # instalment rules). See SALES_BOT_IMPLEMENTATION.md phases B, C, D, L, M.
    #
    # NOTE (repeated from this module's docstring because it has caused two
    # false "field missing in Atlas" reports): adding a field here does NOT
    # backfill existing rows. Only rows saved again after this change carry
    # it -- a `None` on an old conversation means "predates the field", not
    # "the pipeline failed to capture it".

    # ── S1: new vs recurring ────────────────────────────────────────────
    # "The agent must identify whether a client is new or recurring before
    # quoting any price. The pricing approach is different for each."
    # "new" | "recurring" | None (not yet determined). Set by
    # support_pipeline._identify_client_type via the strict S1 ladder
    # (phone -> CRM/app login -> Order ID -> ask).
    client_type: str | None = None
    # True once the bot has asked "Have you placed an order with us before?"
    # so the S1 fallback question is asked exactly once, never looped.
    client_type_asked: bool = False
    # Set once this conversation has tried to inherit the client's durable
    # profile (name, university, degree, nationality, referral, region) from
    # their earlier conversations on the same phone number. A latch, not a
    # success flag: a client with no history must not re-run the lookup on
    # every turn. See `support_pipeline._inherit_client_profile`.
    client_profile_backfilled: bool = False
    # The client answered YES to that question and has more than one order on
    # file, so the bot listed them (Support Bot Script §3) and is waiting to
    # be told which one. Spans the sales/support boundary: the question was
    # asked by the SALES funnel, but the answer is a support-mode order
    # selection, so `route_message` forces SUPPORT while this is set --
    # unless the client's reply names a new task, which cancels it and
    # returns to sales. Cleared the moment an order is confirmed.
    pending_prior_order_lookup: bool = False
    # S1/`B8`: a recurring client is quoted their next due assignment
    # straight away, without being asked anything. Set once the lookup has
    # been attempted -- whether or not it found something -- so a client
    # whose module schedule is empty (or whose Engine Room call failed) is
    # not re-queried on every single turn for the rest of the conversation.
    next_due_lookup_done: bool = False
    # The task name that lookup returned, kept so the offer can be told apart
    # from a task the client typed themselves (they are quoted differently:
    # one leads with "your next due assignment is ...").
    next_due_task: str | None = None

    # ── S2: standard information to collect ─────────────────────────────
    # "May I know your name and who referred you to us?" -- the name half
    # lands in the existing `client_name` above; this is the referral half.
    # Script: "If client is not willing to confirm nationality or referral
    # source -- do not insist, proceed without it", so both of these have a
    # companion `_declined` flag rather than a re-ask counter.
    referral_source: str | None = None
    referral_source_declined: bool = False
    # Degree programme ("MBA", "BSc Business Management"). Third key of the
    # pricing lookup alongside university and task (S2 Scenario A: "Check
    # pricing table using: University + Degree + Task Name").
    client_degree: str | None = None
    # Free-text nationality as the client stated it. Feeds -- but never
    # overrides -- the strict `client_region` enum above: an explicitly
    # stated nationality wins, otherwise the phone country code decides
    # (S2: "If nationality not confirmed -- check client phone number
    # country code"). Kept separate from client_region so a re-derivation
    # can always tell "the client told us" from "we inferred it".
    client_nationality: str | None = None
    client_nationality_declined: bool = False
    # True when the client has said they are NOT a student / not studying at a
    # university ("I'm not a student", "I don't study at uni"). University and
    # degree are then skipped entirely -- they don't apply -- and the funnel
    # goes straight to task + deadline. Pricing degrades to the "Any
    # University" wildcard row, which is exactly right for a non-student.
    client_not_student: bool = False
    # ── Full-script mode only: generic client profile attributes ─────────
    # Every field above this point (client_university/client_degree/
    # client_nationality/referral_source) is a NAMED column, fixed to the
    # academic-writing-services domain this module started with -- a
    # different business's Full Script (a car dealer, a clinic) has no use
    # for "university"/"degree" and no field here to record its own
    # equivalents ("trade-in vehicle", "preferred appointment time"). Rather
    # than add another named column per business, full-script mode
    # (``bot/full_script_tools.py::execute_record_client_details``) stores
    # whatever profile detail the Full Script's own intake instructions ask
    # for here instead, keyed by whatever field name the model/script uses.
    # The pre-migration pipeline (``support_pipeline.py``/``sales_intake.py``)
    # does not read or write this -- it keeps using the named fields above,
    # unaffected. ``conversation_state.py`` surfaces this generically
    # alongside the named-field rendering it already does for that pipeline.
    client_attributes: dict[str, str] = Field(default_factory=dict)
    # Task length (word or page count), asked after the task is known and
    # before the deadline. ``order_length`` is the stored value ("2500 words",
    # "20 pages"); ``order_length_declined`` latches True when the client says
    # there's no set length ("doesn't matter", "any") so it is never asked
    # again; ``pending_length_question`` marks that the length question is the
    # one currently open. Not a pricing key in this module -- captured for the
    # record and to complete the task-gathering step.
    order_length: str | None = None
    order_length_declined: bool = False
    pending_length_question: bool = False
    # True while the "what's the assignment about?" question is open -- asked
    # when we know the task TYPE ("assignment") but not its subject/topic, so
    # the subject is gathered before the length/deadline/quote.
    pending_task_description: bool = False
    # ── TRD §4.5 file reading ───────────────────────────────────────────
    # One-shot notice to prefix to THIS turn's reply, set when a client's
    # uploaded file was read ("Thanks — I've read your file and picked up the
    # assignment, the length and your degree."). Held on the conversation
    # rather than returned to the upload endpoint because the reply that
    # follows it is composed downstream in `bot/engine.py`, and the client
    # must get the acknowledgement and the next question as ONE message --
    # a bare "got your file" costs a round trip at exactly the point the
    # funnel is trying to move forward. Consumed and cleared on use.
    pending_document_notice: str | None = None
    # A budget stated in an uploaded file. Held here rather than acted on at
    # upload time because a budget means nothing until there is a quote to
    # compare it against -- `break_even` is per-task. Consumed by
    # `_fetch_and_reply_quote` at the first quote and routed through
    # `_handle_stated_budget`, the ONLY thing allowed to decide whether a
    # number is acceptable. Never a price, never an agreement.
    document_stated_budget: float | None = None
    # Full-script mode only: the client's own stated budget, persisted the
    # moment it's detected and kept for the rest of the CURRENT order's
    # negotiation (cleared on a new order cycle -- a different task can have
    # a different budget). `full_script_engine.py`'s own `[Budget detected
    # this turn]` note only fires on the turn the number is actually
    # restated; a live transcript showed the model correctly acknowledge a
    # stated budget (AED 1200) and then, several turns later with no fresh
    # restatement in that specific message, ask "could you share what
    # budget you're working with?" again -- the number was in the raw
    # conversation history, but nothing kept reminding the model it was
    # already answered. This field backs a reinforcement that fires on
    # EVERY turn once set, not just the one that stated it.
    client_stated_budget: float | None = None
    # Per-TURN signal (overwritten every turn based on THAT turn's own
    # message, never sticky) for the walk-away-with-budget exception --
    # Engine Room's 2026-08-07 Full Script update: "if the client is
    # leaving and has named a budget, accept it -- but only after
    # Break-Even has been offered and refused." Set in
    # `full_script_engine.py` from the current message text (the same
    # place `client_stated_budget` itself is detected each turn) so
    # `execute_payment_link`/`execute_preview_instalment_plan` -- which
    # only ever receive `conversation`, not the raw client text -- can
    # read it without a dispatch-signature change. See
    # `full_script_tools._walk_away_budget_floor`'s own docstring for why
    # this is a narrow, code-verified exception to the ordinary
    # break-even floor rather than a blanket relaxation.
    client_walk_away_signal: bool = False
    # Per-TURN, same lifecycle as `client_walk_away_signal` above, and the
    # BROADER of the two: this turn's message did not agree to the standing
    # price. Walk-away wording is only one way a client refuses; a live
    # transcript refused four times running -- "i can not becasue i have to
    # take care of my family", "ok then we can not have a deal", "if i give
    # you 500 ?", "sorry i can not" -- and matched `_WALK_AWAY_RE` on none of
    # them, so the last-resort budget exception below stayed shut until the
    # client's final "ok bye", by which point the bot had already said
    # goodbye twice. The business rule is about the client not AGREEING, not
    # about them using leaving words, so this is what gates the exception;
    # `client_walk_away_signal` stays as-is for the objection signal it also
    # feeds. See `full_script_tools.budget_rescue_amount`.
    client_refused_this_turn: bool = False
    # The exact rung `advance_negotiation` resolved for THIS turn, and so
    # the figure this turn's reply is required to state. Per-turn (cleared
    # at the top of every turn in `full_script_engine.py`, set only by that
    # tool).
    #
    # Exists because that tool ratchets `lowest_offered_price` to the rung
    # the moment it runs -- before the model has written anything -- which
    # made the outgoing-text guard measure against a price the client had
    # never been told. Live: standing AED 6,000, the tool resolved 5,400
    # (`using_ladder_rung=5400.0`, logged) and noted it; the reply then said
    # "I can offer a revised rate at AED 4,900", and
    # `repair_price_to_ladder` waved it through because, against a standing
    # price of 5,400, 4,900 IS the next rung due. The 5,400 rung was
    # consumed by the state and never spoken -- the ladder skipped a step
    # while every guard reported itself satisfied. The tool's own resolved
    # figure is the only unambiguous record of what this turn owes the
    # client, so the guard reads it directly instead of re-deriving it from
    # state the tool has already moved.
    full_script_due_rung: float | None = None
    # How many times the client has asked for a LOWER price after one had
    # already been agreed (a link issued, or `negotiated_price` set). Not
    # per-turn: it counts across the re-opened negotiation, and resets when
    # a new price is actually agreed or a new order cycle starts.
    #
    # Once a price is agreed the ladder is over, so a client coming back for
    # less is a fresh, much shorter negotiation: push back ONCE holding the
    # agreed figure, and if they hold their ground, take their number. Live
    # transcript: agreed at AED 900, the client came back with 800, then
    # "800 is my final", then 700 -- and the bot restated 900 every time
    # with no route to closing at all.
    post_agreement_reduction_attempts: int = 0
    # Every figure the client has named for this order, oldest first. A
    # negotiating client MOVES: a live transcript went 2000 -> 2300 -> 2500
    # -> 3000 -> 3500, and treating the first number as "their budget" for
    # the rest of the conversation both understates what they will pay and
    # reads, to them, like the bot is not listening. `client_stated_budget`
    # above is always the LATEST entry here (what they are offering now);
    # this list exists so the model can see the movement and so a later
    # audit can tell a client who climbed from one who never moved.
    client_budget_history: list[float] = []
    # Per-TURN routing signals for the payment tools, same lifecycle as
    # `client_walk_away_signal` above (recomputed every turn from THAT
    # turn's own message, never sticky) and set in the same place. A
    # payment link is a commitment the client has to have actually made:
    # live transcript, the client said "2500 is my final price dear take it
    # or leave it" -- a counter-offer, mid-ladder -- and got a payment link
    # for the bot's own 3800 in reply. `execute_payment_link` reads these
    # to refuse exactly that, since it receives the conversation and never
    # the raw client text.
    client_agreed_this_turn: bool = False
    client_negotiating_this_turn: bool = False
    # A price BELOW break-even that the client named and the bot actually
    # accepted, under the Full Script's own last-resort rule, and then put in
    # writing by minting a payment link for it. Unlike
    # `client_walk_away_signal` above -- which is per-turn by design -- this
    # is durable for the rest of the order: a concession already made and
    # invoiced cannot quietly expire.
    #
    # Live transcript: a client walked away at break-even AED 3,800, was
    # rescued at their own AED 3,000 and sent a link for it, then asked for
    # an instalment plan one message later. That turn carried no walk-away
    # wording, so the exception no longer applied and the ordinary floor
    # clamped the plan total straight back up -- the client was shown a
    # schedule totalling AED 3,800 and told "this is the lowest the system
    # allows", about a price they had already been given. Every later
    # payment/instalment call for this order reads its floor from here.
    accepted_below_floor_price: float | None = None
    # Several files uploaded in one turn that turned out to describe DIFFERENT
    # pieces of work. Nothing is merged in that case -- the bot asks which one
    # the client wants to go ahead with and holds the candidates here, each
    # `{label, filenames, document_ids, fields}` where `fields` is the group's
    # combined extraction in `DocumentExtraction.as_dict()` shape. Merging both
    # would price one project against the other's deadline, which is worse than
    # asking. Consumed by `support_pipeline` when the client picks; cleared then
    # or after `MAX_PROJECT_CHOICE_REASKS` unrecognised replies (the funnel then
    # simply asks for the task itself, which is never a dead end).
    pending_document_projects: list[dict] | None = None
    # How many times the project-choice question above has gone unanswered.
    document_project_reasks: int = 0
    # ── Orders already completed in THIS conversation ───────────────────
    # A client whose order is paid and in production often comes straight back
    # with another one ("I have one new task"). Starting that second sale means
    # clearing the first order's funnel state — including `order_id` /
    # `payment_confirmed_at` / `confirmed_order_snapshot`, which otherwise make
    # the new sale look paid before it starts — so the finished order is
    # archived here first (`support_pipeline._archive_completed_order`).
    # Each entry: `{order_id, task, length, deadline, deadline_iso, amount,
    # currency, confirmed_at, snapshot}`. This is what lets the bot answer
    # "which of my orders?" for orders it can no longer see in
    # `confirmed_order_snapshot`, and it is never the authority on status —
    # the CRM is (`crm_client.get_orders`).
    completed_orders: list[dict] | None = None
    # Which order was pinned when "which of these orders?" was asked, so the
    # answer can be told apart from the state that was already there. S1's own
    # picker asks with NOTHING pinned, so any confirmed order answers it; the
    # support-side re-list (a client with two orders saying "I forget the id")
    # asks with one already pinned, and "an order is confirmed" was therefore
    # true the whole time — clearing the picker on that alone sent the client's
    # "the marketing one" to the sales path, where nothing consumed it.
    # ``""`` means "asked with nothing pinned".
    pending_order_selection_from: str | None = None
    # Which intake question is currently open, so the answer to it is
    # attributed to the right field instead of being pattern-matched blind
    # (one of sales_intake.INTAKE_FIELDS, or None when nothing is pending).
    pending_intake_field: str | None = None
    # Intake fields already asked for, so the bot "never asks for the same
    # information twice" (BRD §04(a) Function 2) even when the client's
    # answer was unusable.
    intake_fields_asked: list[str] | None = None

    # ── S2 Scenario B: portal retrieval ─────────────────────────────────
    # The client who doesn't know their task can share university portal
    # credentials so the task can be looked up. Only an opaque reference to
    # the encrypted record is ever held here -- never the raw username or
    # password (BRD §04(d): "All client credentials stored encrypted at rest
    # -- never plain text. Decrypted only at the moment of use -- never
    # logged, never displayed").
    portal_credentials_ref: str | None = None
    portal_retrieval_offered: bool = False

    # ── DBA-only: deadline unknown, resolved from the portal by a human ──
    # A DBA client who can't state their deadline gives us their portal login
    # + link instead; the funnel then proceeds (quote/negotiate/pay) WITHOUT a
    # deadline, and a human confirms the exact deadline from the portal after
    # payment. Only ever set for a DBA thesis (support_pipeline).
    #   * pending_portal_for_deadline -- we've asked for the portal login/link.
    #   * dba_deadline_via_portal     -- creds received; deadline gate bypassed.
    #   * portal_link                 -- the portal URL (not a secret; the login
    #                                    itself lives encrypted in
    #                                    portal_credentials_encrypted).
    #   * human_review_required       -- set after payment so an operator knows
    #                                    to check the portal and tell the client
    #                                    their deadline. NOT surfaced to the client.
    pending_portal_for_deadline: bool = False
    dba_deadline_via_portal: bool = False
    portal_link: str | None = None
    human_review_required: bool = False

    # ── S2 special case: University of Europe semester pricing ──────────
    # UOE is the ONLY university priced per semester rather than per
    # assignment. Holds "bachelors" | "masters" once the client answers
    # "Are you on a Bachelors or Masters programme?".
    uoe_programme_level: str | None = None

    # ── S11/S12: what KIND of order this is ─────────────────────────────
    # Drives which instalment rules apply, so the bot never asks the client
    # to pick a plan shape the script doesn't allow for their order type.
    # One of negotiation_service.ORDER_TYPES: "dba_thesis" |
    # "mba_dissertation" | "single_assignment" | "module_bundle" |
    # "semester_package" | "other_service".
    order_type: str | None = None
    # S11 DBA-only alternative to month-wise instalments: "monthly" |
    # "chapter_wise". None until a DBA client actually chooses.
    instalment_schedule_kind: str | None = None
    # True while the DBA "month-wise or chapter-wise?" choice is open (a DBA
    # client asked for instalments but hasn't picked a shape yet).
    pending_instalment_kind: bool = False

    @field_validator("pending_instalment_kind", mode="before")
    @classmethod
    def _coerce_pending_instalment_kind(cls, value: object) -> object:
        """Tolerate rows persisted with ``null`` for this boolean flag (a
        transient bug wrote ``None`` before it was corrected to ``False``), so
        the document still loads instead of failing validation on read."""
        return False if value is None else value
    # S12 whole-module orders: the module the bundle covers and how many
    # assignments it contains (the module total is divided equally across
    # them, each due as its assignment is delivered).
    module_name: str | None = None
    module_assignment_count: int | None = None
    # S11: "Bot proposes the instalment plan with exact dates. Client confirms
    # or adjusts. Bot enters the agreed plan into CRM automatically."
    #
    # The schedule as PROPOSED but not yet agreed. Distinct from
    # `payment_plan_schedule`, which is the schedule actually registered with
    # Engine Room: nothing is written to the CRM off this field, so a client
    # who never answers leaves no half-created plan behind. Cleared when the
    # proposal is accepted (it becomes `payment_plan_schedule`) or declined.
    pending_instalment_schedule: list[dict] | None = None

    # Full-script mode only (see FULL_SCRIPT_MIGRATION_PLAN.md,
    # bot/full_script_tools.py): the EXACT order_id/order_type/plan_type/
    # total_amount/order_deadline/sale_date params
    # ``preview_instalment_plan`` sent to Engine Room's calculate endpoint,
    # so ``confirm_instalment_plan`` can reuse them verbatim -- Engine Room
    # computes the schedule from these params itself, so any drift between
    # preview and confirm means the client is shown one plan and a
    # different one gets saved. Cleared once confirmed.
    full_script_pending_instalment_params: dict | None = None

    # ── S3: VAT + transaction fee on the final agreed price ─────────────
    # Computed once, at link-issue time, from the agreed net price -- stored
    # so "what am I actually paying?" is answered from the same numbers the
    # client was charged, never recomputed from a percentage that may have
    # been re-configured since.
    vat_amount: float | None = None
    transaction_fee_amount: float | None = None
    gross_amount: float | None = None

    # ── S4: "Discount offer is valid for 24 hours" ──────────────────────
    # When the current standing discount was offered. The validity window
    # itself is CustomerConfig.price_validity_hours (default 24), so the
    # wording and the expiry can never drift apart.
    discount_offered_at: datetime | None = None

    # ── S5: gateway fallback ────────────────────────────────────────────
    # The script sends the DEFAULT gateway's link first and offers the
    # fallback only if the client refuses it or reports a problem -- it
    # never asks which one they want. True once the fallback has been
    # offered, so it is offered once rather than on every complaint.
    payment_fallback_offered: bool = False

    # ── S4 stage 13: no below-break-even state exists, by design ────────
    # There is deliberately NO `pending_below_floor_*` field here. Business
    # policy (which supersedes both the script's stage 13 "accept as last
    # resort" and the BRD's human-in-the-loop approval path): the bot never
    # prices below `break_even` and never hands a budget disagreement to a
    # human -- it holds at the floor and keeps negotiating until the client
    # agrees at `break_even` or above. Since no below-floor price is ever
    # accepted, there is nothing to hold pending approval. Enforced in
    # `support_pipeline._hold_at_break_even` / `_handle_stated_budget` and,
    # for relayed Engine Room offers, in
    # `negotiation_service._enforce_offer_invariant`.

    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
    deleted_at: datetime | None = None
    deleted_by: str | None = None

    @before_event(Insert, Replace, Save)
    def _sync_derived_fields(self) -> None:
        self.is_active = self.status == "ACTIVE"
        self.updated_at = utcnow()
        if not self.tenant_id:
            # Backend's own Conversation model (shared collection, see this
            # module's docstring) filters its /conversations read endpoint by
            # tenant_id -- stamp the one tenant the seeded Engine Room service
            # account belongs to (settings.engine_room_tenant_id) so every
            # conversation this module creates is actually visible there.
            from app.core.config import settings

            self.tenant_id = settings.engine_room_tenant_id or self.tenant_id

    class Settings:
        name = "conversations"
        indexes = [
            IndexModel([("tenant_id", ASCENDING)]),
            IndexModel([("agent_id", ASCENDING), ("client_id", ASCENDING)]),
            IndexModel([("product_id", ASCENDING)]),
            IndexModel([("client_id", ASCENDING)]),
            IndexModel([("order_id", ASCENDING)]),
            IndexModel([("status", ASCENDING)]),
        ]
