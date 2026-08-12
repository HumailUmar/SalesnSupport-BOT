# MIGRATION STATUS: Partially migrated
# Some complex queries remain and need manual conversion:
# - func.count/sum/max/min → MongoDB aggregation pipeline
# - JOINs → MongoDB $lookup in aggregation
# - GROUP BY → MongoDB $group in aggregation
# - Complex WHERE → MongoDB query operators
# See MongoDB aggregation docs: https://docs.mongodb.com/manual/aggregation/

# TODO: Complex query migration needed - contains JOINs/aggregations
"""
Instalment Schemas

Request/response schemas for instalment plan management.
"""

from datetime import date, datetime
from typing import List, Optional

from pydantic import BaseModel, Field, field_validator

class InstalmentScheduleItem(BaseModel):
    """Single instalment in a payment schedule."""
    instalment_number: int = Field(..., description="Instalment number (1, 2, 3...)")
    amount: float = Field(..., gt=0, description="Instalment amount")
    due_date: date = Field(..., description="Due date")
    status: str = Field(..., description="pending, paid, overdue, waived")
    paid_date: Optional[date] = Field(None, description="Date when paid")
    chapter_number: Optional[int] = Field(None, description="Chapter number (for chapter-wise)")
    chapter_name: Optional[str] = Field(None, description="Chapter name")
    reminder_sent: bool = Field(default=False, description="Whether reminder was sent")
    follow_up_count: int = Field(default=0, description="Number of follow-ups sent")

class InstalmentPlanCreateRequest(BaseModel):
    """Request to create an instalment plan."""
    tenant_id: str = Field(..., description="Tenant/Product ID")
    bot_id: Optional[str] = Field(None, description="Bot ID (overridden from verified query param)")
    conversation_id: str = Field(..., description="Conversation ID")
    client_id: str = Field(..., description="Client identifier")
    order_id: Optional[str] = Field(None, description="CRM Order ID")
    
    # Both are resolved against the tenant's own InstalmentPlanTemplate rows at
    # request time, so neither carries a fixed vocabulary here. `order_type` is
    # the pricing task the plan is for (matched against a template's
    # `task_name`); `plan_type` identifies the plan itself by `code` or by the
    # `name` an admin gave it on the Instalment Manager page. Validating them
    # against a hardcoded enum is what rejected every admin-defined plan --
    # see InstalmentService._resolve_template.
    order_type: str = Field(..., description="Pricing task name the plan is for, e.g. 'Marketing Assignment'")
    plan_type: str = Field(..., description="Instalment plan template code or name, e.g. 'marketing_3_monthly'")
    
    total_amount: float = Field(..., gt=0, description="Total order amount")
    order_deadline: date = Field(..., description="Order delivery deadline")
    sale_date: Optional[date] = Field(None, description="Sale date (defaults to today)")
    
    # For chapter-wise plans
    chapter_delivery_dates: Optional[List[date]] = Field(
        None, 
        description="Expected chapter delivery dates (for chapter-wise DBA plans)"
    )

    # For module_bundle plans — one instalment per assignment delivery.
    assignment_delivery_dates: Optional[List[date]] = Field(
        None,
        description="Expected assignment delivery dates (for module bundle per_assignment plans, TRD §S12)")
    
    # How MANY milestone dates a plan needs is a property of its template
    # (`instalment_count` / `first_due_on_sale` / cadence), which this schema
    # cannot see -- so only the order is checked here. A short list is caught
    # by InstalmentTemplateService.build_schedule, which names the plan and
    # says exactly how many more dates it needs.
    @field_validator('chapter_delivery_dates')
    @classmethod
    def validate_chapter_dates(cls, v, info):
        if v and v != sorted(v):
            raise ValueError('chapter_delivery_dates must be in ascending order')
        return v

    @field_validator('assignment_delivery_dates')
    @classmethod
    def validate_assignment_dates(cls, v, info):
        if v and v != sorted(v):
            raise ValueError('assignment_delivery_dates must be in ascending order')
        return v

class InstalmentPlanResponse(BaseModel):
    """Response with instalment plan details."""
    id: str
    tenant_id: str
    conversation_id: str
    client_id: str
    order_id: Optional[str]
    
    order_type: str
    plan_type: str
    total_amount: float
    total_instalments: int
    
    order_deadline: date
    sale_date: date
    
    status: str = Field(..., description="active, completed, on_hold, cancelled")
    missed_instalments_count: int
    follow_up_sequence_triggered: bool
    
    schedules: List[InstalmentScheduleItem] = Field(default_factory=list)
    
    created_at: datetime
    updated_at: datetime
    completed_at: Optional[datetime]
    
    class Config:
        from_attributes = True

class InstalmentScheduleResponse(BaseModel):
    """Response with just the schedule items."""
    plan_id: str
    total_amount: float
    total_instalments: int
    instalments: List[InstalmentScheduleItem]

class InstalmentStatusUpdateRequest(BaseModel):
    """Request to update instalment status."""
    plan_id: str = Field(..., description="Instalment plan ID")
    instalment_number: int = Field(..., description="Which instalment to update")
    status: str = Field(..., description="New status: paid, overdue, waived")
    payment_id: Optional[str] = Field(None, description="Payment ID if marking as paid")
    
    @field_validator('status')
    @classmethod
    def validate_status(cls, v):
        valid_statuses = ['pending', 'paid', 'overdue', 'waived']
        if v not in valid_statuses:
            raise ValueError(f'status must be one of: {", ".join(valid_statuses)}')
        return v

class InstalmentReminderRequest(BaseModel):
    """Request to send instalment reminder."""
    plan_id: str = Field(..., description="Instalment plan ID")
    instalment_number: int = Field(..., description="Which instalment")

class InstalmentOverdueListResponse(BaseModel):
    """Response with list of overdue instalments."""
    overdue_instalments: List[dict] = Field(..., description="List of overdue instalment details")
    total_overdue: int
    total_overdue_amount: float

class InstalmentPlanListRequest(BaseModel):
    """Request to list instalment plans."""
    tenant_id: str
    client_id: Optional[str] = None
    order_id: Optional[str] = None
    status: Optional[str] = None
    overdue_only: bool = Field(default=False, description="Only return plans with overdue instalments")

class InstalmentPlanListResponse(BaseModel):
    """Response with list of instalment plans."""
    plans: List[InstalmentPlanResponse]
    total_count: int

class InstalmentCalculationRequest(BaseModel):
    """Request to calculate instalment schedule before creating."""
    tenant_id: Optional[str] = Field(None, description="Tenant ID (auto-filled from auth)")
    bot_id: Optional[str] = Field(None, description="Bot ID (overridden from verified query param)")
    order_type: str
    plan_type: str
    total_amount: float
    order_deadline: date
    sale_date: Optional[date] = None
    chapter_delivery_dates: Optional[List[date]] = None
    assignment_delivery_dates: Optional[List[date]] = Field(
        None,
        description="Expected assignment delivery dates (for module bundle per_assignment plans, TRD §S12)")

class InstalmentCalculationResponse(BaseModel):
    """Response with calculated instalment schedule."""
    order_type: str
    plan_type: str
    total_amount: float
    total_instalments: int
    calculated_instalments: List[InstalmentScheduleItem]
    first_payment_date: date
    last_payment_date: date
    notes: Optional[str] = Field(None, description="Important notes about the schedule")
