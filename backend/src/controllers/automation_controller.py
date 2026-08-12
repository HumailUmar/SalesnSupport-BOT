"""
Automation Engine API Controller

Handles automated follow-up sequences, trigger management, and execution tracking.
Supports 6 trigger types with time-based message sequences.
Part of the Engine Room module.
"""

import logging
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from src.middleware.auth import get_current_tenant_id
from src.middleware.bot_context import get_verified_bot_id
from src.schemas.automation import (
    AutomationExecutionStatusResponse,
    AutomationSequenceCreate,
    AutomationSequenceResponse,
    AutomationTriggerRequest,
    AutomationTriggerResponse,
)
from src.services.automation_service import AutomationService


class AutomationOptOutRequest(BaseModel):
    client_id: str = Field(..., description="Client identifier to opt out")
    reason: str | None = Field(None, description="Why the client opted out (e.g. replied STOP)")

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/engine-room/automation", tags=["engine-room", "automation"])


@router.post("/trigger", response_model=AutomationTriggerResponse, status_code=status.HTTP_201_CREATED)
async def trigger_automation_sequence(
    request: AutomationTriggerRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    """
    Trigger an automation sequence.

    Starts a time-based follow-up sequence based on trigger event:
    - mid_negotiation_silence: Client stops responding during discussion
    - post_quote_silence: Client receives quote but doesn't respond
    - post_agreement_silence: Client agrees but doesn't complete payment
    - payment_link_sent_standard: Standard follow-up after payment link
    - payment_link_sent_urgent: Urgent/compressed follow-up
    - missed_instalment: Instalment payment reminder

    Sequence automatically stops if client responds.
    """
    try:
        # Override tenant_id/bot_id from auth/verified query param
        request.tenant_id = str(tenant_id)
        request.bot_id = bot_id

        service = AutomationService()
        execution, response = await service.trigger_sequence(request)

        return response

    except ValueError as e:
        logger.error(f"Automation trigger error: {e}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e)
        )
    except Exception as e:
        logger.error(f"Unexpected error in trigger_automation_sequence: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to trigger automation sequence"
        )


@router.post("/stop/{conversation_id}", status_code=status.HTTP_200_OK)
async def stop_automation_sequence(
    conversation_id: str,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    Stop active automation sequence for a conversation.

    Called when client responds to manually stop the automated follow-up.
    """
    try:
        service = AutomationService()
        executions = await service.stop_execution_by_conversation(
            conversation_id=conversation_id,
            reason="client_responded",
        )

        if not executions:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"No active automation found for conversation: {conversation_id}"
            )

        return {
            "success": True,
            "message": f"Stopped {len(executions)} automation sequence(s) for conversation: {conversation_id}"
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error in stop_automation_sequence: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to stop automation sequence"
        )


@router.get("/status/{conversation_id}", response_model=AutomationExecutionStatusResponse, status_code=status.HTTP_200_OK)
async def get_automation_status(
    conversation_id: str,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    Get automation execution status.

    Returns:
    - Current step number
    - Next scheduled run time
    - Execution status (active, stopped, completed, escalated)
    - Completed and failed steps
    - Client response status
    - Escalation details
    """
    try:
        service = AutomationService()
        execution = await service.get_execution_status(
            conversation_id=conversation_id
        )

        if not execution:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"No automation execution found for conversation: {conversation_id}"
            )

        return AutomationExecutionStatusResponse(
            id=str(execution.id),
            sequence_id=str(execution.sequence_id),
            conversation_id=execution.conversation_id,
            client_id=execution.client_id or "",
            order_id=execution.order_id,
            status=execution.status,
            current_step=execution.current_step_number or 0,
            next_step_at=execution.next_run_at,
            stopped_at=execution.stopped_at if hasattr(execution, 'stopped_at') else None,
            stop_reason=execution.stop_reason if hasattr(execution, 'stop_reason') else None,
            steps_completed=[],  # Convert from completed_steps if available
            created_at=execution.created_at,
            updated_at=execution.updated_at,
            completed_at=execution.completed_at
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error in get_automation_status: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve automation status"
        )


@router.post("/sequences", response_model=AutomationSequenceResponse, status_code=status.HTTP_201_CREATED)
async def create_automation_sequence(
    request: AutomationSequenceCreate,
    tenant_id: UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    """
    Create a new automation sequence.

    Define a multi-step follow-up sequence with:
    - Trigger event type
    - Client type filter (new/recurring/all)
    - Steps with delay, message template, and actions
    - Priority for sequence selection

    Used by admins to configure automated follow-ups.
    """
    try:
        # Override tenant_id/bot_id from auth/verified query param
        request.tenant_id = str(tenant_id)
        request.bot_id = bot_id

        service = AutomationService()
        sequence = await service.create_sequence(request)

        return AutomationSequenceResponse(
            sequence_id=str(sequence.id),
            name=sequence.name,
            trigger_event=sequence.trigger_event,
            client_type=sequence.client_type,
            priority=sequence.priority,
            is_active=sequence.is_active,
            total_steps=len(request.steps),
            created_at=sequence.created_at
        )

    except ValueError as e:
        logger.error(f"Automation sequence creation error: {e}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e)
        )
    except Exception as e:
        logger.error(f"Unexpected error in create_automation_sequence: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to create automation sequence"
        )


@router.post("/opt-out", status_code=status.HTTP_200_OK)
async def opt_out_client(
    request: AutomationOptOutRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    """
    Opt a client out of all automated follow-up messaging (BRD §09 / H9).

    Stops any currently-active sequence for the client immediately and
    prevents every future trigger_sequence call from starting a new one,
    until explicitly reversed by deleting the opt-out record.
    """
    try:
        service = AutomationService()
        record = await service.opt_out_client(
            tenant_id=str(tenant_id),
            bot_id=bot_id,
            client_id=request.client_id,
            reason=request.reason,
        )
        return {
            "success": True,
            "client_id": record.client_id,
            "opted_out_at": record.opted_out_at,
        }
    except Exception as e:
        logger.error(f"Unexpected error in opt_out_client: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to record opt-out"
        )


@router.get("/sequences", status_code=status.HTTP_200_OK)
async def list_automation_sequences(
    trigger_event: str = None,
    is_active: bool = None,
    tenant_id: UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    """
    List automation sequences for this tenant (optionally scoped to one bot).

    Filter by trigger event and active status.
    """
    try:
        service = AutomationService()
        sequences = await service.list_sequences(
            tenant_id=str(tenant_id),
            bot_id=bot_id,
            trigger_event=trigger_event,
            is_active=is_active
        )

        step_counts = await service.get_step_counts([str(s.id) for s in sequences])

        return {
            "sequences": [
                {
                    "sequence_id": str(s.id),
                    "name": s.name,
                    "trigger_event": s.trigger_event,
                    "client_type": s.client_type,
                    "priority": s.priority,
                    "is_active": s.is_active,
                    "total_steps": step_counts.get(str(s.id), 0),
                    "created_at": s.created_at
                }
                for s in sequences
            ],
            "total": len(sequences)
        }

    except Exception as e:
        logger.error(f"Unexpected error in list_automation_sequences: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to list automation sequences"
        )
