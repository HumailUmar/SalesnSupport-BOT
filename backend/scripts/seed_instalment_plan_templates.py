"""Seed: express the five hardcoded instalment calculators as plan templates.

Phase E of the generic-SaaS refactor. `InstalmentService` had one hand-written
calculator per `order_type`/`plan_type` combination. Each is a specific point in
the same four-dimensional space — count, split, cadence, labels — so each
becomes a row here, after which the tenant can edit or delete it from the Admin
Panel without a code change.

The templates below were verified to produce schedules **identical** to the
calculators they replace, for the same inputs (see the Phase E notes in
GENERIC_SAAS_IMPLEMENTATION_TRACKER.md).

Codes reuse the legacy `order_type` values so anything already sending
`dba_thesis` keeps resolving. Non-destructive and idempotent: existing codes are
skipped, and `InstalmentService`'s own calculators are untouched.

Usage:
    python -m scripts.seed_instalment_plan_templates --tenant-id <id> [--bot-id <id>]
    python -m scripts.seed_instalment_plan_templates --tenant-id <id> --apply
"""

import argparse
import asyncio
import logging
import sys

from src.core.mongodb import close_mongo_db, init_mongo_db
from src.models_mongo.instalment_plan_template import (
    Cadence,
    InstalmentPlanTemplate,
    SplitRule,
)

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger("seed")


TEMPLATES = [
    dict(
        code="dba_thesis_monthly",
        name="Monthly (up to 5)",
        description="Equal monthly payments, first on the sale date, capped at 5 and at one year.",
        split_rule=SplitRule.EQUAL,
        cadence=Cadence.MONTHLY,
        max_instalments=5,
        first_due_on_sale=True,
        max_months_span=12,
    ),
    dict(
        code="dba_thesis_chapter_wise",
        name="Per milestone (4)",
        description="Four equal payments: one upfront, then one before each delivery milestone.",
        split_rule=SplitRule.EQUAL,
        cadence=Cadence.ON_SUPPLIED_DATES,
        instalment_count=4,
        first_due_on_sale=True,
        due_buffer_days=3,
        milestone_labels=["Upfront", "Milestone 2", "Milestone 3", "Milestone 4"],
    ),
    dict(
        code="mba_dissertation_monthly",
        name="Monthly (up to 3)",
        description="Equal monthly payments, first on the sale date, capped at 3.",
        split_rule=SplitRule.EQUAL,
        cadence=Cadence.MONTHLY,
        max_instalments=3,
        first_due_on_sale=True,
        max_months_span=12,
    ),
    dict(
        code="single_assignment_split",
        name="50 / 50",
        description="Half on the sale date, half shortly before the deadline.",
        split_rule=SplitRule.PERCENTAGES,
        percentages=[50.0, 50.0],
        cadence=Cadence.SPREAD_TO_DEADLINE,
        first_due_on_sale=True,
        due_buffer_days=3,
    ),
    dict(
        code="module_bundle_per_assignment",
        name="Per delivery",
        description="One equal payment before each delivery. No upfront payment.",
        split_rule=SplitRule.EQUAL,
        cadence=Cadence.ON_SUPPLIED_DATES,
        first_due_on_sale=False,
        due_buffer_days=3,
    ),
]


async def seed(tenant_id: str, bot_id: str | None, apply: bool) -> int:
    await init_mongo_db()

    existing = {
        t.code
        for t in await InstalmentPlanTemplate.find(
            {"tenant_id": tenant_id, "bot_id": bot_id}
        ).to_list()
    }

    planned = [
        InstalmentPlanTemplate(tenant_id=tenant_id, bot_id=bot_id, **spec)
        for spec in TEMPLATES
        if spec["code"] not in existing
    ]

    logger.info(
        "Tenant %s / bot %s: %d template(s) already present, %d to create.",
        tenant_id, bot_id, len(existing), len(planned),
    )
    for template in planned:
        logger.info(
            "  %-32s %-18s %-20s %s",
            template.code,
            template.split_rule.value,
            template.cadence.value,
            f"count={template.instalment_count or '-'} cap={template.max_instalments or '-'}",
        )

    if not planned:
        logger.info("Nothing to do.")
        await close_mongo_db()
        return 0

    if not apply:
        logger.info("\nDry run — nothing written. Re-run with --apply to commit.")
        await close_mongo_db()
        return 0

    await InstalmentPlanTemplate.insert_many(planned)
    logger.info(
        "\nDone — %d template(s) created. The built-in calculators are untouched.", len(planned)
    )
    await close_mongo_db()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant-id", required=True)
    parser.add_argument("--bot-id", default=None, help="Omit for the tenant's original/default bot.")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    return asyncio.run(seed(args.tenant_id, args.bot_id, args.apply))


if __name__ == "__main__":
    sys.exit(main())
