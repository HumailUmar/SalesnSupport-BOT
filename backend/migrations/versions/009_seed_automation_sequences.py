"""Seed default automation sequences for all 6 TRD triggers.

Revision ID: 009_seed_automation_sequences
Revises: 008_instalment_pre_due
Create Date: 2026-07-08

Seeds one default sequence per TRD §4.5.1 trigger event:
  1. mid_negotiation_silence
  2. post_quote_silence
  3. post_agreement_silence
  4. payment_link_sent_standard
  5. payment_link_sent_urgent (compressed cadence — TRD §4.5.1)
  6. missed_instalment

Each sequence targets a single seed tenant (any tenant) so admins can either
use these as-is or clone them. Tenants added later can copy these via the
admin API. If no tenants exist yet, this migration seeds nothing.
"""

import json
import uuid
from datetime import datetime
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic
revision = '009_seed_automation_sequences'
down_revision = '008_instalment_pre_due'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# Default sequence definitions.
# Each item: (name, trigger_event, client_type, description, [ steps ])
# A step is (step_number, delay_hours, message_template, crm_action, crm_action_data, is_final, escalate_if_no_response).
_DEFAULT_SEQUENCES = [
    (
        "Mid-Negotiation Silence — Default",
        "mid_negotiation_silence",
        "all",
        "TRD §4.5.1 — client stops responding during discussion.",
        [
            (1, 2, "Just checking in — did you have any questions about the details we discussed?",
             "add_comment", {"comment": "Follow-up 1 sent (mid-negotiation silence)", "target": "lead"}, False, False),
            (2, 24, "Wanted to make sure you got my last message. Happy to answer anything.",
             "update_lead_status", {"new_status": "Follow-up 2"}, False, False),
            (3, 48, "Last check-in on this — let me know if you'd like to proceed or if you have questions.",
             "add_comment", {"comment": "Follow-up 3 — final before escalation", "target": "lead"}, True, True),
        ],
    ),
    (
        "Post-Quote Silence — Default",
        "post_quote_silence",
        "all",
        "TRD §4.5.1 — client received quote but did not respond.",
        [
            (1, 4, "Just checking — would you like me to hold this rate for you?",
             "add_comment", {"comment": "Quote reminder 1 sent", "target": "lead"}, False, False),
            (2, 20, "Wanted to remind you the quote I shared is valid for 24 hours from send. Happy to proceed whenever you're ready.",
             "update_lead_status", {"new_status": "Quote Reminded"}, False, False),
            (3, 48, "This will be my last check on this quote. Let me know if you'd like to proceed.",
             "add_comment", {"comment": "Final quote reminder — escalating", "target": "lead"}, True, True),
        ],
    ),
    (
        "Post-Agreement Silence — Default",
        "post_agreement_silence",
        "all",
        "TRD §4.5.1 — client agreed but did not complete payment.",
        [
            (1, 1, "Here is your payment link again — let me know if you have any issues opening it.",
             "add_comment", {"comment": "Payment reminder 1 sent", "target": "lead"}, False, False),
            (2, 6, "Just checking — were you able to complete the payment? I can send an alternative link if needed.",
             "update_lead_status", {"new_status": "Awaiting Payment"}, False, False),
            (3, 24, "I want to make sure your order is not delayed — please let me know if you have any issues with the payment.",
             "add_comment", {"comment": "Payment reminder 3 — escalating", "target": "lead"}, True, True),
        ],
    ),
    (
        "Payment Link Sent — Standard",
        "payment_link_sent_standard",
        "all",
        "TRD §4.5.1 — standard cadence after payment link sent.",
        [
            (1, 3, "Did you get the payment link? Let me know if you'd like it resent.",
             "add_comment", {"comment": "Standard payment reminder 1", "target": "lead"}, False, False),
            (2, 12, "Following up — would you prefer a different payment method (Stripe/Meezan)?",
             "update_lead_status", {"new_status": "Payment Follow-up"}, False, False),
            (3, 36, "Last check on this payment — please let me know if you need any assistance.",
             "add_comment", {"comment": "Standard payment reminder final — escalating", "target": "lead"}, True, True),
        ],
    ),
    (
        "Payment Link Sent — Urgent",
        "payment_link_sent_urgent",
        "all",
        "TRD §4.5.1 — compressed cadence for urgent orders.",
        [
            (1, 1, "Just making sure — did the payment link arrive? For urgent orders we need to confirm quickly.",
             "add_comment", {"comment": "Urgent payment reminder 1", "target": "lead"}, False, False),
            (2, 2, "Following up on the urgent payment — let me know if you need me to resend the link.",
             "update_lead_status", {"new_status": "Urgent Payment Follow-up"}, False, False),
            (3, 4, "Third check on this urgent payment — please respond so we can start work on time.",
             "add_comment", {"comment": "Urgent payment reminder 3", "target": "lead"}, False, False),
            (4, 8, "This is my final follow-up on your urgent order payment — please confirm ASAP.",
             "add_comment", {"comment": "Urgent payment reminder final — escalating", "target": "lead"}, True, True),
        ],
    ),
    (
        "Missed Instalment — Default",
        "missed_instalment",
        "all",
        "TRD §4.4.7 / §4.5.1 — instalment payment reminders + Hold escalation.",
        [
            (1, 24, "Reminder: your instalment payment is due today. Please complete it to avoid delay.",
             "add_comment", {"comment": "Instalment reminder 1", "target": "order"}, False, False),
            (2, 48, "Following up — your instalment is now overdue. Please pay as soon as possible.",
             "update_lead_status", {"new_status": "Instalment Overdue"}, False, False),
            (3, 72, "Your instalment remains unpaid — please contact us if you need to discuss the schedule.",
             "mark_priority", {"reason": "Instalment unpaid — client unresponsive"}, True, True),
        ],
    ),
]


