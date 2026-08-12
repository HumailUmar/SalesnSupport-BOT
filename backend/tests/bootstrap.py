"""Bootstrap script — runs inside the sales-bot-api container.

Creates (idempotent) a test tenant + admin account, then prints a JSON blob
with the JWT access token and tenant_id that the pytest suite consumes.

Usage:
    docker exec sales-bot-api python tests/bootstrap.py
"""

import asyncio
import json
import os
import sys
import uuid
from pathlib import Path

# Make sure ``src`` is importable when run as a bare script.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select

from src.core.database import get_async_session_factory  # type: ignore
from src.models.tenant import (  # type: ignore
    Account,
    AccountRole,
    AccountStatus,
    Tenant,
    TenantAccountJoin,
    TenantPlan,
    TenantStatus,
    TenantType,
)
from src.services.auth_service import AuthService  # type: ignore


TENANT_NAME = "TRD Test Tenant"
ACCOUNT_EMAIL = "trd-test@synkora.local"


async def ensure_tenant_and_account():
    async_session_maker = get_async_session_factory()
    async with async_session_maker() as db:
        # 1. Tenant
        result = await db.execute(select(Tenant).where(Tenant.name == TENANT_NAME))
        tenant = result.scalar_one_or_none()
        if tenant is None:
            tenant = Tenant(
                name=TENANT_NAME,
                plan=TenantPlan.ENTERPRISE,
                status=TenantStatus.ACTIVE,
                tenant_type=TenantType.EXTERNAL,
            )
            db.add(tenant)
            await db.flush()

        # 2. Account
        result = await db.execute(select(Account).where(Account.email == ACCOUNT_EMAIL))
        account = result.scalar_one_or_none()
        if account is None:
            account = Account(
                name="TRD Test Admin",
                email=ACCOUNT_EMAIL,
                password_hash=None,
                status=AccountStatus.ACTIVE,
                interface_language="en-US",
                timezone="UTC",
            )
            db.add(account)
            await db.flush()

        # 3. TenantAccountJoin
        result = await db.execute(
            select(TenantAccountJoin).where(
                TenantAccountJoin.tenant_id == tenant.id,
                TenantAccountJoin.account_id == account.id,
            )
        )
        join = result.scalar_one_or_none()
        if join is None:
            join = TenantAccountJoin(
                tenant_id=tenant.id,
                account_id=account.id,
                role=AccountRole.OWNER,
            )
            db.add(join)

        await db.commit()

        # 4. Mint access token.
        token = AuthService.generate_access_token(
            account_id=account.id,
            tenant_id=tenant.id,
            role=AccountRole.OWNER,
            token_version=0,
        )

        return {
            "tenant_id": str(tenant.id),
            "account_id": str(account.id),
            "email": account.email,
            "access_token": token,
        }


if __name__ == "__main__":
    result = asyncio.run(ensure_tenant_and_account())
    print(json.dumps(result))
