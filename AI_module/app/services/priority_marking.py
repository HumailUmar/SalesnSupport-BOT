"""VIP / priority order marking (Onboarding Guide §17 "VIP / Priority Order
Marking — Phase 1").

Several Question Bank scenarios describe marking an order as priority (e.g.
scenario 15's resubmission offer, scenario 25's missed-submission
escalation) but the seed data's ``action_type`` bucket
(``crm_action_required``/``escalate_to_team_lead``) is too coarse to tell
"mark priority" apart from any other CRM action from structured data alone
(confirmed while planning this phase — no subtype field exists anywhere in
the schema). This module runs as an independent, testable keyword check
rather than trying to infer intent from a generic action_type bucket,
implementing the Onboarding Guide's Phase-1 spec exactly: *"bot adds a
comment to CRM order: 'Marked as Priority — [reason]'... triggers escalation
notification to Team Lead."* A full VIP dashboard/priority queue is
explicitly Phase 2 (out of scope here).
"""

from __future__ import annotations

from app.mongo.documents.conversation import Conversation
from app.services.crm_client import CrmClient
from app.services.escalation_service import trigger_escalation

REASON_PRIORITY_MARKING = "Priority order marking"

DEFAULT_PRIORITY_KEYWORDS = [
    "priority",
    "urgent",
    "urgently",
    "vip",
    "asap",
    "as soon as possible",
    "expedite",
    "rush",
]


def detect_priority_request(text: str, *, keywords: list[str] | None = None) -> str | None:
    """Returns the matched keyword (used as the CRM comment's ``[reason]``), or None."""
    lowered = (text or "").lower()
    for keyword in keywords or DEFAULT_PRIORITY_KEYWORDS:
        if keyword and keyword.lower() in lowered:
            return keyword
    return None


async def mark_priority(
    *,
    conversation: Conversation,
    product_id: str | None,
    order_id: str,
    reason: str,
    crm_client: CrmClient | None = None,
) -> None:
    """Log the priority-marking comment on the order, then escalate to the team lead.

    Both calls can raise ``CrmClientError`` (mutations, per crm_client.py's
    policy) — callers should catch and decide how to degrade, same as every
    other write path in this pipeline.
    """
    client = crm_client or CrmClient()
    await client.add_order_comment(order_id, text=f"Marked as Priority — {reason}")
    await trigger_escalation(
        conversation=conversation,
        product_id=product_id,
        reason=REASON_PRIORITY_MARKING,
        trigger_text=reason,
        crm_client=client,
        # §9 is "add a comment and notify the Team Lead", not a hand-over --
        # the client asked for priority handling, not for a human.
        notify_only=True,
    )
