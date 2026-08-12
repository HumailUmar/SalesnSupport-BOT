"""Multi-Bot Migration

One-time (idempotent, safe to re-run) migration for the multi-bot refactor.

For every existing tenant at the time this runs:
  1. Ensure a "Sales Bot" Bot document exists for that tenant (create if missing).
  2. Repoint that tenant's ProductConfig row(s) whose product_id is the old
     hardcoded "academic-support" constant to the new bot's id, so
     Bot.id === ProductConfig.product_id going forward (see
     MULTI_BOT_REFACTOR_PLAN.md's architecture decision).
  3. Backfill `bot_id = <new bot id>` on every existing row (that doesn't
     already have a bot_id set) in: PricingRule, NegotiationState,
     InstalmentPlan, Payment, LocalCrmClient, LocalCrmOrder,
     AutomationSequence, AutomationExecution, AutomationOptOut.
  4. Drop AutomationOptOut's old `unique_tenant_client` index (superseded by
     `unique_tenant_bot_client` from the model's new Settings.indexes) --
     Beanie does not auto-drop renamed/changed indexes, so the old
     (tenant_id, client_id) uniqueness would otherwise stay silently
     enforced forever alongside the new one.

New tenants created after this migration runs start with zero bots and use
the normal "Create Bot" flow -- this script only back-fills tenants that
already had Engine Room data before the multi-bot concept existed.
"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from src.models_mongo.automation_opt_out import AutomationOptOut
from src.models_mongo.automation_sequence import AutomationExecution, AutomationSequence
from src.models_mongo.bot import Bot, BotStatus
from src.models_mongo.crm_fallback import LocalCrmClient, LocalCrmOrder
from src.models_mongo.instalment_plan import InstalmentPlan
from src.models_mongo.negotiation_state import NegotiationState
from src.models_mongo.payment import Payment
from src.models_mongo.pricing_rule import PricingRule
from src.models_mongo.product_config import ProductConfig
from src.models_mongo.tenant import Tenant
from src.services.product_config_service import ProductConfigService

DEFAULT_PRODUCT_ID = ProductConfigService.DEFAULT_PRODUCT_ID  # "academic-support"
SALES_BOT_NAME = "Sales Bot"

# (Model, is bot_id an Indexed(str) field -- irrelevant for querying, kept
# only for the summary printout)
BACKFILL_MODELS = [
    PricingRule,
    NegotiationState,
    InstalmentPlan,
    Payment,
    LocalCrmClient,
    LocalCrmOrder,
    AutomationSequence,
    AutomationExecution,
    AutomationOptOut,
]


async def _ensure_sales_bot(tenant_id: str) -> Bot:
    """Return this tenant's Sales Bot, creating it if it doesn't exist yet.
    Idempotent: re-running the migration finds the same bot by (tenant_id, name)
    instead of creating a duplicate."""
    bot = await Bot.find_one(Bot.tenant_id == tenant_id, Bot.name == SALES_BOT_NAME)
    if bot:
        return bot
    bot = Bot(tenant_id=tenant_id, name=SALES_BOT_NAME, status=BotStatus.ACTIVE)
    await bot.insert()
    print(f"  Created Sales Bot {bot.id} for tenant {tenant_id}")
    return bot


async def _repoint_product_config(tenant_id: str, bot_id: str) -> None:
    """Move the tenant's existing 'academic-support' ProductConfig row to
    live under the new bot_id, so Bot.id === ProductConfig.product_id."""
    cfg = await ProductConfig.find_one(
        ProductConfig.tenant_id == tenant_id, ProductConfig.product_id == DEFAULT_PRODUCT_ID
    )
    if not cfg:
        return
    cfg.product_id = bot_id
    await cfg.save()
    print(f"  Repointed ProductConfig {cfg.id} -> product_id={bot_id}")


async def _backfill_bot_id(model, tenant_id: str, bot_id: str) -> int:
    """Set bot_id on every row of `model` for this tenant that doesn't have
    one yet. Explicit per-document loop (not a bulk update) so this stays
    correct regardless of the installed Beanie version's bulk-update API."""
    count = 0
    rows = await model.find(model.tenant_id == tenant_id, model.bot_id == None).to_list()  # noqa: E711
    for row in rows:
        row.bot_id = bot_id
        await row.save()
        count += 1
    return count


async def _drop_stale_opt_out_index() -> None:
    """Drop AutomationOptOut's old (tenant_id, client_id) unique index --
    superseded by the new (tenant_id, bot_id, client_id) one. Safe to call
    even if it's already gone (e.g. migration re-run)."""
    try:
        collection = AutomationOptOut.get_motor_collection()
        await collection.drop_index("unique_tenant_client")
        print("  Dropped stale index unique_tenant_client on automation_opt_outs")
    except Exception as e:
        print(f"  (unique_tenant_client index already gone or never existed: {e})")


async def migrate() -> None:
    print("=" * 80)
    print("MULTI-BOT MIGRATION")
    print("=" * 80)

    await _drop_stale_opt_out_index()

    tenants = await Tenant.find_all().to_list()
    print(f"Found {len(tenants)} tenant(s)")

    for tenant in tenants:
        tenant_id = str(tenant.id)
        print(f"\nTenant {tenant_id} ({tenant.name}):")

        bot = await _ensure_sales_bot(tenant_id)
        await _repoint_product_config(tenant_id, bot.id)

        for model in BACKFILL_MODELS:
            n = await _backfill_bot_id(model, tenant_id, bot.id)
            if n:
                print(f"  Backfilled bot_id on {n} {model.Settings.name} row(s)")

    print("\nMigration complete.")


async def main():
    from src.core.mongodb import init_mongo_db

    await init_mongo_db()
    await migrate()


if __name__ == "__main__":
    asyncio.run(main())
