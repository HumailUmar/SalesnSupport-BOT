"""
Admin Account Seeder

Creates (or updates) a platform-admin Account, an owning Tenant, and the
TenantAccountJoin linking them with OWNER role — mirroring the pattern in
seed_test_data.py so the account can both log in via /console/api/auth/login
and access the /api/v1/admin/* platform-admin endpoints.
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
    Tenant,
    TenantAccountJoin,
    TenantPlan,
    TenantStatus,
    TenantType,
)
from src.services.auth_service import AuthService

ADMIN_EMAIL = "moiz@gmail.com"
ADMIN_PASSWORD = "Moiz2377@123"
ADMIN_NAME = "Moiz"
TENANT_NAME = "Admin Workspace"


async def seed_admin():
    print("=" * 80)
    print("ADMIN ACCOUNT SEEDER")
    print("=" * 80)

    # 1. Tenant
    tenant = await Tenant.find_one(Tenant.name == TENANT_NAME)
    if not tenant:
        tenant = Tenant(
            name=TENANT_NAME,
            status=TenantStatus.ACTIVE,
            tenant_type=TenantType.PLATFORM,
            plan=TenantPlan.ENTERPRISE,
            mfa_required="false",
            auto_assign_domain_users="false",
            disabled_platform_oauth_providers=[],
        )
        await tenant.insert()
        print(f"Created tenant: {tenant.name} (ID: {tenant.id})")
    else:
        print(f"Using existing tenant: {tenant.name} (ID: {tenant.id})")

    # 2. Account
    account = await Account.find_one(Account.email == ADMIN_EMAIL)
    password_hash = AuthService.hash_password(ADMIN_PASSWORD)
    if not account:
        account = Account(
            email=ADMIN_EMAIL,
            name=ADMIN_NAME,
            password_hash=password_hash,
            status=AccountStatus.ACTIVE,
            interface_language="en-US",
            timezone="UTC",
            auth_provider="local",
            two_factor_enabled="false",
            is_platform_admin="true",
        )
        await account.insert()
        print(f"Created account: {account.email} (ID: {account.id})")
    else:
        account.password_hash = password_hash
        account.status = AccountStatus.ACTIVE
        account.is_platform_admin = "true"
        await account.save()
        print(f"Updated existing account: {account.email} (ID: {account.id})")

    # 3. Tenant <-> Account link with OWNER role
    join = await TenantAccountJoin.find_one(
        TenantAccountJoin.tenant_id == tenant.id,
        TenantAccountJoin.account_id == account.id,
    )
    if not join:
        join = TenantAccountJoin(
            tenant_id=tenant.id,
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
    print("Admin credentials:")
    print(f"  Email:    {ADMIN_EMAIL}")
    print(f"  Password: {ADMIN_PASSWORD}")
    print(f"  Account ID: {account.id}")
    print(f"  Tenant ID:  {tenant.id}")
    print("  is_platform_admin: true")
    print("  Tenant role: OWNER")


async def main():
    from src.core.mongodb import init_mongo_db

    await init_mongo_db()
    await seed_admin()


if __name__ == "__main__":
    asyncio.run(main())
