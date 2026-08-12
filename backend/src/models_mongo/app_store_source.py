"""App Store Source model — configured app store source for collecting reviews, linked to a knowledge base."""

from datetime import datetime
from enum import Enum
from typing import Any

from src.models_mongo.base import MongoBaseDocument

class StoreType(str, Enum):
    """App store types."""

    GOOGLE_PLAY = "google_play"
    APPLE_APP_STORE = "apple_app_store"

class SyncFrequency(str, Enum):
    """Sync frequency options."""

    DAILY = "daily"
    WEEKLY = "weekly"
    MONTHLY = "monthly"

class SourceStatus(str, Enum):
    """App store source status."""

    ACTIVE = "active"
    PAUSED = "paused"
    ERROR = "error"

class AppStoreSource(MongoBaseDocument):
    """Configured app store source (Google Play/Apple) for collecting reviews, linked to a knowledge base."""

    tenant_id: str
    knowledge_base_id: str | None = None
    store_type: str
    app_id: str
    app_name: str
    sync_frequency: str = SyncFrequency.DAILY.value
    last_sync_at: datetime | None = None
    next_sync_at: datetime | None = None
    min_rating: int | None = None
    languages: list[Any] | None = None
    countries: list[Any] | None = None
    status: str = SourceStatus.ACTIVE.value
    total_reviews_collected: int = 0
    config: dict[str, Any] | None = None
    last_error: str | None = None

    class Settings:
        name = "app_store_sources"
