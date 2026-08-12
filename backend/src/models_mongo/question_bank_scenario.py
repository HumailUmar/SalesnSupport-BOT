"""Tenant-defined support scenario.

Replaces the forty hardcoded `QB_01`…`QB_40` branches in
`QuestionBankService.execute_scenario_action` — a single if/elif chain grouped
into fixed academic categories ("Marks & Outcomes", "Feedback & Revisions") with
a matching hardcoded keyword map ("low marks", "resubmission", "mitigation",
"supervisor keeps", "portal credentials").

The *plumbing* around that chain was always generic: response templates already
lived in Mongo, per scenario, editable per bot. What wasn't generic was the
taxonomy and the branch bodies. So a scenario becomes a record — code, name,
category, keywords, one action, and its parameters — and the forty branches
collapse onto a handful of reusable primitives (see `ScenarioAction`).

A tenant in any industry defines their own scenarios: a clinic's
"reschedule_appointment", a dealership's "trade_in_valuation".
"""

from enum import Enum
from typing import Any

from beanie import Indexed
from pydantic import Field
from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument


class ScenarioAction(str, Enum):
    """The reusable things a scenario can do.

    These are exactly the primitives the forty bespoke handlers were already
    built out of — they were just keyed to literal scenario codes instead of
    being selectable. `_handle_crm_read`, `_handle_escalation`,
    `_handle_no_action` and friends map onto these one-for-one.
    """

    #: Read something about the order from CRM. `action_params.read_type`
    #: names which read (status, deadline, submission, grades, ...).
    CRM_READ = "crm_read"
    #: Write a note/comment back to the order in CRM.
    CRM_WRITE = "crm_write"
    #: Hand the conversation to a human. `action_params.reason` and
    #: `action_params.priority` describe why and how urgently.
    ESCALATE = "escalate"
    #: Record client feedback against the order.
    LOG_FEEDBACK = "log_feedback"
    #: Start a new order/opportunity from this conversation.
    CREATE_ORDER = "create_order"
    #: Notify the internal team without escalating the conversation itself.
    NOTIFY_TEAM = "notify_team"
    #: Answer from the template alone — no system side effect. This is what
    #: most scenarios actually are.
    REPLY_ONLY = "reply_only"


class QuestionBankScenario(MongoBaseDocument):
    """One tenant-defined support scenario."""

    tenant_id: Indexed(str)  # type: ignore[valid-type]
    # Null means the tenant's original/default bot, matching the convention used
    # by every other bot-scoped collection here.
    bot_id: Indexed(str) | None = None  # type: ignore[valid-type]

    # Tenant's own identifier for the scenario. Unique per tenant+bot. The
    # legacy `QB_nn` codes remain perfectly valid values — the seed script
    # carries them across verbatim — they're just no longer special to the code.
    code: Indexed(str)  # type: ignore[valid-type]

    name: str
    # Free text. Was a fixed set of academic groupings; now whatever the tenant
    # wants to organise by, or nothing.
    category: str | None = None

    # Phrases that route a client message to this scenario. Replaces the
    # hardcoded INTENT_KEYWORDS map.
    keywords: list[str] = Field(default_factory=list)

    action: ScenarioAction = ScenarioAction.REPLY_ONLY
    # Arguments for the action — e.g. {"read_type": "status"} for CRM_READ, or
    # {"reason": "Charge disputed", "priority": "urgent"} for ESCALATE.
    action_params: dict[str, Any] = Field(default_factory=dict)

    # What the bot says. Supports the same placeholder substitution the legacy
    # templates did.
    response_template: str | None = None
    # Whether the template needs CRM data merged in before sending.
    requires_crm_data: bool = False

    is_active: bool | None = True

    class Settings:
        # NOT "question_bank_scenarios" — that name is already taken by a
        # legacy collection (120 live rows across three products, seeded
        # 2026-07-14) with an entirely different schema: product_id,
        # scenario_number, trigger_description, bot_response. Nothing in this
        # repo reads it any more, but squatting on the name made Beanie try to
        # build this unique index over those rows, which failed on startup with
        # a duplicate-key error — every one of them is null under this schema.
        name = "tenant_support_scenarios"
        indexes = [
            IndexModel(
                ["tenant_id", "bot_id", "code"],
                name="unique_tenant_bot_scenario_code",
                unique=True,
            ),
        ]

    def matches(self, text: str) -> int:
        """How strongly this scenario matches a client message.

        Returns the number of matching keywords — the caller picks the highest
        scorer. Same scoring the hardcoded router used; the keywords just come
        from the tenant now.
        """
        if not text or not self.keywords:
            return 0
        lowered = text.lower()
        return sum(1 for keyword in self.keywords if keyword.lower() in lowered)
