"""Tenant-defined support scenario API.

Sits alongside `question_bank_controller.py` (the forty-hardcoded-scenario one),
which is retained for tenants that haven't migrated. Same auth and bot-scoping
pattern as the rest of Engine Room.
"""

import logging
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status

from src.middleware.auth import get_current_tenant_id
from src.middleware.bot_context import get_verified_bot_id
from src.models_mongo.question_bank_scenario import ScenarioAction
from src.schemas.question_bank_scenario import (
    ScenarioActionInfo,
    ScenarioCreateRequest,
    ScenarioMatchRequest,
    ScenarioMatchResponse,
    ScenarioResponse,
    ScenarioUpdateRequest,
)
from src.services.question_bank_scenario_service import QuestionBankScenarioService

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1/engine-room/scenarios", tags=["engine-room", "question-bank-scenarios"]
)

# Descriptions for the Admin Panel's action picker. Kept here rather than on the
# enum so the enum stays a plain data definition.
_ACTION_INFO = [
    ScenarioActionInfo(
        value=ScenarioAction.REPLY_ONLY.value,
        label="Reply only",
        description="Answer from the template. No system action.",
        params=[],
    ),
    ScenarioActionInfo(
        value=ScenarioAction.CRM_READ.value,
        label="Look something up",
        description="Read order information from your CRM and merge it into the reply.",
        params=["read_type"],
    ),
    ScenarioActionInfo(
        value=ScenarioAction.CRM_WRITE.value,
        label="Record a note",
        description="Write a note against the order in your CRM.",
        params=["comment", "comment_type"],
    ),
    ScenarioActionInfo(
        value=ScenarioAction.ESCALATE.value,
        label="Escalate to a human",
        description="Hand the conversation to your team.",
        params=["reason", "priority"],
    ),
    ScenarioActionInfo(
        value=ScenarioAction.LOG_FEEDBACK.value,
        label="Log client feedback",
        description="Record what the client said against the order.",
        params=[],
    ),
    ScenarioActionInfo(
        value=ScenarioAction.CREATE_ORDER.value,
        label="Flag a sales opportunity",
        description="Notify sales that this conversation could become a new order.",
        params=["title", "message", "priority"],
    ),
    ScenarioActionInfo(
        value=ScenarioAction.NOTIFY_TEAM.value,
        label="Notify the team",
        description="Send an internal notification without escalating the conversation.",
        params=["notification_type", "title", "message", "priority"],
    ),
]


def _to_response(scenario) -> ScenarioResponse:
    return ScenarioResponse(
        id=str(scenario.id),
        tenant_id=scenario.tenant_id,
        bot_id=scenario.bot_id,
        code=scenario.code,
        name=scenario.name,
        category=scenario.category,
        keywords=scenario.keywords,
        action=scenario.action,
        action_params=scenario.action_params,
        response_template=scenario.response_template,
        requires_crm_data=scenario.requires_crm_data,
        is_active=scenario.is_active,
        created_at=getattr(scenario, "created_at", None),
        updated_at=getattr(scenario, "updated_at", None),
    )


@router.get("/actions", response_model=list[ScenarioActionInfo], status_code=status.HTTP_200_OK)
async def list_actions():
    """The action primitives a scenario can use. Drives the Admin Panel picker.

    Seven of these replaced forty bespoke handler branches.
    """
    return _ACTION_INFO


@router.get("", response_model=list[ScenarioResponse], status_code=status.HTTP_200_OK)
async def list_scenarios(
    active_only: bool = True,
    tenant_id: UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    scenarios = await QuestionBankScenarioService().list_scenarios(
        str(tenant_id), bot_id, active_only=active_only
    )
    return [_to_response(s) for s in scenarios]


@router.post("", response_model=ScenarioResponse, status_code=status.HTTP_201_CREATED)
async def create_scenario(
    request: ScenarioCreateRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    service = QuestionBankScenarioService()
    if await service.get_scenario(str(tenant_id), bot_id, request.code):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"A scenario with code '{request.code}' already exists for this bot.",
        )

    scenario = await service.create_scenario(
        str(tenant_id), bot_id, **request.model_dump()
    )
    return _to_response(scenario)


@router.put("/{code}", response_model=ScenarioResponse, status_code=status.HTTP_200_OK)
async def update_scenario(
    code: str,
    request: ScenarioUpdateRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    scenario = await QuestionBankScenarioService().update_scenario(
        str(tenant_id), bot_id, code, request.model_dump(exclude_unset=True)
    )
    if not scenario:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"No scenario with code '{code}'"
        )
    return _to_response(scenario)


@router.delete("/{code}", status_code=status.HTTP_200_OK)
async def delete_scenario(
    code: str,
    tenant_id: UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    deleted = await QuestionBankScenarioService().delete_scenario(str(tenant_id), bot_id, code)
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"No scenario with code '{code}'"
        )
    return {"success": True}


@router.post("/match", response_model=ScenarioMatchResponse, status_code=status.HTTP_200_OK)
async def match_scenario(
    request: ScenarioMatchRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    """Route a raw client message to a scenario code using this bot's own keywords.

    A null `scenario_code` is a normal outcome, not an error: it means the
    message didn't match anything, and the caller should send a holding message
    and escalate.
    """
    code = await QuestionBankScenarioService().match_intent(
        str(tenant_id), bot_id, request.raw_query
    )
    return ScenarioMatchResponse(scenario_code=code)
