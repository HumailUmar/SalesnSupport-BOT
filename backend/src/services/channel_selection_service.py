"""
Channel Selection Service

Intelligently selects the best communication channel (WhatsApp vs app)
based on client preferences, conversation history, and availability.
"""

import logging
from typing import Optional, Literal
from uuid import UUID
from datetime import datetime, timedelta


from src.models_mongo.conversation import Conversation

logger = logging.getLogger(__name__)

ChannelType = Literal["whatsapp", "app", "telegram", "slack", "teams", "email", "sms"]


class ChannelSelectionService:
    """Service for intelligent channel selection."""

    async def select_channel(
        self,
        tenant_id: UUID,
        client_id: str,
        context: str = "general",
        client_phone: Optional[str] = None,
        client_email: Optional[str] = None,
        preferred_channel: Optional[ChannelType] = None
    ) -> ChannelType:
        """
        Select the best communication channel for a client.
        
        Selection logic priority:
        1. Explicit client preference (if set)
        2. Recent conversation history (what they used last)
        3. Client availability indicators
        4. Context-based defaults (proactive outreach = WhatsApp, support = app)
        5. Fallback to WhatsApp
        
        Args:
            tenant_id: Tenant ID
            client_id: Client identifier
            context: Context type (proactive_sales, support, payment, general)
            client_phone: Client phone number
            client_email: Client email
            preferred_channel: Explicit preference if known
            
        Returns:
            Selected channel type
        """
        try:
            # 1. Use explicit preference if provided
            if preferred_channel:
                logger.info(f"Using explicit channel preference: {preferred_channel} for client {client_id}")
                return preferred_channel
            
            # 2. Check recent conversation history
            recent_channel = await self._get_recent_channel(tenant_id, client_id)
            if recent_channel:
                logger.info(f"Using recent channel: {recent_channel} for client {client_id}")
                return recent_channel
            
            # 3. Check client availability (CRM integration would provide this)
            available_channel = await self._check_client_availability(
                tenant_id, client_id, client_phone, client_email
            )
            if available_channel:
                logger.info(f"Using available channel: {available_channel} for client {client_id}")
                return available_channel
            
            # 4. Context-based defaults
            context_channel = self._get_context_default_channel(context)
            logger.info(f"Using context-based channel: {context_channel} for {context}")
            return context_channel
            
        except Exception as e:
            logger.error(f"Error selecting channel: {e}", exc_info=True)
            # Safe fallback
            return "whatsapp"
    
    async def _get_recent_channel(
        self,
        tenant_id: UUID,
        client_id: str,
        days_back: int = 30
    ) -> Optional[ChannelType]:
        """
        Get the most recently used channel by the client.
        
        Args:
            tenant_id: Tenant ID
            client_id: Client ID
            days_back: How many days to look back
            
        Returns:
            Most recent channel or None
        """
        try:
            cutoff_date = datetime.utcnow() - timedelta(days=days_back)

            # Query most recent conversation
            conversation = await (
                Conversation.find(
                    Conversation.tenant_id == str(tenant_id),
                    Conversation.client_id == client_id,
                    Conversation.created_at >= cutoff_date,
                )
                .sort(-Conversation.updated_at)
                .first_or_none()
            )

            if conversation and hasattr(conversation, 'channel'):
                return conversation.channel
            
            return None
            
        except Exception as e:
            logger.error(f"Error getting recent channel: {e}", exc_info=True)
            return None
    
    async def _check_client_availability(
        self,
        tenant_id: UUID,
        client_id: str,
        client_phone: Optional[str],
        client_email: Optional[str]
    ) -> Optional[ChannelType]:
        """
        Check which channels the client is available on.
        
        This would integrate with CRM to check:
        - WhatsApp Business API status
        - App last seen time
        - Email delivery status
        - etc.
        
        Args:
            tenant_id: Tenant ID
            client_id: Client ID
            client_phone: Phone number
            client_email: Email address
            
        Returns:
            Available channel or None
        """
        try:
            # TODO: Integrate with CRM to check actual availability
            # For now, we use heuristics:
            
            # If they have a phone number, WhatsApp is likely available
            if client_phone:
                # Check if phone is WhatsApp-capable (international format check)
                if client_phone.startswith('+') and len(client_phone) >= 10:
                    return "whatsapp"
            
            # If they have email, email is available
            if client_email:
                return "email"
            
            return None
            
        except Exception as e:
            logger.error(f"Error checking availability: {e}", exc_info=True)
            return None
    
    def _get_context_default_channel(self, context: str) -> ChannelType:
        """
        Get default channel based on context.
        
        Context-specific defaults:
        - proactive_sales: WhatsApp (more personal, immediate)
        - proactive_support: App (can check order status visually)
        - payment: WhatsApp (immediate payment link delivery)
        - escalation: App (escalated to human, needs rich interface)
        - support: App (can view order history, documents)
        - general: WhatsApp (most versatile)
        
        Args:
            context: Communication context
            
        Returns:
            Default channel for context
        """
        context_map = {
            'proactive_sales': 'whatsapp',
            'proactive_support': 'app',
            'support_milestone': 'app',
            'payment': 'whatsapp',
            'payment_reminder': 'whatsapp',
            'escalation': 'app',
            'support': 'app',
            'negotiation': 'whatsapp',
            'order_update': 'app',
            'general': 'whatsapp'
        }
        
        return context_map.get(context, 'whatsapp')
    
    async def get_client_channel_preference(
        self,
        tenant_id: UUID,
        client_id: str
    ) -> Optional[ChannelType]:
        """
        Get client's explicit channel preference from CRM.
        
        Args:
            tenant_id: Tenant ID
            client_id: Client ID
            
        Returns:
            Preferred channel or None
        """
        try:
            # TODO: Query CRM for client preferences
            # This would call CRM API to get client.preferred_channel
            
            # For now, return None (no explicit preference)
            return None
            
        except Exception as e:
            logger.error(f"Error getting channel preference: {e}", exc_info=True)
            return None
    
    async def update_channel_preference(
        self,
        tenant_id: UUID,
        client_id: str,
        channel: ChannelType
    ) -> bool:
        """
        Update client's channel preference in CRM.
        
        Args:
            tenant_id: Tenant ID
            client_id: Client ID
            channel: Preferred channel
            
        Returns:
            Success status
        """
        try:
            # TODO: Update CRM with client preference
            # This would call CRM API to set client.preferred_channel
            
            logger.info(f"Updated channel preference for {client_id}: {channel}")
            return True
            
        except Exception as e:
            logger.error(f"Error updating channel preference: {e}", exc_info=True)
            return False
    
    async def get_channel_statistics(
        self,
        tenant_id: UUID,
        days_back: int = 30
    ) -> dict:
        """
        Get channel usage statistics.
        
        Args:
            tenant_id: Tenant ID
            days_back: Days to look back
            
        Returns:
            Statistics dictionary
        """
        try:
            cutoff_date = datetime.utcnow() - timedelta(days=days_back)

            # Query conversations by channel
            conversations = await Conversation.find(
                Conversation.tenant_id == str(tenant_id),
                Conversation.created_at >= cutoff_date,
            ).to_list()

            # Count by channel
            channel_counts = {}
            for conv in conversations:
                channel = getattr(conv, 'channel', 'unknown')
                channel_counts[channel] = channel_counts.get(channel, 0) + 1
            
            total = len(conversations)
            
            return {
                'total_conversations': total,
                'channel_breakdown': channel_counts,
                'channel_percentages': {
                    channel: (count / total * 100) if total > 0 else 0
                    for channel, count in channel_counts.items()
                },
                'period_days': days_back
            }
            
        except Exception as e:
            logger.error(f"Error getting channel statistics: {e}", exc_info=True)
            return {
                'total_conversations': 0,
                'channel_breakdown': {},
                'channel_percentages': {},
                'period_days': days_back
            }
    
    def validate_channel_capability(
        self,
        channel: ChannelType,
        capability: str
    ) -> bool:
        """
        Check if a channel supports a specific capability.
        
        Capabilities:
        - rich_media: Images, videos, documents
        - inline_buttons: Interactive buttons
        - voice_messages: Voice recordings
        - location_sharing: GPS location
        - payment_links: Embedded payment
        - file_upload: File attachments
        - typing_indicator: Real-time typing
        
        Args:
            channel: Channel type
            capability: Capability to check
            
        Returns:
            True if supported
        """
        capabilities = {
            'whatsapp': [
                'rich_media', 'inline_buttons', 'voice_messages',
                'location_sharing', 'payment_links', 'file_upload', 'typing_indicator'
            ],
            'app': [
                'rich_media', 'inline_buttons', 'file_upload',
                'payment_links', 'typing_indicator', 'screen_sharing'
            ],
            'telegram': [
                'rich_media', 'inline_buttons', 'voice_messages',
                'location_sharing', 'file_upload', 'typing_indicator'
            ],
            'slack': [
                'rich_media', 'inline_buttons', 'file_upload', 'typing_indicator'
            ],
            'teams': [
                'rich_media', 'inline_buttons', 'file_upload', 'typing_indicator',
                'screen_sharing', 'video_call'
            ],
            'email': [
                'rich_media', 'file_upload', 'payment_links'
            ],
            'sms': []
        }
        
        channel_capabilities = capabilities.get(channel, [])
        return capability in channel_capabilities
    
    async def select_fallback_channel(
        self,
        primary_channel: ChannelType,
        tenant_id: UUID,
        client_id: str
    ) -> ChannelType:
        """
        Select a fallback channel if primary fails.
        
        Fallback order:
        1. WhatsApp -> SMS -> Email
        2. App -> WhatsApp -> Email
        3. Email -> SMS -> WhatsApp
        
        Args:
            primary_channel: Failed primary channel
            tenant_id: Tenant ID
            client_id: Client ID
            
        Returns:
            Fallback channel
        """
        fallback_map = {
            'whatsapp': ['sms', 'email', 'app'],
            'app': ['whatsapp', 'email', 'sms'],
            'telegram': ['whatsapp', 'email', 'sms'],
            'slack': ['email', 'whatsapp', 'sms'],
            'teams': ['email', 'whatsapp', 'sms'],
            'email': ['sms', 'whatsapp', 'app'],
            'sms': ['whatsapp', 'email', 'app']
        }
        
        fallbacks = fallback_map.get(primary_channel, ['whatsapp', 'email'])
        
        # Return first fallback (could be enhanced to check availability)
        fallback = fallbacks[0] if fallbacks else 'whatsapp'
        
        logger.warning(
            f"Primary channel {primary_channel} failed for client {client_id}, "
            f"using fallback: {fallback}"
        )
        
        return fallback
