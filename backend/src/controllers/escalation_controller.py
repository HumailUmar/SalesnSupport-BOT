"""
Escalation Backend API Controller

Handles escalation CRM flagging, 15-minute auto-release timer,
and "Hand Over To Bot" reactivation signal.
Part of the Engine Room module.
"""

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from src.middleware.auth import get_current_tenant_id
from src.services.crm_bridge_service import CRMBridgeService
from src.services.ai_module_bridge_service import AIModuleBridgeService
from src.schemas.crm_bridge import TeamNotificationRequest

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/engine-room/escalation", tags=["engine-room", "escalation"])

# In-memory store for active escalation timers (in production, use Redis)
_active_escalations: dict[str, dict] = {}


# ============================================================================
# Schemas
# ============================================================================

class EscalationFlagRequest(BaseModel):
    """Request to flag a conversation for escalation."""
    conversation_id: str = Field(..., description="Conversation ID")
    client_id: str = Field(..., description="Client ID")
    tenant_id: Optional[str] = Field(None, description="Tenant/Product ID")

    reason: str = Field(
        ...,
        description=(
            "Escalation reason: agent_handling, unrecognised_query, "
            "refund_cancellation, payment_dispute, aggression, manager_request"
        ),
    )
    order_id: Optional[str] = Field(None, description="Related order ID")
    notes: Optional[str] = Field(None, description="Additional notes for the team")
    auto_release_minutes: int = Field(
        default=15,
        ge=1,
        le=60,
        description="Auto-release timer in minutes (default 15)",
    )


class EscalationFlagResponse(BaseModel):
    """Response after flagging an escalation."""
    success: bool
    conversation_id: str
    reason: str
    crm_flag_applied: bool
    team_notified: bool
    auto_release_at: datetime
    message: str


class HandoverToBotRequest(BaseModel):
    """Request to hand conversation back to bot."""
    conversation_id: str = Field(..., description="Conversation ID")
    tenant_id: Optional[str] = Field(None, description="Tenant/Product ID")
    resolved: bool = Field(default=True, description="Whether the issue was resolved")
    resolution_notes: Optional[str] = Field(None, description="Resolution notes")


class HandoverToBotResponse(BaseModel):
    """Response after handing back to bot."""
    success: bool
    conversation_id: str
    was_escalated: bool
    timer_cancelled: bool
    message: str


class EscalationStatusResponse(BaseModel):
    """Response with escalation status."""
    conversation_id: str
    is_escalated: bool
    reason: Optional[str] = None
    escalated_at: Optional[datetime] = None
    auto_release_at: Optional[datetime] = None
    time_remaining_seconds: Optional[int] = None


# ============================================================================
# Escalation Flag Endpoint
# ============================================================================

