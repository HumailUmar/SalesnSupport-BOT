"""Initial base tables - tenants and accounts

Revision ID: 000_initial_base
Revises: 
Create Date: 2026-07-07 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '000_initial_base'
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create initial base tables: tenants and accounts."""
    
    # Create tenants table
    op.create_table(
        'tenants',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('name', sa.String(length=255), nullable=False, comment='Tenant name'),
        sa.Column('plan', sa.Enum('FREE', 'BASIC', 'PRO', 'ENTERPRISE', name='tenantplan'), nullable=False, comment='Subscription plan'),
        sa.Column('tenant_type', sa.Enum('PLATFORM', 'EXTERNAL', name='tenanttype'), nullable=False, comment='Tenant type: PLATFORM for platform tenant, EXTERNAL for customer tenants'),
        sa.Column('domain', sa.String(length=255), nullable=True, comment='Email domain for auto-assigning users (e.g., synkora.ai)'),
        sa.Column('mfa_required', sa.String(length=10), nullable=False, server_default='false', comment='Whether 2FA is required for all members of this tenant (stored as string)'),
        sa.Column('auto_assign_domain_users', sa.String(length=10), nullable=False, server_default='false', comment='Whether to auto-assign users with matching email domain (stored as string)'),
        sa.Column('disabled_platform_oauth_providers', postgresql.JSON(astext_type=sa.Text()), nullable=True, comment='List of platform OAuth providers disabled for this tenant'),
        sa.Column('status', sa.String(length=20), nullable=False, server_default='ACTIVE', comment='Entity status'),
        sa.Column('created_at', sa.DateTime(timezone=False), nullable=False, server_default=sa.text('now()'), comment='Creation timestamp'),
        sa.Column('updated_at', sa.DateTime(timezone=False), nullable=False, server_default=sa.text('now()'), comment='Last update timestamp'),
        sa.PrimaryKeyConstraint('id'),
        comment='Tenant (Organization) model'
    )
    op.create_index(op.f('ix_tenants_domain'), 'tenants', ['domain'], unique=True)
    
    # Create okta_tenants table (required by accounts)
    op.create_table(
        'okta_tenants',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('tenant_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('okta_domain', sa.String(length=255), nullable=False, comment='Okta domain (e.g., company.okta.com)'),
        sa.Column('client_id', sa.String(length=255), nullable=False, comment='Okta client ID'),
        sa.Column('client_secret', sa.String(length=255), nullable=False, comment='Encrypted Okta client secret'),
        sa.Column('is_active', sa.Boolean(), nullable=False, server_default='true'),
        sa.Column('created_at', sa.DateTime(timezone=False), nullable=False, server_default=sa.text('now()')),
        sa.Column('updated_at', sa.DateTime(timezone=False), nullable=False, server_default=sa.text('now()')),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        comment='Okta SSO configuration per tenant'
    )
    op.create_index(op.f('ix_okta_tenants_tenant_id'), 'okta_tenants', ['tenant_id'], unique=False)
    op.create_index(op.f('ix_okta_tenants_okta_domain'), 'okta_tenants', ['okta_domain'], unique=True)
    
    # Create accounts table
    op.create_table(
        'accounts',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('name', sa.String(length=255), nullable=False, comment='User full name'),
        sa.Column('email', sa.String(length=255), nullable=False, comment='User email address'),
        sa.Column('password_hash', sa.String(length=255), nullable=True, comment='Hashed password (null for OAuth users)'),
        sa.Column('interface_language', sa.String(length=10), nullable=False, server_default='en-US', comment='Preferred UI language'),
        sa.Column('timezone', sa.String(length=50), nullable=False, server_default='UTC', comment='User timezone'),
        sa.Column('avatar_url', sa.String(length=500), nullable=True, comment='Profile avatar URL'),
        sa.Column('phone', sa.String(length=20), nullable=True, comment='Phone number'),
        sa.Column('bio', sa.String(length=500), nullable=True, comment='User biography/description'),
        sa.Column('company', sa.String(length=255), nullable=True, comment='Company name'),
        sa.Column('job_title', sa.String(length=100), nullable=True, comment='Job title/position'),
        sa.Column('location', sa.String(length=100), nullable=True, comment='Location (city, country)'),
        sa.Column('website', sa.String(length=255), nullable=True, comment='Personal or company website'),
        sa.Column('two_factor_enabled', sa.String(length=10), nullable=False, server_default='false', comment='Whether 2FA is enabled'),
        sa.Column('two_factor_secret', sa.String(length=255), nullable=True, comment='2FA secret key (encrypted)'),
        sa.Column('two_factor_backup_codes', postgresql.JSON(astext_type=sa.Text()), nullable=True, comment='Hashed 2FA backup/recovery codes'),
        sa.Column('last_login_at', sa.String(length=50), nullable=True, comment='Last login timestamp'),
        sa.Column('last_login_ip', sa.String(length=45), nullable=True, comment='Last login IP address (supports IPv6)'),
        sa.Column('auth_provider', sa.String(length=20), nullable=False, server_default='local', comment='Authentication provider'),
        sa.Column('provider_user_id', sa.String(length=255), nullable=True, comment='User ID from OAuth provider'),
        sa.Column('provider_metadata', sa.String(length=2000), nullable=True, comment='JSON string of additional provider data'),
        sa.Column('okta_tenant_id', postgresql.UUID(as_uuid=True), nullable=True, comment='Okta tenant ID for SSO users'),
        sa.Column('is_platform_admin', sa.String(length=10), nullable=False, server_default='false', comment='Whether user is a platform administrator'),
        sa.Column('notification_preferences', sa.String(length=1000), nullable=True, comment='JSON string of notification preferences'),
        sa.Column('reset_token', sa.String(length=255), nullable=True, comment='Password reset token'),
        sa.Column('reset_token_expires_at', sa.String(length=50), nullable=True, comment='Password reset token expiration timestamp'),
        sa.Column('email_verification_token', sa.String(length=255), nullable=True, comment='Email verification token'),
        sa.Column('email_verification_sent_at', sa.String(length=50), nullable=True, comment='Email verification sent timestamp'),
        sa.Column('status', sa.String(length=20), nullable=False, server_default='ACTIVE', comment='Entity status'),
        sa.Column('created_at', sa.DateTime(timezone=False), nullable=False, server_default=sa.text('now()'), comment='Creation timestamp'),
        sa.Column('updated_at', sa.DateTime(timezone=False), nullable=False, server_default=sa.text('now()'), comment='Last update timestamp'),
        sa.ForeignKeyConstraint(['okta_tenant_id'], ['okta_tenants.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
        comment='User account model'
    )
    op.create_index(op.f('ix_accounts_email'), 'accounts', ['email'], unique=True)
    op.create_index(op.f('ix_accounts_reset_token'), 'accounts', ['reset_token'], unique=False)
    op.create_index(op.f('ix_accounts_email_verification_token'), 'accounts', ['email_verification_token'], unique=False)
    
    # Create roles table (required by tenant_account_joins)
    op.create_table(
        'roles',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('tenant_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('name', sa.String(length=100), nullable=False, comment='Role name'),
        sa.Column('description', sa.String(length=500), nullable=True, comment='Role description'),
        sa.Column('is_system_role', sa.Boolean(), nullable=False, server_default='false', comment='Whether this is a built-in system role'),
        sa.Column('created_at', sa.DateTime(timezone=False), nullable=False, server_default=sa.text('now()')),
        sa.Column('updated_at', sa.DateTime(timezone=False), nullable=False, server_default=sa.text('now()')),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        comment='Role model for granular permissions'
    )
    op.create_index(op.f('ix_roles_tenant_id'), 'roles', ['tenant_id'], unique=False)
    
    # Create tenant_account_joins table
    op.create_table(
        'tenant_account_joins',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('tenant_id', postgresql.UUID(as_uuid=True), nullable=False, comment='Tenant ID'),
        sa.Column('account_id', postgresql.UUID(as_uuid=True), nullable=False, comment='Account ID'),
        sa.Column('role', sa.Enum('OWNER', 'ADMIN', 'EDITOR', 'NORMAL', name='accountrole'), nullable=False, comment='User role in tenant'),
        sa.Column('invited_by', postgresql.UUID(as_uuid=True), nullable=True, comment='Account ID of user who sent the invitation'),
        sa.Column('joined_at', sa.String(length=50), nullable=True, comment='Timestamp when user joined the tenant'),
        sa.Column('custom_permissions', sa.String(length=2000), nullable=True, comment='JSON string of custom permission overrides'),
        sa.Column('role_id', postgresql.UUID(as_uuid=True), nullable=True, comment='Role ID for granular permission control'),
        sa.Column('created_at', sa.DateTime(timezone=False), nullable=False, server_default=sa.text('now()'), comment='Creation timestamp'),
        sa.Column('updated_at', sa.DateTime(timezone=False), nullable=False, server_default=sa.text('now()'), comment='Last update timestamp'),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['account_id'], ['accounts.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['invited_by'], ['accounts.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['role_id'], ['roles.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('tenant_id', 'account_id', name='uq_tenant_account'),
        comment='Association table for tenant-account many-to-many relationship'
    )
    op.create_index(op.f('ix_tenant_account_joins_tenant_id'), 'tenant_account_joins', ['tenant_id'], unique=False)
    op.create_index(op.f('ix_tenant_account_joins_account_id'), 'tenant_account_joins', ['account_id'], unique=False)
    op.create_index(op.f('ix_tenant_account_joins_role_id'), 'tenant_account_joins', ['role_id'], unique=False)


def downgrade() -> None:
    """Drop initial base tables."""
    op.drop_table('tenant_account_joins')
    op.drop_table('roles')
    op.drop_table('accounts')
    op.drop_table('okta_tenants')
    op.drop_table('tenants')
    
    # Drop enums
    op.execute('DROP TYPE IF EXISTS accountrole')
    op.execute('DROP TYPE IF EXISTS tenanttype')
    op.execute('DROP TYPE IF EXISTS tenantplan')
