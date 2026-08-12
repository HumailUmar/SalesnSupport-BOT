"""
Message Batching Service

Handles batching of rapid messages from the same client to:
1. Prevent rate limit abuse
2. Improve conversation quality by combining related questions
3. Reduce API calls and processing overhead

Uses Redis for temporary message storage with TTL.
"""

import json
import logging
from datetime import datetime, timedelta
from typing import List, Optional, Dict, Any
from uuid import UUID

from src.config.redis import get_redis

logger = logging.getLogger(__name__)


class MessageBatchingService:
    """
    Service for batching rapid messages from clients.
    
    When a client sends multiple messages within a short time window,
    they are batched together and processed as a single combined message.
    """
    
    def __init__(
        self,
        batch_window_seconds: int = 30,
        max_batch_size: int = 5,
        min_batch_size: int = 2
    ):
        """
        Initialize message batching service.
        
        Args:
            batch_window_seconds: Time window for batching (default: 30 seconds)
            max_batch_size: Maximum messages per batch (default: 5)
            min_batch_size: Minimum messages to trigger batching (default: 2)
        """
        self.redis = get_redis()
        self.batch_window = batch_window_seconds
        self.max_batch_size = max_batch_size
        self.min_batch_size = min_batch_size
        
        if not self.redis:
            logger.warning("Redis not available, message batching disabled")
    
    def _get_batch_key(self, client_id: str, conversation_id: str) -> str:
        """Generate Redis key for message batch."""
        return f"message_batch:{client_id}:{conversation_id}"
    
    def _get_lock_key(self, client_id: str, conversation_id: str) -> str:
        """Generate Redis key for batch processing lock."""
        return f"message_batch_lock:{client_id}:{conversation_id}"
    
    async def should_batch_message(
        self,
        client_id: str,
        conversation_id: str,
        current_message: str
    ) -> tuple[bool, Optional[List[str]]]:
        """
        Check if message should be batched with recent messages.
        
        Returns:
            Tuple of (should_batch, batched_messages)
            - If should_batch is True, caller should wait for batch to complete
            - If batched_messages is provided, this is the completed batch to process
        
        Logic:
        1. Check if there are recent messages in the batch queue
        2. If yes, add current message to batch
        3. If batch is full or window expired, return all batched messages
        4. Otherwise, return None and set timer for batch processing
        """
        if not self.redis:
            return False, None
        
        batch_key = self._get_batch_key(client_id, conversation_id)
        
        try:
            # Get existing batch
            batch_data = self.redis.get(batch_key)
            
            if batch_data:
                # Existing batch found
                batch = json.loads(batch_data)
                messages = batch.get('messages', [])
                first_message_time = datetime.fromisoformat(batch['first_message_at'])
                
                # Add current message to batch
                messages.append({
                    'content': current_message,
                    'received_at': datetime.utcnow().isoformat()
                })
                
                # Check if batch should be flushed
                time_elapsed = (datetime.utcnow() - first_message_time).total_seconds()
                batch_full = len(messages) >= self.max_batch_size
                window_expired = time_elapsed >= self.batch_window
                
                if batch_full or window_expired:
                    # Flush batch - return all messages for processing
                    self.redis.delete(batch_key)
                    
                    combined_messages = [msg['content'] for msg in messages]
                    
                    logger.info(
                        f"Flushing message batch for client {client_id}: "
                        f"{len(combined_messages)} messages, "
                        f"reason={'full' if batch_full else 'expired'}"
                    )
                    
                    return False, combined_messages
                else:
                    # Update batch and continue waiting
                    batch['messages'] = messages
                    batch['updated_at'] = datetime.utcnow().isoformat()
                    
                    # Reset TTL
                    self.redis.setex(
                        batch_key,
                        self.batch_window + 5,  # Add 5 second buffer
                        json.dumps(batch)
                    )
                    
                    logger.debug(
                        f"Added message to batch for client {client_id}: "
                        f"{len(messages)}/{self.max_batch_size} messages"
                    )
                    
                    return True, None  # Signal to wait for more messages
            
            else:
                # No existing batch - start new one
                batch = {
                    'messages': [{
                        'content': current_message,
                        'received_at': datetime.utcnow().isoformat()
                    }],
                    'first_message_at': datetime.utcnow().isoformat(),
                    'updated_at': datetime.utcnow().isoformat()
                }
                
                # Store batch with TTL
                self.redis.setex(
                    batch_key,
                    self.batch_window + 5,
                    json.dumps(batch)
                )
                
                logger.debug(f"Started new message batch for client {client_id}")
                
                # First message - don't batch yet, process normally
                return False, None
        
        except Exception as e:
            logger.error(f"Error in message batching: {e}", exc_info=True)
            # On error, process message normally
            return False, None
    
    async def combine_messages(
        self,
        messages: List[str],
        separator: str = "\n\n"
    ) -> str:
        """
        Combine multiple messages into a single message.
        
        Args:
            messages: List of message strings
            separator: Separator between messages
        
        Returns:
            Combined message string
        """
        if not messages:
            return ""
        
        if len(messages) == 1:
            return messages[0]
        
        # Add numbering for clarity when multiple messages
        if len(messages) <= 3:
            # For 2-3 messages, use simple separation
            return separator.join(messages)
        else:
            # For 4+ messages, number them
            numbered = [f"{i+1}. {msg}" for i, msg in enumerate(messages)]
            return separator.join(numbered)
    
    async def get_batch_status(
        self,
        client_id: str,
        conversation_id: str
    ) -> Optional[Dict[str, Any]]:
        """
        Get current batch status for a client.
        
        Returns:
            Dict with batch info or None if no active batch
        """
        if not self.redis:
            return None
        
        batch_key = self._get_batch_key(client_id, conversation_id)
        
        try:
            batch_data = self.redis.get(batch_key)
            if batch_data:
                batch = json.loads(batch_data)
                first_message_time = datetime.fromisoformat(batch['first_message_at'])
                time_elapsed = (datetime.utcnow() - first_message_time).total_seconds()
                
                return {
                    'message_count': len(batch['messages']),
                    'first_message_at': batch['first_message_at'],
                    'time_elapsed_seconds': time_elapsed,
                    'time_remaining_seconds': max(0, self.batch_window - time_elapsed),
                    'is_full': len(batch['messages']) >= self.max_batch_size
                }
            return None
        except Exception as e:
            logger.error(f"Error getting batch status: {e}")
            return None
    
    async def cancel_batch(
        self,
        client_id: str,
        conversation_id: str
    ) -> Optional[List[str]]:
        """
        Cancel and flush current batch immediately.
        
        Returns:
            List of batched messages or None if no active batch
        """
        if not self.redis:
            return None
        
        batch_key = self._get_batch_key(client_id, conversation_id)
        
        try:
            batch_data = self.redis.get(batch_key)
            if batch_data:
                batch = json.loads(batch_data)
                messages = [msg['content'] for msg in batch['messages']]
                
                # Delete batch
                self.redis.delete(batch_key)
                
                logger.info(f"Cancelled batch for client {client_id}: {len(messages)} messages")
                return messages
            return None
        except Exception as e:
            logger.error(f"Error cancelling batch: {e}")
            return None
    
    async def clear_expired_batches(self) -> int:
        """
        Clear all expired batches (cleanup task).
        
        Returns:
            Number of batches cleared
        """
        if not self.redis:
            return 0
        
        try:
            # Find all batch keys
            pattern = "message_batch:*"
            cursor = 0
            cleared_count = 0
            
            while True:
                cursor, keys = self.redis.scan(cursor, match=pattern, count=100)
                
                for key in keys:
                    # Redis TTL will handle expiration, but we can log it
                    ttl = self.redis.ttl(key)
                    if ttl <= 0:
                        cleared_count += 1
                
                if cursor == 0:
                    break
            
            if cleared_count > 0:
                logger.info(f"Cleared {cleared_count} expired message batches")
            
            return cleared_count
        except Exception as e:
            logger.error(f"Error clearing expired batches: {e}")
            return 0


