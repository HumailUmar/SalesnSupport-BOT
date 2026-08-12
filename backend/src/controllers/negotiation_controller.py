"""
Negotiation Manager API Controller

Handles 13-stage negotiation flow with one-stage-per-objection enforcement.
Part of the Engine Room module.
"""

import logging
from uuid import UUID

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from src.middleware.auth import get_current_tenant_id
from src.middleware.bot_context import get_verified_bot_id
from src.schemas.negotiation import (
    NegotiationAdvanceRequest,
    NegotiationAdvanceResponse,
    NegotiationStartRequest,
    NegotiationStartResponse,
    NegotiationStateResponse,
)
from src.services.negotiation_service import NegotiationService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/engine-room/negotiation", tags=["engine-room", "negotiation"])


@router.post("/start", response_model=NegotiationStartResponse, status_code=status.HTTP_201_CREATED)
async def start_negotiation(
    request: NegotiationStartRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    """
    Start a new negotiation.
    
    Creates a negotiation state and returns the opening offer with recommendation.
    
    - **conversation_id**: Unique conversation identifier
    - **client_id**: Client identifier (optional)
    - **client_region**: 'UAE' or 'International'
    - **university**: University name
    - **degree**: Degree program
    - **task_name**: Assignment/task name
    - **is_urgent**: Whether order is urgent (affects instalment offer)
    - **is_recurring_client**: Whether client is recurring
    - **is_module_bundle**: Whether this is a module/bundle order
    - **pricing_rule_id**: Existing pricing rule ID (optional)
    """
    try:
        # Override tenant_id/bot_id from auth/verified query param
        request.tenant_id = str(tenant_id)
        request.bot_id = bot_id

        service = NegotiationService()
        negotiation, recommendation = await service.start_negotiation(request)
        
        # Convert recommendation object to string message if it's not already a string
        recommendation_message = recommendation
        if hasattr(recommendation, 'message_template'):
            recommendation_message = recommendation.message_template
        elif not isinstance(recommendation, str):
            recommendation_message = str(recommendation)
        
        return NegotiationStartResponse(
            success=True,
            negotiation_id=str(negotiation.id),
            conversation_id=negotiation.conversation_id,
            initial_price=negotiation.initial_price,
            stage=negotiation.current_stage,
            recommendation=recommendation_message
        )
        
    except ValueError as e:
        logger.error(f"Negotiation start error: {e}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e)
        )
    except Exception as e:
        logger.error(f"Unexpected error in start_negotiation: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to start negotiation"
        )


@router.post("/advance", response_model=NegotiationAdvanceResponse, status_code=status.HTTP_200_OK)
async def advance_negotiation(
    request: NegotiationAdvanceRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    Advance negotiation to the next stage.
    
    Enforces one-stage-per-objection rule. Never skips stages.
    
    - **conversation_id**: Conversation identifier
    - **client_objection**: Optional client objection text
    - **client_stated_budget**: Optional budget provided by client
    """
    try:
        service = NegotiationService()
        negotiation, response = await service.advance_negotiation(
            conversation_id=request.conversation_id,
            client_objection=getattr(request, 'client_objection', None),
            client_stated_budget=getattr(request, 'client_stated_budget', None),
        )
        
        return response
        
    except ValueError as e:
        logger.error(f"Negotiation advance error: {e}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e)
        )
    except Exception as e:
        logger.error(f"Unexpected error in advance_negotiation: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to advance negotiation"
        )


@router.get("/status/{conversation_id}", response_model=NegotiationStateResponse, status_code=status.HTTP_200_OK)
async def get_negotiation_status(
    conversation_id: str,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    Get current negotiation state.
    
    Returns:
    - Current stage and price
    - Price history
    - Discount information and validity
    - Break-even price
    - Client budget (if provided)
    - Urgency flag
    """
    try:
        service = NegotiationService()
        negotiation = await service.get_negotiation_by_conversation(
            conversation_id=conversation_id
        )
        
        if not negotiation:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Negotiation not found for conversation: {conversation_id}"
            )
        
        return NegotiationStateResponse(
            id=str(negotiation.id),
            tenant_id=str(negotiation.tenant_id),
            conversation_id=negotiation.conversation_id,
            client_id=negotiation.client_id,
            current_stage=negotiation.current_stage,
            max_stage=negotiation.max_stage,
            can_advance=negotiation.can_advance_stage(),
            task_name=negotiation.task_name,
            client_region=negotiation.client_region,
            initial_price=negotiation.initial_price,
            current_price=negotiation.current_price,
            break_even_price=negotiation.break_even_price,
            agreed_price=negotiation.agreed_price,
            price_history=negotiation.price_history or [],
            last_discount_offered=negotiation.last_discount_offered,
            discount_valid_until=negotiation.discount_valid_until,
            discount_is_valid=negotiation.is_discount_valid(),
            client_stated_budget=negotiation.client_stated_budget,
            is_urgent=negotiation.is_urgent,
            is_recurring_client=negotiation.is_recurring_client,
            instalment_offered=negotiation.instalment_offered or False,
            instalment_stage=negotiation.instalment_stage,
            status=negotiation.status,
            negotiation_result=negotiation.negotiation_result,
            is_at_break_even=negotiation.is_at_break_even(),
            has_university_exception=negotiation.has_university_exception or False,
            is_module_pricing=negotiation.is_module_bundle or False,
            created_at=negotiation.created_at,
            updated_at=negotiation.updated_at,
            completed_at=negotiation.completed_at
        )
        
    except Exception as e:
        logger.error(f"Unexpected error in get_negotiation_status: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve negotiation status"
        )


@router.post("/reset/{conversation_id}", status_code=status.HTTP_200_OK)
async def reset_negotiation(
    conversation_id: str,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    Reset negotiation to initial state.
    
    Useful if negotiation needs to restart due to error or client request.
    """
    try:
        service = NegotiationService()
        negotiation = await service.reset_negotiation(conversation_id=conversation_id)
        
        if not negotiation:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Negotiation not found for conversation: {conversation_id}"
            )
        
        return {
            "success": True,
            "message": f"Negotiation reset for conversation: {conversation_id}"
        }
        
    except Exception as e:
        logger.error(f"Unexpected error in reset_negotiation: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to reset negotiation"
        )
