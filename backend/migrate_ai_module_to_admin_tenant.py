"""One-off: move the AI_module service account (and any data it created
during integration testing) from its own standalone "Sales Bot" tenant into
the real Admin Workspace tenant, so bot-created pricing/negotiations/
payments/conversations are visible in the Admin Panel the admin actually
uses, instead of being isolated in a tenant nobody logs into.
"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from src.models_mongo.tenant import Account, AccountRole, Tenant, TenantAccountJoin
from src.models_mongo.pricing_rule import PricingRule
from src.models_mongo.negotiation_state import NegotiationState
from src.models_mongo.payment import Payment
from src.models_mongo.conversation import Conversation

OLD_TENANT_NAME = "Sales Bot"
ADMIN_EMAIL = "moiz@gmail.com"
SERVICE_EMAIL = "ai-module@salesbot-integration.com"


async def main():
    from src.core.mongodb import init_mongo_db

    await init_mongo_db()

    admin_account = await Account.find_one(Account.email == ADMIN_EMAIL)
    if not admin_account:
        print(f"Admin account {ADMIN_EMAIL} not found -- aborting")
        return
    admin_join = await TenantAccountJoin.find_one(TenantAccountJoin.account_id == admin_account.id)
    if not admin_join:
        print("Admin account has no tenant membership -- aborting")
        return
    admin_tenant_id = str(admin_join.tenant_id)
    print(f"Admin Workspace tenant_id = {admin_tenant_id}")

    old_tenant = await Tenant.find_one(Tenant.name == OLD_TENANT_NAME)
    old_tenant_id = str(old_tenant.id) if old_tenant else None
    print(f"Old 'Sales Bot' tenant_id = {old_tenant_id}")

    # 1. Re-link the service account to the admin's tenant.
    service_account = await Account.find_one(Account.email == SERVICE_EMAIL)
    if not service_account:
        print(f"Service account {SERVICE_EMAIL} not found -- aborting")
        return

    joins = await TenantAccountJoin.find(TenantAccountJoin.account_id == service_account.id).to_list()
    for join in joins:
        await join.delete()
    new_join = TenantAccountJoin(
        tenant_id=admin_tenant_id,
        account_id=service_account.id,
        role=AccountRole.OWNER,
        joined_at="",
    )
    await new_join.insert()
    print(f"Re-linked {SERVICE_EMAIL} to tenant {admin_tenant_id}")

    if not old_tenant_id or old_tenant_id == admin_tenant_id:
        print("Nothing to migrate.")
        return

    # 2. Move any data the smoke tests created under the old tenant.
    moved = 0
    for rule in await PricingRule.find(PricingRule.tenant_id == old_tenant_id).to_list():
        rule.tenant_id = admin_tenant_id
        await rule.save()
        moved += 1
    print(f"Moved {moved} PricingRule rows")

    moved = 0
    for neg in await NegotiationState.find(NegotiationState.tenant_id == old_tenant_id).to_list():
        neg.tenant_id = admin_tenant_id
        await neg.save()
        moved += 1
    print(f"Moved {moved} NegotiationState rows")

    moved = 0
    for pay in await Payment.find(Payment.tenant_id == old_tenant_id).to_list():
        pay.tenant_id = admin_tenant_id
        await pay.save()
        moved += 1
    print(f"Moved {moved} Payment rows")

    moved = 0
    for conv in await Conversation.find(Conversation.tenant_id == old_tenant_id).to_list():
        conv.tenant_id = admin_tenant_id
        await conv.save()
        moved += 1
    print(f"Moved {moved} Conversation rows")


if __name__ == "__main__":
    asyncio.run(main())
