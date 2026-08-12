"""
Product Configuration API Controller

Admin-facing CRUD surface for Engine Room's own per-product settings (VAT/fee
rates, negotiation stage count and discount validity, instalment maxima per
order type, escalation contacts/timer, automation check interval, proactive
outreach lead time, payment provider order). Distinct from
ai_module_admin_controller.py, which proxies to the *external* Bot Engine's
CustomerConfig — this controller owns Engine Room's side of product config
(SALES_BOT_IMPLEMENTATION.md N6).
"""

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status

from src.middleware.auth import get_current_tenant_id
from src.schemas.product_config import (
    NegotiationStageCreateRequest,
    NegotiationStageReorderRequest,
    NegotiationStageResponse,
    NegotiationStagesResponse,
    NegotiationStageUpdateRequest,
    ProductConfigCreateRequest,
    ProductConfigListResponse,
    ProductConfigResponse,
    ProductConfigUpdateRequest,
)
from src.services.negotiation_stage_service import NegotiationStageConfigService
from src.services.product_config_service import ProductConfigService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/engine-room/config", tags=["engine-room", "product-config"])


def _to_response(config, tenant_id: str, product_id: str) -> ProductConfigResponse:
    """Note: ``id``/``created_at``/``updated_at`` are always populated (the
    model generates them via ``default_factory`` even before ``insert()``),
    so a response from ``GET /{product_id}`` may show an id that is not yet
    persisted if no row exists for this product. ``GET /`` (list) only ever
    returns saved rows, so its ids are always real."""
    data = config.model_dump()
    data["tenant_id"] = tenant_id
    data["product_id"] = product_id
    return ProductConfigResponse(**data)


