"""Tenant and Account models — multi-tenancy models for organizations and user accounts."""

from enum import StrEnum
from typing import Any

from pydantic import Field
from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class TenantPlan(StrEnum):
    """Tenant subscription plans."""

    FREE = "FREE"
    BASIC = "BASIC"
    PRO = "PRO"
    ENTERPRISE = "ENTERPRISE"

class TenantStatus(StrEnum):
    """Tenant status values."""

    ACTIVE = "ACTIVE"
    SUSPENDED = "SUSPENDED"
    DELETED = "DELETED"

class TenantType(StrEnum):
    """Tenant type values."""

    PLATFORM = "PLATFORM"
    EXTERNAL = "EXTERNAL"

class AccountRole(StrEnum):
    """User roles within a tenant."""

    OWNER = "OWNER"
    ADMIN = "ADMIN"
    EDITOR = "EDITOR"
    NORMAL = "NORMAL"

class AccountStatus(StrEnum):
    """Account status values."""

    ACTIVE = "ACTIVE"
    INACTIVE = "INACTIVE"
    SUSPENDED = "SUSPENDED"
    DELETED = "DELETED"

class Tenant(MongoBaseDocument):
    """Tenant (Organization) model — represents an organization/workspace; core multi-tenancy root."""

    status: str = "ACTIVE"
    name: str
    plan: TenantPlan = TenantPlan.FREE
    tenant_type: TenantType = TenantType.EXTERNAL
    domain: str | None = None
    mfa_required: str = "false"
    auto_assign_domain_users: str = "false"
    disabled_platform_oauth_providers: list[Any] | None = Field(default_factory=list)

    class Settings:
        name = "tenants"
        indexes = [
            # `sparse=True` alone doesn't work here: Pydantic always serializes an unset
            # `domain` as an explicit `null` (never an absent key), and MongoDB's sparse
            # option only excludes documents where the field is genuinely *missing* — not
            # present-with-null. Every self-registered personal tenant has domain=None, so
            # the second one collides with a unique-index DuplicateKeyError. A partial index
            # scoped to string values only expresses the intended "unique once set" rule.
            IndexModel(
                ["domain"],
                name="ix_tenants_domain",
                unique=True,
                partialFilterExpression={"domain": {"$type": "string"}},
            ),
            IndexModel(["status"], name="ix_tenants_status"),
        ]

class Account(MongoBaseDocument):
    """User account model — represents a user who can belong to multiple tenants with different roles."""

    status: str = "ACTIVE"
    name: str
    email: str
    password_hash: str | None = None
    password_history: list[str] | None = None
    interface_language: str = "en-US"
    timezone: str = "UTC"
    avatar_url: str | None = None
    phone: str | None = None
    bio: str | None = None
    company: str | None = None
    job_title: str | None = None
    location: str | None = None
    website: str | None = None
    two_factor_enabled: str = "false"
    two_factor_secret: str | None = None
    two_factor_backup_codes: list[Any] | None = None
    last_login_at: str | None = None
    last_login_ip: str | None = None
    auth_provider: str = "local"
    provider_user_id: str | None = None
    provider_metadata: str | None = None
    okta_tenant_id: str | None = None
    is_platform_admin: str = "false"
    notification_preferences: dict[str, Any] | None = None
    reset_token: str | None = None
    reset_token_expires_at: str | None = None
    email_verification_token: str | None = None
    email_verification_sent_at: str | None = None

    class Settings:
        name = "accounts"
        indexes = [
            IndexModel(["email"], name="ix_accounts_email", unique=True),
            IndexModel(["status"], name="ix_accounts_status"),
            IndexModel(["reset_token"], name="ix_accounts_reset_token"),
            IndexModel(["email_verification_token"], name="ix_accounts_email_verification_token"),
        ]

    def to_dict(self, exclude: set[str] | None = None) -> dict[str, Any]:
        """Convert to dict, always excluding password_hash."""
        exclude = set(exclude) if exclude else set()
        exclude.add("password_hash")
        return super().to_dict(exclude=exclude)

class TenantAccountJoin(MongoBaseDocument):
    """Association between tenants and accounts; links users to tenants with specific roles."""

    tenant_id: str
    account_id: str
    role: AccountRole = AccountRole.NORMAL
    invited_by: str | None = None
    joined_at: str | None = None
    custom_permissions: Any | None = None
    role_id: str | None = None

    class Settings:
        name = "tenant_account_joins"
        indexes = [
            IndexModel(["tenant_id", "account_id"], name="uq_tenant_account", unique=True),
            IndexModel(["role_id"], name="ix_tenant_account_joins_role_id"),
        ]

    @property
    def is_owner(self) -> bool:
        """Check if user is owner."""
        return self.role == AccountRole.OWNER

    @property
    def is_admin(self) -> bool:
        """Check if user is admin or owner."""
        return self.role in (AccountRole.OWNER, AccountRole.ADMIN)

    @property
    def can_edit(self) -> bool:
        """Check if user can edit resources."""
        return self.role in (AccountRole.OWNER, AccountRole.ADMIN, AccountRole.EDITOR)
