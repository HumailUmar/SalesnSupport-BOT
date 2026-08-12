"""
Escalation Service

Handles escalation lifecycle, timeouts, and auto-release logic.
"""

import logging
from datetime import datetime, timedelta
from typing import List, Optional
from uuid import UUID

from src.models_mongo.conversation import Conversation, ConversationStatus
from src.services.automation_service import AutomationService

logger = logging.getLogger(__name__)


class EscalationService:
    """Service for managing conversation escalations and timeouts."""

    async def release_expired_escalations(
        self,
        timeout_minutes: int = 15
    ) -> int:
        """
        Auto-release escalations that have exceeded timeout without agent response.
        
        Args:
            timeout_minutes: Timeout in minutes (default: 15)
            
        Returns:
            Number of escalations released
        """
        cutoff_time = datetime.utcnow() - timedelta(minutes=timeout_minutes)

        # Find conversations that:
        # 1. Are in escalated status
        # 2. Were updated before cutoff time (no recent agent activity)
        # Note: the Conversation model has no JSON metadata column; if manual-hold
        # tracking is needed later, add a dedicated column or use handoff_status.
        expired_conversations = await Conversation.find(
            Conversation.status == ConversationStatus.ESCALATED,
            Conversation.updated_at < cutoff_time,
        ).to_list()

        if not expired_conversations:
            return 0

        automation_service = AutomationService()
        released_count = 0

        for conversation in expired_conversations:
            try:
                # Update conversation status back to active
                conversation.set_status(ConversationStatus.ACTIVE)
                conversation.handoff_status = "none"
                await conversation.save()

                # Send auto-release message to client
                if conversation.agent_id and conversation.account_id:
                    await automation_service.send_message(
                        agent_id=conversation.agent_id,
                        account_id=conversation.account_id,
                        conversation_id=conversation.id,
                        message="Thank you for your patience. I'm back to assist you. How can I help?"
                    )

                released_count += 1
                logger.info(
                    f"Auto-released escalation: conversation_id={conversation.id}, "
                    f"escalated_for={timeout_minutes}min"
                )

            except Exception as e:
                logger.error(
                    f"Failed to auto-release escalation {conversation.id}: {e}",
                    exc_info=True
                )

        logger.info(
            f"Auto-released {released_count}/{len(expired_conversations)} "
            f"expired escalations (timeout: {timeout_minutes}min)"
        )
        
        return released_count

    async def escalate_conversation(
        self,
        conversation_id: UUID,
        reason: str,
        priority: str = 'normal',
        manual: bool = False
    ) -> bool:
        """
        Escalate a conversation to human agent.
        
        Args:
            conversation_id: Conversation to escalate
            reason: Escalation reason
            priority: Priority level (low, normal, high, urgent)
            manual: Whether this is a manual escalation (bypasses auto-release)
            
        Returns:
            True if escalated successfully
        """
        conversation = await Conversation.get(str(conversation_id))

        if not conversation:
            logger.warning(f"Conversation {conversation_id} not found for escalation")
            return False

        # Update conversation status
        conversation.set_status(ConversationStatus.ESCALATED)
        conversation.handoff_status = "escalated"
        conversation.handoff_at = datetime.utcnow()
        # Store reason/priority in handoff_summary (Conversation has no JSON metadata column).
        conversation.handoff_summary = (
            f"reason={reason}; priority={priority}; manual={manual}"
        )

        await conversation.save()

        logger.info(
            f"Escalated conversation {conversation_id}: "
            f"reason={reason}, priority={priority}, manual={manual}"
        )
        
        # Send notification to team (via CRM or notification service)
        # This would integrate with your notification system
        try:
            from src.services.crm_bridge_service import CRMBridgeService
            from src.schemas.crm_bridge import TeamNotificationRequest
            
            crm = CRMBridgeService()
            await crm.send_team_notification(TeamNotificationRequest(
                tenant_id=str(conversation.agent_id) if conversation.agent_id else "",
                notification_type="escalation",
                conversation_id=str(conversation_id),
                title=f"ESCALATION - {priority.upper()}",
                message=f"Reason: {reason}",
                priority=priority
            ))
        except Exception as e:
            logger.error(f"Failed to send escalation notification: {e}")
        
        return True

    async def get_active_escalations(
        self,
        tenant_id: Optional[UUID] = None,
        priority: Optional[str] = None
    ) -> List[Conversation]:
        """
        Get all active escalations, optionally filtered.
        
        Args:
            tenant_id: Filter by tenant
            priority: Filter by priority (low, normal, high, urgent). Priority is
                stored inside handoff_summary since Conversation has no JSON metadata
                column, so filtering is done Python-side.
            
        Returns:
            List of escalated conversations
        """
        conditions = [Conversation.status == ConversationStatus.ESCALATED]

        if tenant_id:
            conditions.append(Conversation.agent_id == str(tenant_id))

        conversations = await Conversation.find(*conditions).sort(+Conversation.updated_at).to_list()

        if priority:
            token = f"priority={priority}"
            conversations = [c for c in conversations if c.handoff_summary and token in c.handoff_summary]

        return conversations

    async def resolve_escalation(
        self,
        conversation_id: UUID,
        resolution_note: Optional[str] = None
    ) -> bool:
        """
        Mark an escalation as resolved by human agent.
        
        Args:
            conversation_id: Conversation to resolve
            resolution_note: Optional note about resolution
            
        Returns:
            True if resolved successfully
        """
        conversation = await Conversation.get(str(conversation_id))

        if not conversation:
            return False

        # Update status back to active
        conversation.set_status(ConversationStatus.ACTIVE)
        conversation.handoff_status = "resolved"

        # Append resolution info to handoff_summary (no JSON metadata column on Conversation)
        resolution_line = f" | resolved_at={datetime.utcnow().isoformat()}"
        if resolution_note:
            resolution_line += f" | note={resolution_note}"
        conversation.handoff_summary = (conversation.handoff_summary or "") + resolution_line

        await conversation.save()

        logger.info(f"Resolved escalation: conversation_id={conversation_id}")
        
        return True
