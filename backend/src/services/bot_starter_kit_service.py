"""Industry-neutral starting content for a brand-new bot.

Phase A removed the academic defaults a new bot used to inherit — the
13-stage ladder written for one dissertation service, the forty `QB_nn`
scenarios, the DBA/MBA instalment plans. That was correct: a car dealership's
bot should never have negotiated using "the standard your university expects".

But removing them left new tenants with a blank stage ladder, a blank question
bank, and no payment plans, which does not actually deliver "configurable from
the Admin Panel without a developer" — an empty form is not a starting point.
This is the other half of that change: a small, genuinely neutral kit a tenant
can apply in one click and then edit.

Everything here is deliberately generic and deliberately short. It describes
*shapes* — an opening quote, a value round, a concession, a floor — not any
industry's language. Nothing is applied automatically; a tenant asks for it.
"""

import logging
from typing import Any, Optional

from src.models_mongo.instalment_plan_template import (
    Cadence,
    InstalmentPlanTemplate,
    SplitRule,
)
from src.models_mongo.question_bank_scenario import QuestionBankScenario, ScenarioAction
from src.services.negotiation_stage_service import NegotiationStageConfigService
from src.services.product_config_service import ProductConfigService

logger = logging.getLogger(__name__)


# A five-round ladder covering the shape most negotiated sales follow. Price
# points are left unset: they can't be known before the tenant has pricing, and
# a stage with no price point is pure guidance, which is a safe default.
STARTER_STAGES: list[dict[str, Any]] = [
    {
        "name": "Opening quote",
        "template": "Based on what you've described, the price is {current_price}. Shall I go ahead?",
        "kind": "price",
        "price_point": None,
        "can_offer_discount": False,
    },
    {
        "name": "Reinforce value",
        "template": (
            "I understand. Here's what's included at that price — happy to walk "
            "through any part of it in more detail."
        ),
        "kind": "usp",
        "price_point": None,
        "can_offer_discount": False,
    },
    {
        "name": "Payment flexibility",
        "template": "I can split this into instalments if that helps. Would that work for you?",
        "kind": "usp",
        "price_point": None,
        "can_offer_instalment": True,
        "skip_if_urgent": True,
    },
    {
        "name": "Concession",
        "template": "I can bring this down to {current_price}. That's a genuine reduction on our standard rate.",
        "kind": "price",
        "price_point": None,
        "can_offer_discount": True,
    },
    {
        "name": "Ask their budget",
        "template": "What budget are you working with? I'll do what I can to meet it.",
        "kind": "usp",
        "use_client_budget": True,
    },
]


# Six scenarios every business fields, in neutral wording.
STARTER_SCENARIOS: list[dict[str, Any]] = [
    {
        "code": "ORDER_STATUS",
        "name": "Where is my order?",
        "category": "Orders",
        "keywords": ["status", "update", "progress", "where is my order", "any news"],
        "action": ScenarioAction.CRM_READ,
        "action_params": {"read_type": "status"},
        "requires_crm_data": True,
    },
    {
        "code": "DELIVERY_DATE",
        "name": "When will it be ready?",
        "category": "Orders",
        "keywords": ["when will", "delivery date", "how long", "ready by"],
        "action": ScenarioAction.CRM_READ,
        "action_params": {"read_type": "deadline"},
        "requires_crm_data": True,
    },
    {
        "code": "COMPLAINT",
        "name": "Complaint",
        "category": "Service",
        "keywords": ["not happy", "complaint", "poor quality", "disappointed", "unacceptable"],
        "action": ScenarioAction.ESCALATE,
        "action_params": {"reason": "Customer complaint", "priority": "high"},
    },
    {
        "code": "FEEDBACK",
        "name": "Feedback",
        "category": "Service",
        "keywords": ["feedback", "suggestion", "wanted to say"],
        "action": ScenarioAction.LOG_FEEDBACK,
        "action_params": {},
    },
    {
        "code": "PAYMENT_QUERY",
        "name": "Payment question",
        "category": "Payments",
        "keywords": ["invoice", "receipt", "payment", "charged", "refund"],
        "action": ScenarioAction.ESCALATE,
        "action_params": {"reason": "Payment query", "priority": "high"},
    },
    {
        "code": "NEW_ENQUIRY",
        "name": "New enquiry",
        "category": "Sales",
        "keywords": ["how much", "quote", "interested in", "pricing", "can you do"],
        "action": ScenarioAction.CREATE_ORDER,
        "action_params": {"title": "New enquiry from chat"},
    },
]


