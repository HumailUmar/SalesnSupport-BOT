"""Starter-kit API — neutral starting content for a new bot.

Exists because removing the academic defaults (Phase A) left new tenants
staring at empty forms. Applying the kit is always the tenant's explicit
choice, and it never overwrites anything they already have.
"""

import logging
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field

from src.middleware.auth import get_current_tenant_id
from src.middleware.bot_context import get_verified_bot_id
from src.services.bot_starter_kit_service import BotStarterKitService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/engine-room/starter-kit", tags=["engine-room", "starter-kit"])


class StarterKitStatusResponse(BaseModel):
    has_stages: bool
    has_scenarios: bool
    has_plans: bool
    can_apply: bool = Field(..., description="False once the bot has all three")


class StarterKitApplyRequest(BaseModel):
    include_stages: bool = True
    include_scenarios: bool = True
    include_plans: bool = True


class StarterKitApplyResponse(BaseModel):
    stages: int
    scenarios: int
    plans: int


@router.get("", response_model=StarterKitStatusResponse, status_code=status.HTTP_200_OK)
async def starter_kit_status(
    tenant_id: UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    """What this bot already has configured."""
    return await BotStarterKitService().status(str(tenant_id), bot_id)


@router.post("/apply", response_model=StarterKitApplyResponse, status_code=status.HTTP_201_CREATED)
async def apply_starter_kit(
    request: StarterKitApplyRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    """Add industry-neutral starting content, skipping anything already present.

    Additive only — existing stages, scenarios and plans are never modified or
    removed, so this is safe to call on a partly-configured bot.
    """
    created = await BotStarterKitService().apply(
        str(tenant_id),
        bot_id,
        include_stages=request.include_stages,
        include_scenarios=request.include_scenarios,
        include_plans=request.include_plans,
    )
    return StarterKitApplyResponse(**created)
