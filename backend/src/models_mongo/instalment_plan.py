"""Instalment payment schedule configuration and per-instalment schedule entries for DBA/MBA/Single Assignment orders."""

from datetime import date, datetime

from beanie import Indexed
from pydantic import Field

from src.models_mongo.base import MongoBaseDocument

class InstalmentPlan(MongoBaseDocument):
    """Instalment plan configuration (DBA thesis, MBA dissertation, single assignment)."""

    tenant_id: Indexed(str)  # type: ignore[valid-type]
    # Which bot this instalment plan belongs to. Nullable for rows created
    # before the multi-bot migration backfilled it -- treat null as "Bot #1".
    bot_id: Indexed(str) | None = None  # type: ignore[valid-type]
    conversation_id: Indexed(str)  # type: ignore[valid-type]
    client_id: Indexed(str)  # type: ignore[valid-type]
    order_id: Indexed(str) | None = None  # type: ignore[valid-type]
    order_type: str
    plan_type: str
    total_amount: float
    amount_paid: float = 0.0
    amount_pending: float
    total_instalments: int
    instalments_paid: int = 0
    order_deadline: date
    sale_date: date = Field(default_factory=lambda: datetime.utcnow().date())
    status: str | None = "active"
    missed_instalments_count: int | None = 0
    last_missed_instalment_date: date | None = None
    follow_up_sequence_triggered: bool | None = False
    notes: str | None = None
    completed_at: datetime | None = None

    class Settings:
        name = "instalment_plans"

    def complete_plan(self) -> None:
        """Mark plan as completed when all instalments are paid."""
        self.status = "completed"
        self.completed_at = datetime.utcnow()

    def put_on_hold(self, reason: str) -> None:
        """Put plan on hold due to missed payments."""
        self.status = "on_hold"
        self.notes = f"On hold: {reason}"

class InstalmentSchedule(MongoBaseDocument):
    """A single instalment entry within an InstalmentPlan (due date, amount, status)."""

    plan_id: Indexed(str)  # type: ignore[valid-type]
    instalment_number: int
    amount: float
    due_date: Indexed(date)  # type: ignore[valid-type]
    status: str | None = "pending"
    paid_date: date | None = None
    payment_id: str | None = None
    chapter_number: int | None = None
    chapter_name: str | None = None
    reminder_sent: bool | None = False
    reminder_sent_at: datetime | None = None
    follow_up_count: int | None = 0
    notes: str | None = None

    class Settings:
        name = "instalment_schedules"

    def is_overdue(self) -> bool:
        """Check if instalment is overdue."""
        return self.status == "pending" and datetime.utcnow().date() > self.due_date

    def mark_paid(self, payment_id: str | None = None) -> None:
        """Mark instalment as paid."""
        self.status = "paid"
        self.paid_date = datetime.utcnow().date()
        if payment_id:
            self.payment_id = payment_id

    def mark_overdue(self) -> None:
        """Mark instalment as overdue."""
        if self.status == "pending":
            self.status = "overdue"

    def send_reminder(self) -> None:
        """Mark that a reminder was sent."""
        self.reminder_sent = True
        self.reminder_sent_at = datetime.utcnow()
        self.follow_up_count = (self.follow_up_count or 0) + 1
