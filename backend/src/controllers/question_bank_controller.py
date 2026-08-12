"""
Question Bank API Controller

Exposes the Question Bank System Action Execution Service to the Bot Engine.
Part of the Engine Room module.
"""

import logging
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from src.middleware.auth import get_current_tenant_id
from src.services.question_bank_service import (
    QuestionBankService,
    ScenarioExecutionRequest,
    ScenarioExecutionResponse
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/engine-room/question-bank", tags=["engine-room", "question-bank"])

@router.post("/execute", response_model=ScenarioExecutionResponse, status_code=status.HTTP_200_OK)
async def execute_scenario(
    request: ScenarioExecutionRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    Execute backend system actions for a Question Bank scenario.

    The Bot Engine passes the scenario code (e.g. QB_GRADE_EVALUATION)
    and the Engine Room handles the CRM lookups, writes, escalations,
    or order creations needed.

    Returns the response template with placeholders that the AI service
    should use to generate the natural language response.
    """
    try:
        # Override tenant_id from auth for security
        request.tenant_id = str(tenant_id)

        service = QuestionBankService()
        response = await service.execute_scenario_action(request)

        return response

    except Exception as e:
        logger.error(f"Failed to execute scenario action: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to execute scenario action"
        )


@router.get("/templates", status_code=status.HTTP_200_OK)
async def get_all_templates(
    category: str | None = None,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    Get all question bank templates (for admin panel or AI service).

    Optional filter by category:
    - Order & Delivery
    - Feedback & Revisions
    - Marks & Outcomes
    - Meetings & Additional Services
    - Payments & Billing
    - Complaints & Escalations
    - Account & Technical
    - General & Other
    """
    try:
        from src.models_mongo.question_bank_template import QuestionBankTemplate

        conditions = [QuestionBankTemplate.is_active == True]  # noqa: E712

        if category:
            conditions.append(QuestionBankTemplate.scenario_category == category)

        templates = await (
            QuestionBankTemplate.find(*conditions).sort(+QuestionBankTemplate.scenario_code).to_list()
        )

        return {
            "success": True,
            "count": len(templates),
            "templates": [
                {
                    "scenario_code": t.scenario_code,
                    "scenario_name": t.scenario_name,
                    "scenario_category": t.scenario_category,
                    "response_template": t.response_template,
                    "action_type": t.action_type,
                    "requires_crm_data": t.requires_crm_data,
                    "context_note": t.context_note,
                }
                for t in templates
            ]
        }

    except Exception as e:
        logger.error(f"Failed to fetch templates: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to fetch templates"
        )



# ============================================================================
# TRD Support Bot Section 4 - Intent detection endpoint
# ============================================================================

class IntentMatchRequest(BaseModel):
    raw_query: str = Field(..., description="Client raw message text")


class IntentMatchResponse(BaseModel):
    matched: bool
    scenario_code: Optional[str] = None
    fallback_action: Optional[str] = None
    fallback_response: Optional[str] = None


@router.post("/match-intent", response_model=IntentMatchResponse, status_code=status.HTTP_200_OK)
async def match_intent(
    request: IntentMatchRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """Map a raw client message to a Question Bank scenario code.

    If no scenario matches, returns fallback_action = 'escalate_unanswered'
    with a holding response, per TRD Support Bot Section 5.
    """
    code = QuestionBankService.match_intent(request.raw_query)
    if code:
        return IntentMatchResponse(matched=True, scenario_code=code)
    return IntentMatchResponse(
        matched=False,
        fallback_action="escalate_unanswered",
        fallback_response="Let me check this for you and get back to you shortly.",
    )


# ============================================================================
# TRD Support Bot Section 3 - Multi-order disambiguation
# ============================================================================

class OrderDisambiguationRequest(BaseModel):
    client_id: str
    conversation_id: str
    max_orders_listed: int = Field(default=5, ge=1, le=10)


class OrderDisambiguationResponse(BaseModel):
    needs_disambiguation: bool
    active_order_count: int
    auto_selected_order_id: Optional[str] = None
    prompt: Optional[str] = None
    order_summaries: list = []


@router.post(
    "/disambiguate-order",
    response_model=OrderDisambiguationResponse,
    status_code=status.HTTP_200_OK,
)
async def disambiguate_active_order(
    request: OrderDisambiguationRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """Fetch the client active orders and decide whether to prompt for Order ID.

    Rules (TRD Support Bot Section 3):
      * ONE active order: auto-select and return it.
      * MULTIPLE active orders: return a prompt plus at most 5 order summaries.
      * More than max_orders_listed: ask for Order ID directly.
      * NO active orders: needs_disambiguation False.
    """
    from src.services.crm_bridge_service import CRMBridgeService

    crm = CRMBridgeService()
    try:
        response = await crm.list_orders(
            client_id=request.client_id,
            tenant_id=str(tenant_id),
            active_only=True,
        )
        orders = response.orders if hasattr(response, "orders") else []
    except Exception as e:
        logger.error(f"Failed to fetch active orders: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="CRM unavailable")

    count = len(orders)

    if count == 0:
        return OrderDisambiguationResponse(needs_disambiguation=False, active_order_count=0)

    if count == 1:
        order = orders[0]
        oid = getattr(order, "order_id", None)
        if oid is None and isinstance(order, dict):
            oid = order.get("order_id")
        return OrderDisambiguationResponse(
            needs_disambiguation=False,
            active_order_count=1,
            auto_selected_order_id=oid,
        )

    if count > request.max_orders_listed:
        prompt = (
            f"I can see you have {count} active orders with us. "
            "Could you please share your Order ID so I can check the details for you?"
        )
        return OrderDisambiguationResponse(
            needs_disambiguation=True,
            active_order_count=count,
            prompt=prompt,
            order_summaries=[],
        )

    summaries = []
    for order in orders[: request.max_orders_listed]:
        oid = getattr(order, "order_id", None) or (order.get("order_id") if isinstance(order, dict) else None)
        name = getattr(order, "task_name", None) or (order.get("task_name") if isinstance(order, dict) else None) or "Order"
        stat = getattr(order, "status", None) or (order.get("status") if isinstance(order, dict) else None) or "In Progress"
        summaries.append({"order_id": oid, "task_name": name, "status": stat})

    prompt = (
        f"I can see you have {count} active orders with us. "
        "Could you let me know which one you are referring to?"
    )

    return OrderDisambiguationResponse(
        needs_disambiguation=True,
        active_order_count=count,
        prompt=prompt,
        order_summaries=summaries,
    )
