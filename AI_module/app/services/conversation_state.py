"""Structured conversation-state surfacing for the LLM fallback path.

Every scripted branch in ``support_pipeline.py`` is already fully
state-aware: it reads the ``Conversation`` document's own fields (task,
deadline, quote, negotiation stage, payment method/plan, order, escalation)
before deciding anything, and relays a verbatim reply. The **LLM fallback
path** -- reached when ``support_pipeline.route_message`` returns ``None``
(general sales/support chat: greeting, pitching, answering an open question)
or after a ``defer_to_llm`` result -- is the one place that historically saw
*only* the persona prompt, the rolling summary, and the last-N raw messages,
never the structured state that lives on the conversation row itself. That
let the LLM re-ask for a task/deadline the client already gave, forget a
quote/negotiation had already happened, or invent a backend value it had no
way to know.

This module closes that gap **read-only**: it renders the facts already
stored on the ``Conversation`` document into a compact, human-readable
system-context block that ``bot/engine.py`` injects on the LLM path -- the
same mechanism Phase 3 already uses to inject the rolling summary and the
session-timeout note, and that ``support_pipeline``'s ``defer_to_llm`` uses
for its own per-turn note. It adds **no new business rules, no new
detectors, and no hardcoded scenarios**: every value comes from a field
some existing pipeline branch already wrote. When nothing concrete is known
yet (a brand-new or purely-general conversation), it returns ``""`` so the
LLM path stays byte-for-byte identical to before.

Deliberately does NOT mutate the conversation, call the CRM, or make any
routing decision -- those all remain the deterministic pipeline's job. This
is purely "let the LLM see the state the pipeline already tracks" so a
generated reply is grounded in the complete conversation, not just the last
message.
"""

from __future__ import annotations

from typing import Any

from app.services import negotiation_service, sales_intake


