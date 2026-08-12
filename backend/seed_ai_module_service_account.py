"""
AI_module (Bot Engine) Service Account Seeder

Creates (or updates) the Account the separate AI_module service authenticates
as when calling this backend's Engine Room endpoints (`/api/v1/engine-room/*`),
which are JWT-only (see ENGINE_ROOM_API.md).

Links that account into the SAME tenant the real admin user (OWNER_EMAIL
below) already owns -- not a separate standalone tenant. Pricing rules,
negotiations, payments, orders, and conversations the bot creates need to be
visible in the Admin Panel the admin actually logs into (Pricing/Negotiations/
Payments/CRM/Bot Chat pages), which are all tenant-scoped; a separate tenant
would isolate every bit of bot activity from the person managing it.

AI_module logs in once via POST /console/api/auth/login with these
credentials, caches the returned access token, and re-logs-in on
expiry/401 (see app/services/crm_client.py on the AI_module side). Login
embeds this account's tenant membership's tenant_id into the JWT, which is
what `get_current_tenant_id` resolves on every Engine Room call.
"""

import asyncio
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from src.models_mongo.tenant import (
    Account,
    AccountRole,
    AccountStatus,
    TenantAccountJoin,
)
from src.services.auth_service import AuthService

SERVICE_EMAIL = "ai-module@salesbot-integration.com"
SERVICE_PASSWORD = "AiModuleService2377@Bot"
SERVICE_NAME = "AI Module Service Account"
# The real admin account whose tenant the bot should share -- change this if
# your admin login is different (must already exist, e.g. via
# seed_admin_account.py).
OWNER_EMAIL = "moiz@gmail.com"


async def seed_ai_module_service_account():
    print("=" * 80)
    print("AI_MODULE SERVICE ACCOUNT SEEDER")
    print("=" * 80)

    # 1. Find the tenant to join -- the admin's own, so bot activity is
    # visible in the same Admin Panel the admin already uses.
    owner_account = await Account.find_one(Account.email == OWNER_EMAIL)
    if not owner_account:
        raise SystemExit(
            f"Owner account {OWNER_EMAIL!r} not found -- run seed_admin_account.py "
            "first, or change OWNER_EMAIL to an existing admin account."
        )
    owner_join = await TenantAccountJoin.find_one(TenantAccountJoin.account_id == owner_account.id)
    if not owner_join:
        raise SystemExit(f"Owner account {OWNER_EMAIL!r} has no tenant membership -- aborting")
    tenant_id = str(owner_join.tenant_id)
    print(f"Joining tenant of {OWNER_EMAIL} (ID: {tenant_id})")

    # 2. Account
    account = await Account.find_one(Account.email == SERVICE_EMAIL)
    password_hash = AuthService.hash_password(SERVICE_PASSWORD)
    if not account:
        account = Account(
            email=SERVICE_EMAIL,
            name=SERVICE_NAME,
            password_hash=password_hash,
            status=AccountStatus.ACTIVE,
            interface_language="en-US",
            timezone="UTC",
            auth_provider="local",
            two_factor_enabled="false",
            is_platform_admin="false",
        )
        await account.insert()
        print(f"Created account: {account.email} (ID: {account.id})")
    else:
        account.password_hash = password_hash
        account.status = AccountStatus.ACTIVE
        await account.save()
        print(f"Updated existing account: {account.email} (ID: {account.id})")

    # 3. Tenant <-> Account link with OWNER role -- remove any other tenant
    # memberships this service account had (e.g. from an earlier standalone
    # tenant) so login always resolves to the shared tenant above.
    stale_joins = await TenantAccountJoin.find(
        TenantAccountJoin.account_id == account.id,
        TenantAccountJoin.tenant_id != tenant_id,
    ).to_list()
    for stale in stale_joins:
        await stale.delete()
        print(f"Removed stale membership in tenant {stale.tenant_id}")

    join = await TenantAccountJoin.find_one(
        TenantAccountJoin.tenant_id == tenant_id,
        TenantAccountJoin.account_id == account.id,
    )
    if not join:
        join = TenantAccountJoin(
            tenant_id=tenant_id,
            account_id=account.id,
            role=AccountRole.OWNER,
            joined_at=datetime.utcnow().isoformat(),
        )
        await join.insert()
        print(f"Linked account to tenant with role: {AccountRole.OWNER}")
    elif join.role != AccountRole.OWNER:
        join.role = AccountRole.OWNER
        await join.save()
        print(f"Updated role to: {AccountRole.OWNER}")
    else:
        print(f"Account already linked to tenant with role: {join.role}")

    print("")
    print("AI_module service credentials (put these in AI_module/.env):")
    print(f"  ENGINE_ROOM_SERVICE_EMAIL={SERVICE_EMAIL}")
    print(f"  ENGINE_ROOM_SERVICE_PASSWORD={SERVICE_PASSWORD}")
    print(f"  Account ID: {account.id}")
    print(f"  Tenant ID:  {tenant_id}")
    print("  Tenant role: OWNER")


async def main():
    from src.core.mongodb import init_mongo_db

    await init_mongo_db()
    await seed_ai_module_service_account()


if __name__ == "__main__":
    asyncio.run(main())
