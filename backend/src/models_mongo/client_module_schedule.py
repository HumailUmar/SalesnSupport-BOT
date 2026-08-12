"""ClientModuleSchedule model — tracks upcoming module/assignment schedule for recurring clients."""

from datetime import date
from typing import Any

from beanie import Indexed

from src.models_mongo.base import MongoBaseDocument

class ClientModuleSchedule(MongoBaseDocument):
    """Tracks upcoming module/assignment schedule for recurring clients, enabling instant recurring quotes."""

    tenant_id: str
    client_id: Indexed(str)  # type: ignore[valid-type]
    client_phone: Indexed(str) | None = None  # type: ignore[valid-type]
    client_email: Indexed(str) | None = None  # type: ignore[valid-type]
    # Optional since Phase F. These were required columns, which meant a
    # returning-customer schedule — an idea that applies to any business with
    # repeat purchases — could only be created for an academic client.
    university: str | None = None
    degree: str | None = None
    course_code: str | None = None
    course_name: str | None = None
    module_code: Indexed(str) | None = None  # type: ignore[valid-type]
    module_name: str
    assignment_number: int | None = None
    assignment_type: str
    due_date: Indexed(date)  # type: ignore[valid-type]
    semester: str | None = None
    academic_year: str | None = None
    status: str = "scheduled"
    order_id: Indexed(str) | None = None  # type: ignore[valid-type]
    order_placed_date: date | None = None
    order_completed_date: date | None = None
    last_quoted_price: str | None = None
    last_paid_price: str | None = None
    is_urgent: bool = False
    is_bundle_part: bool = False
    crm_order_id: Indexed(str) | None = None  # type: ignore[valid-type]
    crm_client_id: Indexed(str) | None = None  # type: ignore[valid-type]
    notes: str | None = None
    custom_data: dict[str, Any] | None = None

    class Settings:
        name = "client_module_schedules"

    @property
    def is_due_soon(self) -> bool:
        """Check if assignment is due within 7 days."""
        if self.status != "scheduled":
            return False
        return (self.due_date - date.today()).days <= 7

    @property
    def is_overdue(self) -> bool:
        """Check if assignment is overdue."""
        if self.status != "scheduled":
            return False
        return self.due_date < date.today()
