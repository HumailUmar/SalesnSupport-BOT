"""Beanie counterpart of app.models.channel_template.ChannelTemplate
(MySQL `channel_templates` table).

Vertical RAG package templates (marketplace listing for a pre-built bot).
Field-for-field port — see DATABASE_SCHEMA.md #14.
"""

from __future__ import annotations

from pymongo import ASCENDING, IndexModel

from app.mongo.documents.base import TimestampedDocument


class ChannelTemplate(TimestampedDocument):
    name: str
    description: str | None = None
    category: str = "customer_service"
    icon: str | None = None
    price_monthly_cents: int = 0
    price_yearly_cents: int = 0
    trial_days: int = 14
    is_published: bool = False
    sort_order: int = 0
    default_ai_config_id: str | None = None
    default_ai_config_spec: dict | None = None
    default_skill_ids: list[str] | None = None
    default_knowledge_base_ids: list[str] | None = None
    default_knowledge_base_spec: dict | None = None
    default_theme: dict | None = None
    default_welcome_message: str | None = None
    default_offline_message: str | None = None
    integration_schema: list[dict] | None = None

    class Settings:
        name = "channel_templates"
        indexes = [IndexModel([("category", ASCENDING)])]
