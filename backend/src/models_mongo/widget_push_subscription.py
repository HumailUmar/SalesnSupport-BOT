"""Widget push subscription model for FCM mobile push notifications."""

from src.models_mongo.base import MongoBaseDocument

class WidgetPushSubscription(MongoBaseDocument):
    """Stores FCM device tokens per widget/conversation so the backend can push notifications on agent replies.

    Deliberately has no FK constraints, so it survives widget or conversation deletion.
    """

    widget_id: str
    tenant_id: str
    conversation_id: str | None = None
    fcm_token: str
    platform: str
    external_user_id: str | None = None

    class Settings:
        name = "widget_push_subscriptions"
