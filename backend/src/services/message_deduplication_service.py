"""
Message Deduplication & Integrity Service

Handles WhatsApp message ID deduplication, message burst batching,
and debounce mechanisms for incoming messages.
Part of the Engine Room module.
"""

import logging
import asyncio
from typing import Optional, List, Dict, Any
from datetime import datetime, timedelta
import hashlib

from src.config.redis import get_redis

logger = logging.getLogger(__name__)


class MessageDeduplicationService:
    """
    Message deduplication and integrity service.
    
    Features:
    - WhatsApp message ID deduplication (24-hour TTL)
    - Message burst batching
    - Debounce mechanism (2-second window)
    """
    
    def __init__(self):
        self.redis = get_redis()
        self.deduplication_ttl = 86400  # 24 hours in seconds
        self.debounce_window = 2  # 2 seconds
        self.batch_window = 2  # 2 seconds for burst batching
    
    async def is_duplicate_message(
        self,
        message_id: str,
        tenant_id: Optional[str] = None
    ) -> bool:
        """
        Check if message ID has already been processed.
        
        Args:
            message_id: WhatsApp message ID or unique message identifier
            tenant_id: Tenant identifier for multi-tenancy
            
        Returns:
            True if duplicate (already processed), False if new
        """
        try:
            key = self._get_message_key(message_id, tenant_id)
            
            # Check if key exists in Redis
            exists = await self.redis.exists(key)
            
            if exists:
                logger.info(f"Duplicate message detected: {message_id}")
                return True
            
            # Mark message as processed (with 24h TTL)
            await self.redis.setex(
                key,
                self.deduplication_ttl,
                datetime.utcnow().isoformat()
            )
            
            logger.debug(f"New message recorded: {message_id}")
            return False
            
        except Exception as e:
            logger.error(f"Deduplication check failed: {e}")
            # Fail open - allow message through if Redis unavailable
            return False
    
    async def mark_message_processed(
        self,
        message_id: str,
        tenant_id: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None
    ) -> bool:
        """
        Explicitly mark a message as processed.
        
        Args:
            message_id: Message identifier
            tenant_id: Tenant identifier
            metadata: Additional metadata to store
            
        Returns:
            True if successful
        """
        try:
            key = self._get_message_key(message_id, tenant_id)
            
            value = {
                "processed_at": datetime.utcnow().isoformat(),
                "metadata": metadata or {}
            }
            
            await self.redis.setex(
                key,
                self.deduplication_ttl,
                str(value)
            )
            
            return True
            
        except Exception as e:
            logger.error(f"Failed to mark message processed: {e}")
            return False
    
    async def debounce_message(
        self,
        client_id: str,
        conversation_id: str,
        message_content: str,
        tenant_id: Optional[str] = None
    ) -> bool:
        """
        Debounce mechanism - prevent rapid-fire duplicate messages.
        
        If client sends same message within debounce window, ignore it.
        
        Args:
            client_id: Client identifier
            conversation_id: Conversation identifier
            message_content: Message text
            tenant_id: Tenant identifier
            
        Returns:
            True if should process, False if within debounce window
        """
        try:
            # Create hash of message content
            content_hash = hashlib.sha256(message_content.encode()).hexdigest()[:16]
            
            key = f"debounce:{tenant_id}:{conversation_id}:{content_hash}"
            
            # Check if this exact message was sent recently
            exists = await self.redis.exists(key)
            
            if exists:
                logger.info(f"Message debounced for conversation {conversation_id}")
                return False
            
            # Set debounce window
            await self.redis.setex(
                key,
                self.debounce_window,
                datetime.utcnow().isoformat()
            )
            
            return True
            
        except Exception as e:
            logger.error(f"Debounce check failed: {e}")
            # Fail open
            return True
    
    async def batch_burst_messages(
        self,
        client_id: str,
        conversation_id: str,
        tenant_id: Optional[str] = None
    ) -> List[str]:
        """
        Batch incoming message burst.
        
        If client sends multiple messages quickly (within batch window),
        queue them and return as batch after window expires.
        
        Args:
            client_id: Client identifier
            conversation_id: Conversation identifier
            tenant_id: Tenant identifier
            
        Returns:
            List of message IDs in the batch
        """
        try:
            key = f"burst:{tenant_id}:{conversation_id}"
            
            # Get current batch
            batch = await self.redis.lrange(key, 0, -1)
            
            if batch:
                # Batch exists, wait for window to expire
                ttl = await self.redis.ttl(key)
                
                if ttl > 0:
                    # Still within batch window
                    logger.debug(f"Batch window active for conversation {conversation_id}, TTL: {ttl}s")
                    await asyncio.sleep(ttl)
                
                # Return and clear batch
                batch = await self.redis.lrange(key, 0, -1)
                await self.redis.delete(key)
                
                return [msg.decode() if isinstance(msg, bytes) else msg for msg in batch]
            
            return []
            
        except Exception as e:
            logger.error(f"Burst batching failed: {e}")
            return []
    
    async def add_to_burst_batch(
        self,
        conversation_id: str,
        message_id: str,
        tenant_id: Optional[str] = None
    ) -> None:
        """
        Add message to burst batch queue.
        
        Args:
            conversation_id: Conversation identifier
            message_id: Message identifier
            tenant_id: Tenant identifier
        """
        try:
            key = f"burst:{tenant_id}:{conversation_id}"
            
            # Add to batch list
            await self.redis.rpush(key, message_id)
            
            # Set/refresh expiration
            await self.redis.expire(key, self.batch_window)
            
            logger.debug(f"Added message {message_id} to burst batch")
            
        except Exception as e:
            logger.error(f"Failed to add to burst batch: {e}")
    
    async def clear_conversation_state(
        self,
        conversation_id: str,
        tenant_id: Optional[str] = None
    ) -> None:
        """
        Clear all deduplication state for a conversation.
        
        Useful when conversation ends or is reset.
        """
        try:
            # Clear burst batch
            burst_key = f"burst:{tenant_id}:{conversation_id}"
            await self.redis.delete(burst_key)
            
            # Clear debounce keys (pattern match)
            debounce_pattern = f"debounce:{tenant_id}:{conversation_id}:*"
            cursor = 0
            
            while True:
                cursor, keys = await self.redis.scan(
                    cursor,
                    match=debounce_pattern,
                    count=100
                )
                
                if keys:
                    await self.redis.delete(*keys)
                
                if cursor == 0:
                    break
            
            logger.info(f"Cleared deduplication state for conversation {conversation_id}")
            
        except Exception as e:
            logger.error(f"Failed to clear conversation state: {e}")
    
    def _get_message_key(
        self,
        message_id: str,
        tenant_id: Optional[str] = None
    ) -> str:
        """Generate Redis key for message deduplication."""
        return f"msg_dedup:{tenant_id}:{message_id}"
    
    async def get_deduplication_stats(
        self,
        tenant_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Get deduplication statistics.
        
        Returns:
            Dictionary with deduplication metrics
        """
        try:
            # Count deduplicated messages
            pattern = f"msg_dedup:{tenant_id}:*"
            cursor = 0
            total_deduplicated = 0
            
            while True:
                cursor, keys = await self.redis.scan(
                    cursor,
                    match=pattern,
                    count=1000
                )
                
                total_deduplicated += len(keys)
                
                if cursor == 0:
                    break
            
            # Count active burst batches
            burst_pattern = f"burst:{tenant_id}:*"
            cursor = 0
            active_batches = 0
            
            while True:
                cursor, keys = await self.redis.scan(
                    cursor,
                    match=burst_pattern,
                    count=100
                )
                
                active_batches += len(keys)
                
                if cursor == 0:
                    break
            
            return {
                "total_deduplicated_messages": total_deduplicated,
                "active_burst_batches": active_batches,
                "deduplication_ttl_hours": self.deduplication_ttl / 3600,
                "debounce_window_seconds": self.debounce_window,
                "batch_window_seconds": self.batch_window
            }
            
        except Exception as e:
            logger.error(f"Failed to get deduplication stats: {e}")
            return {}
