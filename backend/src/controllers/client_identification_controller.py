"""
Client Identification API Controller

Exposes client identification and context loading endpoints.
Part of the Engine Room module.
"""

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status

from src.middleware.auth import get_current_tenant_id
from src.schemas.client_identification import (
    ClientIdentificationRequest,
    ClientContextResponse,
    TagClientRequest,
    TagClientResponse
)
from src.services.client_identification_service import ClientIdentificationService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/engine-room/client", tags=["engine-room", "client-identification"])


@router.post("/identify", response_model=ClientContextResponse, status_code=status.HTTP_200_OK)
async def identify_client(
    request: ClientIdentificationRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    Identify client using multiple lookup strategies.
    
    Priority order:
    1. Phone number (primary)
    2. Session ID
    3. Order ID (fallback)
    
    Returns full client context including:
    - New vs recurring status
    - Module schedule (if tagged)
    - Next due assignment
    """
    try:
        service = ClientIdentificationService()
        
        context = await service.identify_client(
            phone_number=request.phone_number,
            session_id=request.session_id,
            order_id=request.order_id,
            product_id=request.product_id,
            tenant_id=str(tenant_id)
        )
        
        if not context:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Client not found with provided identifiers"
            )
        
        return ClientContextResponse(**context.to_dict())
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Client identification failed: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )


@router.post("/tag", response_model=TagClientResponse, status_code=status.HTTP_200_OK)
async def tag_client_to_university(
    request: TagClientRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    Tag client to university + degree programme on first order.
    
    This triggers:
    - Module schedule loading
    - Next due assignment identification
    """
    try:
        service = ClientIdentificationService()
        
        success = await service.tag_client_to_university(
            client_id=request.client_id,
            university=request.university,
            degree_programme=request.degree_programme,
            product_id=request.product_id,
            tenant_id=str(tenant_id)
        )
        
        if not success:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to tag client to university"
            )
        
        return TagClientResponse(
            success=True,
            message=f"Client tagged to {request.university} - {request.degree_programme}"
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Tag client failed: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )
