"""Beanie counterpart of app.models.question_bank.QuestionBankScenario
(MySQL `question_bank_scenarios` table).

Support Bot Script §4 — trigger -> response -> action mapping, 40 seeded
scenarios per product. Field-for-field port — see DATABASE_SCHEMA.md #23.
Multi-tenant isolation key: `product_id`.

`action_type` is one of five documented values (`crm_read_respond`,
`crm_action_required`, `escalate_to_team_lead`, `trigger_sales_bot`,
`response_only`) but is kept as a plain `str`, not a Pydantic `Literal`/enum —
Beanie/Pydantic validation on write won't catch an out-of-set value by itself,
so `scripts/migrate_mysql_to_mongo.py`'s enum-consistency check flags any row
whose real MySQL value falls outside this set explicitly, rather than
silently accepting or coercing it.
"""

from __future__ import annotations

from pymongo import ASCENDING, IndexModel

from app.mongo.documents.base import TimestampedDocument

ACTION_TYPES = {
    "crm_read_respond",
    "crm_action_required",
    "escalate_to_team_lead",
    "trigger_sales_bot",
    "response_only",
}


class QuestionBankScenario(TimestampedDocument):
    product_id: str
    scenario_number: int | None = None
    category: str | None = None
    trigger_description: str
    bot_response: str
    action_type: str
    order_id_required: bool = True
    confidence_threshold_override: float | None = None
    sort_order: int = 0
    active: bool = True

    class Settings:
        name = "question_bank_scenarios"
        indexes = [IndexModel([("product_id", ASCENDING)])]
