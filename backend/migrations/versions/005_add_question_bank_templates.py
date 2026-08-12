"""Add question bank templates table with all 40 scenarios

Revision ID: 005_add_question_bank_templates
Revises: 004_add_client_module_schedules
Create Date: 2026-07-08 15:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from datetime import datetime

# revision identifiers, used by Alembic.
revision = '005_add_question_bank_templates'
down_revision = '004_add_client_module_schedules'
branch_labels = None
depends_on = None


def upgrade():
    """Create question bank templates table and seed all 40 scenarios."""
    
    # Check if table already exists (idempotent migration)
    from sqlalchemy import inspect
    from sqlalchemy import create_engine
    
    bind = op.get_bind()
    inspector = inspect(bind)
    
    if 'question_bank_templates' in inspector.get_table_names():
        print("✓ question_bank_templates table already exists, skipping creation")
        # Check if data exists
        result = bind.execute(sa.text("SELECT COUNT(*) FROM question_bank_templates"))
        count = result.scalar()
        if count > 0:
            print(f"✓ Found {count} templates, skipping seed")
            return
        print("⚠ Table exists but empty, proceeding with seed")
    else:
        # Create table
        op.create_table(
            'question_bank_templates',
            sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('scenario_code', sa.String(length=20), nullable=False),
            sa.Column('scenario_name', sa.String(length=200), nullable=False),
            sa.Column('scenario_category', sa.String(length=50), nullable=False),
            sa.Column('response_template', sa.Text(), nullable=False),
            sa.Column('action_type', sa.String(length=50), nullable=False),
            sa.Column('requires_crm_data', sa.Boolean(), nullable=False, server_default='false'),
            sa.Column('context_note', sa.Text(), nullable=True),
            sa.Column('is_active', sa.Boolean(), nullable=False, server_default='true'),
            sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.Column('updated_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.PrimaryKeyConstraint('id'),
            sa.UniqueConstraint('scenario_code')
        )
        
        # Create indexes
        op.create_index('ix_qb_template_scenario_active', 'question_bank_templates', ['scenario_code', 'is_active'])
        op.create_index('ix_qb_template_category', 'question_bank_templates', ['scenario_category'])
        op.create_index(op.f('ix_question_bank_templates_scenario_code'), 'question_bank_templates', ['scenario_code'])
    
    # Seed all 40 templates (runs whether table was just created or already existed but empty)
    templates = [
        # ORDER & DELIVERY (01-07)
        {
            'scenario_code': 'QB_01',
            'scenario_name': 'Client asks for work progress/update',
            'scenario_category': 'Order & Delivery',
            'response_template': 'I have checked your order and the team is currently working on it. Your final file will be ready by [Order Deadline Date]. Would you like me to share a draft version for your review?',
            'action_type': 'crm_read',
            'requires_crm_data': True,
            'context_note': 'Fetch order status and deadline from CRM. Offer draft if available.'
        },
        {
            'scenario_code': 'QB_02',
            'scenario_name': 'Client asks for final file',
            'scenario_category': 'Order & Delivery',
            'response_template': 'As today is the committed deadline, your final file will be shared with you by [Delivery Time]. Thank you for your patience.',
            'action_type': 'crm_read',
            'requires_crm_data': True,
            'context_note': 'Confirm deadline date and file delivery status from CRM.'
        },
        {
            'scenario_code': 'QB_03',
            'scenario_name': 'Client asks about submission status',
            'scenario_category': 'Order & Delivery',
            'response_template': 'I have checked your order. Your file has been submitted. You will receive an update on the outcome in due course.',
            'action_type': 'crm_read',
            'requires_crm_data': True,
            'context_note': 'If not submitted, inform expected submission date instead.'
        },
        {
            'scenario_code': 'QB_04',
            'scenario_name': 'Delay in file delivery',
            'scenario_category': 'Order & Delivery',
            'response_template': 'Please accept my sincere apologies for the delay. Our team identified some points for improvement during final review and has sent the file back for refinement. Your updated file will be ready by [Revised Date].',
            'action_type': 'crm_read',
            'requires_crm_data': True,
            'context_note': 'Fetch revised deadline from CRM and update client.'
        },
        {
            'scenario_code': 'QB_05',
            'scenario_name': 'Client asks to finish work early',
            'scenario_category': 'Order & Delivery',
            'response_template': 'Sure, please do not worry. Your work will be completed before the actual deadline. I have noted your request.',
            'action_type': 'crm_write',
            'requires_crm_data': False,
            'context_note': 'If complex order, escalate to Team Lead instead.'
        },
        {
            'scenario_code': 'QB_06',
            'scenario_name': 'Client wants files sent by email',
            'scenario_category': 'Order & Delivery',
            'response_template': 'Sure. Kindly confirm your email address and we will send the files across shortly.',
            'action_type': 'crm_write',
            'requires_crm_data': False,
            'context_note': 'Confirm email and trigger file send via system.'
        },
        {
            'scenario_code': 'QB_07',
            'scenario_name': 'Client asks what happens after submission',
            'scenario_category': 'Order & Delivery',
            'response_template': 'Your work has been submitted. You will receive an update on your results in due course. If anything further is required from your side, our team will be in touch.',
            'action_type': 'no_action',
            'requires_crm_data': False,
            'context_note': 'Response only, no backend action required.'
        },
        
        # FEEDBACK & REVISIONS (08-11)
        {
            'scenario_code': 'QB_08',
            'scenario_name': 'Client shares feedback on delivered work',
            'scenario_category': 'Feedback & Revisions',
            'response_template': 'Thank you for providing your feedback. We appreciate your input and will address all your comments to ensure the final deliverable meets your expectations. Your revised file will be ready by [Revised Deadline Date].',
            'action_type': 'crm_write',
            'requires_crm_data': True,
            'context_note': 'Upload feedback to CRM, update order status to Feedback, set revised deadline.'
        },
        {
            'scenario_code': 'QB_09',
            'scenario_name': 'Client not happy with quality',
            'scenario_category': 'Feedback & Revisions',
            'response_template': 'Please accept our apologies that the work did not meet your expectations. We take your feedback seriously and are fully committed to making the necessary improvements. Our team will review and revise the work thoroughly and keep you updated throughout the process.',
            'action_type': 'crm_write',
            'requires_crm_data': False,
            'context_note': 'Log concern in CRM and notify team.'
        },
        {
            'scenario_code': 'QB_10',
            'scenario_name': 'Revision not addressed',
            'scenario_category': 'Feedback & Revisions',
            'response_template': 'We appreciate your patience. We will review the feedback and ensure all comments are fully incorporated. Your revised file will be ready by [Revised Deadline Date].',
            'action_type': 'crm_write',
            'requires_crm_data': True,
            'context_note': 'Update order status and set revised deadline in CRM.'
        },
        {
            'scenario_code': 'QB_11',
            'scenario_name': 'Multiple revision cycles',
            'scenario_category': 'Feedback & Revisions',
            'response_template': 'Receiving ongoing feedback from your supervisor is a normal part of any iterative work process. We will continue to address each round of feedback to ensure the final output meets the required standards. Rest assured we remain committed to delivering the best possible result.',
            'action_type': 'no_action',
            'requires_crm_data': False,
            'context_note': 'Response only, reassure client about iterative process.'
        },
        
        # MARKS & OUTCOMES (12-16)
        {
            'scenario_code': 'QB_12',
            'scenario_name': 'Client asks about marks',
            'scenario_category': 'Marks & Outcomes',
            'response_template': 'Let me check the portal for your results and I will update you within 30 minutes.',
            'action_type': 'crm_read',
            'requires_crm_data': True,
            'context_note': 'Check grades in CRM. If uploaded inform client, else ask client to share.'
        },
        {
            'scenario_code': 'QB_13',
            'scenario_name': 'Low marks (above minimum threshold)',
            'scenario_category': 'Marks & Outcomes',
            'response_template': 'I sincerely apologise for the outcome. Let me review the feedback to understand the areas for improvement. We will work closely with you to align our efforts with the required standards and ensure better results moving forward.',
            'action_type': 'crm_write',
            'requires_crm_data': True,
            'context_note': 'Check if grades between low threshold and passing. Log against order.'
        },
        {
            'scenario_code': 'QB_14',
            'scenario_name': 'Failed result (below minimum threshold)',
            'scenario_category': 'Marks & Outcomes',
            'response_template': 'Please accept my sincere apologies for this outcome. We understand how important this is and are fully committed to reviewing what went wrong. We will work with you to find the best way to address the situation and make improvements.',
            'action_type': 'escalate',
            'requires_crm_data': True,
            'context_note': 'Check if below failure threshold. Escalate to Team Lead, mark as priority.'
        },
        {
            'scenario_code': 'QB_15',
            'scenario_name': 'Resubmission after failed result',
            'scenario_category': 'Marks & Outcomes',
            'response_template': 'We would like to offer a resubmission at no additional cost, along with priority handling for your order to ensure it receives the utmost attention and care.',
            'action_type': 'crm_write',
            'requires_crm_data': True,
            'context_note': 'Confirm resubmission eligibility, create resubmission order, mark priority.'
        },
        {
            'scenario_code': 'QB_16',
            'scenario_name': 'Mitigation after multiple failures',
            'scenario_category': 'Marks & Outcomes',
            'response_template': 'As there is no further chance of resubmission, we will proceed with applying for a mitigation case on your behalf. We will make your case as strong as possible. I request your patience while this is being processed.',
            'action_type': 'escalate',
            'requires_crm_data': True,
            'context_note': 'Confirm same subject failed twice. Initiate mitigation, escalate to Team Lead.'
        },
        
        # MEETINGS & ADDITIONAL SERVICES (17-19)
        {
            'scenario_code': 'QB_17',
            'scenario_name': 'Client wants meeting with team',
            'scenario_category': 'Meetings & Additional Services',
            'response_template': 'Sure, we can arrange a meeting for you. Please note that this is an additional service with separate charges. Kindly confirm if you would like to proceed and share your preferred date and time.',
            'action_type': 'sales_handoff',
            'requires_crm_data': False,
            'context_note': 'If confirmed, trigger sales bot to create meeting order with fees.'
        },
        {
            'scenario_code': 'QB_18',
            'scenario_name': 'Attend meeting with supervisor on behalf',
            'scenario_category': 'Meetings & Additional Services',
            'response_template': 'Please note that attending the meeting on your behalf involves certain risks. If the supervisor identifies that a representative is attending, we will not be held responsible for any consequences. Kindly confirm if you still wish to proceed.',
            'action_type': 'sales_handoff',
            'requires_crm_data': False,
            'context_note': 'If confirmed, trigger sales bot and notify operations team.'
        },
        {
            'scenario_code': 'QB_19',
            'scenario_name': 'Recording a presentation',
            'scenario_category': 'Meetings & Additional Services',
            'response_template': 'Your presentation will be recorded using the appropriate platform in accordance with the relevant guidelines. Our team will confirm the recording details with you.',
            'action_type': 'no_action',
            'requires_crm_data': False,
            'context_note': 'Response only. Notify team if recording date confirmed.'
        },
        
        # PAYMENTS & BILLING (20-23)
        {
            'scenario_code': 'QB_20',
            'scenario_name': 'Payment related query',
            'scenario_category': 'Payments & Billing',
            'response_template': 'Thank you for getting in touch. Let me connect you with the relevant team who will be able to assist you with this.',
            'action_type': 'sales_handoff',
            'requires_crm_data': False,
            'context_note': 'Notify sales team. Bot goes silent, sales handles.'
        },
        {
            'scenario_code': 'QB_21',
            'scenario_name': 'Upcoming instalment query',
            'scenario_category': 'Payments & Billing',
            'response_template': 'Your next payment of [Amount] is due on [Due Date]. You will receive a payment link shortly. Please let us know if you have any questions.',
            'action_type': 'crm_read',
            'requires_crm_data': True,
            'context_note': 'Fetch instalment schedule, next due amount and date. Send payment link.'
        },
        {
            'scenario_code': 'QB_22',
            'scenario_name': 'Dispute a charge',
            'scenario_category': 'Payments & Billing',
            'response_template': 'Thank you for raising this. Let me connect you with the relevant team who will review this with you directly.',
            'action_type': 'escalate',
            'requires_crm_data': False,
            'context_note': 'Escalate immediately to Team Lead. Bot goes silent.'
        },
        {
            'scenario_code': 'QB_23',
            'scenario_name': 'Invoice or receipt request',
            'scenario_category': 'Payments & Billing',
            'response_template': 'Sure. Your payment receipt will be shared with you shortly. Please allow a few moments.',
            'action_type': 'crm_read',
            'requires_crm_data': True,
            'context_note': 'Check payment record, send receipt from CRM if available.'
        },
        
        # COMPLAINTS & ESCALATIONS (24-28)
        {
            'scenario_code': 'QB_24',
            'scenario_name': 'No response from team',
            'scenario_category': 'Complaints & Escalations',
            'response_template': 'Please accept my sincere apologies for the delay in responding. I am here to assist you. Kindly share your concern and I will make sure it is addressed immediately.',
            'action_type': 'escalate',
            'requires_crm_data': False,
            'context_note': 'Trigger Team Lead escalation. Flag as urgent.'
        },
        {
            'scenario_code': 'QB_25',
            'scenario_name': 'Missed submission',
            'scenario_category': 'Complaints & Escalations',
            'response_template': 'Please accept our sincere apologies for the inconvenience caused. We acknowledge this situation and are investigating it as a priority. Your order will be marked as priority and we will ensure your resubmission is delivered on time.',
            'action_type': 'escalate',
            'requires_crm_data': True,
            'context_note': 'Mark order priority, escalate to Team Lead immediately.'
        },
        {
            'scenario_code': 'QB_26',
            'scenario_name': 'Wrong submission',
            'scenario_category': 'Complaints & Escalations',
            'response_template': 'Please accept our sincere apologies for this error. We are investigating the matter as a priority and are fully committed to resolving it promptly. As this was our error we will ensure it is corrected immediately.',
            'action_type': 'escalate',
            'requires_crm_data': True,
            'context_note': 'Confirm wrong submission. Notify Team Lead, mark priority.'
        },
        {
            'scenario_code': 'QB_27',
            'scenario_name': 'Stop working on order',
            'scenario_category': 'Complaints & Escalations',
            'response_template': 'Could you please confirm the reason for putting your work on hold? Kindly share your concerns so we can assist you accordingly.',
            'action_type': 'escalate',
            'requires_crm_data': False,
            'context_note': 'Escalate to Sales Team Lead. Do not stop order until management confirms.'
        },
        {
            'scenario_code': 'QB_28',
            'scenario_name': 'Writer complaint or change request',
            'scenario_category': 'Complaints & Escalations',
            'response_template': 'Thank you for sharing your feedback. We do not engage multiple team members for the same assignment as a standard practice. However, I will forward your concern to the team for review.',
            'action_type': 'escalate',
            'requires_crm_data': True,
            'context_note': 'Trigger Team Lead escalation. Log concern against order.'
        },
        
        # ACCOUNT & TECHNICAL (29-33)
        {
            'scenario_code': 'QB_29',
            'scenario_name': 'Portal/account credentials shared',
            'scenario_category': 'Account & Technical',
            'response_template': 'Thank you for sharing your credentials. Let me log in and check the details for you. Please allow up to 15 minutes.',
            'action_type': 'crm_write',
            'requires_crm_data': True,
            'context_note': 'Match with CRM credentials, update if different. Notify team.'
        },
        {
            'scenario_code': 'QB_30',
            'scenario_name': 'App or technical problem',
            'scenario_category': 'Account & Technical',
            'response_template': 'Thank you for bringing this to our attention. Could you kindly share a screenshot of the issue you are experiencing? This will help us assist you more effectively.',
            'action_type': 'escalate',
            'requires_crm_data': False,
            'context_note': 'If screenshot received, escalate to technical team.'
        },
        {
            'scenario_code': 'QB_31',
            'scenario_name': 'Account locked or blocked',
            'scenario_category': 'Account & Technical',
            'response_template': 'Please allow us to check your account and we will update you shortly.',
            'action_type': 'escalate',
            'requires_crm_data': True,
            'context_note': 'Escalate to Team Lead with client details and order ID.'
        },
        {
            'scenario_code': 'QB_32',
            'scenario_name': 'Check pending items on account',
            'scenario_category': 'Account & Technical',
            'response_template': 'Sure. Please allow me a moment to check your account and I will update you shortly.',
            'action_type': 'escalate',
            'requires_crm_data': True,
            'context_note': 'Escalate to Team Lead. Check all active orders, respond with summary.'
        },
        {
            'scenario_code': 'QB_33',
            'scenario_name': 'Not receiving notifications',
            'scenario_category': 'Account & Technical',
            'response_template': 'Thank you for letting us know. Let me check your notification settings and ensure everything is configured correctly.',
            'action_type': 'crm_write',
            'requires_crm_data': True,
            'context_note': 'Check notification preferences, verify WhatsApp/app settings, update if needed.'
        },
        
        # GENERAL & OTHER (34-40)
        {
            'scenario_code': 'QB_34',
            'scenario_name': 'Client shares course material',
            'scenario_category': 'General & Other',
            'response_template': 'Thank you for sharing the material. We have passed it on to the team for review and it will be incorporated into your work accordingly.',
            'action_type': 'no_action',
            'requires_crm_data': False,
            'context_note': 'Response only. Notify team that material received.'
        },
        {
            'scenario_code': 'QB_35',
            'scenario_name': 'Personal documents required',
            'scenario_category': 'General & Other',
            'response_template': 'Thank you. We require your documents as they are needed to complete a specific section of your work. Kindly share them at your earliest convenience.',
            'action_type': 'no_action',
            'requires_crm_data': False,
            'context_note': 'Response only.'
        },
        {
            'scenario_code': 'QB_36',
            'scenario_name': 'Draft email on behalf',
            'scenario_category': 'General & Other',
            'response_template': 'Sure. Please share the details of your concern in full and we will draft the email for you accordingly.',
            'action_type': 'crm_write',
            'requires_crm_data': False,
            'context_note': 'Once details received, draft email and send to client for approval.'
        },
        {
            'scenario_code': 'QB_37',
            'scenario_name': 'No follow-up from supervisor',
            'scenario_category': 'General & Other',
            'response_template': 'We review correspondence on a regular basis. As of now there is no new feedback from your supervisor. If any feedback is received our team will action it immediately and update you.',
            'action_type': 'crm_read',
            'requires_crm_data': True,
            'context_note': 'Check last follow-up date. If beyond threshold, escalate to Team Lead.'
        },
        {
            'scenario_code': 'QB_38',
            'scenario_name': 'Referral discount or loyalty',
            'scenario_category': 'General & Other',
            'response_template': 'Thank you for your continued trust in us. Please allow me to connect you with the right person who can assist you with this.',
            'action_type': 'sales_handoff',
            'requires_crm_data': False,
            'context_note': 'Trigger sales team. Do not confirm discount, leave to sales.'
        },
        {
            'scenario_code': 'QB_39',
            'scenario_name': 'Cancel order',
            'scenario_category': 'General & Other',
            'response_template': 'We are sorry to hear that. Could you kindly share the reason for the cancellation so we can understand your concern better and see how we can help?',
            'action_type': 'escalate',
            'requires_crm_data': True,
            'context_note': 'Do not cancel directly. Escalate to Team Lead immediately with order ID.'
        },
        {
            'scenario_code': 'QB_40',
            'scenario_name': 'Referral inquiry',
            'scenario_category': 'General & Other',
            'response_template': 'Thank you for your interest. Please allow me to connect you with the right team who can assist you with this.',
            'action_type': 'sales_handoff',
            'requires_crm_data': False,
            'context_note': 'Trigger sales team handoff. No further bot action.'
        }
    ]
    
    # Insert all templates
    from uuid import uuid4
    
    op.bulk_insert(
        sa.table(
            'question_bank_templates',
            sa.column('id', postgresql.UUID(as_uuid=True)),
            sa.column('scenario_code', sa.String),
            sa.column('scenario_name', sa.String),
            sa.column('scenario_category', sa.String),
            sa.column('response_template', sa.Text),
            sa.column('action_type', sa.String),
            sa.column('requires_crm_data', sa.Boolean),
            sa.column('context_note', sa.Text),
            sa.column('is_active', sa.Boolean),
            sa.column('created_at', sa.DateTime),
            sa.column('updated_at', sa.DateTime),
        ),
        [
            {
                'id': uuid4(),
                'scenario_code': t['scenario_code'],
                'scenario_name': t['scenario_name'],
                'scenario_category': t['scenario_category'],
                'response_template': t['response_template'],
                'action_type': t['action_type'],
                'requires_crm_data': t['requires_crm_data'],
                'context_note': t.get('context_note'),
                'is_active': True,
                'created_at': datetime.utcnow(),
                'updated_at': datetime.utcnow(),
            }
            for t in templates
        ]
    )


def downgrade():
    """Drop question bank templates table."""
    op.drop_index('ix_qb_template_category', table_name='question_bank_templates')
    op.drop_index('ix_qb_template_scenario_active', table_name='question_bank_templates')
    op.drop_index(op.f('ix_question_bank_templates_scenario_code'), table_name='question_bank_templates')
    op.drop_table('question_bank_templates')
