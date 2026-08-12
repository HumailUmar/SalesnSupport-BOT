"""
Admin Account Approval Controller

Lets a platform administrator review newly self-registered accounts
(created with status=INACTIVE, pending email verification) and approve
or reject them directly from the admin panel, without requiring the
user to click the emailed verification link.

Also lets an admin see every already-active account and, for ones that
aren't yet members of the admin's own tenant (e.g. approved before
domain auto-join was configured, or registered under a different
domain), add them to the workspace so they see the same data.
"""

import logging
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status

from src.middleware.auth_middleware import get_current_account, get_current_tenant_id
from src.models_mongo.tenant import Account, AccountRole, AccountStatus, Tenant, TenantAccountJoin

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/admin/pending-accounts", tags=["admin", "accounts"])
workspace_router = APIRouter(prefix="/api/v1/admin/accounts", tags=["admin", "accounts"])


async def require_platform_admin(current_account: Account = Depends(get_current_account)) -> Account:
    """Restrict access to platform administrators."""
    if str(current_account.is_platform_admin).lower() != "true":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Platform administrator access required",
        )
    return current_account


async def _account_to_dict(account: Account) -> dict:
    join = await TenantAccountJoin.find(TenantAccountJoin.account_id == str(account.id)).sort(
        TenantAccountJoin.created_at
    ).first_or_none()
    tenant = await Tenant.get(join.tenant_id) if join else None

    return {
        "id": str(account.id),
        "name": account.name,
        "email": account.email,
        "status": account.status,
        "tenant_name": tenant.name if tenant else None,
        "role": join.role if join else None,
        "created_at": account.created_at.isoformat() if account.created_at else None,
    }


@router.get("")
async def list_pending_accounts(
    _admin: Account = Depends(require_platform_admin),
):
    """List accounts awaiting approval (status = INACTIVE)."""
    accounts = await (
        Account.find(Account.status == AccountStatus.INACTIVE).sort(-Account.created_at).to_list()
    )

    return [await _account_to_dict(account) for account in accounts]


@router.post("/{account_id}/approve")
async def approve_account(
    account_id: UUID,
    _admin: Account = Depends(require_platform_admin),
):
    """Approve a pending account: activates it so it can log in."""
    account = await Account.get(str(account_id))

    if not account:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Account not found")

    account.status = AccountStatus.ACTIVE
    account.email_verification_token = None
    account.updated_at = datetime.utcnow()

    await account.save()

    logger.info(f"Account {account.email} approved by admin {_admin.email}")

    return await _account_to_dict(account)


@router.post("/{account_id}/reject")
async def reject_account(
    account_id: UUID,
    _admin: Account = Depends(require_platform_admin),
):
    """Reject a pending account: marks it suspended so it cannot log in."""
    account = await Account.get(str(account_id))

    if not account:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Account not found")

    account.status = AccountStatus.SUSPENDED
    account.updated_at = datetime.utcnow()

    await account.save()

    logger.info(f"Account {account.email} rejected by admin {_admin.email}")

    return await _account_to_dict(account)


@workspace_router.get("")
async def list_active_accounts(
    _admin: Account = Depends(require_platform_admin),
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    List every active (approved) account, flagging which ones are already
    members of the current admin's workspace/tenant.
    """
    accounts = await (
        Account.find(Account.status == AccountStatus.ACTIVE).sort(-Account.created_at).to_list()
    )

    members = await TenantAccountJoin.find(TenantAccountJoin.tenant_id == str(tenant_id)).to_list()
    member_ids = {m.account_id for m in members}

    return [
        {
            "id": str(account.id),
            "name": account.name,
            "email": account.email,
            "status": account.status,
            "created_at": account.created_at.isoformat() if account.created_at else None,
            "in_workspace": str(account.id) in member_ids,
        }
        for account in accounts
    ]


@workspace_router.post("/{account_id}/add-to-workspace")
async def add_account_to_workspace(
    account_id: UUID,
    _admin: Account = Depends(require_platform_admin),
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """Add an already-active account as a member of the admin's current tenant."""
    account = await Account.get(str(account_id))

    if not account:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Account not found")

    existing = await TenantAccountJoin.find_one(
        TenantAccountJoin.tenant_id == str(tenant_id),
        TenantAccountJoin.account_id == str(account_id),
    )
    if existing:
        return {"success": True, "message": "Account is already a member of this workspace"}

    join = TenantAccountJoin(
        tenant_id=str(tenant_id),
        account_id=str(account_id),
        role=AccountRole.NORMAL,
        joined_at=datetime.utcnow().isoformat(),
    )
    await join.insert()

    logger.info(f"Account {account.email} added to workspace {tenant_id} by admin {_admin.email}")

    return {"success": True, "message": f"{account.name} added to your workspace"}
