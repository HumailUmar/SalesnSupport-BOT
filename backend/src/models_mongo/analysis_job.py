"""AnalysisJob model — tracks background database query/write jobs."""

from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import Field

from src.models_mongo.base import MongoBaseDocument

class JobStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"

class JobType(str, Enum):
    READ = "read"
    WRITE = "write"

class AnalysisJob(MongoBaseDocument):
    """Tracks background database query/write jobs."""

    tenant_id: str
    agent_id: str
    conversation_id: str
    status: JobStatus = JobStatus.PENDING
    job_type: JobType = JobType.READ
    source_type: str | None = None
    connection_id: str | None = None
    query: str | None = None
    analysis_spec: dict[str, Any] | None = Field(default_factory=dict)
    result_summary: dict[str, Any] | None = None
    write_log: dict[str, Any] | None = None
    rows_processed: int | None = None
    error: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None

    class Settings:
        name = "analysis_jobs"