# Two plans that between them cover most businesses. Neither mentions an
# industry; both are editable.
STARTER_PLANS: list[dict[str, Any]] = [
    {
        "code": "split_50_50",
        "name": "50 / 50",
        "description": "Half up front, half before delivery.",
        "split_rule": SplitRule.PERCENTAGES,
        "percentages": [50.0, 50.0],
        "cadence": Cadence.SPREAD_TO_DEADLINE,
        "first_due_on_sale": True,
        "due_buffer_days": 3,
    },
    {
        "code": "monthly_3",
        "name": "Monthly (up to 3)",
        "description": "Equal monthly payments, first on the day of sale.",
        "split_rule": SplitRule.EQUAL,
        "cadence": Cadence.MONTHLY,
        "max_instalments": 3,
        "first_due_on_sale": True,
    },
]


class BotStarterKitService:
    """Applies neutral starting content to a bot that has none."""

    async def status(self, tenant_id: str, bot_id: Optional[str]) -> dict[str, Any]:
        """What this bot already has, so the Admin Panel can offer the kit only
        where it's useful."""
        product_id = bot_id or ProductConfigService.DEFAULT_PRODUCT_ID
        stages = await NegotiationStageConfigService().get_stages(tenant_id, product_id)
        scenario_count = await QuestionBankScenario.find(
            {"tenant_id": tenant_id, "bot_id": bot_id}
        ).count()
        plan_count = await InstalmentPlanTemplate.find(
            {"tenant_id": tenant_id, "bot_id": bot_id}
        ).count()

        return {
            "has_stages": len(stages) > 0,
            "has_scenarios": scenario_count > 0,
            "has_plans": plan_count > 0,
            "can_apply": not (len(stages) > 0 and scenario_count > 0 and plan_count > 0),
        }

    async def apply(
        self,
        tenant_id: str,
        bot_id: Optional[str],
        *,
        include_stages: bool = True,
        include_scenarios: bool = True,
        include_plans: bool = True,
    ) -> dict[str, Any]:
        """Add starter content, skipping anything the bot already has.

        Never overwrites. A bot with three stages of its own keeps them and gets
        scenarios and plans only — applying the kit can't destroy work.
        """
        product_id = bot_id or ProductConfigService.DEFAULT_PRODUCT_ID
        created = {"stages": 0, "scenarios": 0, "plans": 0}

        if include_stages:
            stage_service = NegotiationStageConfigService()
            existing = await stage_service.get_stages(tenant_id, product_id)
            if existing:
                logger.info("Bot %s already has %d stage(s) — skipping", product_id, len(existing))
            else:
                for stage in STARTER_STAGES:
                    await stage_service.add_stage(
                        tenant_id,
                        product_id,
                        name=stage["name"],
                        template=stage["template"],
                        kind=stage.get("kind", "usp"),
                        price_point=stage.get("price_point"),
                        use_client_budget=stage.get("use_client_budget", False),
                        allow_below_floor=stage.get("allow_below_floor", False),
                        can_offer_discount=stage.get("can_offer_discount", False),
                        can_offer_instalment=stage.get("can_offer_instalment", False),
                        skip_if_urgent=stage.get("skip_if_urgent", False),
                    )
                    created["stages"] += 1

        if include_scenarios:
            existing_codes = {
                s.code
                for s in await QuestionBankScenario.find(
                    {"tenant_id": tenant_id, "bot_id": bot_id}
                ).to_list()
            }
            new_scenarios = [
                QuestionBankScenario(tenant_id=tenant_id, bot_id=bot_id, **spec)
                for spec in STARTER_SCENARIOS
                if spec["code"] not in existing_codes
            ]
            if new_scenarios:
                await QuestionBankScenario.insert_many(new_scenarios)
                created["scenarios"] = len(new_scenarios)

        if include_plans:
            existing_codes = {
                t.code
                for t in await InstalmentPlanTemplate.find(
                    {"tenant_id": tenant_id, "bot_id": bot_id}
                ).to_list()
            }
            new_plans = [
                InstalmentPlanTemplate(tenant_id=tenant_id, bot_id=bot_id, **spec)
                for spec in STARTER_PLANS
                if spec["code"] not in existing_codes
            ]
            if new_plans:
                await InstalmentPlanTemplate.insert_many(new_plans)
                created["plans"] = len(new_plans)

        logger.info("Applied starter kit to %s: %s", product_id, created)
        return created
