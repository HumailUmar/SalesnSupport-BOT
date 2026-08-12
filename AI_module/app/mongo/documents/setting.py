"""Beanie counterpart of app.models.setting.Setting (MySQL `settings` table).

Key-value global configuration. Field-for-field port — see DATABASE_SCHEMA.md
#12. Note this one has **no `created_at`** in the original MySQL model (only
`updated_at`), so it deliberately does not inherit `TimestampedDocument`.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import Field
from pymongo import ASCENDING, IndexModel

from beanie import Insert, Replace, Save, before_event

from app.mongo.documents.base import UUIDDocument, utcnow


class Setting(UUIDDocument):
    key: str
    value: str = ""
    category: str = "general"
    updated_at: datetime = Field(default_factory=utcnow)

    @before_event(Insert, Replace, Save)
    def _touch_updated_at(self) -> None:
        self.updated_at = utcnow()

    class Settings:
        name = "settings"
        indexes = [IndexModel([("key", ASCENDING)], unique=True)]
