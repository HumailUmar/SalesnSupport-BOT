"""Schemas for admin-defined instalment plan templates."""

from datetime import date, datetime
from typing import Any, Optional

from pydantic import BaseModel, Field

from src.models_mongo.instalment_plan_template import Cadence, SplitRule


class PlanTemplateCreateRequest(BaseModel):
    code: str = Field(..., min_length=1, max_length=64, description="Your identifier for this plan")
    name: str = Field(..., min_length=1, max_length=200)
    description: Optional[str] = None
    task_name: Optional[str] = Field(
        None, description="Pricing-table task this plan applies to. Null = every task."
    )

    split_rule: SplitRule = SplitRule.EQUAL
    cadence: Cadence = Cadence.MONTHLY

    instalment_count: Optional[int] = Field(
        None, ge=1, description="Fixed number of instalments. Null = as many as the cadence fits."
    )
    max_instalments: Optional[int] = Field(
        None, ge=1, description="Upper bound when instalment_count is null."
    )
    percentages: Optional[list[float]] = Field(
        None, description="Per-instalment percentages. Must sum to 100. Required for the 'percentages' split."
    )

    first_due_on_sale: bool = True
    due_buffer_days: int = Field(
        3, ge=0, description="Days before a milestone or the deadline that a payment falls due"
    )
    max_months_span: Optional[int] = Field(
        12, ge=1, description="Never schedule beyond this many months from the sale date. Null = unbounded."
    )
    milestone_labels: Optional[list[str]] = Field(
        None, description="Per-instalment labels, applied in order"
    )


class PlanTemplateUpdateRequest(BaseModel):
    """Partial update — only fields explicitly set are applied. `code` is
    immutable; it's what existing plans reference."""

    name: Optional[str] = Field(None, min_length=1, max_length=200)
    description: Optional[str] = None
    task_name: Optional[str] = Field(None, description="Null is ignored on update; send '*' to clear back to all tasks")
    split_rule: Optional[SplitRule] = None
    cadence: Optional[Cadence] = None
    instalment_count: Optional[int] = Field(None, ge=1)
    max_instalments: Optional[int] = Field(None, ge=1)
    percentages: Optional[list[float]] = None
    first_due_on_sale: Optional[bool] = None
    due_buffer_days: Optional[int] = Field(None, ge=0)
    max_months_span: Optional[int] = Field(None, ge=1)
    milestone_labels: Optional[list[str]] = None
    is_active: Optional[bool] = None


class PlanTemplateResponse(BaseModel):
    id: str
    tenant_id: str
    bot_id: Optional[str] = None
    code: str
    name: str
    description: Optional[str] = None
    task_name: Optional[str] = None
    split_rule: SplitRule
    cadence: Cadence
    instalment_count: Optional[int] = None
    max_instalments: Optional[int] = None
    percentages: Optional[list[float]] = None
    first_due_on_sale: bool
    due_buffer_days: int
    max_months_span: Optional[int] = None
    milestone_labels: Optional[list[str]] = None
    is_active: Optional[bool] = True
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class PlanPreviewRequest(BaseModel):
    """Preview a schedule without persisting anything — lets an admin see what
    a template actually produces before offering it to a client."""

    total_amount: float = Field(..., gt=0)
    order_deadline: date
    sale_date: Optional[date] = None
    supplied_dates: Optional[list[date]] = Field(
        None, description="Milestone/delivery dates, for the 'on supplied dates' cadence"
    )


class PlanPreviewResponse(BaseModel):
    schedule: list[dict[str, Any]]
    total: float
