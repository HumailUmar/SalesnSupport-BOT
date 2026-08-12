"""Add client_module_schedules table

Revision ID: 004_add_client_module_schedules
Revises: 003_add_product_configs
Create Date: 2026-07-08 14:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = '004_add_client_module_schedules'
down_revision = '003_add_product_configs'
branch_labels = None
depends_on = None


def upgrade():
    # Create client_module_schedules table
    op.create_table(
        'client_module_schedules',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('tenant_id', postgresql.UUID(as_uuid=True), nullable=False, index=True),
        sa.Column('client_id', sa.String(length=255), nullable=False, index=True),
        sa.Column('client_phone', sa.String(length=50), nullable=True, index=True),
        sa.Column('client_email', sa.String(length=255), nullable=True, index=True),
        
        # Module/Course details
        sa.Column('university', sa.String(length=255), nullable=False),
        sa.Column('degree', sa.String(length=255), nullable=False),
        sa.Column('course_code', sa.String(length=100), nullable=True),
        sa.Column('course_name', sa.String(length=255), nullable=True),
        
        # Assignment/Module details
        sa.Column('module_code', sa.String(length=100), nullable=True, index=True),
        sa.Column('module_name', sa.String(length=255), nullable=False),
        sa.Column('assignment_number', sa.Integer(), nullable=True),
        sa.Column('assignment_type', sa.String(length=100), nullable=False),
        
        # Scheduling
        sa.Column('due_date', sa.Date(), nullable=False, index=True),
        sa.Column('semester', sa.String(length=50), nullable=True),
        sa.Column('academic_year', sa.String(length=20), nullable=True),
        
        # Status tracking
        sa.Column('status', sa.String(length=50), nullable=False, server_default='scheduled', index=True),
        
        # Order tracking
        sa.Column('order_id', sa.String(length=255), nullable=True, index=True),
        sa.Column('order_placed_date', sa.Date(), nullable=True),
        sa.Column('order_completed_date', sa.Date(), nullable=True),
        
        # Price tracking
        sa.Column('last_quoted_price', sa.String(length=20), nullable=True),
        sa.Column('last_paid_price', sa.String(length=20), nullable=True),
        
        # Flags
        sa.Column('is_urgent', sa.Boolean(), default=False, nullable=False),
        sa.Column('is_bundle_part', sa.Boolean(), default=False, nullable=False),
        
        # CRM integration
        sa.Column('crm_order_id', sa.String(length=255), nullable=True, index=True),
        sa.Column('crm_client_id', sa.String(length=255), nullable=True, index=True),
        
        # Additional metadata
        sa.Column('notes', sa.Text(), nullable=True),
        sa.Column('custom_data', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        
        # Timestamps
        sa.Column('created_at', sa.DateTime(), nullable=True, server_default=sa.text('now()')),
        sa.Column('updated_at', sa.DateTime(), nullable=True, server_default=sa.text('now()')),
        
        sa.PrimaryKeyConstraint('id')
    )
    
    # Create indexes for common queries
    op.create_index('ix_module_schedules_tenant_client', 'client_module_schedules', ['tenant_id', 'client_id'])
    op.create_index('ix_module_schedules_tenant_status_due', 'client_module_schedules', ['tenant_id', 'status', 'due_date'])
    op.create_index('ix_module_schedules_crm_client', 'client_module_schedules', ['crm_client_id'])


def downgrade():
    op.drop_index('ix_module_schedules_crm_client', table_name='client_module_schedules')
    op.drop_index('ix_module_schedules_tenant_status_due', table_name='client_module_schedules')
    op.drop_index('ix_module_schedules_tenant_client', table_name='client_module_schedules')
    op.drop_table('client_module_schedules')
