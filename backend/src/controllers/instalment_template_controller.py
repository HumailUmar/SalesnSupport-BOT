"""Admin-defined instalment plan template API.

Sits alongside `instalment_controller.py`, which still serves the legacy fixed
order types for the tenant that hasn't migrated.
"""

import logging
from datetime import date
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import ValidationError

from src.middleware.auth import get_current_tenant_id
from src.middleware.bot_context import get_verified_bot_id
from src.schemas.instalment_template import (
    PlanPreviewRequest,
    PlanPreviewResponse,
    PlanTemplateCreateRequest,
    PlanTemplateResponse,
    PlanTemplateUpdateRequest,
)
from src.services.instalment_template_service import InstalmentTemplateService

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1/engine-room/instalment-plans", tags=["engine-room", "instalment-plans"]
)


def _to_response(template) -> PlanTemplateResponse:
    return PlanTemplateResponse(
        id=str(template.id),
        tenant_id=template.tenant_id,
        bot_id=template.bot_id,
        code=template.code,
        name=template.name,
        description=template.description,
        task_name=template.task_name,
        split_rule=template.split_rule,
        cadence=template.cadence,
        instalment_count=template.instalment_count,
        max_instalments=template.max_instalments,
        percentages=template.percentages,
        first_due_on_sale=template.first_due_on_sale,
        due_buffer_days=template.due_buffer_days,
        max_months_span=template.max_months_span,
        milestone_labels=template.milestone_labels,
        is_active=template.is_active,
        created_at=getattr(template, "created_at", None),
        updated_at=getattr(template, "updated_at", None),
    )


@router.get("", response_model=list[PlanTemplateResponse], status_code=status.HTTP_200_OK)
async def list_plan_templates(
    active_only: bool = True,
    tenant_id: UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    templates = await InstalmentTemplateService().list_templates(
        str(tenant_id), bot_id, active_only=active_only
    )
    return [_to_response(t) for t in templates]


@router.post("", response_model=PlanTemplateResponse, status_code=status.HTTP_201_CREATED)
async def create_plan_template(
    request: PlanTemplateCreateRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    service = InstalmentTemplateService()
    if await service.get_template(str(tenant_id), bot_id, request.code):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"A plan with code '{request.code}' already exists for this bot.",
        )

    try:
        template = await service.create_template(str(tenant_id), bot_id, **request.model_dump())
    except ValidationError as e:
        # Most likely a percentages list that doesn't sum to 100 — a real
        # configuration error worth reporting precisely rather than as a 500.
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))

    return _to_response(template)


@router.put("/{code}", response_model=PlanTemplateResponse, status_code=status.HTTP_200_OK)
async def update_plan_template(
    code: str,
    request: PlanTemplateUpdateRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    try:
        template = await InstalmentTemplateService().update_template(
            str(tenant_id), bot_id, code, request.model_dump(exclude_unset=True)
        )
    except (ValidationError, ValueError) as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))

    if not template:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"No plan template with code '{code}'"
        )
    return _to_response(template)


@router.delete("/{code}", status_code=status.HTTP_200_OK)
async def delete_plan_template(
    code: str,
    tenant_id: UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    deleted = await InstalmentTemplateService().delete_template(str(tenant_id), bot_id, code)
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"No plan template with code '{code}'"
        )
    return {"success": True}


@router.post("/{code}/preview", response_model=PlanPreviewResponse, status_code=status.HTTP_200_OK)
async def preview_plan(
    code: str,
    request: PlanPreviewRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    """Show the schedule a template would produce, without saving anything.

    Worth having because a plan's shape is now admin-authored: an admin who sets
    a cadence and a cap should be able to see the resulting dates and amounts
    before a client ever does.
    """
    service = InstalmentTemplateService()
    template = await service.get_template(str(tenant_id), bot_id, code)
    if not template:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"No plan template with code '{code}'"
        )

    try:
        schedule = service.build_schedule(
            template,
            request.total_amount,
            request.sale_date or date.today(),
            request.order_deadline,
            request.supplied_dates,
        )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))

    return PlanPreviewResponse(
        schedule=[
            {**item, "due_date": item["due_date"].isoformat()} for item in schedule
        ],
        total=round(sum(item["amount"] for item in schedule), 2),
    )
