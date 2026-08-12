"""
Account Linking Service.

Handles linking social auth providers to existing accounts and creating new accounts
from social login providers.
"""

import logging
import uuid
from datetime import UTC, datetime

from src.models_mongo.social_auth_provider import AccountProvider
from src.models_mongo.subscription_plan import PlanTier
from src.models_mongo.tenant import (
    Account,
    AccountRole,
    AccountStatus,
    Tenant,
    TenantAccountJoin,
    TenantPlan,
    TenantStatus,
)
from src.models_mongo.role import Role
from src.services.billing.subscription_service import SubscriptionService

logger = logging.getLogger(__name__)


class AccountLinkingService:
    """Service for linking social auth providers to accounts."""

    @staticmethod
    async def find_account_by_email(email: str) -> Account | None:
        """
        Find an account by email address.

        Args:
            email: Email address to search for

        Returns:
            Account if found, None otherwise
        """
        return await Account.find_one(Account.email == email)

    @staticmethod
    async def find_account_by_provider(
        provider: str,
        provider_user_id: str,
    ) -> Account | None:
        """
        Find an account by social auth provider.

        Args:
            provider: Provider name (google, microsoft, apple)
            provider_user_id: User ID from the provider

        Returns:
            Account if found, None otherwise
        """
        social_auth = await AccountProvider.find_one(
            AccountProvider.provider == provider, AccountProvider.provider_user_id == provider_user_id
        )

        if not social_auth:
            return None

        return await Account.get(social_auth.account_id)

    @staticmethod
    async def link_provider_to_account(
        account_id: uuid.UUID,
        provider: str,
        provider_user_id: str,
        provider_email: str,
        provider_data: dict,
    ) -> AccountProvider:
        """
        Link a social auth provider to an existing account.

        Args:
            account_id: Account UUID to link to
            provider: Provider name (google, microsoft, apple)
            provider_user_id: User ID from the provider
            provider_email: Email from the provider
            provider_data: Additional data from the provider

        Returns:
            Created AccountProvider instance

        Raises:
            ValueError: If provider is already linked to another account
        """
        # Check if provider is already linked
        existing = await AccountProvider.find_one(
            AccountProvider.provider == provider, AccountProvider.provider_user_id == provider_user_id
        )

        if existing:
            if str(existing.account_id) != str(account_id):
                raise ValueError(f"{provider.capitalize()} account is already linked to another user")
            # Update existing link
            existing.provider_email = provider_email
            existing.provider_metadata = provider_data
            existing.last_used_at = datetime.now(UTC).isoformat()
            await existing.save()
            return existing

        # Create new link
        social_auth = AccountProvider(
            account_id=str(account_id),
            provider=provider,
            provider_user_id=provider_user_id,
            provider_email=provider_email,
            provider_metadata=provider_data,
            connected_at=datetime.now(UTC).isoformat(),
            last_used_at=datetime.now(UTC).isoformat(),
        )
        await social_auth.insert()

        return social_auth

    @staticmethod
    async def create_account_from_provider(
        provider: str,
        provider_user_id: str,
        provider_email: str,
        provider_name: str,
        provider_data: dict,
        tenant_name: str | None = None,
    ) -> tuple[Account, Tenant, AccountProvider]:
        """
        Create a new account from social auth provider.

        Args:
            provider: Provider name (google, microsoft, apple)
            provider_user_id: User ID from the provider
            provider_email: Email from the provider
            provider_name: Name from the provider
            provider_data: Additional data from the provider
            tenant_name: Optional tenant name

        Returns:
            Tuple of (Account, Tenant, AccountProvider)

        Raises:
            ValueError: If email already exists
        """
        # Check if email already exists
        existing = await Account.find_one(Account.email == provider_email)
        if existing:
            raise ValueError("Email already registered")

        # Create account (no password for social login)
        account = Account(
            name=provider_name,
            email=provider_email,
            password_hash=None,  # No password for social login
            status=AccountStatus.ACTIVE,
        )
        await account.insert()

        # Create tenant
        if not tenant_name:
            tenant_name = f"{provider_name}'s Workspace"

        tenant = Tenant(
            name=tenant_name,
            plan=TenantPlan.FREE,
            status=TenantStatus.ACTIVE,
        )
        await tenant.insert()

        # Add account as owner of tenant
        membership = TenantAccountJoin(
            tenant_id=tenant.id,
            account_id=account.id,
            role=AccountRole.OWNER,
        )
        await membership.insert()

        # Link social auth provider
        social_auth = AccountProvider(
            account_id=account.id,
            provider=provider,
            provider_user_id=provider_user_id,
            provider_email=provider_email,
            provider_metadata=provider_data,
            connected_at=datetime.now(UTC).isoformat(),
            last_used_at=datetime.now(UTC).isoformat(),
        )
        await social_auth.insert()

        # Create free subscription for the new tenant
        try:
            subscription_service = SubscriptionService()
            free_plan = await subscription_service.get_plan_by_tier(PlanTier.FREE)
            if free_plan:
                await subscription_service.create_subscription(tenant_id=tenant.id, plan_id=free_plan.id)
        except Exception as e:
            # Log error but don't fail registration if subscription creation fails
            logger.error(f"Failed to create free subscription for tenant {tenant.id}: {e}")

        # Auto-assign user to company tenant if domain matches
        email_domain = provider_email.split("@")[-1].lower() if "@" in provider_email else None
        if email_domain:
            try:
                # Find tenant with matching domain that has auto-assign enabled
                company_tenant = await Tenant.find_one(
                    Tenant.domain == email_domain,
                    Tenant.auto_assign_domain_users == "true",
                    Tenant.status == TenantStatus.ACTIVE,
                )

                if company_tenant and company_tenant.id != tenant.id:
                    logger.info(f"Found company tenant {company_tenant.name} for domain {email_domain}")

                    # Check if user is not already a member
                    existing_membership = await TenantAccountJoin.find_one(
                        TenantAccountJoin.tenant_id == company_tenant.id,
                        TenantAccountJoin.account_id == account.id,
                    )

                    if not existing_membership:
                        # Get member role for company tenant
                        member_role = await Role.find_one(
                            Role.name == "Member", Role.tenant_id == None, Role.is_system == True  # noqa: E711,E712
                        )

                        if not member_role:
                            member_role = await Role.find_one(
                                Role.name == "member", Role.tenant_id == None, Role.is_system == True  # noqa: E711,E712
                            )

                        # Add user as member of company tenant
                        company_membership = TenantAccountJoin(
                            tenant_id=company_tenant.id,
                            account_id=account.id,
                            role=AccountRole.NORMAL,
                            role_id=member_role.id if member_role else None,
                            joined_at=datetime.now(UTC).isoformat(),
                        )
                        await company_membership.insert()
                        logger.info(f"Auto-assigned user {provider_email} to company tenant {company_tenant.name}")
            except Exception as e:
                logger.error(f"Error auto-assigning user to company tenant: {e}")
                # Don't fail registration if auto-assignment fails

        return account, tenant, social_auth

    @staticmethod
    async def update_last_login(
        provider: str,
        provider_user_id: str,
    ) -> None:
        """
        Update the last login timestamp for a social auth provider.

        Args:
            provider: Provider name
            provider_user_id: User ID from the provider
        """
        social_auth = await AccountProvider.find_one(
            AccountProvider.provider == provider, AccountProvider.provider_user_id == provider_user_id
        )

        if social_auth:
            social_auth.last_used_at = datetime.now(UTC).isoformat()
            await social_auth.save()

    @staticmethod
    async def unlink_provider(
        account_id: uuid.UUID,
        provider: str,
    ) -> bool:
        """
        Unlink a social auth provider from an account.

        Args:
            account_id: Account UUID
            provider: Provider name to unlink

        Returns:
            True if unlinked, False if not found

        Raises:
            ValueError: If this is the only auth method and account has no password
        """
        # Check if account has a password
        account = await Account.get(str(account_id))
        if not account:
            return False

        # Count linked providers
        provider_count = await AccountProvider.find(AccountProvider.account_id == str(account_id)).count()

        # Don't allow unlinking if it's the only auth method and no password
        if provider_count == 1 and not account.password_hash:
            raise ValueError("Cannot unlink the only authentication method. Please set a password first.")

        # Find and delete the provider link
        social_auth = await AccountProvider.find_one(
            AccountProvider.account_id == str(account_id), AccountProvider.provider == provider
        )

        if not social_auth:
            return False

        await social_auth.delete()

        return True

    @staticmethod
    async def get_linked_providers(
        account_id: uuid.UUID,
    ) -> list[AccountProvider]:
        """
        Get all linked social auth providers for an account.

        Args:
            account_id: Account UUID

        Returns:
            List of AccountProvider instances
        """
        return await AccountProvider.find(AccountProvider.account_id == str(account_id)).to_list()

    @staticmethod
    async def link_or_create_account(
        provider: str,
        provider_user_id: str,
        provider_email: str,
        provider_name: str,
        provider_data: dict,
    ) -> tuple[Account, Tenant, bool]:
        """
        Link provider to existing account or create new account.

        This is the main method for social login flow.

        SECURITY: This method now enforces strict email verification requirements:
        1. If provider is already linked, allow login
        2. If email exists but provider not linked, ONLY auto-link if:
           - The OAuth provider confirms the email is verified
           - The existing account was created via the same email (not password-based)
        3. For password-based accounts, require explicit linking via authenticated session

        Args:
            provider: Provider name (google, microsoft, apple)
            provider_user_id: User ID from the provider
            provider_email: Email from the provider
            provider_name: Name from the provider
            provider_data: Additional data from the provider

        Returns:
            Tuple of (Account, Tenant, is_new_account)

        Raises:
            ValueError: If email exists but cannot be auto-linked (requires explicit linking)
        """
        # Check if provider is already linked
        account = await AccountLinkingService.find_account_by_provider(provider, provider_user_id)

        if account:
            # Update last login
            await AccountLinkingService.update_last_login(provider, provider_user_id)
            # Get primary tenant
            membership = await TenantAccountJoin.find_one(TenantAccountJoin.account_id == str(account.id))
            tenant = await Tenant.get(membership.tenant_id) if membership else None
            return account, tenant, False

        # Check if email exists
        existing_account = await AccountLinkingService.find_account_by_email(provider_email)

        if existing_account:
            # SECURITY: Check if we can safely auto-link this provider

            # Check if OAuth provider verified the email
            email_verified = provider_data.get("email_verified", False)
            if isinstance(email_verified, str):
                email_verified = email_verified.lower() == "true"

            # Check if existing account has a password (password-based account)
            has_password = existing_account.password_hash is not None

            # Check if existing account already has other OAuth providers linked
            existing_providers = await AccountProvider.find(
                AccountProvider.account_id == str(existing_account.id)
            ).to_list()
            has_other_oauth = len(existing_providers) > 0

            # SECURITY: Only auto-link if ALL of these conditions are met:
            # 1. OAuth provider verified the email address
            # 2. Either:
            #    a) The account was created via OAuth (no password, has OAuth providers)
            #    b) The account has no password AND no other OAuth (was created via this flow before)
            can_auto_link = email_verified and (
                (not has_password and has_other_oauth)  # Pure OAuth account
                or (not has_password and not has_other_oauth)  # Orphan account (edge case)
            )

            if can_auto_link:
                logger.info(
                    f"Auto-linking {provider} to existing OAuth account {existing_account.id} "
                    f"(email_verified={email_verified}, has_password={has_password})"
                )
                # Link provider to existing OAuth-based account
                await AccountLinkingService.link_provider_to_account(
                    existing_account.id,
                    provider,
                    provider_user_id,
                    provider_email,
                    provider_data,
                )
                # Get primary tenant
                membership = await TenantAccountJoin.find_one(
                    TenantAccountJoin.account_id == str(existing_account.id)
                )
                tenant = await Tenant.get(membership.tenant_id) if membership else None
                return existing_account, tenant, False

            # SECURITY: For password-based accounts or unverified emails, reject auto-linking
            # User must sign in to their existing account and explicitly link the provider
            logger.warning(
                f"Rejecting auto-link of {provider} to account {existing_account.id}: "
                f"email_verified={email_verified}, has_password={has_password}"
            )
            raise ValueError(
                f"An account with email {provider_email} already exists. "
                f"Please sign in to your existing account first, then link your {provider.capitalize()} account "
                f"from the account settings."
            )

        # Create new account (email doesn't exist)
        account, tenant, _ = await AccountLinkingService.create_account_from_provider(
            provider,
            provider_user_id,
            provider_email,
            provider_name,
            provider_data,
        )

        return account, tenant, True
