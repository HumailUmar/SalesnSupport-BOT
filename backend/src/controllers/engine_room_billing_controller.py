"""
Engine Room Billing & Onboarding API

Exposes endpoints for subscription billing, self-onboarding,
and white-label agency configurations.
"""

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from src.middleware.auth import get_current_tenant_id

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/engine-room/billing", tags=["engine-room", "billing"])

class SelfOnboardingRequest(BaseModel):
    email: str
    company_name: str
    plan_id: str
    password: str

@router.post("/onboard", status_code=status.HTTP_201_CREATED)
async def self_onboard(
    request: SelfOnboardingRequest,
):
    """
    Self-onboarding endpoint for new agencies/clients.
    Creates tenant, user, and initiates subscription billing.
    """
    try:
        # Placeholder response
        return {
            "status": "success",
            "message": "Self-onboarding initiated. Please check email to verify and complete billing.",
            "data": {
                "email": request.email,
                "company": request.company_name,
                "plan": request.plan_id
            }
        }
    except Exception as e:
        logger.error(f"Self-onboarding failed: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )

class WhiteLabelConfigRequest(BaseModel):
    brand_name: str
    primary_color: str
    logo_url: str
    custom_domain: str

@router.post("/white-label", status_code=status.HTTP_200_OK)
async def configure_white_label(
    request: WhiteLabelConfigRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    Configure white-label settings for an agency.
    """
    return {
        "status": "success",
        "message": "White-label configuration updated successfully."
    }

class AgentAssignmentRequest(BaseModel):
    conversation_id: str
    target_agent_id: str
    assignment_rule: str = "manual"

@router.post("/multi-agent/assign", status_code=status.HTTP_200_OK)
async def assign_agent(
    request: AgentAssignmentRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    Multi-agent assignment & ownership tracking.
    Transfer a conversation to another agent (e.g. Sales to Support).
    """
    # Logic to update conversation.agent_id or create a handoff record
    return {
        "status": "success",
        "message": f"Conversation {request.conversation_id} assigned to agent {request.target_agent_id}."
    }

@router.get("/marketplace/addons", status_code=status.HTTP_200_OK)
async def list_marketplace_addons(
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    Add-on marketplace APIs.
    List available add-ons for the agency to purchase.
    """
    return {
        "status": "success",
        "data": [
            {"id": "addon_lms_sync", "name": "LMS Auto-Sync", "price": 49.00},
            {"id": "addon_vip_queue", "name": "VIP Dashboard Queue", "price": 99.00}
        ]
    }

@router.get("/vip-queue", status_code=status.HTTP_200_OK)
async def get_vip_dashboard_queue(
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    VIP dashboard queue endpoints.
    Prioritizes urgent client requests for human review.
    """
    # Mock data for phase 2 implementation
    return {
        "status": "success",
        "data": [
            {"client_id": "C-100", "urgency": "High", "reason": "VIP Client, 2h deadline"}
        ]
    }
