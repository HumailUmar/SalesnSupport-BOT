"""Backfill: project every `PricingRule` onto the generic `PricingItem` model.

Phase B of the generic-SaaS refactor. `PricingRule`'s shape was the domain —
`university`/`degree`/`task_name` as columns and a fixed six-step price ladder.
`PricingItem` keeps the same information but in two open dicts, so a tenant in
any industry can describe their own.

Field-by-field:

    university, degree, task_name  -> attributes (only the ones actually set)
    client_region                  -> segment
    task_name                      -> name
    opening_price                  -> price_points["opening"]
    second_offer                   -> price_points["second"]
    third_offer                    -> price_points["third"]
    first_discount                 -> price_points["first_discount"]
    second_discount                -> price_points["second_discount"]
    break_even_cost                -> price_points["floor"]  + floor_price_point="floor"

`floor` rather than `break_even_cost` because a negotiation stage now points at
"the price point we must not go below" by name; calling it `floor` keeps that
readable for a tenant who has never heard of break-even analysis. The mapping is
mirrored by `_LEGACY_PRICE_SOURCE_TO_POINT` in negotiation_stage_service.

Non-destructive: `pricing_rules` is only read. Re-running is safe — a rule whose
id already has a matching item is skipped, so this can be run repeatedly while
the old and new engines run side by side.

Usage:
    python -m scripts.backfill_pricing_items            # dry run
    python -m scripts.backfill_pricing_items --apply
"""

import argparse
import asyncio
import logging
import sys

from src.core.mongodb import close_mongo_db, get_mongo_database, init_mongo_db

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger("backfill")

# PricingRule column -> PricingItem price_points key.
PRICE_POINT_MAP = {
    "opening_price": "opening",
    "second_offer": "second",
    "third_offer": "third",
    "first_discount": "first_discount",
    "second_discount": "second_discount",
    "break_even_cost": "floor",
}

ATTRIBUTE_COLUMNS = ("university", "degree", "task_name")

FLOOR_KEY = "floor"


def build_item(rule: dict) -> dict:
    """Project one legacy rule onto the generic shape."""
    price_points = {}
    for column, key in PRICE_POINT_MAP.items():
        value = rule.get(column)
        if value is not None:
            try:
                price_points[key] = float(value)
            except (TypeError, ValueError):
                continue

    attributes = {}
    for column in ATTRIBUTE_COLUMNS:
        value = rule.get(column)
        if value not in (None, ""):
            attributes[column] = str(value)

    return {
        "tenant_id": rule.get("tenant_id"),
        "bot_id": rule.get("bot_id"),
        "name": rule.get("task_name") or "Unnamed item",
        "segment": rule.get("client_region"),
        "attributes": attributes,
        "price_points": price_points,
        # Only claim a floor if the legacy row actually had a break-even value;
        # pointing at a missing price point would silently disable enforcement
        # in a way that looks configured.
        "floor_price_point": FLOOR_KEY if FLOOR_KEY in price_points else None,
        "currency": rule.get("currency") or "AED",
        "vat_rate": rule.get("vat_rate", 0.05),
        "transaction_fee_rate": rule.get("transaction_fee_rate", 0.04),
        "is_active": rule.get("is_active", True),
        # Provenance, and what makes re-runs idempotent.
        "migrated_from_pricing_rule_id": str(rule.get("_id")),
    }


async def backfill(apply: bool) -> int:
    await init_mongo_db()
    database = get_mongo_database()
    rules = database["pricing_rules"]
    items = database["pricing_items"]

    already = set()
    async for existing in items.find({}, {"migrated_from_pricing_rule_id": 1}):
        source_id = existing.get("migrated_from_pricing_rule_id")
        if source_id:
            already.add(source_id)

    planned = []
    scanned = 0
    async for rule in rules.find({}):
        scanned += 1
        if str(rule.get("_id")) in already:
            continue
        item = build_item(rule)
        if not item["price_points"]:
            logger.warning("  skipping rule %s — no usable price values", rule.get("_id"))
            continue
        planned.append(item)

    logger.info(
        "Scanned %d pricing_rules row(s); %d already migrated; %d to create.",
        scanned, len(already), len(planned),
    )

    for item in planned[:20]:
        logger.info(
            "  %s [%s] attrs=%s points=%s",
            item["name"], item["segment"], item["attributes"], item["price_points"],
        )
    if len(planned) > 20:
        logger.info("  ... and %d more", len(planned) - 20)

    if not planned:
        logger.info("Nothing to do.")
        await close_mongo_db()
        return 0

    if not apply:
        logger.info("\nDry run — nothing written. Re-run with --apply to commit.")
        await close_mongo_db()
        return 0

    from datetime import datetime, timezone

    now = datetime.now(timezone.utc)
    for item in planned:
        item.setdefault("created_at", now)
        item.setdefault("updated_at", now)

    await items.insert_many(planned)
    logger.info(
        "\nDone — %d pricing_item(s) created. pricing_rules untouched as a rollback path.",
        len(planned),
    )
    await close_mongo_db()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Commit. Without this, prints the plan only.")
    args = parser.parse_args()
    return asyncio.run(backfill(args.apply))


if __name__ == "__main__":
    sys.exit(main())
