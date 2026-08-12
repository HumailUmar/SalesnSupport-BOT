"""One-off: seed a couple of PricingRule rows under the "Sales Bot" tenant
(the AI_module service account's tenant) for live integration smoke-testing.
Not part of the app's regular seed scripts -- safe to delete after testing."""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from src.models_mongo.pricing_rule import PricingRule

TENANT_ID = "7d4be495-132c-4834-8bba-702b72b27266"

ROWS = [
    {
        "client_region": "UAE",
        "university": "University of Leicester",
        "degree": "BSc",
        "task_name": "Business Management Assignment",
        "opening_price": 1200.0,
        "second_offer": 1000.0,
        "third_offer": 900.0,
        "first_discount": 800.0,
        "second_discount": 750.0,
        "break_even_cost": 700.0,
    },
    {
        "client_region": "International",
        "university": "University of Leicester",
        "degree": "BSc",
        "task_name": "Business Management Assignment",
        "opening_price": 1400.0,
        "second_offer": 1200.0,
        "third_offer": 1100.0,
        "first_discount": 950.0,
        "second_discount": 900.0,
        "break_even_cost": 800.0,
    },
]


async def main():
    from src.core.mongodb import init_mongo_db

    await init_mongo_db()
    for row in ROWS:
        existing = await PricingRule.find_one(
            PricingRule.tenant_id == TENANT_ID,
            PricingRule.client_region == row["client_region"],
            PricingRule.task_name == row["task_name"],
        )
        if existing:
            print(f"Already exists: {row['client_region']} / {row['task_name']}")
            continue
        rule = PricingRule(tenant_id=TENANT_ID, is_active=True, **row)
        await rule.insert()
        print(f"Created: {row['client_region']} / {row['task_name']} (id={rule.id})")


if __name__ == "__main__":
    asyncio.run(main())
