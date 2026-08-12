"""Beanie counterpart of app.models.skill_schedule (MySQL `skill_schedules` +
`skill_schedule_runs` tables).

Field-for-field port — see DATABASE_SCHEMA.md #17 and #18.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import Field
from pymongo import ASCENDING, IndexModel

from app.mongo.documents.base import TimestampedDocument, UUIDDocument, utcnow


class SkillSchedule(TimestampedDocument):
    user_id: str
    skill_id: str | None = None
    workflow_id: str | None = None
    target_type: str = "skill"  # skill, workflow
    name: str
    cron_expr: str
    timezone: str = "UTC"
    payload: dict | None = None
    enabled: bool = True
    last_run_at: datetime | None = None
    next_run_at: datetime | None = None

    class Settings:
        name = "skill_schedules"
        indexes = [
            IndexModel([("user_id", ASCENDING)]),
            IndexModel([("skill_id", ASCENDING)]),
            IndexModel([("workflow_id", ASCENDING)]),
        ]


class SkillScheduleRun(UUIDDocument):
    schedule_id: str | None = None
    user_id: str
    skill_id: str | None = None
    workflow_id: str | None = None
    target_type: str = "skill"
    target_name: str | None = None
    trigger_type: str = "cron"
    status: str = "running"
    payload: dict | None = None
    result: dict | None = None
    error: str | None = None
    duration_ms: int | None = None
    started_at: datetime = Field(default_factory=utcnow)
    finished_at: datetime | None = None

    class Settings:
        name = "skill_schedule_runs"
        indexes = [
            IndexModel([("schedule_id", ASCENDING)]),
            IndexModel([("user_id", ASCENDING)]),
            IndexModel([("skill_id", ASCENDING)]),
            IndexModel([("workflow_id", ASCENDING)]),
            IndexModel([("started_at", ASCENDING)]),
        ]
