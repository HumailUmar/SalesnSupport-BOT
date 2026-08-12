"""
CRM Bridge API Controller

Thin API layer for CodeIgniter 3.1 CRM operations.
Handles client, order, lead, and instalment operations.
Part of the Engine Room module.
"""

import logging
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status

from src.middleware.auth import get_current_tenant_id
from src.middleware.bot_context import get_verified_bot_id
from src.schemas.crm_bridge import (
    ClientCreateRequest,
    ClientListResponse,
    ClientResponse,
    CredentialsResponse,
    FeedbackLogRequest,
    FeedbackResponse,
    LeadAddCommentRequest,
    LeadUpdateStatusRequest,
    MarkPriorityRequest,
    MarkPriorityResponse,
    OrderAddCommentRequest,
    OrderCreateRequest,
    OrderDeadlineResponse,
    OrderGradesResponse,
    OrderListResponse,
    OrderResponse,
    OrderSubmissionResponse,
    OrderUpdateRequest,
    RecurringServiceScheduleResponse,
    TeamNotificationRequest,
    TeamNotificationResponse,
)
from src.services.crm_bridge_service import CRMBridgeService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/engine-room/crm", tags=["engine-room", "crm"])


# ============================================================================
# Client Operations
# ============================================================================

@router.get("/client", response_model=ClientResponse, status_code=status.HTTP_200_OK)
async def find_client(
    phone_number: str,
    tenant_id: UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    """
    Find client by phone number.

    Returns client profile if found, 404 if not found.
    """
    try:
        service = CRMBridgeService()
        client = await service.find_client(
            phone_number=phone_number,
            tenant_id=str(tenant_id),
            bot_id=bot_id,
        )
        
        if not client:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Client not found with phone: {phone_number}"
            )
        
        return client
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error in find_client: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to find client"
        )


