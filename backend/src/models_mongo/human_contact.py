"""Human team member that agents can escalate to; supports Slack/WhatsApp/Email notifications."""

from beanie import Indexed

from src.models_mongo.base import MongoBaseDocument

class HumanContact(MongoBaseDocument):
    """Human contact that agents can escalate to, with multi-channel notification preferences."""

    tenant_id: str
    name: str
    email: Indexed(str) | None = None  # type: ignore[valid-type]
    slack_user_id: Indexed(str) | None = None  # type: ignore[valid-type]
    slack_workspace_id: str | None = None
    whatsapp_number: str | None = None
    account_id: str | None = None
    preferred_channel: str = "email"
    is_active: bool = True
    timezone: str | None = "UTC"
    notification_preferences: str = "all"

    class Settings:
        name = "human_contacts"

    @property
    def has_slack(self) -> bool:
        """Check if Slack notifications are configured."""
        return bool(self.slack_user_id and self.slack_workspace_id)

    @property
    def has_whatsapp(self) -> bool:
        """Check if WhatsApp notifications are configured."""
        return bool(self.whatsapp_number)

    @property
    def has_email(self) -> bool:
        """Check if email notifications are configured."""
        return bool(self.email)

    def get_available_channels(self) -> list[str]:
        """Get list of available notification channels."""
        channels = []
        if self.has_email:
            channels.append("email")
        if self.has_slack:
            channels.append("slack")
        if self.has_whatsapp:
            channels.append("whatsapp")
        return channels