def upgrade() -> None:
    """Seed one copy of each default sequence per existing tenant.

    If no tenants exist yet, this migration is a no-op — sequences will be
    created lazily by the admin API when tenants sign up.
    """
    conn = op.get_bind()

    tenants = list(conn.execute(sa.text("SELECT id FROM tenants LIMIT 50")).fetchall())
    if not tenants:
        return

    now = datetime.utcnow()

    for tenant in tenants:
        tenant_id = tenant[0]
        for name, trigger, client_type, description, steps in _DEFAULT_SEQUENCES:
            # Skip if already seeded (idempotency).
            existing = conn.execute(
                sa.text(
                    "SELECT id FROM automation_sequences "
                    "WHERE tenant_id = :tid AND name = :nm AND trigger_event = :tr LIMIT 1"
                ),
                {"tid": tenant_id, "nm": name, "tr": trigger},
            ).fetchone()
            if existing:
                continue

            seq_id = str(uuid.uuid4())
            conn.execute(
                sa.text(
                    """
                    INSERT INTO automation_sequences
                        (id, tenant_id, name, trigger_event, client_type,
                         is_active, priority, description, created_at, updated_at)
                    VALUES
                        (:id, :tid, :nm, :tr, :ct,
                         true, 10, :desc, :now, :now)
                    """
                ),
                {
                    "id": seq_id, "tid": tenant_id, "nm": name, "tr": trigger,
                    "ct": client_type, "desc": description, "now": now,
                },
            )

            for (step_number, delay_hours, message_template, crm_action,
                 crm_action_data, is_final, escalate_if_no_response) in steps:
                conn.execute(
                    sa.text(
                        """
                        INSERT INTO automation_steps
                            (id, sequence_id, step_number, delay_hours, message_template,
                             crm_action, crm_action_data, is_final_step,
                             escalate_if_no_response, created_at, updated_at)
                        VALUES
                            (:id, :sid, :num, :delay, :msg,
                             :action, CAST(:data AS jsonb), :final,
                             :esc, :now, :now)
                        """
                    ),
                    {
                        "id": str(uuid.uuid4()),
                        "sid": seq_id,
                        "num": step_number,
                        "delay": delay_hours,
                        "msg": message_template,
                        "action": crm_action,
                        "data": json.dumps(crm_action_data),
                        "final": is_final,
                        "esc": escalate_if_no_response,
                        "now": now,
                    },
                )


def downgrade() -> None:
    """Remove the seeded default sequences (identified by exact name)."""
    conn = op.get_bind()
    for name, trigger, *_ in _DEFAULT_SEQUENCES:
        conn.execute(
            sa.text(
                "DELETE FROM automation_steps WHERE sequence_id IN ("
                "SELECT id FROM automation_sequences WHERE name = :nm AND trigger_event = :tr)"
            ),
            {"nm": name, "tr": trigger},
        )
        conn.execute(
            sa.text("DELETE FROM automation_sequences WHERE name = :nm AND trigger_event = :tr"),
            {"nm": name, "tr": trigger},
        )
