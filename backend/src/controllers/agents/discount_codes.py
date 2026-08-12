"""Discount code endpoints for agent pricing."""

import logging
from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from src.middleware.auth_middleware import get_current_account, get_current_tenant_id
from src.models_mongo.agent import Agent
from src.models_mongo.agent_discount_code import AgentDiscountCode, DiscountType
from src.models_mongo.agent_pricing import AgentPricing
from src.services.billing.discount_code_service import DiscountCodeService

logger = logging.getLogger(__name__)

router = APIRouter()  # Auth: prefix /api/v1/agents
public_router = APIRouter()  # Public: no prefix


class CreateDiscountCodeRequest(BaseModel):
    code: str
    discount_type: DiscountType
    discount_value: Decimal
    max_uses: int | None = None
    valid_from: str | None = None  # ISO datetime string
    valid_until: str | None = None


class ValidateDiscountRequest(BaseModel):
    code: str
    agent_pricing_id: UUID


@router.get("/{agent_slug}/discount-codes")
async def list_discount_codes(
    agent_slug: str,
    account=Depends(get_current_account),
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """List discount codes for an agent."""
    agent = await Agent.find_one(Agent.slug == agent_slug, Agent.tenant_id == str(tenant_id))
    if agent is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agent not found")

    pricing = await AgentPricing.find_one(AgentPricing.agent_id == agent.id)
    if pricing is None:
        return {"codes": []}

    codes = await AgentDiscountCode.find(AgentDiscountCode.agent_pricing_id == pricing.id).to_list()
    return {"codes": [c.to_dict() for c in codes]}


@router.post("/{agent_slug}/discount-codes")
async def create_discount_code(
    agent_slug: str,
    body: CreateDiscountCodeRequest,
    account=Depends(get_current_account),
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """Create a discount code for an agent."""
    from datetime import UTC, datetime

    agent = await Agent.find_one(Agent.slug == agent_slug, Agent.tenant_id == str(tenant_id))
    if agent is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agent not found")

    pricing = await AgentPricing.find_one(AgentPricing.agent_id == agent.id)
    if pricing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agent has no pricing configuration")

    def _parse_dt(s: str) -> datetime:
        dt = datetime.fromisoformat(s)
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)

    valid_from = _parse_dt(body.valid_from) if body.valid_from else None
    valid_until = _parse_dt(body.valid_until) if body.valid_until else None

    try:
        code = await DiscountCodeService.create_code(
            agent_pricing_id=pricing.id,
            tenant_id=tenant_id,
            code=body.code,
            discount_type=body.discount_type,
            discount_value=body.discount_value,
            max_uses=body.max_uses,
            valid_from=valid_from,
            valid_until=valid_until,
        )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))

    return {"code": code.to_dict()}


@router.delete("/{agent_slug}/discount-codes/{code_id}")
async def delete_discount_code(
    agent_slug: str,
    code_id: UUID,
    account=Depends(get_current_account),
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """Deactivate a discount code."""
    code = await AgentDiscountCode.find_one(
        AgentDiscountCode.id == str(code_id),
        AgentDiscountCode.tenant_id == str(tenant_id),
    )
    if code is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Discount code not found")

    code.is_active = False
    await code.save()
    return {"deleted": True}


@public_router.post("/api/public/discount-codes/validate")
async def validate_discount_code(body: ValidateDiscountRequest):
    """Validate a discount code publicly."""
    discount = await DiscountCodeService.validate_code(body.code, body.agent_pricing_id)
    if discount is None:
        return {"valid": False}
    return {
        "valid": True,
        "discount_type": discount.discount_type,
        "discount_value": float(discount.discount_value),
    }
