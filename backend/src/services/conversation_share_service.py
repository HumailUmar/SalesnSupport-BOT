"""
Service for creating, listing, revoking, and validating conversation share links.
"""

import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID

from src.models_mongo.conversation_share import ConversationShare


class ConversationShareService:
    """CRUD + validation for conversation share tokens."""

    @staticmethod
    async def create_share(
        conversation_id: UUID,
        tenant_id: UUID,
        created_by: UUID,
        expires_in_seconds: int,
    ) -> tuple[ConversationShare, str]:
        """
        Create a share link.

        Returns (share_record, plaintext_token). The plaintext token is returned
        exactly once and must be forwarded to the caller — it is never stored.
        """
        token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        share = ConversationShare(
            conversation_id=str(conversation_id),
            tenant_id=str(tenant_id),
            created_by=str(created_by),
            share_token_hash=token_hash,
            expires_at=datetime.now(UTC) + timedelta(seconds=expires_in_seconds),
        )
        await share.insert()
        return share, token

    @staticmethod
    async def list_active_shares(
        conversation_id: UUID,
        tenant_id: UUID,
    ) -> list[ConversationShare]:
        """Return all non-revoked, non-expired shares for a conversation."""
        return await ConversationShare.find(
            ConversationShare.conversation_id == str(conversation_id),
            ConversationShare.tenant_id == str(tenant_id),
            ConversationShare.revoked_at == None,  # noqa: E711
            ConversationShare.expires_at > datetime.now(UTC),
        ).to_list()

    @staticmethod
    async def revoke_share(
        share_id: UUID,
        conversation_id: UUID,
        tenant_id: UUID,
    ) -> bool:
        """
        Revoke a share link.

        Returns True when the share was found and revoked; False when not found
        or already belonging to a different tenant/conversation.
        """
        share = await ConversationShare.find_one(
            ConversationShare.id == str(share_id),
            ConversationShare.conversation_id == str(conversation_id),
            ConversationShare.tenant_id == str(tenant_id),
        )
        if not share:
            return False
        share.revoked_at = datetime.now(UTC)
        await share.save()
        return True

    @staticmethod
    async def validate_token(token: str) -> ConversationShare | None:
        """
        Validate a share token.

        Returns the share record if valid (not revoked, not expired), otherwise None.
        """
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        return await ConversationShare.find_one(
            ConversationShare.share_token_hash == token_hash,
            ConversationShare.revoked_at == None,  # noqa: E711
            ConversationShare.expires_at > datetime.now(UTC),
        )
