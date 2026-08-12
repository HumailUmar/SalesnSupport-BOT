"""Seed: turn the forty hardcoded QB scenarios into tenant-owned records.

Phase D of the generic-SaaS refactor. `QuestionBankService` hardcoded forty
`QB_01`…`QB_40` branches plus an `INTENT_KEYWORDS` map, both in the vocabulary
of one academic-writing business. This projects them into
`tenant_support_scenarios` rows for a given tenant, after which that tenant can
rename, reword, re-key, or delete any of them from the Admin Panel — and the
code no longer needs to know they exist.

Keywords are lifted verbatim from `QuestionBankService.INTENT_KEYWORDS`, so
routing behaviour is unchanged at the moment of migration. The `QB_nn` codes are
kept as-is too: any external caller (the Bot Engine) that already sends them
keeps working.

Non-destructive: `QuestionBankService` is untouched and still handles any code
that has no record. Idempotent: an existing scenario with the same code is
skipped, never overwritten, so an admin's edits survive a re-run.

Usage:
    python -m scripts.seed_question_bank_scenarios --tenant-id <id> [--bot-id <id>]
    python -m scripts.seed_question_bank_scenarios --tenant-id <id> --apply
"""

import argparse
import asyncio
import logging
import sys

from src.core.mongodb import close_mongo_db, init_mongo_db
from src.models_mongo.question_bank_scenario import QuestionBankScenario, ScenarioAction
from src.services.question_bank_service import QuestionBankService

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger("seed")


# How each legacy QB code maps onto (action, action_params, name, category).
# Derived by reading what each branch of `execute_scenario_action` actually did
# — the forty bespoke handlers were already built from these few operations.
_ESCALATE = ScenarioAction.ESCALATE
_READ = ScenarioAction.CRM_READ
_REPLY = ScenarioAction.REPLY_ONLY
_NOTIFY = ScenarioAction.NOTIFY_TEAM
_FEEDBACK = ScenarioAction.LOG_FEEDBACK
_NEW_ORDER = ScenarioAction.CREATE_ORDER

SCENARIOS: dict[str, tuple] = {
    # code: (name, category, action, action_params)
    "QB_01": ("Work progress update", "Order & Delivery", _READ, {"read_type": "status"}),
    "QB_02": ("Final file / delivery time", "Order & Delivery", _READ, {"read_type": "status"}),
    "QB_03": ("Submission status", "Order & Delivery", _READ, {"read_type": "submission"}),
    "QB_04": ("Delivery delay", "Order & Delivery", _READ, {"read_type": "deadline"}),
    "QB_05": ("Early delivery request", "Order & Delivery", _NOTIFY,
              {"title": "Early delivery requested", "priority": "normal"}),
    "QB_06": ("Send files by email", "Order & Delivery", _NOTIFY,
              {"notification_type": "file_share", "title": "Client asked for files by email"}),
    "QB_07": ("Post-submission process", "Order & Delivery", _REPLY, {}),
    "QB_08": ("Client feedback shared", "Feedback & Revisions", _FEEDBACK, {}),
    "QB_09": ("Quality complaint", "Feedback & Revisions", _ESCALATE,
              {"reason": "Quality complaint", "priority": "high"}),
    "QB_10": ("Revision not addressed", "Feedback & Revisions", _ESCALATE,
              {"reason": "Revision not incorporated", "priority": "high"}),
    "QB_11": ("Multiple revision cycles", "Feedback & Revisions", _REPLY, {}),
    "QB_12": ("Marks / results enquiry", "Marks & Outcomes", _READ, {"read_type": "grades"}),
    "QB_13": ("Low marks reported", "Marks & Outcomes", _READ, {"read_type": "grades"}),
    "QB_14": ("Failed result reported", "Marks & Outcomes", _ESCALATE,
              {"reason": "Failed result reported", "priority": "urgent"}),
    "QB_15": ("Resubmission required", "Marks & Outcomes", _ESCALATE,
              {"reason": "Resubmission required", "priority": "high"}),
    "QB_16": ("Mitigation case", "Marks & Outcomes", _ESCALATE,
              {"reason": "Mitigation case required", "priority": "urgent"}),
    "QB_17": ("Meeting request", "Meetings", _NOTIFY,
              {"notification_type": "meeting_request", "title": "Meeting requested"}),
    "QB_18": ("Proxy meeting request", "Meetings", _ESCALATE,
              {"reason": "Proxy attendance requested", "priority": "high"}),
    "QB_19": ("Presentation recording", "Meetings", _REPLY, {}),
    "QB_20": ("Payment issue", "Payments", _ESCALATE,
              {"reason": "Payment issue raised", "priority": "high"}),
    "QB_21": ("Upcoming instalment", "Payments", _READ, {"read_type": "status"}),
    "QB_22": ("Charge disputed", "Payments", _ESCALATE,
              {"reason": "Charge disputed", "priority": "urgent"}),
    "QB_23": ("Invoice / receipt request", "Payments", _NOTIFY,
              {"notification_type": "receipt_request", "title": "Receipt requested"}),
    "QB_24": ("No response complaint", "Service Issues", _ESCALATE,
              {"reason": "No response complaint", "priority": "high"}),
    "QB_25": ("Missed submission", "Service Issues", _ESCALATE,
              {"reason": "Missed submission reported", "priority": "urgent"}),
    "QB_26": ("Wrong submission", "Service Issues", _ESCALATE,
              {"reason": "Wrong submission reported", "priority": "urgent"}),
    "QB_27": ("Stop work / hold order", "Service Issues", _ESCALATE,
              {"reason": "Client instructed to stop work", "priority": "high"}),
    "QB_28": ("Writer complaint", "Service Issues", _ESCALATE,
              {"reason": "Complaint about writer", "priority": "normal"}),
    "QB_29": ("Portal credentials shared", "Account & Access", _NOTIFY,
              {"notification_type": "credentials", "title": "Client shared credentials",
               "priority": "high"}),
    "QB_30": ("Technical / app issue", "Account & Access", _NOTIFY,
              {"notification_type": "technical", "title": "Technical issue reported"}),
    "QB_31": ("Account locked or blocked", "Account & Access", _ESCALATE,
              {"reason": "Account locked or blocked", "priority": "high"}),
    "QB_32": ("Pending items check", "Account & Access", _READ, {"read_type": "status"}),
    "QB_33": ("Notifications not received", "Account & Access", _NOTIFY,
              {"notification_type": "technical", "title": "Notifications not received"}),
    "QB_34": ("Course material shared", "General & Other", _REPLY, {}),
    "QB_35": ("Required documents", "General & Other", _REPLY, {}),
    "QB_36": ("Draft an email", "General & Other", _NOTIFY,
              {"notification_type": "draft_request", "title": "Email draft requested"}),
    "QB_37": ("No supervisor follow-up", "General & Other", _ESCALATE,
              {"reason": "No supervisor follow-up", "priority": "normal"}),
    "QB_38": ("Referral / loyalty offer", "General & Other", _NEW_ORDER,
              {"title": "Referral or loyalty offer enquiry"}),
    "QB_39": ("Cancel order", "General & Other", _ESCALATE,
              {"reason": "Order cancellation requested", "priority": "urgent"}),
    "QB_40": ("Referral process", "General & Other", _REPLY, {}),
}


