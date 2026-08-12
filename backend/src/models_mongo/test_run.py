"""Test Run Model — individual load test executions."""

from datetime import datetime
from enum import StrEnum
from typing import Any

from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class TestRunStatus(StrEnum):
    """Test run execution status."""

    PENDING = "pending"
    INITIALIZING = "initializing"
    RUNNING = "running"
    STOPPING = "stopping"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"

class TestRun(MongoBaseDocument):
    """Individual load test execution — stores execution state, generated K6 script, and summary metrics."""

    tenant_id: str
    load_test_id: str
    status: TestRunStatus = TestRunStatus.PENDING
    started_at: datetime | None = None
    completed_at: datetime | None = None
    k6_script: str | None = None
    k6_options: dict[str, Any] | None = None
    summary_metrics: dict[str, Any] | None = None
    error_message: str | None = None
    executor_info: dict[str, Any] | None = None
    peak_vus: int | None = None
    total_requests: int | None = None

    class Settings:
        name = "test_runs"
        indexes = [
            IndexModel(["tenant_id", "status"], name="ix_test_runs_tenant_status"),
            IndexModel(["load_test_id", "status"], name="ix_test_runs_load_test_status"),
            IndexModel(["started_at"], name="ix_test_runs_started_at"),
        ]

    @property
    def duration_seconds(self) -> float | None:
        """Calculate run duration in seconds."""
        if self.started_at and self.completed_at:
            return (self.completed_at - self.started_at).total_seconds()
        return None

    @property
    def is_active(self) -> bool:
        """Check if run is currently active."""
        return self.status in (
            TestRunStatus.PENDING,
            TestRunStatus.INITIALIZING,
            TestRunStatus.RUNNING,
            TestRunStatus.STOPPING)

    def to_dict(self, exclude: set[str] | None = None) -> dict[str, Any]:
        """Convert to dictionary with computed fields."""
        data = super().to_dict(exclude=exclude)
        data["duration_seconds"] = self.duration_seconds
        data["is_active"] = self.is_active
        return data
