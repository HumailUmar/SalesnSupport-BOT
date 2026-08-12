"""
Instalment Plan Manager API Controller

Handles instalment plan creation, schedule management, and status updates.
Supports DBA (5 monthly or 4 chapter-wise), MBA (3 monthly), and Single (50/50) plans.
Part of the Engine Room module.
"""

import logging
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status

from src.middleware.auth import get_current_tenant_id
from src.middleware.bot_context import get_verified_bot_id
from src.schemas.instalment import (
    InstalmentCalculationRequest,
    InstalmentCalculationResponse,
    InstalmentPlanCreateRequest,
    InstalmentPlanResponse,
    InstalmentScheduleItem,
    InstalmentScheduleResponse,
    InstalmentStatusUpdateRequest,
)
from src.services.instalment_service import InstalmentService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/engine-room/instalments", tags=["engine-room", "instalments"])


@router.post("/calculate", response_model=InstalmentCalculationResponse, status_code=status.HTTP_200_OK)
async def calculate_instalment_schedule(
    request: InstalmentCalculationRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    """
    Calculate instalment schedule without creating it.
    
    Preview how instalments will be split with exact dates and amounts.
    
    - **order_type**: 'dba_thesis', 'mba_dissertation', or 'single_assignment'
    - **plan_type**: 'monthly', 'chapter_wise', or 'split'
    - **total_amount**: Total order amount
    - **order_deadline**: Final delivery deadline
    - **sale_date**: Date of sale (defaults to today)
    - **chapter_delivery_dates**: For chapter-wise plans (optional)
    """
    try:
        # Override tenant_id/bot_id from auth/verified query param
        request.tenant_id = str(tenant_id)
        request.bot_id = bot_id

        service = InstalmentService()
        calculation = await service.calculate_instalment_schedule(request)
        
        return calculation
        
    except ValueError as e:
        logger.error(f"Instalment calculation error: {e}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e)
        )
    except Exception as e:
        logger.error(f"Unexpected error in calculate_instalment_schedule: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to calculate instalment schedule"
        )


@router.post("/create", response_model=InstalmentPlanResponse, status_code=status.HTTP_201_CREATED)
async def create_instalment_plan(
    request: InstalmentPlanCreateRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    """
    Create an instalment plan with automatic schedule generation.
    
    DBA Thesis:
    - Monthly: Up to 5 instalments, first on sale date, rest monthly
    - Chapter-wise: 4 instalments tied to chapter delivery
    
    MBA Dissertation:
    - Monthly: Up to 3 instalments
    
    Single Assignment:
    - Split: 50% on sale, 50% before delivery
    
    Returns created plan with full schedule automatically entered into CRM.
    """
    try:
        # Override tenant_id/bot_id from auth/verified query param
        request.tenant_id = str(tenant_id)
        request.bot_id = bot_id

        service = InstalmentService()
        plan, schedules = await service.create_instalment_plan(request)
        
        # Convert to response format
        schedule_items = [
            InstalmentScheduleItem(
                instalment_number=s.instalment_number,
                amount=s.amount,
                due_date=s.due_date,
                status=s.status,
                chapter_number=s.chapter_number,
                chapter_name=s.chapter_name,
            )
            for s in schedules
        ]
        
        return InstalmentPlanResponse(
            id=str(plan.id),
            tenant_id=str(plan.tenant_id),
            conversation_id=plan.conversation_id,
            client_id=plan.client_id,
            order_id=plan.order_id,
            order_type=plan.order_type,
            plan_type=plan.plan_type,
            total_amount=plan.total_amount,
            total_instalments=plan.total_instalments,
            order_deadline=plan.order_deadline,
            sale_date=plan.sale_date,
            status=plan.status,
            missed_instalments_count=plan.missed_instalments_count or 0,
            follow_up_sequence_triggered=plan.follow_up_sequence_triggered or False,
            schedules=schedule_items,
            created_at=plan.created_at,
            updated_at=plan.updated_at,
            completed_at=plan.completed_at
        )
        
    except ValueError as e:
        logger.error(f"Instalment plan creation error: {e}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e)
        )
    except Exception as e:
        logger.error(f"Unexpected error in create_instalment_plan: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to create instalment plan"
        )


@router.get("/{plan_id}", response_model=InstalmentPlanResponse, status_code=status.HTTP_200_OK)
async def get_instalment_plan(
    plan_id: str,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    Get instalment plan details.
    
    Returns plan information and full schedule with payment status.
    """
    try:
        service = InstalmentService()
        result = await service.get_plan_with_schedule(
            plan_id=plan_id
        )
        
        if not result:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Instalment plan not found: {plan_id}"
            )
        
        plan, schedules = result
        
        # Convert schedules to response format
        schedule_items = [
            {
                "instalment_number": s.instalment_number,
                "amount": s.amount,
                "due_date": s.due_date,
                "status": s.status,
                "paid_date": s.paid_date,
                "chapter_number": s.chapter_number,
                "chapter_name": s.chapter_name,
                "reminder_sent": s.reminder_sent,
                "follow_up_count": s.follow_up_count,
            }
            for s in schedules
        ]
        
        return InstalmentPlanResponse(
            id=str(plan.id),
            tenant_id=str(plan.tenant_id),
            conversation_id=plan.conversation_id,
            client_id=plan.client_id,
            order_id=plan.order_id,
            order_type=plan.order_type,
            plan_type=plan.plan_type,
            total_amount=plan.total_amount,
            total_instalments=plan.total_instalments,
            order_deadline=plan.order_deadline,
            sale_date=plan.sale_date,
            status=plan.status,
            missed_instalments_count=plan.missed_instalments_count or 0,
            follow_up_sequence_triggered=plan.follow_up_sequence_triggered or False,
            schedules=schedule_items,
            completed_at=plan.completed_at,
            created_at=plan.created_at,
            updated_at=plan.updated_at
        )
        
    except Exception as e:
        logger.error(f"Unexpected error in get_instalment_plan: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve instalment plan"
        )


@router.get("/{plan_id}/schedule", response_model=InstalmentScheduleResponse, status_code=status.HTTP_200_OK)
async def get_instalment_schedule(
    plan_id: str,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    Get instalment schedule for a plan.
    
    Returns just the schedule items without full plan details.
    """
    try:
        service = InstalmentService()
        result = await service.get_plan_with_schedule(plan_id=plan_id)
        
        if not result:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Instalment schedule not found for plan: {plan_id}"
            )
        
        plan, schedules = result
        
        schedule_items = [
            {
                "instalment_number": s.instalment_number,
                "amount": s.amount,
                "due_date": s.due_date,
                "status": s.status,
                "paid_date": s.paid_date,
                "chapter_number": s.chapter_number,
                "chapter_name": s.chapter_name,
                "reminder_sent": s.reminder_sent,
                "follow_up_count": s.follow_up_count,
            }
            for s in schedules
        ]
        
        return InstalmentScheduleResponse(
            plan_id=plan_id,
            total_amount=plan.total_amount,
            total_instalments=plan.total_instalments,
            instalments=schedule_items
        )
        
    except Exception as e:
        logger.error(f"Unexpected error in get_instalment_schedule: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve instalment schedule"
        )


@router.put("/update-status", status_code=status.HTTP_200_OK)
async def update_instalment_status(
    request: InstalmentStatusUpdateRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    Update instalment payment status.
    
    Mark instalment as paid, overdue, or waived.
    Automatically updates plan totals and completion status.
    """
    try:
        service = InstalmentService()
        success = await service.update_instalment_status(
            plan_id=request.plan_id,
            instalment_number=request.instalment_number,
            status=request.status,
            payment_id=request.payment_id,
            tenant_id=str(tenant_id)
        )
        
        if not success:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Instalment not found: plan={request.plan_id}, number={request.instalment_number}"
            )
        
        return {
            "success": True,
            "message": f"Instalment #{request.instalment_number} marked as {request.status}"
        }
        
    except ValueError as e:
        logger.error(f"Instalment status update error: {e}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e)
        )
    except Exception as e:
        logger.error(f"Unexpected error in update_instalment_status: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update instalment status"
        )