async def seed(tenant_id: str, bot_id: str | None, apply: bool) -> int:
    await init_mongo_db()

    keywords_by_code = QuestionBankService.INTENT_KEYWORDS

    existing_codes = {
        s.code
        for s in await QuestionBankScenario.find(
            {"tenant_id": tenant_id, "bot_id": bot_id}
        ).to_list()
    }

    planned = []
    for code, (name, category, action, params) in SCENARIOS.items():
        if code in existing_codes:
            continue
        planned.append(
            QuestionBankScenario(
                tenant_id=tenant_id,
                bot_id=bot_id,
                code=code,
                name=name,
                category=category,
                keywords=list(keywords_by_code.get(code, [])),
                action=action,
                action_params=params,
                # Response templates already live in `question_bank_templates`,
                # per scenario, and are looked up by code — so they are left
                # exactly where they are rather than duplicated onto this row.
                response_template=None,
                requires_crm_data=action == ScenarioAction.CRM_READ,
            )
        )

    logger.info(
        "Tenant %s / bot %s: %d scenario(s) already present, %d to create.",
        tenant_id, bot_id, len(existing_codes), len(planned),
    )
    for scenario in planned:
        logger.info(
            "  %s  %-32s %-18s %s",
            scenario.code, scenario.name, scenario.action.value,
            f"{len(scenario.keywords)} keyword(s)",
        )

    if not planned:
        logger.info("Nothing to do.")
        await close_mongo_db()
        return 0

    if not apply:
        logger.info("\nDry run — nothing written. Re-run with --apply to commit.")
        await close_mongo_db()
        return 0

    await QuestionBankScenario.insert_many(planned)
    logger.info("\nDone — %d scenario(s) created. The built-in handler is untouched.", len(planned))
    await close_mongo_db()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant-id", required=True, help="Tenant to seed scenarios for")
    parser.add_argument(
        "--bot-id",
        default=None,
        help="Bot to scope them to. Omit for the tenant's original/default bot.",
    )
    parser.add_argument("--apply", action="store_true", help="Commit. Without this, prints the plan only.")
    args = parser.parse_args()
    return asyncio.run(seed(args.tenant_id, args.bot_id, args.apply))


if __name__ == "__main__":
    sys.exit(main())
