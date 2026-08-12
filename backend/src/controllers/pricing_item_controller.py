"""Industry-neutral pricing API.

Sits alongside `pricing_controller.py` (the academic-shaped one) rather than
replacing it, so the tenant still running on `PricingRule` is unaffected while
new tenants use this. Same auth and bot-scoping pattern as every other Engine
Room controller: tenant from the token, bot from an ownership-verified query
param, and both applied server-side rather than trusted from the body.
"""

import io
import json
import logging
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status

from src.middleware.auth import get_current_tenant_id
from src.middleware.bot_context import get_verified_bot_id
from src.schemas.pricing_item import (
    ExcelInspectResponse,
    PricingImportRequest,
    PricingImportResponse,
    PricingItemCreateRequest,
    PricingItemResponse,
    PricingItemUpdateRequest,
    PricingSchemaResponse,
)
from src.services.pricing_item_service import PricingItemService

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1/engine-room/pricing-items", tags=["engine-room", "pricing-items"]
)


def _to_response(item) -> PricingItemResponse:
    return PricingItemResponse(
        id=str(item.id),
        tenant_id=item.tenant_id,
        bot_id=item.bot_id,
        name=item.name,
        segment=item.segment,
        attributes=item.attributes,
        price_points=item.price_points,
        floor_price_point=item.floor_price_point,
        currency=item.currency,
        vat_rate=item.vat_rate,
        transaction_fee_rate=item.transaction_fee_rate,
        is_active=item.is_active,
        created_at=getattr(item, "created_at", None),
        updated_at=getattr(item, "updated_at", None),
    )


@router.get("/schema", response_model=PricingSchemaResponse, status_code=status.HTTP_200_OK)
async def get_pricing_schema(
    tenant_id: UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    """What this bot's pricing table is shaped like — which attribute keys and
    price-point keys it actually uses.

    The admin table, the add-item form, and the negotiation stage editor all
    render from this rather than from a fixed field list. An empty response is
    normal and correct for a bot with no pricing yet; it is not an error.
    """
    return await PricingItemService().describe_schema(str(tenant_id), bot_id)


@router.get("", response_model=list[PricingItemResponse], status_code=status.HTTP_200_OK)
async def list_pricing_items(
    segment: Optional[str] = None,
    active_only: bool = True,
    tenant_id: UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    items = await PricingItemService().list_items(
        str(tenant_id), bot_id, segment=segment, active_only=active_only
    )
    return [_to_response(item) for item in items]


@router.post("", response_model=PricingItemResponse, status_code=status.HTTP_201_CREATED)
async def create_pricing_item(
    request: PricingItemCreateRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    """Add one priced item by hand. Purely additive — nothing else is touched."""
    if request.floor_price_point and request.floor_price_point not in request.price_points:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"floor_price_point '{request.floor_price_point}' is not one of this item's "
                f"price points ({sorted(request.price_points)})."
            ),
        )

    item = await PricingItemService().create_item(
        str(tenant_id),
        bot_id,
        name=request.name,
        attributes=request.attributes,
        price_points=request.price_points,
        segment=request.segment,
        floor_price_point=request.floor_price_point,
        currency=request.currency,
        vat_rate=request.vat_rate,
        transaction_fee_rate=request.transaction_fee_rate,
    )
    return _to_response(item)


@router.put("/{item_id}", response_model=PricingItemResponse, status_code=status.HTTP_200_OK)
async def update_pricing_item(
    item_id: str,
    request: PricingItemUpdateRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    updates = request.model_dump(exclude_unset=True)
    item = await PricingItemService().update_item(item_id, str(tenant_id), bot_id, updates)
    if not item:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No pricing item found with id '{item_id}'",
        )
    return _to_response(item)


@router.delete("/{item_id}", status_code=status.HTTP_200_OK)
async def delete_pricing_item(
    item_id: str,
    tenant_id: UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    deleted = await PricingItemService().delete_item(item_id, str(tenant_id), bot_id)
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No pricing item found with id '{item_id}'",
        )
    return {"success": True}


@router.post("/inspect", response_model=ExcelInspectResponse, status_code=status.HTTP_200_OK)
async def inspect_pricing_excel(
    file: UploadFile = File(..., description="Any pricing spreadsheet — .xlsx, .xls or .csv; sheet and column names are free"),
    tenant_id: UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    """Step 1 of import: read the workbook and report what's in it.

    Nothing is written. The response lists every sheet and column with sample
    values and a suggested attribute/price-point role, which the admin confirms
    or corrects before calling `/import`.
    """
    if not file.filename.lower().endswith((".xlsx", ".xls", ".csv")):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only Excel or CSV files (.xlsx, .xls, .csv) are supported",
        )

    content = await file.read()
    service = PricingItemService()
    try:
        result = service.inspect_excel(io.BytesIO(content))
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except Exception as e:
        logger.error(f"Failed to inspect pricing workbook: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Could not read that workbook — is it a valid Excel file?",
        )

    result["saved_mapping"] = await service.get_saved_mapping(str(tenant_id), bot_id)
    return result


@router.post("/import", response_model=PricingImportResponse, status_code=status.HTTP_201_CREATED)
async def import_pricing_excel(
    file: UploadFile = File(...),
    mapping: str = Form(..., description="JSON-encoded PricingImportRequest"),
    tenant_id: UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    """Step 2 of import: apply the admin-confirmed column mapping.

    `mapping` arrives as a JSON string rather than a JSON body because the file
    is uploaded in the same multipart request.

    Existing rows are *deactivated*, never deleted, when `replace_existing` is
    set — so a bad import is recoverable by reactivating them.
    """
    if not file.filename.lower().endswith((".xlsx", ".xls", ".csv")):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only Excel or CSV files (.xlsx, .xls, .csv) are supported",
        )

    try:
        request = PricingImportRequest(**json.loads(mapping))
    except json.JSONDecodeError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=f"mapping is not valid JSON: {e}"
        )
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Invalid mapping: {e}")

    content = await file.read()
    try:
        return await PricingItemService().import_excel(
            str(tenant_id),
            bot_id,
            io.BytesIO(content),
            request.mapping.model_dump(),
            replace_existing=request.replace_existing,
            currency=request.currency,
            vat_rate=request.vat_rate,
            transaction_fee_rate=request.transaction_fee_rate,
        )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except Exception as e:
        logger.error(f"Failed to import pricing workbook: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to import pricing workbook",
        )