def extract_known_facts(conversation: Any) -> dict[str, Any]:
    """Return the established facts already stored on ``conversation``, as a
    plain dict, omitting anything not yet known.

    Reads only existing ``Conversation`` fields (see
    ``app/mongo/documents/conversation.py``) -- ``negotiated_price``/
    ``last_quoted_price`` are read through ``negotiation_service.
    effective_total`` (the single shared "what is actually owed right now"
    helper) rather than recomputed here, so this can never disagree with
    what the payment link / CRM order actually charge.
    """
    facts: dict[str, Any] = {}

    mode = getattr(conversation, "mode", None)
    if mode:
        facts["mode"] = mode

    # DSS Script S1/S2: who this client is and what was collected before
    # pricing. Surfaced so the LLM can neither re-ask for something already
    # on file ("never asks for the same information twice") nor invent a
    # university/degree the client never stated.
    client_type = getattr(conversation, "client_type", None)
    if client_type:
        facts["client_type"] = client_type
    intake = sales_intake.known_facts_summary(conversation)
    if intake:
        facts["intake"] = intake
    pending_intake = getattr(conversation, "pending_intake_field", None)
    if pending_intake:
        facts["awaiting_intake_field"] = pending_intake

    # Full-script mode's generic client profile store
    # (``Conversation.client_attributes`` -- see that field's own comment).
    # Unlike ``intake`` above (named columns fixed to this pipeline's
    # original academic domain), this can hold literally any key a
    # business's own Full Script asks its bot to collect, so it is surfaced
    # verbatim rather than through any named-field rendering.
    attributes = getattr(conversation, "client_attributes", None)
    if isinstance(attributes, dict) and attributes:
        facts["client_attributes"] = {str(k): str(v) for k, v in attributes.items() if v}

    task = getattr(conversation, "pending_order_task", None)
    if task:
        facts["task"] = task

    deadline = getattr(conversation, "confirmed_deadline", None)
    if deadline:
        facts["deadline"] = deadline
        iso = getattr(conversation, "confirmed_deadline_iso", None)
        if iso:
            facts["deadline_iso"] = iso
    elif getattr(conversation, "pending_deadline_clarification", None):
        facts["awaiting_deadline_answer"] = True

    if getattr(conversation, "last_quoted_price", None) is not None:
        try:
            facts["quoted_total"] = negotiation_service.effective_total(conversation)
            # Carried so every rendered amount below uses the currency Engine
            # Room actually quoted in (normally AED) instead of a hardcoded
            # "$" -- otherwise the LLM path can restate an AED figure in
            # dollars while every scripted reply says AED.
            currency = negotiation_service.quote_currency(conversation)
            if currency:
                facts["currency"] = currency
        except Exception:
            # Never let a malformed cached quote break reply generation --
            # the LLM simply won't be told a price, same as before this module.
            pass
        negotiated = getattr(conversation, "negotiated_price", None)
        if negotiated is not None:
            facts["negotiated_price"] = negotiated

    stage = getattr(conversation, "negotiation_stage", 1) or 1
    if stage > 1:
        facts["negotiation_stage"] = stage

    payment_method = getattr(conversation, "payment_method", None)
    if payment_method in ("stripe", "meezan"):
        facts["payment_method"] = payment_method
    elif payment_method == "pending":
        facts["awaiting_payment_method"] = True

    payment_plan = getattr(conversation, "payment_plan", None)
    if payment_plan in ("full", "instalment"):
        facts["payment_plan"] = payment_plan
    elif payment_plan == "pending":
        facts["awaiting_payment_plan"] = True

    if getattr(conversation, "payment_confirmed_at", None) is not None:
        facts["payment_confirmed"] = True

    # The actual issued payment link. Surfaced so a turn that mentions it is
    # repeating a stored value instead of inventing one -- the LLM used to be
    # told to "remind them the payment link is still valid" with no access to
    # the URL, and fabricated both a link and an amount.
    payment_link = getattr(conversation, "payment_link", None)
    if payment_link:
        facts["payment_link"] = payment_link
        link_amount = getattr(conversation, "payment_link_amount", None)
        if link_amount is not None:
            facts["payment_link_amount"] = float(link_amount)

    # "Answer future questions early": a gateway/plan the client volunteered
    # before the payment stage. Only surface a preference the live payment
    # stage hasn't already consumed into payment_method/payment_plan (avoid
    # saying it twice once it's the actual chosen value).
    if "payment_method" not in facts and not facts.get("awaiting_payment_method"):
        pref_method = getattr(conversation, "preferred_payment_method", None)
        if pref_method in ("stripe", "meezan"):
            facts["preferred_payment_method"] = pref_method
    if "payment_plan" not in facts and not facts.get("awaiting_payment_plan"):
        pref_plan = getattr(conversation, "preferred_payment_plan", None)
        if pref_plan in ("full", "instalment"):
            facts["preferred_payment_plan"] = pref_plan

    order_id = getattr(conversation, "order_id", None)
    if order_id:
        facts["order_id"] = order_id
        snapshot = getattr(conversation, "confirmed_order_snapshot", None)
        if isinstance(snapshot, dict):
            # The whole snapshot, not just the status. A returning client
            # asking "what is my assignment?" or "when is it due?" was getting
            # a reply composed by a model that had been told an order id and
            # nothing else -- so it either dodged or invented. These are facts
            # the record already holds; withholding them from the prompt is
            # what forces the model to improvise.
            if snapshot.get("status"):
                facts["order_status"] = str(snapshot["status"])
            if snapshot.get("task"):
                facts["order_task"] = str(snapshot["task"])
            for key in ("revised_deadline_date", "deadline_date", "deadline"):
                if snapshot.get(key):
                    facts["order_deadline"] = str(snapshot[key])
                    break
            if snapshot.get("price") not in (None, ""):
                facts["order_price"] = str(snapshot["price"])

    # Earlier orders sold in THIS conversation (`support_pipeline.
    # _archive_completed_order`, called from `order_fulfillment_service` at
    # each order's own payment confirmation -- shared by both pipelines,
    # not support_pipeline-only). Only the ones that are NOT the currently
    # pinned order: a client asking "what about my first order?" after a
    # second sale had nowhere for that answer to come from -- the state
    # block only ever surfaced the single current `order_id`/snapshot above,
    # so the model (full-script mode has no separate order-history tool)
    # had to say it had no record of anything earlier, even though the data
    # was sitting right there in `completed_orders`.
    completed = getattr(conversation, "completed_orders", None)
    current_order_id = str(order_id) if order_id else ""
    if isinstance(completed, list):
        earlier = [
            entry for entry in completed
            if isinstance(entry, dict) and str(entry.get("order_id") or "") != current_order_id
        ]
        if earlier:
            facts["completed_orders"] = earlier

    if getattr(conversation, "crm_client_id", None):
        facts["known_client"] = True

    # Softer, free-form facts captured on the LLM path by
    # ``client_facts_service`` (name, location, institution, contact/language
    # preference, remember-this instructions...). Stored as a flat
    # {key: value} map; surfaced verbatim so the LLM stops re-asking for them.
    soft = getattr(conversation, "client_facts", None)
    if isinstance(soft, dict) and soft:
        facts["client_facts"] = {str(k): str(v) for k, v in soft.items()}

    return facts


