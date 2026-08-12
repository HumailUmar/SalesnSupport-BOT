"""
Cryptography Service for Engine Room

Provides utility functions to encrypt and decrypt sensitive data 
at rest (e.g., CRM credentials) using Fernet symmetric encryption.
"""

import os
import logging
from cryptography.fernet import Fernet

logger = logging.getLogger(__name__)

class CryptoService:
    """Service to encrypt and decrypt sensitive data."""
    
    def __init__(self, key: str = None):
        """
        Initialize with a base64 encoded 32-byte key.
        If no key is provided, it attempts to read ENGINE_ROOM_ENCRYPTION_KEY from environment.
        """
        encryption_key = key or os.getenv("ENGINE_ROOM_ENCRYPTION_KEY")
        if not encryption_key:
            # Fallback to a securely generated key if missing (though will invalidate across restarts if not saved)
            # In production, this should always be provided in ENV
            logger.warning("ENGINE_ROOM_ENCRYPTION_KEY is missing. Generating a temporary key.")
            encryption_key = Fernet.generate_key().decode('utf-8')
            os.environ["ENGINE_ROOM_ENCRYPTION_KEY"] = encryption_key
            
        self.fernet = Fernet(encryption_key.encode('utf-8'))
        
    def encrypt(self, data: str) -> str:
        """Encrypt string data and return string token."""
        if not data:
            return data
        try:
            return self.fernet.encrypt(data.encode('utf-8')).decode('utf-8')
        except Exception as e:
            logger.error(f"Encryption failed: {e}")
            raise ValueError("Failed to encrypt data")
            
    def decrypt(self, token: str) -> str:
        """Decrypt token and return string data."""
        if not token:
            return token
        try:
            return self.fernet.decrypt(token.encode('utf-8')).decode('utf-8')
        except Exception as e:
            logger.error(f"Decryption failed: {e}")
            raise ValueError("Failed to decrypt data")
