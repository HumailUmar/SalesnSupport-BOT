"""Add product_configs table

Revision ID: 003_add_product_configs
Revises: 002_encrypt_crm_credentials
Create Date: 2026-07-07 23:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = '003_add_product_configs'
down_revision = '002_encrypt_crm_credentials'
branch_labels = None
depends_on = None


def upgrade():
    # Create product_configs table
    op.create_table(
        'product_configs',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('tenant_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('product_id', sa.String(length=50), nullable=False),
        sa.Column('product_name', sa.String(length=200), nullable=True),
        
        # Pricing configuration
        sa.Column('currency_code', sa.String(length=3), nullable=True, server_default='AED'),
        sa.Column('vat_rate', sa.Numeric(precision=5, scale=4), nullable=True, server_default='0.0500'),
        sa.Column('transaction_fee_rate', sa.Numeric(precision=5, scale=4), nullable=True, server_default='0.0400'),
        
        # Negotiation configuration
        sa.Column('negotiation_max_stages', sa.Integer(), nullable=True, server_default='13'),
        sa.Column('negotiation_discount_validity_hours', sa.Integer(), nullable=True, server_default='24'),
        sa.Column('break_even_enforcement', sa.Boolean(), nullable=True, server_default='true'),
        sa.Column('fifty_fifty_enabled', sa.Boolean(), nullable=True, server_default='true'),
        sa.Column('writer_meeting_base_fee', sa.Numeric(precision=10, scale=2), nullable=True, server_default='0.00'),
        sa.Column('writer_meeting_min_fee', sa.Numeric(precision=10, scale=2), nullable=True, server_default='0.00'),
        
        # Instalment configuration
        sa.Column('instalment_dba_max_monthly', sa.Integer(), nullable=True, server_default='5'),
        sa.Column('instalment_dba_chapter_wise', sa.Integer(), nullable=True, server_default='4'),
        sa.Column('instalment_mba_max_monthly', sa.Integer(), nullable=True, server_default='3'),
        sa.Column('instalment_single_assignment', sa.Integer(), nullable=True, server_default='2'),
        
        # Automation configuration
        sa.Column('automation_check_interval_minutes', sa.Integer(), nullable=True, server_default='5'),
        sa.Column('proactive_outreach_weeks_before', sa.Integer(), nullable=True, server_default='4'),
        
        # Escalation configuration
        sa.Column('escalation_trigger_keywords', postgresql.JSON(astext_type=sa.Text()), nullable=True),
        sa.Column('escalation_sales_contact', sa.String(length=200), nullable=True),
        sa.Column('escalation_support_contact', sa.String(length=200), nullable=True),
        sa.Column('auto_release_minutes', sa.Integer(), nullable=True, server_default='15'),
        
        # Grade thresholds
        sa.Column('failure_percentage', sa.Numeric(precision=5, scale=2), nullable=True, server_default='40.00'),
        sa.Column('low_marks_percentage', sa.Numeric(precision=5, scale=2), nullable=True, server_default='50.00'),
        
        # Payment gateway configuration
        sa.Column('payment_provider_order', postgresql.JSON(astext_type=sa.Text()), nullable=True),
        sa.Column('stripe_enabled', sa.Boolean(), nullable=True, server_default='true'),
        sa.Column('meezan_enabled', sa.Boolean(), nullable=True, server_default='true'),
        
        # Session/pricing validity
        sa.Column('pricing_validity_hours', sa.Integer(), nullable=True, server_default='24'),
        sa.Column('session_timeout_hours', sa.Integer(), nullable=True, server_default='24'),
        
        # Follow-up timing
        sa.Column('followup_first_delay_hours', sa.Integer(), nullable=True, server_default='2'),
        sa.Column('followup_second_delay_hours', sa.Integer(), nullable=True, server_default='24'),
        sa.Column('followup_final_delay_hours', sa.Integer(), nullable=True, server_default='72'),
        
        # Feature flags (Phase 2)
        sa.Column('va_engine_enabled', sa.Boolean(), nullable=True, server_default='false'),
        sa.Column('va_engine_monitoring_interval_hours', sa.Integer(), nullable=True, server_default='24'),
        sa.Column('va_engine_portal_type', sa.String(length=50), nullable=True),
        
        # Billing configuration (Phase 2)
        sa.Column('plan_tier', sa.String(length=50), nullable=True),
        sa.Column('billing_enabled', sa.Boolean(), nullable=True, server_default='false'),
        sa.Column('white_label_enabled', sa.Boolean(), nullable=True, server_default='false'),
        
        # Multi-agent configuration (Phase 2)
        sa.Column('multi_agent_enabled', sa.Boolean(), nullable=True, server_default='false'),
        sa.Column('max_concurrent_agents', sa.Integer(), nullable=True, server_default='1'),
        
        # Additional metadata
        sa.Column('custom_settings', postgresql.JSON(astext_type=sa.Text()), nullable=True),
        
        # Timestamps
        sa.Column('created_at', sa.DateTime(), nullable=True, server_default=sa.text('now()')),
        sa.Column('updated_at', sa.DateTime(), nullable=True, server_default=sa.text('now()')),
        
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('tenant_id', 'product_id', name='unique_tenant_product')
    )
    
    # Create indexes
    op.create_index('ix_product_configs_tenant_id', 'product_configs', ['tenant_id'], unique=False)
    op.create_index('ix_product_configs_product_id', 'product_configs', ['product_id'], unique=False)


def downgrade():
    op.drop_index('ix_product_configs_product_id', table_name='product_configs')
    op.drop_index('ix_product_configs_tenant_id', table_name='product_configs')
    op.drop_table('product_configs')
