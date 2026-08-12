"""Pydantic schemas for skill management."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict


class SkillCreate(BaseModel):
    name: str
    description: str | None = None
    skill_type: str = "tool"


class SkillUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    skill_type: str | None = None
    config: dict | None = None
    enabled: bool | None = None


class SkillResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    name: str
    description: str | None = None
    skill_type: str
    path: str | None = None
    config: dict | None = None
    enabled: bool
    created_at: datetime
    updated_at: datetime


class SkillInstallUrlRequest(BaseModel):
    url: str
    name: str | None = None


class SkillCatalogItem(BaseModel):
    name: str
    title: str
    description: str | None = None
    homepage: str | None = None
    download_url: str | None = None


class SkillCatalogResponse(BaseModel):
    source: str
    items: list[SkillCatalogItem]


class SkillCacheEntry(BaseModel):
    skill_id: str
    name: str
    db_path: str | None = None
    canonical_path: str | None = None
    prompt_body_stale: bool
    path_stale: bool
    disk_missing: bool
    cached_chars: int
    disk_chars: int
    disk_modified_at: datetime | None = None


class SkillCacheStatusResponse(BaseModel):
    items: list[SkillCacheEntry]
    stale_count: int


class SkillCacheRefreshResponse(BaseModel):
    refreshed: int
    message: str
