"""Add Engine Room models - pricing, negotiation, payment, instalment, automation

Revision ID: 001_engine_room
Revises: 000_initial_base
Create Date: 2024-12-07 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '001_engine_room'
down_revision: Union[str, None] = '000_initial_base'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create Engine Room tables."""
    
    # Create pricing_rules table
    op.create_table(
        'pricing_rules',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('tenant_id', postgresql.UUID(as_uuid=True), nullable=False, index=True),
        sa.Column('client_region', sa.String(50), nullable=False),
        sa.Column('university', sa.String(255), nullable=False),
        sa.Column('degree', sa.String(255), nullable=False),
        sa.Column('task_name', sa.String(255), nullable=False),
        sa.Column('extra_amount_1', sa.Float, nullable=False),
        sa.Column('extra_amount_2', sa.Float, nullable=False),
        sa.Column('fixed_cost', sa.Float, nullable=False),
        sa.Column('first_discount', sa.Float, nullable=False),
        sa.Column('second_discount', sa.Float, nullable=False),
        sa.Column('break_even_cost', sa.Float, nullable=False),
        sa.Column('currency', sa.String(3), default='AED', nullable=False),
        sa.Column('vat_rate', sa.Float, default=0.05, nullable=False),
        sa.Column('transaction_fee_rate', sa.Float, default=0.04, nullable=False),
        sa.Column('is_assignment', sa.Boolean, default=True, nullable=False),
        sa.Column('is_semester_based', sa.Boolean, default=False, nullable=False),
        sa.Column('is_module', sa.Boolean, default=False, nullable=False),
        sa.Column('service_category', sa.String(100), nullable=True),
        sa.Column('is_active', sa.Boolean, default=True, nullable=False),
        sa.Column('created_at', sa.DateTime, nullable=False),
        sa.Column('updated_at', sa.DateTime, nullable=False),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id']),
    )
    op.create_index('ix_pricing_rules_tenant_region', 'pricing_rules', ['tenant_id', 'client_region'])
    op.create_index('ix_pricing_rules_university_degree', 'pricing_rules', ['university', 'degree'])
    
    # Create negotiation_states table
    op.create_table(
        'negotiation_states',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('tenant_id', postgresql.UUID(as_uuid=True), nullable=False, index=True),
        sa.Column('conversation_id', sa.String(255), nullable=False, unique=True, index=True),
        sa.Column('client_id', sa.String(255), nullable=True),
        sa.Column('order_id', sa.String(255), nullable=True),
        sa.Column('pricing_rule_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('task_name', sa.String(255), nullable=False),
        sa.Column('client_region', sa.String(50), nullable=False),
        sa.Column('university', sa.String(255), nullable=True),
        sa.Column('degree', sa.String(255), nullable=True),
        sa.Column('current_stage', sa.Integer, default=1, nullable=False),
        sa.Column('max_stage', sa.Integer, default=13, nullable=False),
        sa.Column('price_history', postgresql.JSONB, nullable=True),
        sa.Column('break_even_price', sa.Float, nullable=False),
        sa.Column('current_price', sa.Float, nullable=False),
        sa.Column('last_discount_offered', sa.Float, nullable=True),
        sa.Column('discount_valid_until', sa.DateTime, nullable=True),
        sa.Column('discount_validity_hours', sa.Integer, default=24, nullable=False),
        sa.Column('client_stated_budget', sa.Float, nullable=True),
        sa.Column('is_urgent', sa.Boolean, default=False, nullable=False),
        sa.Column('is_recurring_client', sa.Boolean, default=False, nullable=False),
        sa.Column('is_module_bundle', sa.Boolean, default=False, nullable=False),
        sa.Column('status', sa.String(50), default='active', nullable=False, index=True),
        sa.Column('completed_at', sa.DateTime, nullable=True),
        sa.Column('created_at', sa.DateTime, nullable=False),
        sa.Column('updated_at', sa.DateTime, nullable=False),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id']),
        sa.ForeignKeyConstraint(['pricing_rule_id'], ['pricing_rules.id']),
    )
    op.create_index('ix_negotiation_states_status', 'negotiation_states', ['status'])
    
    # Create payments table
    op.create_table(
        'payments',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('tenant_id', postgresql.UUID(as_uuid=True), nullable=False, index=True),
        sa.Column('conversation_id', sa.String(255), nullable=False, index=True),
        sa.Column('client_id', sa.String(255), nullable=False),
        sa.Column('order_id', sa.String(255), nullable=True, index=True),
        sa.Column('negotiation_state_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('payment_provider', sa.String(50), nullable=False),
        sa.Column('payment_id', sa.String(255), nullable=True, unique=True, index=True),
        sa.Column('payment_link', sa.Text, nullable=True),
        sa.Column('payment_link_id', sa.String(255), nullable=True, index=True),
        sa.Column('amount', sa.Float, nullable=False),
        sa.Column('currency', sa.String(3), default='AED', nullable=False),
        sa.Column('vat_amount', sa.Float, nullable=False),
        sa.Column('transaction_fee_amount', sa.Float, nullable=False),
        sa.Column('total_amount', sa.Float, nullable=False),
        sa.Column('status', sa.String(50), default='pending', nullable=False, index=True),
        sa.Column('webhook_received', sa.Boolean, default=False, nullable=False),
        sa.Column('webhook_data', postgresql.JSONB, nullable=True),
        sa.Column('is_instalment', sa.Boolean, default=False, nullable=False),
        sa.Column('instalment_plan_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('instalment_number', sa.Integer, nullable=True),
        sa.Column('payment_started_at', sa.DateTime, nullable=True),
        sa.Column('payment_completed_at', sa.DateTime, nullable=True),
        sa.Column('payment_failed_at', sa.DateTime, nullable=True),
        sa.Column('error_message', sa.Text, nullable=True),
        sa.Column('retry_count', sa.Integer, default=0, nullable=False),
        sa.Column('created_at', sa.DateTime, nullable=False),
        sa.Column('updated_at', sa.DateTime, nullable=False),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id']),
        sa.ForeignKeyConstraint(['negotiation_state_id'], ['negotiation_states.id']),
    )
    op.create_index('ix_payments_status_created', 'payments', ['status', 'created_at'])
    
    # Create instalment_plans table
    op.create_table(
        'instalment_plans',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('tenant_id', postgresql.UUID(as_uuid=True), nullable=False, index=True),
        sa.Column('conversation_id', sa.String(255), nullable=False, index=True),
        sa.Column('client_id', sa.String(255), nullable=False),
        sa.Column('order_id', sa.String(255), nullable=True),
        sa.Column('order_type', sa.String(50), nullable=False),
        sa.Column('plan_type', sa.String(50), nullable=False),
        sa.Column('total_amount', sa.Float, nullable=False),
        sa.Column('total_instalments', sa.Integer, nullable=False),
        sa.Column('instalments_paid', sa.Integer, default=0, nullable=False),
        sa.Column('amount_paid', sa.Float, default=0.0, nullable=False),
        sa.Column('amount_pending', sa.Float, nullable=False),
        sa.Column('order_deadline', sa.Date, nullable=False),
        sa.Column('sale_date', sa.Date, nullable=False),
        sa.Column('status', sa.String(50), default='active', nullable=False, index=True),
        sa.Column('completed_at', sa.DateTime, nullable=True),
        sa.Column('notes', sa.Text, nullable=True),
        sa.Column('created_at', sa.DateTime, nullable=False),
        sa.Column('updated_at', sa.DateTime, nullable=False),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id']),
    )
    op.create_index('ix_instalment_plans_status', 'instalment_plans', ['status'])
    
    # Create instalment_schedules table
    op.create_table(
        'instalment_schedules',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('plan_id', postgresql.UUID(as_uuid=True), nullable=False, index=True),
        sa.Column('instalment_number', sa.Integer, nullable=False),
        sa.Column('amount', sa.Float, nullable=False),
        sa.Column('due_date', sa.Date, nullable=False),
        sa.Column('status', sa.String(50), default='pending', nullable=False, index=True),
        sa.Column('paid_date', sa.Date, nullable=True),
        sa.Column('payment_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('chapter_number', sa.Integer, nullable=True),
        sa.Column('chapter_name', sa.String(255), nullable=True),
        sa.Column('reminder_sent', sa.Boolean, default=False, nullable=False),
        sa.Column('reminder_sent_at', sa.DateTime, nullable=True),
        sa.Column('follow_up_count', sa.Integer, default=0, nullable=False),
        sa.Column('notes', sa.Text, nullable=True),
        sa.Column('created_at', sa.DateTime, nullable=False),
        sa.Column('updated_at', sa.DateTime, nullable=False),
        sa.ForeignKeyConstraint(['plan_id'], ['instalment_plans.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['payment_id'], ['payments.id']),
    )
    op.create_index('ix_instalment_schedules_status_due', 'instalment_schedules', ['status', 'due_date'])
    
    # Add foreign key from payments to instalment_plans
    op.create_foreign_key(
        'fk_payments_instalment_plan',
        'payments', 'instalment_plans',
        ['instalment_plan_id'], ['id']
    )
    
    # Create automation_sequences table
    op.create_table(
        'automation_sequences',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('tenant_id', postgresql.UUID(as_uuid=True), nullable=False, index=True),
        sa.Column('name', sa.String(255), nullable=False),
        sa.Column('trigger_event', sa.String(100), nullable=False, index=True),
        sa.Column('client_type', sa.String(50), default='all', nullable=False),
        sa.Column('description', sa.Text, nullable=True),
        sa.Column('priority', sa.Integer, default=0, nullable=False),
        sa.Column('is_active', sa.Boolean, default=True, nullable=False),
        sa.Column('created_at', sa.DateTime, nullable=False),
        sa.Column('updated_at', sa.DateTime, nullable=False),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id']),
    )
    op.create_index('ix_automation_sequences_trigger_active', 'automation_sequences', ['trigger_event', 'is_active'])
    
    # Create automation_steps table
    op.create_table(
        'automation_steps',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('sequence_id', postgresql.UUID(as_uuid=True), nullable=False, index=True),
        sa.Column('step_number', sa.Integer, nullable=False),
        sa.Column('delay_hours', sa.Integer, nullable=False),
        sa.Column('message_template', sa.Text, nullable=False),
        sa.Column('template_variables', postgresql.JSONB, nullable=True),
        sa.Column('crm_action', sa.String(100), nullable=True),
        sa.Column('crm_action_data', postgresql.JSONB, nullable=True),
        sa.Column('additional_action', sa.String(100), nullable=True),
        sa.Column('additional_action_data', postgresql.JSONB, nullable=True),
        sa.Column('is_final_step', sa.Boolean, default=False, nullable=False),
        sa.Column('escalate_if_no_response', sa.Boolean, default=False, nullable=False),
        sa.Column('notes', sa.Text, nullable=True),
        sa.Column('created_at', sa.DateTime, nullable=False),
        sa.Column('updated_at', sa.DateTime, nullable=False),
        sa.ForeignKeyConstraint(['sequence_id'], ['automation_sequences.id'], ondelete='CASCADE'),
    )
    op.create_index('ix_automation_steps_sequence_step', 'automation_steps', ['sequence_id', 'step_number'])
    
    # Create automation_executions table
    op.create_table(
        'automation_executions',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('tenant_id', postgresql.UUID(as_uuid=True), nullable=False, index=True),
        sa.Column('sequence_id', postgresql.UUID(as_uuid=True), nullable=False, index=True),
        sa.Column('conversation_id', sa.String(255), nullable=False, index=True),
        sa.Column('client_id', sa.String(255), nullable=False),
        sa.Column('trigger_event', sa.String(100), nullable=False),
        sa.Column('current_step_number', sa.Integer, default=1, nullable=False),
        sa.Column('next_run_at', sa.DateTime, nullable=False, index=True),
        sa.Column('status', sa.String(50), default='active', nullable=False, index=True),
        sa.Column('completed_steps', postgresql.JSONB, nullable=True),
        sa.Column('failed_steps', postgresql.JSONB, nullable=True),
        sa.Column('client_responded_at', sa.DateTime, nullable=True),
        sa.Column('escalated_at', sa.DateTime, nullable=True),
        sa.Column('escalated_to', sa.String(255), nullable=True),
        sa.Column('completed_at', sa.DateTime, nullable=True),
        sa.Column('error_message', sa.Text, nullable=True),
        sa.Column('created_at', sa.DateTime, nullable=False),
        sa.Column('updated_at', sa.DateTime, nullable=False),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id']),
        sa.ForeignKeyConstraint(['sequence_id'], ['automation_sequences.id']),
    )
    op.create_index('ix_automation_executions_status_next_run', 'automation_executions', ['status', 'next_run_at'])
    

def downgrade() -> None:
    """Drop Engine Room tables."""
    op.drop_table('automation_executions')
    op.drop_table('automation_steps')
    op.drop_table('automation_sequences')
    op.drop_table('instalment_schedules')
    op.drop_table('instalment_plans')
    op.drop_table('payments')
    op.drop_table('negotiation_states')
    op.drop_table('pricing_rules')
