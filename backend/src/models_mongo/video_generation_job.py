"""VideoGenerationJob model — tracks async AI video generation jobs."""

from datetime import datetime
from enum import StrEnum

from src.models_mongo.base import MongoBaseDocument

class VideoJobStatus(StrEnum):
    """Status of an async video generation job."""

    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"

class VideoGenerationJob(MongoBaseDocument):
    """Tracks async AI video generation jobs (kling/minimax_video providers)."""

    tenant_id: str
    agent_id: str
    conversation_id: str
    status: VideoJobStatus = VideoJobStatus.PENDING
    provider: str
    prompt: str
    duration: int = 5
    external_task_id: str | None = None
    video_url: str | None = None
    error: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None

    class Settings:
        name = "video_generation_jobs"
