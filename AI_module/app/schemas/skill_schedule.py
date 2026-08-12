"""Pydantic schemas for skill scheduling."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel


class SkillScheduleCreate(BaseModel):
    target_type: str
    skill_id: str | None = None
    workflow_id: str | None = None
    name: str
    cron_expr: str
    timezone: str = "UTC"
    payload: dict | None = None
    enabled: bool = True


class SkillScheduleUpdate(BaseModel):
    target_type: str | None = None
    skill_id: str | None = None
    workflow_id: str | None = None
    name: str | None = None
    cron_expr: str | None = None
    timezone: str | None = None
    payload: dict | None = None
    enabled: bool | None = None


class SkillScheduleResponse(BaseModel):
    id: str
    target_type: str
    skill_id: str | None = None
    skill_name: str | None = None
    workflow_id: str | None = None
    workflow_name: str | None = None
    target_name: str
    name: str
    cron_expr: str
    timezone: str
    payload: dict | None = None
    enabled: bool
    last_run_at: datetime | None = None
    next_run_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class SkillScheduleRunOnceRequest(BaseModel):
    payload: dict | None = None


class SkillScheduleRunResponse(BaseModel):
    id: str
    schedule_id: str | None = None
    target_type: str
    target_name: str | None = None
    skill_id: str | None = None
    skill_name: str | None = None
    workflow_id: str | None = None
    workflow_name: str | None = None
    trigger_type: str
    status: str
    payload: dict | None = None
    result: dict | None = None
    error: str | None = None
    duration_ms: int | None = None
    started_at: datetime
    finished_at: datetime | None = None


class SkillScheduleRunResult(BaseModel):
    run: SkillScheduleRunResponse
