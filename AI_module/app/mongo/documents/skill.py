"""Beanie counterpart of app.models.skill.Skill (MySQL `skills` table).

Field-for-field port — see DATABASE_SCHEMA.md #5.
"""

from __future__ import annotations

from pymongo import ASCENDING, IndexModel

from app.mongo.documents.base import TimestampedDocument


class Skill(TimestampedDocument):
    user_id: str
    name: str
    description: str | None = None
    skill_type: str = "tool"  # tool, function, webhook
    path: str | None = None
    config: dict | None = None
    enabled: bool = True

    class Settings:
        name = "skills"
        indexes = [
            IndexModel([("user_id", ASCENDING)]),
            IndexModel([("name", ASCENDING)]),
        ]