@router.get("/support-clients", response_model=ClientListResponse, status_code=status.HTTP_200_OK)
async def list_clients(
    has_orders: bool = False,
    limit: int = 50,
    tenant_id: UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    """
    Enumerate clients belonging to this bot/tenant.

    Backs the support-client directory (SUPPORT_BOT_IMPLEMENTATION.md §12.3)
    — served from the local fallback store, scoped by bot_id the same
    OR-NULL way `GET /client` is.

    NOT at `/clients` (what §12.3 originally asked for): that exact path is
    already claimed by `dashboard_controller.get_crm_clients`, a pre-existing
    sales-analytics endpoint (derived from NegotiationState/Payment, unrelated
    shape) registered at the same literal path. That route silently shadowed
    this one until this was caught and moved — see SUPPORT_BOT_IMPLEMENTATION.md
    §12.7.
    """
    try:
        service = CRMBridgeService()
        return await service.list_clients(
            tenant_id=str(tenant_id),
            bot_id=bot_id,
            has_orders=has_orders,
            limit=min(limit, 200),
        )
    except Exception as e:
        logger.error(f"Unexpected error in list_clients: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to list clients",
        )


@router.post("/client", response_model=ClientResponse, status_code=status.HTTP_201_CREATED)
async def create_client(
    request: ClientCreateRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    """
    Create new client profile in CRM.

    Returns created client with generated client_id.
    """
    try:
        # Override tenant_id/bot_id from auth/verified query param
        request.tenant_id = str(tenant_id)
        request.bot_id = bot_id

        service = CRMBridgeService()
        client = await service.create_client(request)
        
        return client
        
    except ValueError as e:
        logger.error(f"Client creation error: {e}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e)
        )
    except Exception as e:
        logger.error(f"Unexpected error in create_client: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to create client"
        )


@router.put("/client/{client_id}", response_model=ClientResponse, status_code=status.HTTP_200_OK)
async def update_client(
    client_id: str,
    request: dict,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    Update client profile in CRM.
    
    Pass any fields to update (name, email, phone, etc.).
    """
    try:
        from pydantic import BaseModel
        
        class UpdateRequest(BaseModel):
            client_id: str
            tenant_id: str
            
        update_request = UpdateRequest(
            client_id=client_id,
            tenant_id=str(tenant_id)
        )
        
        # Add all fields from request
        for key, value in request.items():
            setattr(update_request, key, value)
        
        service = CRMBridgeService()
        client = await service.update_client(update_request)
        
        return client
        
    except ValueError as e:
        logger.error(f"Client update error: {e}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e)
        )
    except Exception as e:
        logger.error(f"Unexpected error in update_client: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update client"
        )


# ============================================================================
# Order Operations
# ============================================================================

@router.post("/order", response_model=OrderResponse, status_code=status.HTTP_201_CREATED)
async def create_order(
    request: OrderCreateRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    """
    Create new order in CRM.

    Returns order_id, username, and password for client portal access.
    """
    try:
        # Override tenant_id/bot_id from auth/verified query param
        request.tenant_id = str(tenant_id)
        request.bot_id = bot_id

        service = CRMBridgeService()
        order = await service.create_order(request)
        
        return order
        
    except ValueError as e:
        logger.error(f"Order creation error: {e}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e)
        )
    except Exception as e:
        logger.error(f"Unexpected error in create_order: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to create order"
        )


@router.get("/order/{order_id}", response_model=OrderResponse, status_code=status.HTTP_200_OK)
async def get_order(
    order_id: str,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    Get order details from CRM.
    """
    try:
        service = CRMBridgeService()
        order = await service.get_order(
            order_id=order_id,
            tenant_id=str(tenant_id)
        )
        
        if not order:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Order not found: {order_id}"
            )
        
        return order
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error in get_order: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve order"
        )


@router.put("/order/{order_id}", status_code=status.HTTP_200_OK)
async def update_order(
    order_id: str,
    request: OrderUpdateRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    Update order status in CRM.
    
    Valid statuses: Pending, In Progress, Feedback, Priority, Revision, Completed, Cancelled
    """
    try:
        # Override tenant_id and order_id from path
        request.order_id = order_id
        request.tenant_id = str(tenant_id)
        
        service = CRMBridgeService()
        success = await service.update_order(request)
        
        if not success:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Order not found: {order_id}"
            )
        
        return {
            "success": True,
            "message": f"Order {order_id} updated to status: {request.status}"
        }
        
    except ValueError as e:
        logger.error(f"Order update error: {e}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e)
        )
    except Exception as e:
        logger.error(f"Unexpected error in update_order: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update order"
        )


@router.post("/order/{order_id}/comment", status_code=status.HTTP_201_CREATED)
async def add_order_comment(
    order_id: str,
    request: OrderAddCommentRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    Add comment to order.
    
    Comment types: note, feedback, revision, escalation
    """
    try:
        # Override tenant_id and order_id from path
        request.order_id = order_id
        request.tenant_id = str(tenant_id)
        
        service = CRMBridgeService()
        success = await service.add_order_comment(request)
        
        if not success:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Order not found: {order_id}"
            )
        
        return {
            "success": True,
            "message": f"Comment added to order: {order_id}"
        }
        
    except Exception as e:
        logger.error(f"Unexpected error in add_order_comment: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to add order comment"
        )


# ============================================================================
# Lead Operations
# ============================================================================

@router.put("/lead/status", status_code=status.HTTP_200_OK)
async def update_lead_status(
    request: LeadUpdateStatusRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    Update lead status in CRM.
    
    Valid statuses: New, Contacted, Qualified, Negotiating, Quote Sent, Won, Lost
    """
    try:
        # Override tenant_id from auth
        request.tenant_id = str(tenant_id)
        
        service = CRMBridgeService()
        success = await service.update_lead_status(request)
        
        if not success:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Lead not found: {request.client_id}"
            )
        
        return {
            "success": True,
            "message": f"Lead status updated to: {request.lead_status}"
        }
        
    except Exception as e:
        logger.error(f"Unexpected error in update_lead_status: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update lead status"
        )


@router.post("/lead/comment", status_code=status.HTTP_201_CREATED)
async def add_lead_comment(
    request: LeadAddCommentRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    Add comment to lead.
    """
    try:
        # Override tenant_id from auth
        request.tenant_id = str(tenant_id)
        
        service = CRMBridgeService()
        success = await service.add_lead_comment(request)
        
        if not success:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Lead not found: {request.client_id}"
            )
        
        return {
            "success": True,
            "message": f"Comment added to lead: {request.client_id}"
        }
        
    except Exception as e:
        logger.error(f"Unexpected error in add_lead_comment: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to add lead comment"
        )


# ============================================================================
# Support Operations — Credentials & Schedule
# ============================================================================

@router.get("/credentials/{client_id}", response_model=CredentialsResponse, status_code=status.HTTP_200_OK)
async def get_client_credentials(
    client_id: str,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    Get client portal credentials.

    Returns username and password for client to access their portal.
    """
    try:
        service = CRMBridgeService()
        credentials = await service.get_credentials(
            client_id=client_id,
            tenant_id=str(tenant_id),
        )

        if not credentials:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Credentials not found for client: {client_id}",
            )

        return credentials

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error in get_client_credentials: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve credentials",
        )


@router.get("/schedule/{client_id}", response_model=RecurringServiceScheduleResponse, status_code=status.HTTP_200_OK)
async def get_recurring_schedule(
    client_id: str,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    Get recurring service schedule for client.

    Returns list of assignments/modules the client is subscribed to.
    """
    try:
        service = CRMBridgeService()
        schedule = await service.get_recurring_schedule(
            client_id=client_id,
            tenant_id=str(tenant_id),
        )

        if not schedule:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Schedule not found for client: {client_id}",
            )

        return schedule

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error in get_recurring_schedule: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve recurring schedule",
        )


