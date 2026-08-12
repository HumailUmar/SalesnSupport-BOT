"""Schemas for tenant-defined support scenarios."""

from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, Field

from src.models_mongo.question_bank_scenario import ScenarioAction


class ScenarioCreateRequest(BaseModel):
    code: str = Field(..., min_length=1, max_length=64, description="Your identifier for this scenario")
    name: str = Field(..., min_length=1, max_length=200)
    category: Optional[str] = Field(None, max_length=100, description="Free text — group these however you like")
    keywords: list[str] = Field(
        default_factory=list, description="Phrases that route a client message here"
    )
    action: ScenarioAction = ScenarioAction.REPLY_ONLY
    action_params: dict[str, Any] = Field(
        default_factory=dict,
        description="Arguments for the action, e.g. {'read_type': 'status'} or {'priority': 'urgent'}",
    )
    response_template: Optional[str] = None
    requires_crm_data: bool = False


class ScenarioUpdateRequest(BaseModel):
    """Partial update — only fields explicitly set are applied. `code` is
    immutable; delete and recreate to change it, since it's what routing and
    any external caller reference."""

    name: Optional[str] = Field(None, min_length=1, max_length=200)
    category: Optional[str] = Field(None, max_length=100)
    keywords: Optional[list[str]] = None
    action: Optional[ScenarioAction] = None
    action_params: Optional[dict[str, Any]] = None
    response_template: Optional[str] = None
    requires_crm_data: Optional[bool] = None
    is_active: Optional[bool] = None


class ScenarioResponse(BaseModel):
    id: str
    tenant_id: str
    bot_id: Optional[str] = None
    code: str
    name: str
    category: Optional[str] = None
    keywords: list[str] = Field(default_factory=list)
    action: ScenarioAction
    action_params: dict[str, Any] = Field(default_factory=dict)
    response_template: Optional[str] = None
    requires_crm_data: bool = False
    is_active: Optional[bool] = True
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class ScenarioMatchRequest(BaseModel):
    raw_query: str = Field(..., min_length=1)


class ScenarioMatchResponse(BaseModel):
    scenario_code: Optional[str] = Field(
        None, description="Null means unrecognised — caller should send a holding message and escalate"
    )


class ScenarioActionInfo(BaseModel):
    """One available action primitive, for the Admin Panel's action picker."""

    value: str
    label: str
    description: str
    params: list[str] = Field(default_factory=list)
