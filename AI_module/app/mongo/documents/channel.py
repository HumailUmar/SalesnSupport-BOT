"""Beanie counterpart of app.models.channel.Channel (MySQL `channels` table).

Communication channel integration configs. Field-for-field port — see
DATABASE_SCHEMA.md #13.
"""

from __future__ import annotations

from pymongo import ASCENDING, IndexModel

from app.mongo.documents.base import TimestampedDocument


class Channel(TimestampedDocument):
    user_id: str
    name: str
    channel_type: str  # web_widget, wechat, dingtalk, whatsapp, telegram, custom
    config: dict | None = None
    enabled: bool = False
    is_connected: bool = False

    class Settings:
        name = "channels"
        indexes = [IndexModel([("user_id", ASCENDING)])]
