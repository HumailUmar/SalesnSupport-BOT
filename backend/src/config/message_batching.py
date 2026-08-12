"""
Message Batching Configuration

Configurable settings for message batching behavior.
"""

import os
from typing import Optional

class MessageBatchingConfig:
    """Configuration for message batching service."""
    
    # Enable/disable message batching globally
    ENABLED: bool = os.getenv('MESSAGE_BATCHING_ENABLED', 'true').lower() == 'true'
    
    # Time window for batching messages (seconds)
    # Messages within this window will be grouped together
    BATCH_WINDOW_SECONDS: int = int(os.getenv('MESSAGE_BATCH_WINDOW_SECONDS', '30'))
    
    # Maximum number of messages in a batch
    # When reached, batch is immediately processed
    MAX_BATCH_SIZE: int = int(os.getenv('MESSAGE_BATCH_MAX_SIZE', '5'))
    
    # Minimum number of messages to trigger batching
    # Single messages are processed immediately
    MIN_BATCH_SIZE: int = int(os.getenv('MESSAGE_BATCH_MIN_SIZE', '2'))
    
    # Message separator when combining
    MESSAGE_SEPARATOR: str = os.getenv('MESSAGE_BATCH_SEPARATOR', '\n\n')
    
    # Whether to number messages when combining (for 4+ messages)
    NUMBER_MESSAGES: bool = os.getenv('MESSAGE_BATCH_NUMBER', 'true').lower() == 'true'
    
    @classmethod
    def get_config_dict(cls) -> dict:
        """Get configuration as dictionary."""
        return {
            'enabled': cls.ENABLED,
            'batch_window_seconds': cls.BATCH_WINDOW_SECONDS,
            'max_batch_size': cls.MAX_BATCH_SIZE,
            'min_batch_size': cls.MIN_BATCH_SIZE,
            'message_separator': cls.MESSAGE_SEPARATOR,
            'number_messages': cls.NUMBER_MESSAGES
        }
    
    @classmethod
    def validate(cls) -> list[str]:
        """
        Validate configuration and return list of warnings.
        
        Returns:
            List of warning messages (empty if valid)
        """
        warnings = []
        
        if cls.BATCH_WINDOW_SECONDS < 5:
            warnings.append(
                f"Batch window too short ({cls.BATCH_WINDOW_SECONDS}s). "
                "Recommended minimum: 5 seconds"
            )
        
        if cls.BATCH_WINDOW_SECONDS > 120:
            warnings.append(
                f"Batch window too long ({cls.BATCH_WINDOW_SECONDS}s). "
                "May impact user experience. Recommended maximum: 120 seconds"
            )
        
        if cls.MAX_BATCH_SIZE < 2:
            warnings.append(
                f"Max batch size too small ({cls.MAX_BATCH_SIZE}). "
                "Batching disabled effectively. Minimum: 2"
            )
        
        if cls.MAX_BATCH_SIZE > 20:
            warnings.append(
                f"Max batch size too large ({cls.MAX_BATCH_SIZE}). "
                "May create overwhelming combined messages. Recommended maximum: 10"
            )
        
        if cls.MIN_BATCH_SIZE > cls.MAX_BATCH_SIZE:
            warnings.append(
                f"Min batch size ({cls.MIN_BATCH_SIZE}) exceeds "
                f"max batch size ({cls.MAX_BATCH_SIZE})"
            )
        
        return warnings

# Example environment variable configuration:
"""
# Enable message batching
MESSAGE_BATCHING_ENABLED=true

# Batch messages within 30 seconds
MESSAGE_BATCH_WINDOW_SECONDS=30

# Maximum 5 messages per batch
MESSAGE_BATCH_MAX_SIZE=5

# Minimum 2 messages to trigger batching
MESSAGE_BATCH_MIN_BATCH_SIZE=2

# Separator between messages
MESSAGE_BATCH_SEPARATOR=\n\n

# Number messages when combining 4+
MESSAGE_BATCH_NUMBER=true
"""
