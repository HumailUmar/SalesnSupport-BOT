"""
Pricing Engine API Controller

Handles pricing calculations, Excel file uploads, and pricing rule management.
Part of the Engine Room module.
"""

import io
import logging
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status

from src.middleware.auth import get_current_tenant_id
from src.middleware.bot_context import get_verified_bot_id
from src.schemas.pricing import (
    ModulePricingRequest,
    ModulePricingResponse,
    PricingRequest,
    PricingResponse,
    PricingRuleCreate,
    PricingUploadResponse,
)
from src.services.pricing_service import PricingService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/engine-room/pricing", tags=["engine-room", "pricing"])


@router.post("/calculate", response_model=PricingResponse, status_code=status.HTTP_200_OK)
async def calculate_price(
    request: PricingRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    """
    Calculate price for a single task.

    Returns pricing for all stages: opening offer, second offer, structured offer,
    first discount, second discount, and break-even cost.

    - **tenant_id**: Automatically extracted from authentication
    - **bot_id**: Which bot's pricing table to use (query param, ownership-verified)
    - **client_region**: 'UAE' or 'International'
    - **university**: University name
    - **degree**: Degree program
    - **task_name**: Assignment/task name
    - **is_recurring**: Whether client is recurring (optional)
    - **client_id**: Client identifier (optional, for recurring pricing)
    """
    try:
        # Override tenant_id/bot_id from auth/verified query param
        request.tenant_id = str(tenant_id)
        request.bot_id = bot_id

        service = PricingService()
        pricing = await service.get_price(request)

        if not pricing:
            # Include *why*, so the caller can tell a typo apart from a genuine
            # data gap (e.g. the task is priced for UAE but not International).
            reason = await service.diagnose_missing_pricing(request)
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Pricing not found for task: {request.task_name} ({reason})"
            )

        return pricing

    except HTTPException:
        # Re-raise HTTP exceptions (404, 400, etc.)
        raise
    except ValueError as e:
        logger.error(f"Pricing calculation error: {e}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e)
        )
    except Exception as e:
        logger.error(f"Unexpected error in calculate_price: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to calculate price"
        )


# TRD §5.1 alias — the spec exposes /api/v1/pricing as the primary route.
@router.post("", response_model=PricingResponse, status_code=status.HTTP_200_OK, include_in_schema=True)
async def calculate_price_alias(
    request: PricingRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    """Alias for /pricing/calculate — matches TRD §5.1 endpoint path."""
    return await calculate_price(request, tenant_id, bot_id)


@router.post("/bundle", response_model=ModulePricingResponse, status_code=status.HTTP_200_OK)
async def calculate_bundle_price(
    request: ModulePricingRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    """
    Calculate price for a module/bundle (multiple tasks).

    Sums the fixed cost of all tasks and starts negotiation from that total.

    - **tenant_id**: Automatically extracted from authentication
    - **bot_id**: Which bot's pricing table to use (query param, ownership-verified)
    - **client_region**: 'UAE' or 'International'
    - **university**: University name
    - **degree**: Degree program
    - **task_names**: List of task/assignment names in the bundle
    """
    try:
        # Override tenant_id/bot_id from auth/verified query param
        request.tenant_id = str(tenant_id)
        request.bot_id = bot_id

        service = PricingService()
        pricing = await service.get_module_price(request)

        if not pricing:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Could not calculate bundle pricing - one or more tasks not found"
            )

        return pricing

    except HTTPException:
        # Re-raise HTTP exceptions (404, 400, etc.)
        raise
    except ValueError as e:
        logger.error(f"Bundle pricing calculation error: {e}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e)
        )
    except Exception as e:
        logger.error(f"Unexpected error in calculate_bundle_price: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to calculate bundle price"
        )


@router.post("/upload", response_model=PricingUploadResponse, status_code=status.HTTP_201_CREATED)
async def upload_pricing_excel(
    file: UploadFile = File(..., description="Excel file with UAE and International pricing sheets"),
    tenant_id: UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    """
    Upload pricing Excel file.

    Expected file structure:
    - Two sheets, one per region — accepts "UAE" or "UAE Clients" and
      "International" or "International Clients" (case-insensitive)
    - Columns: University, Degree, Task Name, Extra Amount 1, Extra Amount 2,
      Fixed Cost, 1st Discount, 2nd Discount, Break-Even Cost

    All existing pricing rules for this tenant will be marked as inactive,
    and new rules will be created from the uploaded file.

    Returns:
    - Success status
    - Number of rules created per sheet
    - Any errors encountered during parsing
    """
    try:
        # Validate file type
        if not file.filename.endswith(('.xlsx', '.xls')):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Only Excel files (.xlsx, .xls) are supported"
            )

        # Read file content
        content = await file.read()

        service = PricingService()
        upload_result = await service.upload_pricing_excel(
            tenant_id=str(tenant_id),
            bot_id=bot_id,
            file_path=io.BytesIO(content),
            file_name=file.filename
        )

        return upload_result

    except ValueError as e:
        logger.error(f"Excel upload validation error: {e}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e)
        )
    except Exception as e:
        logger.error(f"Unexpected error in upload_pricing_excel: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to process pricing Excel file"
        )


@router.post("/rules", status_code=status.HTTP_201_CREATED)
async def create_pricing_rule(
    request: PricingRuleCreate,
    tenant_id: UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    """Add a single task/service to the pricing table by hand.

    Purely additive -- inserts one new row alongside whatever already
    exists (unlike POST /upload, which deactivates the tenant's existing
    rules when replace_existing is true). Every other pricing rule is
    left untouched.
    """
    try:
        # Override tenant_id/bot_id from auth/verified query param, same
        # pattern as every other write endpoint here.
        request.tenant_id = str(tenant_id)
        request.bot_id = bot_id
        service = PricingService()
        rule = await service.create_pricing_rule(request)
        return rule.to_dict()
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except Exception as e:
        logger.error(f"Unexpected error in create_pricing_rule: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to create pricing rule",
        )


@router.get("/rules", status_code=status.HTTP_200_OK)
async def list_pricing_rules(
    client_region: Optional[str] = None,
    active_only: bool = True,
    tenant_id: UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    """List pricing rules for the current bot."""
    service = PricingService()
    rules = await service.list_pricing_rules(
        tenant_id=str(tenant_id),
        bot_id=bot_id,
        client_region=client_region,
        active_only=active_only,
    )
    return [rule.to_dict() for rule in rules]


@router.delete("/rules/{rule_id}", status_code=status.HTTP_200_OK)
async def delete_pricing_rule(
    rule_id: str,
    tenant_id: UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    """Remove one task from the pricing table. Every other rule is left untouched."""
    service = PricingService()
    deleted = await service.delete_pricing_rule(rule_id, str(tenant_id), bot_id)
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No pricing rule found with id '{rule_id}'",
        )
    return {"success": True}


@router.get("/health", status_code=status.HTTP_200_OK)
async def pricing_health():
    """
    Health check endpoint for pricing service.

    Returns OK if the service is operational.
    """
    return {
        "status": "healthy",
        "service": "pricing-engine",
        "version": "1.0.0"
    }
