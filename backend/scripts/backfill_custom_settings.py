"""Backfill: move the academic-only ProductConfig columns into `custom_settings`.

Phase A2 of the generic-SaaS refactor. These eight fields encoded one tenant's
business (an academic writing service) rather than anything universal, so they
stopped being fixed columns on `ProductConfig` and became entries in the
free-form `custom_settings` dict under the *same key names*.

Non-destructive by design: the old top-level fields are left exactly where they
are. Beanie ignores them now that they're off the model, so they cost nothing
and remain a rollback path. Nothing here deletes anything.

Idempotent: a key already present in `custom_settings` is never overwritten, so
re-running after an admin has edited a value won't clobber their edit.

Usage:
    python -m scripts.backfill_custom_settings            # dry run, prints a plan
    python -m scripts.backfill_custom_settings --apply    # actually writes
"""

import argparse
import asyncio
import logging
import sys

from src.core.mongodb import close_mongo_db, get_mongo_database, init_mongo_db
from src.models_mongo.product_config import ProductConfig

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger("backfill")

# The three va_engine_* columns are deliberately NOT migrated. The VA Engine
# was removed from the product outright (Phase A1) rather than genericized, so
# carrying its settings forward into custom_settings would preserve dead config.
# They stay as orphaned top-level fields in Mongo, same as everything else here.
MIGRATED_KEYS = ProductConfig.MIGRATED_TO_CUSTOM


async def backfill(apply: bool) -> int:
    await init_mongo_db()
    collection = get_mongo_database()["product_configs"]

    scanned = 0
    planned: list[tuple[str, str, dict]] = []

    async for doc in collection.find({}):
        scanned += 1
        existing_custom = doc.get("custom_settings") or {}
        moves = {
            key: doc[key]
            for key in MIGRATED_KEYS
            # `is not None` matters: a column explicitly set to null carries no
            # information, and copying it would shadow the code default that
            # custom_decimal/custom_int would otherwise fall back to.
            if doc.get(key) is not None and key not in existing_custom
        }
        if moves:
            planned.append((doc["_id"], f"{doc.get('tenant_id')}:{doc.get('product_id')}", moves))

    logger.info("Scanned %d product_configs row(s); %d need backfill.", scanned, len(planned))

    for _id, label, moves in planned:
        rendered = ", ".join(f"{k}={v}" for k, v in moves.items())
        logger.info("  %s -> custom_settings: %s", label, rendered)

    if not planned:
        logger.info("Nothing to do.")
        await close_mongo_db()
        return 0

    if not apply:
        logger.info("\nDry run — nothing written. Re-run with --apply to commit.")
        await close_mongo_db()
        return 0

    for _id, label, moves in planned:
        await collection.update_one(
            {"_id": _id},
            {"$set": {f"custom_settings.{key}": value for key, value in moves.items()}},
        )
        logger.info("  migrated %s", label)

    logger.info("\nDone — %d row(s) updated. Old columns left in place as a rollback path.", len(planned))
    await close_mongo_db()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Commit the changes. Without this the script only prints its plan.",
    )
    args = parser.parse_args()
    return asyncio.run(backfill(args.apply))


if __name__ == "__main__":
    sys.exit(main())