@router.get("", response_model=ProductConfigListResponse, status_code=status.HTTP_200_OK)
async def list_product_configs(
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """List every saved product configuration for this tenant."""
    service = ProductConfigService()
    configs = await service.list_configs(str(tenant_id))
    return ProductConfigListResponse(
        configs=[_to_response(c, str(tenant_id), c.product_id) for c in configs],
        total=len(configs),
    )


@router.get("/{product_id}", response_model=ProductConfigResponse, status_code=status.HTTP_200_OK)
async def get_product_config(
    product_id: str,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """Get the effective configuration for a product — a saved row if one
    exists, otherwise the model's built-in defaults (not persisted)."""
    service = ProductConfigService()
    config = await service.get_config(str(tenant_id), product_id)
    return _to_response(config, str(tenant_id), product_id)


@router.post("", response_model=ProductConfigResponse, status_code=status.HTTP_201_CREATED)
async def create_product_config(
    request: ProductConfigCreateRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """Create a saved configuration row for a product. Fields left unset use
    the model's own defaults (5% VAT, 4% fee, 13 negotiation stages, etc.)."""
    service = ProductConfigService()
    payload = request.model_dump(exclude={"product_id"}, exclude_unset=True)
    try:
        config = await service.create_config(
            tenant_id=str(tenant_id),
            product_id=request.product_id,
            **payload,
        )
    except Exception as e:
        logger.error(f"Failed to create product config: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Could not create product config (it may already exist): {e}",
        )

    return _to_response(config, str(tenant_id), request.product_id)


@router.put("/{product_id}", response_model=ProductConfigResponse, status_code=status.HTTP_200_OK)
async def update_product_config(
    product_id: str,
    request: ProductConfigUpdateRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """Partial update — only fields explicitly set in the request body are changed."""
    service = ProductConfigService()
    updates = request.model_dump(exclude_unset=True)

    if not updates:
        config = await service.get_config(str(tenant_id), product_id)
        return _to_response(config, str(tenant_id), product_id)

    updated = await service.update_config(str(tenant_id), product_id, updates)
    if not updated:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No saved config for product '{product_id}' — create one first via POST",
        )

    config = await service.get_config(str(tenant_id), product_id)
    return _to_response(config, str(tenant_id), product_id)


@router.delete("/{product_id}", status_code=status.HTTP_200_OK)
async def delete_product_config(
    product_id: str,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """Delete a saved configuration row, reverting that product to defaults."""
    service = ProductConfigService()
    deleted = await service.delete_config(str(tenant_id), product_id)
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No saved config for product '{product_id}'",
        )
    return {"success": True}


# ============================================================================
# Negotiation stages — fully admin-managed
# ============================================================================
# Every stage (name, script text, order, price behavior, discount %,
# instalment/urgent-skip flags) is admin-editable -- nothing about the
# negotiation ladder is hardcoded in code. Position in the list IS the stage
# number: moving a stage to a new position changes when it fires. See
# NegotiationStageConfigService for the non-destructive migration off the
# old fixed-13 + custom-appended model.


def _to_stage_response(stages: list[dict], index: int) -> NegotiationStageResponse:
    s = stages[index]
    return NegotiationStageResponse(
        id=s["id"],
        stage=index + 1,
        name=s.get("name", f"Stage {index + 1}"),
        template=s.get("template", ""),
        kind=s.get("kind", "usp"),
        price_point=s.get("price_point"),
        use_client_budget=bool(s.get("use_client_budget", False)),
        allow_below_floor=bool(s.get("allow_below_floor", False)),
        price_source=s.get("price_source"),
        discount_percentage=s.get("discount_percentage"),
        can_offer_discount=bool(s.get("can_offer_discount", False)),
        can_offer_instalment=bool(s.get("can_offer_instalment", False)),
        skip_if_urgent=bool(s.get("skip_if_urgent", False)),
    )


def _to_stages_response(stages: list[dict]) -> NegotiationStagesResponse:
    return NegotiationStagesResponse(stages=[_to_stage_response(stages, i) for i in range(len(stages))])


@router.get(
    "/{product_id}/negotiation-stages",
    response_model=NegotiationStagesResponse,
    status_code=status.HTTP_200_OK,
)
async def list_negotiation_stages(
    product_id: str,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """List every negotiation stage in order. First call for a tenant/bot
    migrates the legacy fixed-13 + custom-appended data (if any) into this
    unified model, without deleting the legacy fields."""
    stages = await NegotiationStageConfigService().get_stages(str(tenant_id), product_id)
    return _to_stages_response(stages)


@router.post(
    "/{product_id}/negotiation-stages",
    response_model=NegotiationStagesResponse,
    status_code=status.HTTP_201_CREATED,
)
async def add_negotiation_stage(
    product_id: str,
    request: NegotiationStageCreateRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """Add a new stage, appended at the end. Reposition it afterward via
    the reorder endpoint if it needs to fire earlier."""
    stages = await NegotiationStageConfigService().add_stage(
        str(tenant_id),
        product_id,
        name=request.name,
        template=request.template,
        kind=request.kind,
        price_point=request.price_point,
        use_client_budget=request.use_client_budget,
        allow_below_floor=request.allow_below_floor,
        discount_percentage=request.discount_percentage,
        can_offer_discount=request.can_offer_discount,
        can_offer_instalment=request.can_offer_instalment,
        skip_if_urgent=request.skip_if_urgent,
    )
    return _to_stages_response(stages)


@router.put(
    "/{product_id}/negotiation-stages/reorder",
    response_model=NegotiationStagesResponse,
    status_code=status.HTTP_200_OK,
)
async def reorder_negotiation_stages(
    product_id: str,
    request: NegotiationStageReorderRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """Persist a new full stage order -- this is how "priority follows
    stage number" works: an id's position here is what stage number it
    becomes for every negotiation started after this call."""
    try:
        stages = await NegotiationStageConfigService().reorder_stages(
            str(tenant_id), product_id, request.stage_ids
        )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    return _to_stages_response(stages)


@router.put(
    "/{product_id}/negotiation-stages/{stage_id}",
    response_model=NegotiationStagesResponse,
    status_code=status.HTTP_200_OK,
)
async def update_negotiation_stage(
    product_id: str,
    stage_id: str,
    request: NegotiationStageUpdateRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """Edit any subset of a stage's fields. Does not change its position --
    use the reorder endpoint for that."""
    try:
        stages = await NegotiationStageConfigService().update_stage(
            str(tenant_id), product_id, stage_id, request.model_dump(exclude_unset=True)
        )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    return _to_stages_response(stages)


@router.delete(
    "/{product_id}/negotiation-stages/{stage_id}",
    response_model=NegotiationStagesResponse,
    status_code=status.HTTP_200_OK,
)
async def delete_negotiation_stage(
    product_id: str,
    stage_id: str,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """Remove a stage -- every stage after it shifts down one position
    (its stage number), since numbering is purely positional."""
    try:
        stages = await NegotiationStageConfigService().delete_stage(str(tenant_id), product_id, stage_id)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    return _to_stages_response(stages)