@router.post("/flag", response_model=EscalationFlagResponse, status_code=status.HTTP_201_CREATED)
async def flag_escalation(
    request: EscalationFlagRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    Flag a conversation for human escalation.

    Actions performed:
    1. Flag the conversation in CRM (e.g. "Agent Handling", "Unrecognised query")
    2. Notify Team Lead / escalation contact
    3. Start 15-minute auto-release timer

    The Bot Engine should go silent after calling this endpoint.
    After the timer expires, the system sends a reactivation signal.
    """
    try:
        request.tenant_id = str(tenant_id)

        crm = CRMBridgeService()

        # Compose from the conversation instead of just echoing the raw ids
        # the caller sent (SUPPORT_BOT_IMPLEMENTATION.md §5.4/§10.13): client
        # name and mode come from the shared `conversations` collection, the
        # unmatched query text from the shared `escalation_events` collection
        # AI_module already writes to, and order details from the CRM bridge
        # when an order_id was given.
        client_name: Optional[str] = None
        mode_label: Optional[str] = None
        product_id: Optional[str] = None
        try:
            from src.models_mongo.conversation import Conversation
            conversation = await Conversation.get(request.conversation_id)
            if conversation:
                client_name = conversation.client_name
                product_id = conversation.product_id
                if conversation.mode == "support":
                    mode_label = "Support"
                elif conversation.mode == "sales":
                    mode_label = "Sales"
        except Exception as e:
            logger.warning(f"Could not look up conversation for escalation summary: {e}")

        # §10.16/§11.5 — route to the mode-specific escalation contact when one
        # is configured, falling back to whichever contact IS set rather than
        # silently dropping it when the mode can't be resolved.
        #
        # `conversation.product_id` is an AI_module CustomerConfig id, but
        # ProductConfig rows are keyed by the native Bot id -- passing it
        # through unmapped matched nothing, so no escalation ever resolved a
        # contact and every one of them fell through to None silently.
        escalation_contact: Optional[str] = None
        if product_id:
            try:
                from src.services.bot_scope_service import BotScopeService
                from src.services.product_config_service import ProductConfigService
                native_bot_id = await BotScopeService.native_bot_id_for_product(product_id)
                contacts = await ProductConfigService().get_escalation_contacts(
                    tenant_id=str(tenant_id), product_id=native_bot_id or product_id
                )
                if mode_label == "Support":
                    escalation_contact = contacts.get("support") or contacts.get("sales")
                elif mode_label == "Sales":
                    escalation_contact = contacts.get("sales") or contacts.get("support")
                else:
                    escalation_contact = contacts.get("support") or contacts.get("sales")
            except Exception as e:
                logger.warning(f"Could not resolve escalation contact for product {product_id}: {e}")

        trigger_text: Optional[str] = None
        try:
            from src.models_mongo.escalation_event import EscalationEvent
            latest_event = await (
                EscalationEvent.find(EscalationEvent.conversation_id == request.conversation_id)
                .sort(-EscalationEvent.escalated_at)
                .first_or_none()
            )
            if latest_event:
                trigger_text = latest_event.trigger_text
        except Exception as e:
            logger.warning(f"Could not look up escalation event for trigger text: {e}")

        order_summary: Optional[str] = None
        if request.order_id:
            try:
                order = await crm.get_order(request.order_id, str(tenant_id))
                if order:
                    order_summary = f"Order {order.order_id} — {order.task_name} — {order.status}"
            except Exception as e:
                logger.warning(f"Could not fetch order for escalation summary: {e}")

        flag_label = f"Agent Handling — {mode_label}" if mode_label else "Agent Handling"

        summary_parts = [f"Reason: {request.reason}."]
        if client_name:
            summary_parts.append(f"Client: {client_name}.")
        if order_summary:
            summary_parts.append(f"{order_summary}.")
        if trigger_text:
            summary_parts.append(f'Client said: "{trigger_text}"')
        if request.notes:
            summary_parts.append(request.notes)
        summary = " ".join(summary_parts)

        # 1. Flag in CRM via lead comment
        crm_flag_applied = False
        try:
            from src.schemas.crm_bridge import LeadAddCommentRequest
            await crm.add_lead_comment(LeadAddCommentRequest(
                client_id=request.client_id,
                tenant_id=str(tenant_id),
                comment=f"[{flag_label}] {summary}",
                comment_type="escalation",
            ))
            crm_flag_applied = True
        except Exception as e:
            logger.error(f"Failed to flag CRM for escalation: {e}")

        # 2. Notify team
        team_notified = False
        try:
            await crm.send_team_notification(TeamNotificationRequest(
                tenant_id=str(tenant_id),
                notification_type="escalation",
                order_id=request.order_id,
                client_id=request.client_id,
                conversation_id=request.conversation_id,
                title=f"{flag_label}: {request.reason}",
                message=summary,
                priority="high",
                additional_data={
                    "reason": request.reason,
                    "order_id": request.order_id,
                    "client_name": client_name,
                    "escalation_contact": escalation_contact,
                },
            ))
            team_notified = True
        except Exception as e:
            logger.error(f"Failed to notify team for escalation: {e}")

        # 3. Start auto-release timer
        auto_release_at = datetime.now(timezone.utc) + timedelta(minutes=request.auto_release_minutes)

        _active_escalations[request.conversation_id] = {
            "reason": request.reason,
            "client_id": request.client_id,
            "tenant_id": str(tenant_id),
            "escalated_at": datetime.now(timezone.utc),
            "auto_release_at": auto_release_at,
            "order_id": request.order_id,
        }

        # Schedule auto-release (fire-and-forget background task)
        asyncio.create_task(
            _auto_release_timer(request.conversation_id, request.auto_release_minutes)
        )

        logger.warning(
            f"Escalation flagged: conversation={request.conversation_id}, "
            f"reason={request.reason}, auto_release_at={auto_release_at}"
        )

        return EscalationFlagResponse(
            success=True,
            conversation_id=request.conversation_id,
            reason=request.reason,
            crm_flag_applied=crm_flag_applied,
            team_notified=team_notified,
            auto_release_at=auto_release_at,
            message=f"Escalation flagged. Auto-release in {request.auto_release_minutes} minutes.",
        )

    except Exception as e:
        logger.error(f"Unexpected error in flag_escalation: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to flag escalation",
        )


# ============================================================================
# Hand Over To Bot Endpoint
# ============================================================================

@router.post("/handover-to-bot", response_model=HandoverToBotResponse, status_code=status.HTTP_200_OK)
async def handover_to_bot(
    request: HandoverToBotRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    Hand conversation back to bot.

    Called by CRM "Hand Over To Bot" button or auto-release timer.
    Cancels any active auto-release timer and signals Bot Engine to reactivate.
    """
    try:
        request.tenant_id = str(tenant_id)

        was_escalated = request.conversation_id in _active_escalations
        timer_cancelled = False

        if was_escalated:
            del _active_escalations[request.conversation_id]
            timer_cancelled = True

        # Log resolution in CRM
        try:
            crm = CRMBridgeService()
            from src.schemas.crm_bridge import LeadAddCommentRequest
            await crm.add_lead_comment(LeadAddCommentRequest(
                client_id=request.tenant_id,
                tenant_id=str(tenant_id),
                comment=f"[HANDOVER TO BOT] Resolved: {request.resolved}. Notes: {request.resolution_notes or 'N/A'}",
                comment_type="note",
            ))
        except Exception as e:
            logger.error(f"Failed to log handover in CRM: {e}")

        # Signal Bot Engine (AI_module) to actually resume replying — this is the
        # release side of ARCHITECTURE.md §6's escalation sequence; without it the
        # bot stays silent on this conversation forever.
        try:
            await AIModuleBridgeService().force_support(request.conversation_id)
        except Exception as e:
            logger.error(f"Failed to notify AI_module of handover: {e}")

        logger.info(
            f"Handover to bot: conversation={request.conversation_id}, "
            f"was_escalated={was_escalated}, resolved={request.resolved}"
        )

        return HandoverToBotResponse(
            success=True,
            conversation_id=request.conversation_id,
            was_escalated=was_escalated,
            timer_cancelled=timer_cancelled,
            message="Bot reactivated" if was_escalated else "No active escalation found, bot activated",
        )

    except Exception as e:
        logger.error(f"Unexpected error in handover_to_bot: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to hand over to bot",
        )


# ============================================================================
# Active Escalations ("Human Required") List
# ============================================================================

class SendHumanMessageRequest(BaseModel):
    """A human agent's free-form reply to send to the client on an escalated
    conversation."""
    message: str = Field(..., min_length=1, description="Message text to send verbatim")


class SendHumanMessageResponse(BaseModel):
    success: bool
    conversation_id: str
    message: str


@router.get("/active")
async def list_active_escalations(
    bot_id: str = Query(..., description="Native Bot id -- scopes the queue to this bot"),
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    List every conversation currently escalated to a human (`released_at is None`
    on the shared `escalation_events` collection — AI_module is the writer, this
    just reads it), enriched with client/product info from the shared
    `conversations` collection so the "Human Required" admin page doesn't need a
    second round trip per row.

    Scoped to **one bot** as well as the caller's tenant. `EscalationEvent.
    product_id` holds an AI_module CustomerConfig id, not a native Bot id, so the
    filter runs against this bot's full set of CustomerConfig ids (see
    `BotScopeService`) — without that translation every bot's workspace showed
    the whole tenant's queue.

    An EscalationEvent with no matching Conversation for this tenant (a different
    tenant's AI_module product, or the conversation lookup failing) is silently
    skipped rather than leaked across tenants.
    """
    from beanie.operators import In
    from src.models_mongo.conversation import Conversation
    from src.models_mongo.escalation_event import EscalationEvent
    from src.models_mongo.message import Message
    from src.services.bot_scope_service import BotScopeService

    product_ids = await BotScopeService.customer_config_ids(bot_id)

    events = await (
        EscalationEvent.find(
            EscalationEvent.released_at == None,  # noqa: E711
            In(EscalationEvent.product_id, product_ids),
        )
        .sort(-EscalationEvent.escalated_at)
        .to_list()
    )

    if not events:
        return []

    conversation_ids = [e.conversation_id for e in events]
    conversations = await (
        Conversation.find(
            In(Conversation.id, conversation_ids),
            Conversation.tenant_id == str(tenant_id),
            # Belt-and-braces: an event tagged for this bot whose conversation
            # says otherwise doesn't belong in this bot's queue either.
            In(Conversation.product_id, product_ids),
        ).to_list()
    )
    conversations_by_id = {c.id: c for c in conversations}

    # Last message per conversation, for a preview line in the list.
    last_messages_by_conv: dict[str, Message] = {}
    if conversations_by_id:
        messages = await (
            Message.find(In(Message.conversation_id, list(conversations_by_id.keys())))
            .sort(-Message.created_at)
            .to_list()
        )
        for msg in messages:
            if msg.conversation_id not in last_messages_by_conv:
                last_messages_by_conv[msg.conversation_id] = msg

    results = []
    for event in events:
        conversation = conversations_by_id.get(event.conversation_id)
        if not conversation:
            continue

        last_message = last_messages_by_conv.get(event.conversation_id)
        results.append({
            "escalation_id": event.id,
            "conversation_id": event.conversation_id,
            "product_id": event.product_id or conversation.product_id,
            "client_id": conversation.client_id,
            "client_name": conversation.client_name,
            "client_phone": conversation.client_phone,
            "reason": event.reason,
            "trigger_text": event.trigger_text,
            "escalated_at": event.escalated_at,
            "message_count": conversation.message_count,
            "last_message_preview": (last_message.content[:200] if last_message else None),
            "last_activity_at": conversation.last_activity_at,
        })

    return results


# ============================================================================
# Send a free-form human message to the client
# ============================================================================

@router.post(
    "/{conversation_id}/message",
    response_model=SendHumanMessageResponse,
    status_code=status.HTTP_200_OK,
)
async def send_human_message(
    conversation_id: str,
    request: SendHumanMessageRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    Send a human agent's free-form reply directly to the client on an escalated
    conversation.

    Relays through AI_module's `POST /bot/message/send` (`AIModuleBridgeService.
    send_message`) — passing the raw text as `template_name` with no `variables`
    makes AI_module's template renderer return it verbatim (the same trick
    `AutomationService._send_message` already relies on), so this needs no new
    AI_module endpoint. AI_module persists it as a real message and delivers it
    through the conversation's channel adapter (WhatsApp today).
    """
    from src.models_mongo.conversation import Conversation

    conversation = await Conversation.get(conversation_id)
    if not conversation or conversation.tenant_id != str(tenant_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Conversation not found: {conversation_id}",
        )

    sent = await AIModuleBridgeService().send_message(
        conversation_id=conversation_id,
        template_name=request.message,
    )

    if not sent:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="AI_module did not accept the message (unreachable or conversation not found there)",
        )

    return SendHumanMessageResponse(
        success=True,
        conversation_id=conversation_id,
        message=request.message,
    )


# ============================================================================
# Escalation Status Check
# ============================================================================

@router.get("/status/{conversation_id}", response_model=EscalationStatusResponse, status_code=status.HTTP_200_OK)
async def get_escalation_status(
    conversation_id: str,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    Check if a conversation is currently escalated.

    Returns escalation status, reason, and time remaining on auto-release timer.
    """
    escalation = _active_escalations.get(conversation_id)

    if not escalation:
        return EscalationStatusResponse(
            conversation_id=conversation_id,
            is_escalated=False,
        )

    now = datetime.now(timezone.utc)
    auto_release_at = escalation["auto_release_at"]
    remaining = max(0, int((auto_release_at - now).total_seconds()))

    return EscalationStatusResponse(
        conversation_id=conversation_id,
        is_escalated=True,
        reason=escalation["reason"],
        escalated_at=escalation["escalated_at"],
        auto_release_at=auto_release_at,
        time_remaining_seconds=remaining,
    )


# ============================================================================
# Internal: Auto-Release Timer
# ============================================================================

async def _auto_release_timer(conversation_id: str, minutes: int):
    """
    Background coroutine that waits for the auto-release period then signals
    Bot Engine to reactivate. If the escalation was already resolved (removed
    from _active_escalations), this is a no-op.
    """
    try:
        await asyncio.sleep(minutes * 60)

        if conversation_id not in _active_escalations:
            logger.debug(f"Auto-release skipped (already resolved): {conversation_id}")
            return

        logger.info(f"Auto-release triggered for conversation: {conversation_id}")

        # Remove from active escalations
        escalation = _active_escalations.pop(conversation_id, None)

        # Log in CRM
        if escalation:
            try:
                crm = CRMBridgeService()
                from src.schemas.crm_bridge import LeadAddCommentRequest
                await crm.add_lead_comment(LeadAddCommentRequest(
                    client_id=escalation.get("client_id", "unknown"),
                    tenant_id=escalation.get("tenant_id", "unknown"),
                    comment=f"[AUTO-RELEASE] 15-minute timer expired. Bot reactivated.",
                    comment_type="note",
                ))
            except Exception as e:
                logger.error(f"Failed to log auto-release in CRM: {e}")

            # Same release signal handover_to_bot sends — the timer is the other
            # caller of "reactivate the bot" this endpoint's docstring describes.
            try:
                await AIModuleBridgeService().force_support(conversation_id)
            except Exception as e:
                logger.error(f"Failed to notify AI_module of auto-release: {e}")

    except asyncio.CancelledError:
        logger.debug(f"Auto-release timer cancelled for: {conversation_id}")
    except Exception as e:
        logger.error(f"Error in auto-release timer: {e}", exc_info=True)
