"""
Test Data Seeder for Engine Room Demo

Creates:
- Test tenant and account
- Sample pricing rules (UAE and International)
- Returns JWT token for testing
"""

import asyncio
import sys
from datetime import datetime
from pathlib import Path

# Add parent directory to path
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
from src.models_mongo.pricing_rule import PricingRule
from src.services.auth_service import AuthService


async def seed_test_data():
    """Seed test data for Engine Room demonstration."""

    print("=" * 80)
    print("ENGINE ROOM TEST DATA SEEDER")
    print("=" * 80)
    print("")

    # ========================================================================
    # 1. CREATE TEST TENANT
    # ========================================================================
    print("[1/4] Creating test tenant...")

    tenant = await Tenant.find_one(Tenant.name == "Demo Tenant")

    if not tenant:
        tenant = Tenant(
            name="Demo Tenant",
            status=TenantStatus.ACTIVE,
            tenant_type=TenantType.EXTERNAL,
            plan=TenantPlan.FREE,
            domain="demo-tenant.example.com",
            mfa_required="false",
            auto_assign_domain_users="false",
            disabled_platform_oauth_providers=[],
        )
        await tenant.insert()
        print(f"✓ Created tenant: {tenant.name} (ID: {tenant.id})")
    else:
        print(f"✓ Using existing tenant: {tenant.name} (ID: {tenant.id})")

    # ========================================================================
    # 2. CREATE TEST ACCOUNT
    # ========================================================================
    print("\n[2/4] Creating test account...")

    account = await Account.find_one(Account.email == "demo@example.com")

    if not account:
        account = Account(
            email="demo@example.com",
            name="Demo User",
            password_hash="$2b$12$dummy.hash.for.testing.purposes.only",  # Not used for JWT
            status=AccountStatus.ACTIVE,
            interface_language="en-US",
            timezone="UTC",
            auth_provider="local",
            two_factor_enabled="false",
            is_platform_admin="false",
        )
        await account.insert()
        print(f"✓ Created account: {account.email} (ID: {account.id})")
    else:
        print(f"✓ Using existing account: {account.email} (ID: {account.id})")

    # Link account to tenant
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
        print(f"✓ Linked account to tenant with role: {AccountRole.OWNER}")

    # ========================================================================
    # 3. CREATE PRICING RULES
    # ========================================================================
    print("\n[3/4] Creating pricing rules...")

    pricing_rules = [
        # UAE Pricing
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
            "client_region": "UAE",
            "university": "University of Leicester",
            "degree": "Masters",
            "task_name": "Research Methods Assignment",
            "opening_price": 1500.0,
            "second_offer": 1300.0,
            "third_offer": 1200.0,
            "first_discount": 1100.0,
            "second_discount": 1000.0,
            "break_even_cost": 900.0,
        },
        {
            "client_region": "UAE",
            "university": "ARU",
            "degree": "MBA",
            "task_name": "Strategic Management",
            "opening_price": 2000.0,
            "second_offer": 1800.0,
            "third_offer": 1600.0,
            "first_discount": 1500.0,
            "second_discount": 1400.0,
            "break_even_cost": 1300.0,
        },
        # International Pricing
        {
            "client_region": "International",
            "university": "University of Leicester",
            "degree": "BSc",
            "task_name": "Business Management Assignment",
            "opening_price": 1500.0,
            "second_offer": 1300.0,
            "third_offer": 1200.0,
            "first_discount": 1100.0,
            "second_discount": 1000.0,
            "break_even_cost": 900.0,
        },
        {
            "client_region": "International",
            "university": "ARU",
            "degree": "Masters",
            "task_name": "Dissertation",
            "opening_price": 5000.0,
            "second_offer": 4500.0,
            "third_offer": 4000.0,
            "first_discount": 3800.0,
            "second_discount": 3500.0,
            "break_even_cost": 3200.0,
        },
    ]

    created_count = 0
    for rule_data in pricing_rules:
        existing_rule = await PricingRule.find_one(
            PricingRule.tenant_id == tenant.id,
            PricingRule.client_region == rule_data["client_region"],
            PricingRule.university == rule_data["university"],
            PricingRule.degree == rule_data["degree"],
            PricingRule.task_name == rule_data["task_name"],
        )

        if not existing_rule:
            rule = PricingRule(
                tenant_id=tenant.id,
                client_region=rule_data["client_region"],
                university=rule_data["university"],
                degree=rule_data["degree"],
                task_name=rule_data["task_name"],
                opening_price=rule_data["opening_price"],
                second_offer=rule_data["second_offer"],
                third_offer=rule_data["third_offer"],
                first_discount=rule_data["first_discount"],
                second_discount=rule_data["second_discount"],
                break_even_cost=rule_data["break_even_cost"],
                currency="AED",
                vat_rate=0.05,
                transaction_fee_rate=0.04,
                is_assignment=True,
                is_semester_based=False,
                is_module=False,
                is_active=True,
            )
            await rule.insert()
            created_count += 1

    if created_count > 0:
        print(f"✓ Created {created_count} pricing rules")
    else:
        print(f"✓ All pricing rules already exist ({len(pricing_rules)} total)")

    # ========================================================================
    # 4. GENERATE JWT TOKEN
    # ========================================================================
    print("\n[4/4] Generating JWT token...")

    token = AuthService.generate_access_token(
        account_id=account.id,
        tenant_id=tenant.id,
        role=AccountRole.OWNER,
    )

    print("✓ JWT token generated")

    # ========================================================================
    # SUMMARY
    # ========================================================================
    print("")
    print("=" * 80)
    print("TEST DATA SEEDED SUCCESSFULLY")
    print("=" * 80)
    print("")
    print("Test Credentials:")
    print(f"  Tenant ID:  {tenant.id}")
    print(f"  Account ID: {account.id}")
    print(f"  Email:      {account.email}")
    print("")
    print("JWT Token (valid for 15 minutes):")
    print("-" * 80)
    print(token)
    print("-" * 80)
    print("")
    print("Use this token in API requests:")
    print('  Authorization: Bearer <token>')
    print(f'  X-Tenant-ID: {tenant.id}')
    print("")
    print("Sample Pricing Rules Created:")
    for rule in pricing_rules:
        print(f"  ✓ {rule['client_region']:13} | {rule['university']:25} | {rule['task_name']}")
    print("")
    print("Ready for demo! Run: .\\BOSS_DEMO_WITH_AUTH.ps1")
    print("")

    # Save credentials to file
    creds_file = Path(__file__).parent / "test_credentials.txt"
    with open(creds_file, "w") as f:
        f.write(f"TENANT_ID={tenant.id}\n")
        f.write(f"ACCOUNT_ID={account.id}\n")
        f.write(f"JWT_TOKEN={token}\n")
        f.write(f"EMAIL={account.email}\n")

    print(f"Credentials saved to: {creds_file}")
    print("")


async def main():
    from src.core.mongodb import init_mongo_db

    await init_mongo_db()
    await seed_test_data()


if __name__ == "__main__":
    asyncio.run(main())