# Header + closing directive are per-turn system *context* (the same shape as
# the rolling-summary/session-timeout notes the engine already injects), not a
# change to the configured persona/system prompt or any scripted reply wording.
_STATE_HEADER = "[Conversation state so far — established facts, do NOT ask the client to repeat any of these]"
_STATE_DIRECTIVE = (
    "Base your reply on the whole conversation and the facts above, not just the client's "
    "last message. Never ask again for anything already listed here. Never invent or state a "
    "price, deadline, order status, payment status, or any other backend detail that is not "
    "shown above — if you genuinely don't have it, say you'll check rather than guessing."
)


def _render_lines(facts: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    if facts.get("mode"):
        lines.append(f"- Current mode: {facts['mode']}")
    if facts.get("client_type"):
        lines.append(
            f"- Client type: {facts['client_type']}"
            + (" (a returning client -- do not ask them to introduce themselves again)"
               if facts["client_type"] == "recurring" else "")
        )
    if facts.get("intake"):
        lines.append(
            f"- Client details already collected ({facts['intake']}) -- "
            "never ask for any of these again"
        )
    if facts.get("awaiting_intake_field"):
        lines.append(
            f"- Still waiting on the client's {facts['awaiting_intake_field'].replace('_', ' ')} "
            "(it has already been asked for -- don't re-ask it a different way)"
        )
    if facts.get("client_attributes"):
        rendered = "; ".join(f"{k}: {v}" for k, v in facts["client_attributes"].items())
        lines.append(
            f"- Other client details already recorded ({rendered}) -- "
            "never ask for any of these again"
        )
    if facts.get("task"):
        lines.append(f'- Task/topic already provided: "{facts["task"]}"')
    if facts.get("deadline"):
        iso = facts.get("deadline_iso")
        canonical = f" (i.e. {iso})" if iso and iso != facts["deadline"] else ""
        lines.append(f'- Deadline already provided: "{facts["deadline"]}"{canonical}')
    elif facts.get("awaiting_deadline_answer"):
        lines.append("- A deadline has already been asked for and is still awaited (don't re-ask a different way)")
    if "quoted_total" in facts:
        quoted = negotiation_service.format_money(facts["quoted_total"], facts.get("currency"))
        if "negotiated_price" in facts:
            lines.append(
                f"- Price already quoted and negotiated to: {quoted} "
                f"(do not re-quote or change this number)"
            )
        else:
            lines.append(
                f"- Price already quoted: {quoted} "
                f"(do not re-quote or change this number)"
            )
    if facts.get("negotiation_stage"):
        lines.append(f"- Price negotiation is in progress (stage {facts['negotiation_stage']})")
    if facts.get("payment_method"):
        lines.append(
            f"- Payment gateway already chosen: "
            f"{negotiation_service.payment_method_label(facts['payment_method'])}"
        )
    elif facts.get("awaiting_payment_method"):
        lines.append(
            f"- The client was already asked which payment gateway "
            f"({negotiation_service.PAYMENT_METHOD_CHOICE_TEXT}) and it's still awaited"
        )
    if facts.get("payment_plan"):
        # "Already chosen" was read as "settled" once, live, and cost a sale:
        # the client had a full-payment link on file, asked to switch to
        # instalments, and was told they had "previously selected full
        # payment" with the stale link repeated. Nothing about an UNPAID
        # plan is final -- a client may switch either way right up until the
        # payment actually confirms.
        _provisional = (
            ""
            if facts.get("payment_confirmed")
            else " (provisional -- nothing is paid yet, so the client may still switch "
            "between full payment and an instalment plan; if they ask to, follow the "
            "new choice rather than repeating this one back at them)"
        )
        lines.append(f"- Payment plan already chosen: {facts['payment_plan']}{_provisional}")
    elif facts.get("awaiting_payment_plan"):
        lines.append("- The client was already asked full-vs-instalment and it's still awaited")
    if facts.get("payment_confirmed"):
        lines.append("- Payment has already been confirmed for this order")
    if facts.get("payment_link"):
        amount = facts.get("payment_link_amount")
        amount_note = (
            f" for {negotiation_service.format_money(amount, facts.get('currency'))}"
            if amount is not None
            else ""
        )
        lines.append(
            f"- A payment link has already been sent{amount_note}: {facts['payment_link']} "
            f"(if you refer to it, repeat this EXACT link and amount -- never generate "
            f"a different link, a different amount, or a placeholder)"
        )
        if not facts.get("payment_confirmed"):
            lines.append(
                "  That link is UNPAID and therefore not binding: if the client now "
                "asks for a different payment plan, a plan change supersedes it -- "
                "preview the new plan and issue the link the plan tool returns, "
                "instead of re-sending the link above"
            )
    if facts.get("preferred_payment_method"):
        lines.append(
            f"- Client already indicated a preferred payment gateway: "
            f"{negotiation_service.payment_method_label(facts['preferred_payment_method'])} "
            f"(don't re-ask when the payment stage arrives)"
        )
    if facts.get("preferred_payment_plan"):
        lines.append(
            f"- Client already indicated a preferred payment plan: "
            f"{facts['preferred_payment_plan']} (don't re-ask when the payment stage arrives)"
        )
    if facts.get("order_id"):
        status = f" (status: {facts['order_status']})" if facts.get("order_status") else ""
        lines.append(f"- Order on file: {facts['order_id']}{status}")
        if facts.get("order_task"):
            lines.append(f"- That order is for: {facts['order_task']}")
        if facts.get("order_deadline"):
            lines.append(
                f"- That order's delivery date: {facts['order_deadline']} "
                "(state this exactly if asked; never estimate a different one)"
            )
        if facts.get("order_price"):
            lines.append(f"- That order's agreed total: {facts['order_price']}")
    if facts.get("completed_orders"):
        earlier = facts["completed_orders"]
        lines.append(
            f"- {len(earlier)} other order(s) already sold earlier in this conversation "
            "(distinct from the current order on file above -- state these exact details "
            "if the client asks about a previous/first/earlier order):"
        )
        for entry in earlier:
            oid = entry.get("order_id") or "unknown"
            task = entry.get("task") or "Order"
            amount = entry.get("amount")
            amount_text = (
                negotiation_service.format_money(amount, entry.get("currency"))
                if amount is not None else "amount unknown"
            )
            deadline = entry.get("deadline") or entry.get("deadline_iso") or "unknown"
            lines.append(f"  - Order {oid}: {task}, {amount_text}, due {deadline}")
    if facts.get("known_client"):
        lines.append("- This is a known client already in the CRM (don't ask for details already on record)")
    soft = facts.get("client_facts")
    if isinstance(soft, dict) and soft:
        for key, value in soft.items():
            label = key.replace("_", " ")
            lines.append(f"- Client {label}: {value}")
    return lines


def build_state_context(conversation: Any) -> str:
    """Render the established-facts block for the LLM prompt, or ``""`` when
    nothing concrete is known yet.

    ``mode`` alone is deliberately NOT enough to emit a block -- a
    brand-new conversation whose only "fact" is that mode detection tagged
    it ``sales`` this turn has nothing the LLM needs reminding of, and
    emitting a near-empty block there would change the prompt for every
    first-turn general chat. The block is only produced once at least one
    substantive fact (task, deadline, quote, negotiation, payment, or order)
    exists -- exactly the situations where the LLM could otherwise re-ask or
    hallucinate.
    """
    facts = extract_known_facts(conversation)
    substantive = any(
        key in facts
        for key in (
            "intake",
            "client_type",
            "awaiting_intake_field",
            "client_attributes",
            "task",
            "deadline",
            "awaiting_deadline_answer",
            "quoted_total",
            "negotiation_stage",
            "payment_method",
            "awaiting_payment_method",
            "payment_plan",
            "awaiting_payment_plan",
            "payment_confirmed",
            "payment_link",
            "order_id",
            "completed_orders",
            "client_facts",
            "preferred_payment_method",
            "preferred_payment_plan",
        )
    )
    if not substantive:
        return ""
    lines = _render_lines(facts)
    if not lines:
        return ""
    return _STATE_HEADER + "\n" + "\n".join(lines) + "\n\n" + _STATE_DIRECTIVE
