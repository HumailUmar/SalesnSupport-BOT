"""Team Invitation model — email-based team member invitations with tokens."""

import secrets
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from src.models_mongo.base import MongoBaseDocument

class InvitationStatus(StrEnum):
    """Invitation status values."""

    PENDING = "PENDING"
    ACCEPTED = "ACCEPTED"
    EXPIRED = "EXPIRED"
    REVOKED = "REVOKED"

class TeamInvitation(MongoBaseDocument):
    """Email-based team member invitation with expiry and unique token."""

    tenant_id: str
    email: str
    role: str
    invited_by: str | None = None
    token: str
    status: InvitationStatus = InvitationStatus.PENDING
    expires_at: datetime
    accepted_at: datetime | None = None
    revoked_at: datetime | None = None

    class Settings:
        name = "team_invitations"

    @staticmethod
    def generate_token() -> str:
        """Generate a secure random token for invitation."""
        return secrets.token_urlsafe(32)

    @classmethod
    def create_invitation(
        cls,
        tenant_id: str,
        email: str,
        role: str,
        invited_by: str,
        expiry_days: int = 7) -> "TeamInvitation":
        """Create a new team invitation."""
        return cls(
            tenant_id=tenant_id,
            email=email,
            role=role,
            invited_by=invited_by,
            token=cls.generate_token(),
            status=InvitationStatus.PENDING,
            expires_at=datetime.now(UTC) + timedelta(days=expiry_days))

    @property
    def is_expired(self) -> bool:
        """Check if invitation has expired."""
        return datetime.now(UTC) > self.expires_at

    @property
    def is_pending(self) -> bool:
        """Check if invitation is still pending."""
        return self.status == InvitationStatus.PENDING and not self.is_expired

    def accept(self) -> None:
        """Mark invitation as accepted."""
        self.status = InvitationStatus.ACCEPTED
        self.accepted_at = datetime.now(UTC)

    def revoke(self) -> None:
        """Revoke the invitation."""
        self.status = InvitationStatus.REVOKED
        self.revoked_at = datetime.now(UTC)

    def mark_expired(self) -> None:
        """Mark invitation as expired."""
        self.status = InvitationStatus.EXPIRED
