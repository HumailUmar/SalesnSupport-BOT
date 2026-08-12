"""Generic sales-workflow dependency invalidation.

The sales funnel is a chain of client decisions where each one is built on
top of the ones before it (task -> deadline -> quote -> negotiation -> final
price -> gateway/plan -> schedule -> payment link). Every reset site in
``support_pipeline.py`` used to clear its own hand-maintained subset of
``Conversation`` fields, and each site missed different downstream ones:
a deadline change kept the old payment link and instalment-plan id, a
reopened objection at the link-issued stage kept the link and schedule, and
a full->instalment plan switch could leave the full-amount link stored --
which the LLM state block then happily re-served, so a client who had
switched to instalments paid the stale full-amount link (the live
transcript this module closes).

This module is the single authority on "when decision X changes, what
becomes invalid". It is configuration-driven: ``WORKFLOW_GRAPH`` declares
which decision feeds which, ``NODE_FIELDS`` declares which ``Conversation``
fields carry each decision's state/artifacts. Call sites only ever say
*which decision changed* (``invalidate_downstream(conversation,
"payment_plan")``); the graph decides what gets cleared. Adding a new
dependent field means adding it to its node here -- no call-site changes,
no new hand-maintained reset lists.

Deliberately NOT nodes in this graph (each for a stated reason -- do not
"complete" the graph with them):

- ``payment_confirmed_at`` / ``order_id`` / ``confirmed_order_snapshot``:
  settled real-world facts, not revocable decisions -- clearing them cannot
  un-pay a payment, and the duplicate-webhook idempotency guard in
  ``api/engine_room_bridge.py`` depends on them surviving.
- ``preferred_payment_method`` / ``preferred_payment_plan``: early-stated
  *preferences*, which survive re-quotes by design (a client's gateway
  preference doesn't change because the task/price did) -- see their field
  comment in ``mongo/documents/conversation.py``.
- ``client_region`` / ``client_university`` / ``client_facts``: facts about
  the client, not workflow decisions. Same for the whole DSS Script S1/S2
  intake set (``client_type``, ``referral_source``, ``client_degree``,
  ``client_nationality``, ``uoe_programme_level``, ``portal_credentials_ref``)
  -- a client's university does not stop being their university because the
  task changed, and re-asking for it would violate S2's "never asks for the
  same information twice". A *correction* to one of these still invalidates
  the quote, but through ``_quote_is_valid``'s ``last_quoted_region`` /
  ``last_quoted_university`` cache-key comparison, not through this graph.
- ``sales_reask_count`` / ``task_clarification_asked`` /
  ``client_type_asked`` / ``intake_fields_asked`` /
  ``portal_retrieval_offered``: question-ladder counters and
  asked-once latches with their own reset sites.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from loguru import logger

if TYPE_CHECKING:  # duck-typed at runtime so pure unit tests need no Mongo
    from app.mongo.documents.conversation import Conversation


# Decision node -> the decisions directly derived from it. A DAG, not a
# straight chain: gateway and plan are siblings both derived from the
# negotiated outcome (switching gateway keeps the chosen plan -- existing
# business rule), and both feed the schedule and the link. ``task`` and
# ``deadline`` are likewise siblings feeding the quote: a new task does NOT
# discard a confirmed deadline (existing behaviour -- clients change the
# task far more often than the date, and the S2 gate re-asks if it is
# genuinely unknown).
WORKFLOW_GRAPH: dict[str, tuple[str, ...]] = {
    "task": ("quote", "order_type"),
    "deadline": ("quote",),
    # DSS Script S11/S12: WHAT KIND of order this is (DBA thesis / MBA
    # dissertation / single assignment / module bundle / semester package)
    # decides which instalment rules are even legal -- an MBA has no
    # chapter-wise option, a single assignment is capped at a 50/50 split.
    # So it is derived from the task and it feeds the plan: change the task
    # and a chapter-wise DBA schedule must not survive onto an essay.
    "order_type": ("payment_plan",),
    "quote": ("negotiation",),
    "negotiation": ("payment_method", "payment_plan"),
    "payment_method": ("payment_schedule", "payment_link"),
    "payment_plan": ("payment_schedule", "payment_link"),
    "payment_schedule": ("payment_link",),
    "payment_link": (),
}

# Which Conversation fields carry each decision's state/artifacts.
NODE_FIELDS: dict[str, tuple[str, ...]] = {
    "task": ("pending_order_task",),
    "deadline": ("confirmed_deadline", "confirmed_deadline_iso"),
    # S12 whole-module orders: which module the bundle covers and how many
    # assignments it spans. Both are properties of the ordered work, so they
    # ride with the order type rather than the quote -- a re-quote of the
    # same module must not forget it is a module.
    "order_type": ("order_type", "module_name", "module_assignment_count"),
    # last_quoted_region/university are the quote-cache keys -- a quote is
    # only as valid as the (region, university) it was priced for, so they
    # live and die with it. (A client correcting their university therefore
    # invalidates the quote through `_quote_is_valid`'s key comparison, which
    # is why `client_university` itself is deliberately not a node here.)
    "quote": (
        "last_quoted_price",
        "last_quoted_at",
        "last_quoted_region",
        "last_quoted_university",
        "last_quoted_degree",
    ),
    "negotiation": (
        "negotiation_stage",
        "negotiated_price",
        "lowest_offered_price",
        # S4 "Discount offer is valid for 24 hours" -- the clock belongs to
        # the offer that started it. A new quote version restarts it; there
        # is no such thing as a discount surviving the price it discounted.
        "discount_offered_at",
    ),
    # S5: whether the FALLBACK gateway has already been offered is part of
    # the gateway decision -- re-opening it re-arms the fallback offer.
    "payment_method": ("payment_method", "payment_fallback_offered"),
    # S11: month-wise vs chapter-wise is a property of the chosen plan.
    "payment_plan": ("payment_plan", "instalment_schedule_kind"),
    "payment_schedule": (
        "payment_plan_schedule",
        "payment_plan_instalment_count",
        "instalment_plan_id",
        # S11's proposed-but-unconfirmed schedule belongs to the same
        # decision: a re-quote or plan change must not leave an old proposal
        # standing, or the client's next "yes" would confirm dates and
        # amounts computed for a price that no longer applies.
        "pending_instalment_schedule",
    ),
    # S3: VAT / fee / gross are computed at link-issue time off the agreed
    # net price, so they are artifacts OF the link -- regenerate the link and
    # they must be recomputed, never carried over.
    "payment_link": (
        "payment_link",
        "payment_link_amount",
        "payment_link_issued_at",
        "vat_amount",
        "transaction_fee_amount",
        "gross_amount",
    ),
}

# Reset value per field; anything not listed resets to None.
FIELD_RESET_VALUES: dict[str, Any] = {
    "negotiation_stage": 1,
    "payment_fallback_offered": False,
    # Ladder latches, reset only by `start_new_order_cycle` below (the graph
    # itself deliberately leaves them alone -- see the module docstring).
    "order_length_declined": False,
    "pending_length_question": False,
    "pending_task_description": False,
    "task_clarification_asked": False,
    "sales_reask_count": 0,
    # Non-optional booleans: resetting one of these to None is a Pydantic
    # validation error on the next save, which took the whole turn out with a
    # 500 (three of them at once, live).
    "human_review_required": False,
    "dba_deadline_via_portal": False,
    "pending_portal_for_deadline": False,
}

# ── A SECOND order in the same conversation ──────────────────────────────
#
# The fields above describe ONE order. A client whose first order is paid and
# in production routinely comes back with another ("I have one new task"), and
# every field that made the first sale work now describes the wrong order: the
# funnel reads `payment_confirmed_at` and thinks this sale is already paid,
# `pending_order_task` prices the previous assignment, and the old deadline is
# somebody else's date.
#
# This is the one transition allowed to clear the settled facts the module
# docstring protects, and only because the finished order has been archived
# onto `Conversation.completed_orders` first -- the conversation still knows
# about it, the webhook idempotency guard has nothing left to be idempotent
# about (that payment is done and its order exists in the CRM), and the next
# payment must be able to confirm.
SETTLED_ORDER_FIELDS: tuple[str, ...] = (
    "payment_confirmed_at",
    "payment_id",
    "order_id",
    "confirmed_order_snapshot",
    # The webhook's duplicate guard dedupes on the instalment number, so the
    # first order's "1" made the SECOND order's payment look like a duplicate
    # and it could never be confirmed -- verified live: the second sale's
    # webhook returned `already_confirmed` and created no order. The numbers
    # belong to the order that has just been archived.
    #
    # The window this opens is narrow and deliberate: a genuinely duplicate
    # webhook for the OLD payment arriving after a new cycle has started would
    # no longer be deduped. Duplicates fire milliseconds apart (the guard's own
    # comment records 3ms), while "I have one new task" arrives minutes or days
    # later -- and the alternative, refusing to clear it, means a returning
    # client can never pay again.
    "confirmed_instalment_numbers",
    # Set after payment so an operator checks the client's portal for the
    # deadline of THAT order (DBA flow). Carrying it into the next order would
    # flag work nobody asked to review.
    "human_review_required",
    "dba_deadline_via_portal",
    "pending_portal_for_deadline",
    "portal_link",
)

# Per-order state that is not a workflow node: the length is a pricing input
# for THIS task, and the rest are question latches that must re-arm so the
# new task's ladder asks its questions.
_NEW_CYCLE_EXTRA_FIELDS: tuple[str, ...] = (
    "order_length",
    "order_length_declined",
    "pending_length_question",
    "pending_task_description",
    "task_clarification_asked",
    "sales_reask_count",
    "pending_deadline_clarification",
    "document_stated_budget",
    "pending_new_task_text",
    "pending_cancel_choice",
)


def start_new_order_cycle(conversation: "Conversation") -> list[str]:
    """Clear a FINISHED order so the same conversation can sell another.

    Everything from the task and the deadline downwards, plus the settled
    facts of the completed order (see ``SETTLED_ORDER_FIELDS``). The client's
    own facts are untouched -- name, university, degree, nationality, referral,
    region and ``client_type`` all still describe the same person, and S2's
    "never ask for the same information twice" applies across orders as much
    as within one.

    **Archive the finished order before calling this** (see
    ``support_pipeline._archive_completed_order``): it is the last moment the
    conversation can still see it.
    """
    cleared = invalidate_downstream(conversation, "task", include_self=True)
    # The deadline is a sibling of the task in the graph, so a *task change*
    # deliberately keeps it. A new ORDER is different: the previous order's due
    # date is not this one's, and pricing reads urgency off it.
    cleared += invalidate_downstream(conversation, "deadline", include_self=True)
    for field in SETTLED_ORDER_FIELDS + _NEW_CYCLE_EXTRA_FIELDS:
        reset = FIELD_RESET_VALUES.get(field)
        if getattr(conversation, field, reset) != reset:
            setattr(conversation, field, reset)
            cleared.append(field)
    logger.info(
        "sales_new_order_cycle conversation_id={} cleared={}",
        getattr(conversation, "id", None), cleared,
    )
    return cleared


def downstream_nodes(changed: str, *, include_self: bool = False) -> tuple[str, ...]:
    """Every node reachable from ``changed`` (strictly downstream unless
    ``include_self``), in ``NODE_FIELDS`` declaration order so the result --
    and therefore every log line built from it -- is deterministic."""
    if changed not in WORKFLOW_GRAPH:
        raise KeyError(f"unknown workflow node: {changed!r}")
    reached: set[str] = {changed} if include_self else set()
    frontier = [changed]
    while frontier:
        for child in WORKFLOW_GRAPH[frontier.pop()]:
            if child not in reached:
                reached.add(child)
                frontier.append(child)
    return tuple(node for node in NODE_FIELDS if node in reached)


def downstream_fields(changed: str, *, include_self: bool = False) -> tuple[str, ...]:
    """The concrete ``Conversation`` field names behind
    ``downstream_nodes(changed)``."""
    return tuple(
        field
        for node in downstream_nodes(changed, include_self=include_self)
        for field in NODE_FIELDS[node]
    )


def invalidate_downstream(
    conversation: "Conversation", changed: str, *, include_self: bool = False
) -> list[str]:
    """Reset every field derived from the ``changed`` decision to its
    default, so no stale artifact (old quote, old negotiated price, old
    schedule, old payment link) can survive an upstream change and leak
    into a later reply or a later backend request.

    Only fields actually holding a non-default value are touched; returns
    their names (empty list == nothing was stale, call was a no-op). One
    ``sales_state_invalidated`` log line whenever anything was discarded,
    so every wipe of agreed state leaves a trail.
    """
    cleared: list[str] = []
    for field in downstream_fields(changed, include_self=include_self):
        reset = FIELD_RESET_VALUES.get(field)
        if getattr(conversation, field) != reset:
            setattr(conversation, field, reset)
            cleared.append(field)
    if cleared:
        logger.info(
            "sales_state_invalidated conversation_id={} changed_node={} include_self={} cleared={}",
            getattr(conversation, "id", None),
            changed,
            include_self,
            cleared,
        )
    return cleared