class MessageBatchingMiddleware:
    """
    Middleware for integrating message batching into conversation flow.
    
    Usage in conversation controller:
        middleware = MessageBatchingMiddleware()
        should_wait, batched_messages = await middleware.process_message(
            client_id, conversation_id, message
        )
        
        if should_wait:
            # Don't process yet, waiting for more messages
            return {"status": "batching"}
        
        if batched_messages:
            # Process combined batch
            message = await middleware.service.combine_messages(batched_messages)
    """
    
    def __init__(
        self,
        enabled: bool = True,
        batch_window_seconds: int = 30,
        max_batch_size: int = 5
    ):
        """
        Initialize batching middleware.
        
        Args:
            enabled: Whether batching is enabled (default: True)
            batch_window_seconds: Batching time window (default: 30s)
            max_batch_size: Maximum messages per batch (default: 5)
        """
        self.enabled = enabled
        self.service = MessageBatchingService(
            batch_window_seconds=batch_window_seconds,
            max_batch_size=max_batch_size
        ) if enabled else None
    
    async def process_message(
        self,
        client_id: str,
        conversation_id: str,
        message: str
    ) -> tuple[bool, Optional[List[str]]]:
        """
        Process incoming message through batching logic.
        
        Returns:
            Tuple of (should_wait, batched_messages)
        """
        if not self.enabled or not self.service:
            return False, None
        
        return await self.service.should_batch_message(
            client_id, conversation_id, message
        )