# ============================================================================
# Support Flow — Read Operations
# ============================================================================

@router.get("/client/{client_id}/orders", response_model=OrderListResponse, status_code=status.HTTP_200_OK)
async def list_client_orders(
    client_id: str,
    status_filter: str = None,
    active_only: bool = True,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    Get all orders for a client.

    Returns list of orders filtered by status and active flag.
    Used by support flow to check active orders.
    """
    try:
        service = CRMBridgeService()
        orders = await service.list_orders(
            client_id=client_id,
            tenant_id=str(tenant_id),
            status=status_filter,
            active_only=active_only,
        )

        return orders

    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except Exception as e:
        logger.error(f"Unexpected error in list_client_orders: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to list client orders",
        )


@router.get("/order/{order_id}/deadline", response_model=OrderDeadlineResponse, status_code=status.HTTP_200_OK)
async def get_order_deadline(
    order_id: str,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    Get order deadline information.

    Returns original deadline, revised deadline, days remaining, and overdue flag.
    """
    try:
        service = CRMBridgeService()
        deadline = await service.get_order_deadline(
            order_id=order_id,
            tenant_id=str(tenant_id),
        )

        return deadline

    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except Exception as e:
        logger.error(f"Unexpected error in get_order_deadline: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve order deadline",
        )


@router.get("/order/{order_id}/grades", response_model=OrderGradesResponse, status_code=status.HTTP_200_OK)
async def get_order_grades(
    order_id: str,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    Get order grades/results if available.

    Returns grade, marks, result date, and any notes.
    """
    try:
        service = CRMBridgeService()
        grades = await service.get_order_grades(
            order_id=order_id,
            tenant_id=str(tenant_id),
        )

        return grades

    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except Exception as e:
        logger.error(f"Unexpected error in get_order_grades: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve order grades",
        )


@router.get("/order/{order_id}/submission", response_model=OrderSubmissionResponse, status_code=status.HTTP_200_OK)
async def get_order_submission_status(
    order_id: str,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    Check order submission status.

    Returns whether order is submitted, submission date, and notes.
    """
    try:
        service = CRMBridgeService()
        submission = await service.get_order_submission(
            order_id=order_id,
            tenant_id=str(tenant_id),
        )

        return submission

    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except Exception as e:
        logger.error(f"Unexpected error in get_order_submission_status: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve submission status",
        )


# ============================================================================
# Support Flow — Write Operations
# ============================================================================

@router.post("/order/{order_id}/feedback", response_model=FeedbackResponse, status_code=status.HTTP_201_CREATED)
async def log_order_feedback(
    order_id: str,
    request: FeedbackLogRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    Log feedback against an order.

    Feedback types: revision, complaint, question.
    Optionally sets a revised deadline.
    """
    try:
        request.order_id = order_id
        request.tenant_id = str(tenant_id)

        service = CRMBridgeService()
        feedback = await service.log_feedback(request)

        return feedback

    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except Exception as e:
        logger.error(f"Unexpected error in log_order_feedback: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to log feedback",
        )


@router.post("/order/{order_id}/priority", response_model=MarkPriorityResponse, status_code=status.HTTP_200_OK)
async def mark_order_priority(
    order_id: str,
    request: MarkPriorityRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    Mark an order as priority/VIP.

    Adds CRM comment and optionally notifies Team Lead.
    """
    try:
        request.order_id = order_id
        request.tenant_id = str(tenant_id)

        service = CRMBridgeService()
        result = await service.mark_priority(request)

        return result

    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except Exception as e:
        logger.error(f"Unexpected error in mark_order_priority: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to mark order as priority",
        )


# ============================================================================
# Client Tagging
# ============================================================================

@router.post("/client/{client_id}/tag", status_code=status.HTTP_201_CREATED)
async def tag_client_to_product(
    client_id: str,
    product_code: str,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    Tag client to a specific product/module.

    Used for marketing, analytics, and targeted follow-ups.
    """
    try:
        service = CRMBridgeService()
        result = await service.tag_client_to_product(
            client_id=client_id,
            product_code=product_code,
            tenant_id=str(tenant_id),
        )

        return result

    except Exception as e:
        logger.error(f"Unexpected error in tag_client_to_product: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to tag client",
        )


# ============================================================================
# Team Notifications
# ============================================================================

@router.post("/notifications/team", response_model=TeamNotificationResponse, status_code=status.HTTP_201_CREATED)
async def send_team_notification(
    request: TeamNotificationRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    Send a notification to the team.

    Types: escalation, priority, feedback, unrecognised.
    Used for CRM flagging, Team Lead alerts, and escalation handling.
    """
    try:
        request.tenant_id = str(tenant_id)

        service = CRMBridgeService()
        result = await service.send_team_notification(request)

        return result

    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except Exception as e:
        logger.error(f"Unexpected error in send_team_notification: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to send team notification",
        )


# ============================================================================
# TRD §4.6.2 — Instalment Operations on CRM
# ============================================================================

from pydantic import BaseModel, Field
from typing import Optional as _Optional


class InstalmentPlanCreateRequest(BaseModel):
    """POST /api/crm/instalment/create — TRD §4.6.2."""
    order_id: str = Field(..., description="CRM Order ID")
    schedule: list[dict] = Field(
        ...,
        description="List of instalments: [{instalment_number, amount, due_date}]",
    )


class InstalmentStatusUpdateRequest(BaseModel):
    """POST /api/crm/instalment/status — TRD §4.6.2."""
    order_id: str
    instalment_number: int
    status: str = Field(..., description="pending | paid | overdue")
    paid_at: _Optional[str] = Field(None, description="ISO timestamp when paid")


@router.post("/instalment/create", status_code=status.HTTP_201_CREATED)
async def crm_create_instalment_plan(
    request: InstalmentPlanCreateRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """Enter full instalment schedule into CRM against an order (TRD §4.6.2)."""
    try:
        from src.schemas.crm_bridge import WriteInstalmentScheduleRequest
        payload = WriteInstalmentScheduleRequest(
            order_id=request.order_id,
            tenant_id=str(tenant_id),
            schedule=request.schedule,
        )
        service = CRMBridgeService()
        result = await service.write_instalment_schedule(payload)
        return {"success": bool(result.get("success", True)), **result}
    except Exception as e:
        logger.error(f"Unexpected error in crm_create_instalment_plan: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to create instalment plan in CRM",
        )


@router.get("/instalment/schedule/{order_id}", status_code=status.HTTP_200_OK)
async def crm_read_instalment_schedule(
    order_id: str,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """Read the full instalment schedule for an order (TRD §4.6.2)."""
    try:
        service = CRMBridgeService()
        data = await service.read_instalment_schedule(order_id=order_id, tenant_id=str(tenant_id))
        return {"success": True, "order_id": order_id, "schedule": data}
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except Exception as e:
        logger.error(f"Unexpected error in crm_read_instalment_schedule: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to read instalment schedule",
        )


@router.post("/instalment/status", status_code=status.HTTP_200_OK)
async def crm_update_instalment_status(
    request: InstalmentStatusUpdateRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """Mark an instalment as Paid / Overdue (TRD §4.6.2)."""
    try:
        service = CRMBridgeService()
        result = await service.update_instalment_status(
            order_id=request.order_id,
            instalment_number=request.instalment_number,
            new_status=request.status,
            tenant_id=str(tenant_id),
            paid_at=request.paid_at,
        )
        return {"success": True, **result}
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except Exception as e:
        logger.error(f"Unexpected error in crm_update_instalment_status: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update instalment status",
        )


# ============================================================================
# TRD §4.6.2 — Schedule/next endpoint
# ============================================================================

@router.get("/schedule/{client_id}/next", status_code=status.HTTP_200_OK)
async def crm_get_next_due_assignment(
    client_id: str,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """Return the client's next due assignment (TRD §4.6.2 — schedule/next).

    Used by the sales bot for recurring-client instant quoting.
    """
    try:
        service = CRMBridgeService()
        data = await service.get_next_due_assignment(client_id=client_id, tenant_id=str(tenant_id))
        return {"success": True, "client_id": client_id, "next_assignment": data}
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except Exception as e:
        logger.error(f"Unexpected error in crm_get_next_due_assignment: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to fetch next due assignment",
        )


@router.get("/client/{client_id}/next-due", status_code=status.HTTP_200_OK)
async def crm_get_next_due_assignment_alias(
    client_id: str,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """Alias of GET /schedule/{client_id}/next at the path AI_module1 actually
    calls (`crm_client.get_next_due_assignment` hits `/crm/client/{id}/next-due`,
    not `/crm/schedule/{id}/next` — SUPPORT_BOT_IMPLEMENTATION.md §0.4 item 7 /
    SALES_BOT_IMPLEMENTATION.md §0.4)."""
    return await crm_get_next_due_assignment(client_id, tenant_id)

