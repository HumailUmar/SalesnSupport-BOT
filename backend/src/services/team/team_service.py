"""Team management service."""

import logging
import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID

from beanie.operators import In

from src.models_mongo.tenant import Account, Tenant, TenantAccountJoin
from src.models_mongo.team_invitation import InvitationStatus, TeamInvitation

logger = logging.getLogger(__name__)


def _normalize_role_for_response(role) -> str:
    """Convert database role to frontend-compatible lowercase format."""
    if role is None:
        return ""
    # Handle enum values (AccountRole) and plain strings
    role_str = role.value if hasattr(role, "value") else str(role)
    role_upper = role_str.upper()
    # Map NORMAL -> member for frontend compatibility
    if role_upper == "NORMAL":
        return "member"
    return role_upper.lower()


class TeamService:
    """Service for managing team members and invitations."""

    def __init__(self):
        """Initialize the team service."""

    async def list_team_members(self, tenant_id: UUID, skip: int = 0, limit: int = 100) -> list[dict]:
        """List all team members for a tenant.

        Args:
            tenant_id: Tenant ID
            skip: Number of records to skip
            limit: Maximum number of records to return

        Returns:
            List of team member dictionaries
        """
        members = await (
            TenantAccountJoin.find(TenantAccountJoin.tenant_id == str(tenant_id)).skip(skip).limit(limit).to_list()
        )

        # Mongo has no relationship eager-load — batch-load accounts.
        account_ids = [m.account_id for m in members]
        accounts_by_id = {}
        if account_ids:
            accounts = await Account.find(In(Account.id, account_ids)).to_list()
            accounts_by_id = {a.id: a for a in accounts}

        return [
            {
                "id": str(m.id),
                "account_id": str(m.account_id),
                "account_name": accounts_by_id[m.account_id].name if m.account_id in accounts_by_id else "Unknown",
                "account_email": accounts_by_id[m.account_id].email if m.account_id in accounts_by_id else "",
                "account_avatar_url": accounts_by_id[m.account_id].avatar_url
                if m.account_id in accounts_by_id
                else None,
                "role": _normalize_role_for_response(m.role),
                "custom_permissions": m.custom_permissions,
                "invited_by": str(m.invited_by) if m.invited_by else None,
                "joined_at": m.joined_at if m.joined_at else "",
                "created_at": m.created_at.isoformat() if m.created_at else "",
            }
            for m in members
        ]

    async def get_team_member(self, tenant_id: UUID, account_id: str) -> dict | None:
        """Get a specific team member.

        Args:
            tenant_id: Tenant ID
            account_id: Account ID

        Returns:
            Team member dictionary or None
        """
        m = await TenantAccountJoin.find_one(
            TenantAccountJoin.tenant_id == str(tenant_id), TenantAccountJoin.account_id == account_id
        )

        if not m:
            return None

        account = await Account.get(m.account_id)

        return {
            "id": str(m.id),
            "account_id": str(m.account_id),
            "account_name": account.name if account else "Unknown",
            "account_email": account.email if account else "",
            "account_avatar_url": account.avatar_url if account else None,
            "role": _normalize_role_for_response(m.role),
            "custom_permissions": m.custom_permissions,
            "invited_by": str(m.invited_by) if m.invited_by else None,
            "joined_at": m.joined_at if m.joined_at else "",
            "created_at": m.created_at.isoformat() if m.created_at else "",
        }

    async def update_team_member(
        self, tenant_id: UUID, account_id: str, role: str | None = None, custom_permissions: list[str] | None = None
    ) -> dict:
        """Update a team member.

        Args:
            tenant_id: Tenant ID
            account_id: Account ID
            role: New role (optional)
            custom_permissions: New custom permissions (optional)

        Returns:
            Updated team member dictionary
        """
        member = await TenantAccountJoin.find_one(
            TenantAccountJoin.tenant_id == str(tenant_id), TenantAccountJoin.account_id == account_id
        )

        if not member:
            raise ValueError("Team member not found")

        if role is not None:
            member.role = role
        if custom_permissions is not None:
            member.custom_permissions = custom_permissions

        await member.save()

        account = await Account.get(member.account_id)

        return {
            "id": str(member.id),
            "account_id": str(member.account_id),
            "account_name": account.name if account else "Unknown",
            "account_email": account.email if account else "",
            "account_avatar_url": account.avatar_url if account else None,
            "role": _normalize_role_for_response(member.role),
            "custom_permissions": member.custom_permissions,
            "invited_by": str(member.invited_by) if member.invited_by else None,
            "joined_at": member.joined_at if member.joined_at else "",
            "created_at": member.created_at.isoformat() if member.created_at else "",
        }

    async def remove_team_member(self, tenant_id: UUID, account_id: str) -> None:
        """Remove a team member.

        Args:
            tenant_id: Tenant ID
            account_id: Account ID
        """
        member = await TenantAccountJoin.find_one(
            TenantAccountJoin.tenant_id == str(tenant_id), TenantAccountJoin.account_id == account_id
        )

        if not member:
            raise ValueError("Team member not found")

        await member.delete()

    async def get_pending_invitations(self, tenant_id: UUID) -> list[TeamInvitation]:
        """Get pending invitations for a tenant.

        Args:
            tenant_id: Tenant ID

        Returns:
            List of pending invitations
        """
        return await TeamInvitation.find(
            TeamInvitation.tenant_id == str(tenant_id),
            TeamInvitation.status == InvitationStatus.PENDING,
            TeamInvitation.expires_at > datetime.now(UTC),
        ).to_list()

    async def create_invitation(
        self,
        tenant_id: UUID,
        email: str,
        role: str,
        invited_by: str,
        custom_permissions: list[str] | None = None,
        expires_in_days: int = 7,
    ) -> dict:
        """Create a team invitation.

        Args:
            tenant_id: Tenant ID
            email: Email address to invite
            role: Role to assign (owner, admin, editor, member)
            invited_by: Account ID of inviter
            custom_permissions: Custom permissions (optional)
            expires_in_days: Days until invitation expires

        Returns:
            Created invitation dictionary
        """
        # Check if user is already a member
        account_with_email = await Account.find_one(Account.email == email)
        if account_with_email:
            existing_membership = await TenantAccountJoin.find_one(
                TenantAccountJoin.tenant_id == str(tenant_id), TenantAccountJoin.account_id == account_with_email.id
            )
            if existing_membership:
                raise ValueError("User is already a team member")

        # Check for existing pending invitation
        existing_invitation = await TeamInvitation.find_one(
            TeamInvitation.tenant_id == str(tenant_id),
            TeamInvitation.email == email,
            TeamInvitation.status == InvitationStatus.PENDING,
            TeamInvitation.expires_at > datetime.now(UTC),
        )
        if existing_invitation:
            raise ValueError("Pending invitation already exists for this email")

        # Generate secure token
        token = secrets.token_urlsafe(32)

        # Create invitation
        invitation = TeamInvitation(
            tenant_id=str(tenant_id),
            email=email,
            role=role,
            token=token,
            invited_by=invited_by,
            expires_at=datetime.now(UTC) + timedelta(days=expires_in_days),
            status=InvitationStatus.PENDING,
        )

        await invitation.insert()

        # Get inviter name
        inviter = await Account.get(invited_by)

        # Send invitation email via Celery task (async)
        try:
            from src.tasks.email_tasks import send_team_invitation_email_task
            from src.utils.config_helper import get_app_base_url

            base_url = await get_app_base_url()
            send_team_invitation_email_task.delay(
                tenant_id=str(tenant_id),
                to_email=email,
                inviter_name=inviter.name if inviter else "A team member",
                invitation_token=token,
                base_url=base_url,
            )
            logger.info(f"Queued invitation email task for {email}")
        except Exception as e:
            logger.error(f"Error queuing invitation email to {email}: {str(e)}")
            # Don't fail the invitation creation if email queuing fails

        return {
            "id": str(invitation.id),
            "tenant_id": str(invitation.tenant_id),
            "email": invitation.email,
            "role": _normalize_role_for_response(invitation.role),
            "custom_permissions": custom_permissions,
            "token": invitation.token,
            "invited_by": invited_by,
            "invited_by_name": inviter.name if inviter else "Unknown",
            "expires_at": invitation.expires_at.isoformat(),
            "accepted_at": invitation.accepted_at.isoformat() if invitation.accepted_at else None,
            "created_at": invitation.created_at.isoformat(),
            "updated_at": invitation.updated_at.isoformat()
            if invitation.updated_at
            else invitation.created_at.isoformat(),
        }

    async def list_invitations(self, tenant_id: UUID, skip: int = 0, limit: int = 100) -> list[dict]:
        """List pending invitations.

        Args:
            tenant_id: Tenant ID
            skip: Number of records to skip
            limit: Maximum number of records to return

        Returns:
            List of invitation dictionaries
        """
        invitations = await (
            TeamInvitation.find(
                TeamInvitation.tenant_id == str(tenant_id), TeamInvitation.status == InvitationStatus.PENDING
            )
            .skip(skip)
            .limit(limit)
            .to_list()
        )

        # Get inviter names
        inviter_ids = [inv.invited_by for inv in invitations if inv.invited_by]
        inviters = {}
        if inviter_ids:
            accounts = await Account.find(In(Account.id, inviter_ids)).to_list()
            inviters = {acc.id: acc.name for acc in accounts}

        return [
            {
                "id": str(inv.id),
                "tenant_id": str(inv.tenant_id),
                "email": inv.email,
                "role": _normalize_role_for_response(inv.role),
                "custom_permissions": None,
                "token": inv.token,
                "invited_by": str(inv.invited_by) if inv.invited_by else None,
                "invited_by_name": inviters.get(inv.invited_by, "Unknown"),
                "expires_at": inv.expires_at.isoformat(),
                "accepted_at": inv.accepted_at.isoformat() if inv.accepted_at else None,
                "created_at": inv.created_at.isoformat(),
                "updated_at": inv.updated_at.isoformat() if inv.updated_at else inv.created_at.isoformat(),
            }
            for inv in invitations
        ]

    async def cancel_invitation(self, invitation_id: str, tenant_id: UUID) -> None:
        """Cancel a pending invitation.

        Args:
            invitation_id: Invitation ID
            tenant_id: Tenant ID
        """
        invitation = await TeamInvitation.find_one(
            TeamInvitation.id == invitation_id, TeamInvitation.tenant_id == str(tenant_id)
        )

        if not invitation:
            raise ValueError("Invitation not found")

        invitation.status = InvitationStatus.REVOKED
        await invitation.save()

    async def resend_invitation(self, invitation_id: str, tenant_id: UUID) -> dict:
        """Resend a team invitation.

        Args:
            invitation_id: Invitation ID
            tenant_id: Tenant ID

        Returns:
            Updated invitation dictionary
        """
        invitation = await TeamInvitation.find_one(
            TeamInvitation.id == invitation_id, TeamInvitation.tenant_id == str(tenant_id)
        )

        if not invitation:
            raise ValueError("Invitation not found")

        # Extend expiration
        invitation.expires_at = datetime.now(UTC) + timedelta(days=7)
        await invitation.save()

        # Get inviter name
        inviter = await Account.get(invitation.invited_by) if invitation.invited_by else None

        # Send invitation email via Celery task (async)
        try:
            from src.tasks.email_tasks import send_team_invitation_email_task
            from src.utils.config_helper import get_app_base_url

            base_url = await get_app_base_url()
            send_team_invitation_email_task.delay(
                tenant_id=str(tenant_id),
                to_email=invitation.email,
                inviter_name=inviter.name if inviter else "A team member",
                invitation_token=invitation.token,
                base_url=base_url,
            )
            logger.info(f"Queued resend invitation email task for {invitation.email}")
        except Exception as e:
            logger.error(f"Error queuing resend invitation email to {invitation.email}: {str(e)}")

        return {
            "id": str(invitation.id),
            "tenant_id": str(invitation.tenant_id),
            "email": invitation.email,
            "role": _normalize_role_for_response(invitation.role),
            "custom_permissions": None,
            "token": invitation.token,
            "invited_by": str(invitation.invited_by) if invitation.invited_by else None,
            "invited_by_name": inviter.name if inviter else "Unknown",
            "expires_at": invitation.expires_at.isoformat(),
            "accepted_at": invitation.accepted_at.isoformat() if invitation.accepted_at else None,
            "created_at": invitation.created_at.isoformat(),
            "updated_at": invitation.updated_at.isoformat()
            if invitation.updated_at
            else invitation.created_at.isoformat(),
        }

    async def accept_invitation(self, token: str, account_id: str) -> dict | None:
        """Accept a team invitation.

        Args:
            token: Invitation token
            account_id: Account ID accepting the invitation

        Returns:
            Created team membership dict or None if invalid
        """
        # Find invitation
        invitation = await TeamInvitation.find_one(
            TeamInvitation.token == token,
            TeamInvitation.status == InvitationStatus.PENDING,
            TeamInvitation.expires_at > datetime.now(UTC),
        )

        if not invitation:
            raise ValueError("Invalid or expired invitation token")

        # Verify email matches
        account = await Account.get(account_id)

        if not account or account.email != invitation.email:
            raise ValueError("This invitation was sent to a different email address")

        # Check if already a member
        existing = await TenantAccountJoin.find_one(
            TenantAccountJoin.tenant_id == invitation.tenant_id, TenantAccountJoin.account_id == account_id
        )
        if existing:
            raise ValueError("You are already a member of this team")

        # Create team membership
        joined_at = datetime.now(UTC)
        membership = TenantAccountJoin(
            tenant_id=invitation.tenant_id,
            account_id=account_id,
            role=invitation.role,
            invited_by=invitation.invited_by,
            joined_at=joined_at.isoformat(),
        )

        await membership.insert()

        # Update invitation status
        invitation.status = InvitationStatus.ACCEPTED
        invitation.accepted_at = datetime.now(UTC)
        await invitation.save()

        return {
            "id": str(membership.id),
            "account_id": str(membership.account_id),
            "account_name": account.name,
            "account_email": account.email,
            "account_avatar_url": account.avatar_url,
            "role": _normalize_role_for_response(membership.role),
            "custom_permissions": membership.custom_permissions,
            "invited_by": str(membership.invited_by) if membership.invited_by else None,
            "joined_at": joined_at.isoformat() if joined_at else "",
            "created_at": membership.created_at.isoformat() if membership.created_at else "",
        }

    async def revoke_invitation(self, invitation_id: UUID) -> bool:
        """Revoke a pending invitation.

        Args:
            invitation_id: Invitation ID

        Returns:
            True if revoked, False if not found
        """
        invitation = await TeamInvitation.get(str(invitation_id))

        if not invitation:
            return False

        invitation.status = InvitationStatus.REVOKED
        await invitation.save()

        return True

    async def update_member_role(self, tenant_id: UUID, account_id: UUID, new_role: str) -> TenantAccountJoin | None:
        """Update a team member's role.

        Args:
            tenant_id: Tenant ID
            account_id: Account ID
            new_role: New role to assign

        Returns:
            Updated membership or None if not found
        """
        membership = await TenantAccountJoin.find_one(
            TenantAccountJoin.tenant_id == str(tenant_id), TenantAccountJoin.account_id == str(account_id)
        )

        if not membership:
            return None

        membership.role = new_role
        await membership.save()

        return membership

    async def remove_member(self, tenant_id: UUID, account_id: UUID) -> bool:
        """Remove a team member.

        Args:
            tenant_id: Tenant ID
            account_id: Account ID to remove

        Returns:
            True if removed, False if not found
        """
        membership = await TenantAccountJoin.find_one(
            TenantAccountJoin.tenant_id == str(tenant_id), TenantAccountJoin.account_id == str(account_id)
        )

        if not membership:
            return False

        await membership.delete()

        return True

    async def get_member_role(self, tenant_id: UUID, account_id: UUID) -> str | None:
        """Get a member's role in a tenant.

        Args:
            tenant_id: Tenant ID
            account_id: Account ID

        Returns:
            Role string or None if not a member
        """
        membership = await TenantAccountJoin.find_one(
            TenantAccountJoin.tenant_id == str(tenant_id), TenantAccountJoin.account_id == str(account_id)
        )

        return membership.role if membership else None

    async def is_member(self, tenant_id: UUID, account_id: UUID) -> bool:
        """Check if an account is a member of a tenant.

        Args:
            tenant_id: Tenant ID
            account_id: Account ID

        Returns:
            True if member, False otherwise
        """
        role = await self.get_member_role(tenant_id, account_id)
        return role is not None

    async def get_user_tenants(self, account_id: UUID) -> list[dict]:
        """Get all tenants a user is a member of.

        Args:
            account_id: Account ID

        Returns:
            List of tenant info with roles
        """
        memberships = await TenantAccountJoin.find(TenantAccountJoin.account_id == str(account_id)).to_list()

        # Mongo has no relationship eager-load — batch-load tenants.
        tenant_ids = [m.tenant_id for m in memberships]
        tenants_by_id = {}
        if tenant_ids:
            tenants = await Tenant.find(In(Tenant.id, tenant_ids)).to_list()
            tenants_by_id = {t.id: t for t in tenants}

        return [
            {
                "tenant_id": m.tenant_id,
                "tenant_name": tenants_by_id[m.tenant_id].name if m.tenant_id in tenants_by_id else None,
                "role": _normalize_role_for_response(m.role),
                "joined_at": m.joined_at,
            }
            for m in memberships
        ]

    async def update_custom_permissions(
        self, tenant_id: UUID, account_id: UUID, permissions: list[str]
    ) -> TenantAccountJoin | None:
        """Update custom permissions for a team member.

        Args:
            tenant_id: Tenant ID
            account_id: Account ID
            permissions: List of permission strings

        Returns:
            Updated membership or None if not found
        """
        membership = await TenantAccountJoin.find_one(
            TenantAccountJoin.tenant_id == str(tenant_id), TenantAccountJoin.account_id == str(account_id)
        )

        if not membership:
            return None

        membership.custom_permissions = permissions
        await membership.save()

        return membership

    async def get_invitation_by_token(self, token: str) -> TeamInvitation | None:
        """Get invitation by token.

        Args:
            token: Invitation token

        Returns:
            Invitation or None if not found
        """
        return await TeamInvitation.find_one(TeamInvitation.token == token)
