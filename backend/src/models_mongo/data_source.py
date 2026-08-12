"""Data source models for external integrations."""

from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import Field

from src.models_mongo.base import MongoBaseDocument

class DataSourceType(str, Enum):
    """Data source types."""

    SLACK = "SLACK"
    GMAIL = "GMAIL"
    GOOGLE_DRIVE = "GOOGLE_DRIVE"
    NOTION = "NOTION"
    CONFLUENCE = "CONFLUENCE"
    GITHUB = "GITHUB"
    GITLAB = "GITLAB"
    TELEGRAM = "TELEGRAM"
    MANUAL = "MANUAL"
    WEB = "WEB"
    CUSTOM = "CUSTOM"
    JIRA = "JIRA"
    CLICKUP = "CLICKUP"
    LINEAR = "LINEAR"
    ASANA = "ASANA"
    DATADOG = "DATADOG"
    DATABRICKS = "DATABRICKS"
    DOCKER_LOGS = "DOCKER_LOGS"
    CSV_FILE = "CSV_FILE"
    ZIP_FILE = "ZIP_FILE"

class DataSourceStatus(str, Enum):
    """Data source connection status."""

    ACTIVE = "ACTIVE"
    INACTIVE = "INACTIVE"
    ERROR = "ERROR"
    SYNCING = "SYNCING"

class SyncStatus(str, Enum):
    """Sync job status."""

    PENDING = "PENDING"
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"

class DataSource(MongoBaseDocument):
    """External integration/connector configuration (Slack, Gmail, GitHub, etc.) feeding a knowledge base."""

    tenant_id: str
    knowledge_base_id: str | None = None
    name: str
    type: DataSourceType
    status: DataSourceStatus = DataSourceStatus.INACTIVE
    oauth_app_id: str | None = None
    access_token_encrypted: str | None = None
    refresh_token_encrypted: str | None = None
    token_expires_at: datetime | None = None
    config: dict[str, Any] = Field(default_factory=dict)
    sync_enabled: bool = True
    sync_frequency_minutes: int = 60
    last_sync_at: datetime | None = None
    next_sync_at: datetime | None = None
    total_documents: int = 0
    last_error: str | None = None
    brain_domain_id: str | None = None
    custom_connector_config: dict[str, Any] = Field(default_factory=dict)

    class Settings:
        name = "data_sources"

class DataSourceDocument(MongoBaseDocument):
    """Individual documents/items pulled from a data source (raw ingestion record, distinct from RAG documents)."""

    data_source_id: str
    tenant_id: str
    external_id: str
    external_url: str | None = None
    title: str | None = None
    content: str
    content_type: str = "text"
    doc_metadata: dict[str, Any] = Field(default_factory=dict)
    storage_tier: str = "hot"
    embedding_id: str | None = None
    is_embedded: bool = False
    source_created_at: datetime | None = None
    source_updated_at: datetime | None = None

    class Settings:
        name = "data_source_documents"

class DataSourceSyncJob(MongoBaseDocument):
    """Sync job run tracking for a data source."""

    data_source_id: str
    tenant_id: str
    status: SyncStatus = SyncStatus.PENDING
    started_at: datetime | None = None
    completed_at: datetime | None = None
    error_message: str | None = None
    documents_processed: int = 0
    documents_added: int = 0
    documents_updated: int = 0
    documents_deleted: int = 0
    documents_failed: int = 0

    class Settings:
        name = "data_source_sync_jobs"
