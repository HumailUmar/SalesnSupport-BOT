"""Data Source API endpoints."""

import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

if TYPE_CHECKING:
    from src.models_mongo.oauth_app import OAuthApp

from src.middleware.auth_middleware import get_current_account, get_current_tenant_id
from src.models_mongo.data_source import DataSource, DataSourceStatus, DataSourceType
from src.models_mongo.knowledge_base import KnowledgeBase
from src.models_mongo.tenant import Account
from src.services.data_sources.databricks_connector import DatabricksConnector
from src.services.data_sources.datadog_connector import DatadogConnector
from src.services.data_sources.docker_logs_connector import DockerLogsConnector
from src.services.data_sources.github_connector import GitHubConnector
from src.services.data_sources.gitlab_connector import GitLabConnector
from src.services.data_sources.gmail_connector import GmailConnector
from src.services.data_sources.slack_connector import SlackConnector
from src.services.data_sources.telegram_connector import TelegramConnector

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/data-sources", tags=["data-sources"])


# Request/Response Models
class CreateDataSourceRequest(BaseModel):
    """Request model for creating a data source."""

    name: str = Field(..., min_length=1, max_length=255)
    type: DataSourceType
    knowledge_base_id: str
    config: dict = Field(default_factory=dict)
    oauth_app_id: str | None = None


class UpdateDataSourceRequest(BaseModel):
    """Request model for updating a data source."""

    name: str | None = Field(None, min_length=1, max_length=255)
    config: dict | None = None
    sync_enabled: bool | None = None


class OAuthAppInfo(BaseModel):
    """OAuth app information for data source response."""

    id: str
    app_name: str
    provider: str


class DataSourceResponse(BaseModel):
    """Response model for data source."""

    id: str
    name: str
    type: str
    knowledge_base_id: str | None
    tenant_id: str
    config: dict
    status: str
    sync_enabled: bool
    last_sync_at: str | None
    last_error: str | None
    total_documents: int
    created_at: str
    updated_at: str
    oauth_app: OAuthAppInfo | None = None  # OAuth app if linked

    model_config = ConfigDict(from_attributes=True)


class ConnectionTestResponse(BaseModel):
    """Response model for connection test."""

    success: bool
    message: str
    details: dict


class SyncJobResponse(BaseModel):
    """Response model for sync job."""

    job_id: str
    status: str
    message: str


class SyncStatusResponse(BaseModel):
    """Response model for sync status."""

    status: str
    total_documents: int
    last_sync_at: str | None
    last_error: str | None
    sync_enabled: bool


# Helper functions
def build_data_source_response(ds: DataSource, oauth_app: "OAuthApp | None" = None) -> DataSourceResponse:
    """Build DataSourceResponse from DataSource model.

    Mongo has no relationship eager-load — callers that want the linked
    OAuthApp included must fetch it themselves and pass it in.
    """
    oauth_app_info = None
    if oauth_app:
        oauth_app_info = OAuthAppInfo(
            id=str(oauth_app.id),
            app_name=oauth_app.app_name,
            provider=oauth_app.provider,
        )

    return DataSourceResponse(
        id=str(ds.id),
        name=ds.name,
        type=ds.type.value,
        knowledge_base_id=ds.knowledge_base_id,
        tenant_id=str(ds.tenant_id),
        config=ds.config,
        status=ds.status.value,
        sync_enabled=ds.sync_enabled,
        last_sync_at=ds.last_sync_at.isoformat() if ds.last_sync_at else None,
        last_error=ds.last_error,
        total_documents=ds.total_documents,
        created_at=ds.created_at.isoformat(),
        updated_at=ds.updated_at.isoformat(),
        oauth_app=oauth_app_info,
    )


async def _fetch_oauth_app(oauth_app_id: str | None) -> "OAuthApp | None":
    """Batch-load helper (single id) — Mongo has no relationship eager-load."""
    if not oauth_app_id:
        return None
    from src.models_mongo.oauth_app import OAuthApp

    return await OAuthApp.get(oauth_app_id)


def get_connector(data_source: DataSource):
    """Get the appropriate connector for a data source."""
    if data_source.type == DataSourceType.SLACK:
        return SlackConnector(data_source)
    elif data_source.type == DataSourceType.GMAIL:
        return GmailConnector(data_source)
    elif data_source.type == DataSourceType.GITHUB:
        return GitHubConnector(data_source)
    elif data_source.type == DataSourceType.GITLAB:
        return GitLabConnector(data_source)
    elif data_source.type == DataSourceType.TELEGRAM:
        return TelegramConnector(data_source)
    elif data_source.type == DataSourceType.DATADOG:
        return DatadogConnector(data_source)
    elif data_source.type == DataSourceType.DATABRICKS:
        return DatabricksConnector(data_source)
    elif data_source.type == DataSourceType.DOCKER_LOGS:
        return DockerLogsConnector(data_source)
    else:
        raise ValueError(f"Unsupported data source type: {data_source.type}")


# Endpoints
@router.post("", response_model=DataSourceResponse, status_code=201)
async def create_data_source(
    request: CreateDataSourceRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
    current_account: Account = Depends(get_current_account),
):
    """Create a new data source."""
    try:
        # Verify knowledge base exists
        kb = await KnowledgeBase.find_one(KnowledgeBase.id == request.knowledge_base_id)

        if not kb:
            raise HTTPException(status_code=404, detail="Knowledge base not found")

        # Start with provided config
        config = dict(request.config) if request.config else {}

        oauth_app = None
        # Verify OAuth app if provided
        if request.oauth_app_id:
            from src.models_mongo.oauth_app import OAuthApp
            from src.models_mongo.user_oauth_token import UserOAuthToken

            oauth_app = await OAuthApp.find_one(
                OAuthApp.id == request.oauth_app_id, OAuthApp.tenant_id == str(tenant_id)
            )

            if not oauth_app:
                raise HTTPException(status_code=404, detail="OAuth app not found")

            # Verify OAuth app provider matches data source type
            if oauth_app.provider.upper() != request.type.value:
                raise HTTPException(
                    status_code=400,
                    detail=f"OAuth app provider ({oauth_app.provider}) does not match data source type ({request.type.value})",
                )

            # Verify user has connected their account to this OAuth app
            user_token = await UserOAuthToken.find_one(
                UserOAuthToken.account_id == str(current_account.id),
                UserOAuthToken.oauth_app_id == request.oauth_app_id,
            )

            if not user_token:
                raise HTTPException(
                    status_code=400,
                    detail="You haven't connected your account to this OAuth app. Please connect first.",
                )

            # Store the account ID in config for token resolution
            config["connected_by_account_id"] = str(current_account.id)

        # Determine initial status
        initial_status = DataSourceStatus.ACTIVE if request.oauth_app_id else DataSourceStatus.INACTIVE

        data_source = DataSource(
            name=request.name,
            type=request.type,
            knowledge_base_id=request.knowledge_base_id,
            tenant_id=str(tenant_id),
            config=config,
            oauth_app_id=request.oauth_app_id,
            status=initial_status,
        )

        await data_source.insert()

        logger.info(
            f"Created data source: {data_source.name} (ID: {data_source.id}) with status {initial_status.value}"
        )

        return build_data_source_response(data_source, oauth_app)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error creating data source: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("", response_model=list[DataSourceResponse])
async def list_data_sources(
    knowledge_base_id: str | None = Query(None),
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=100),
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """List all data sources."""
    try:
        from beanie.operators import In

        from src.models_mongo.oauth_app import OAuthApp

        conditions = [DataSource.tenant_id == str(tenant_id)]
        if knowledge_base_id:
            conditions.append(DataSource.knowledge_base_id == knowledge_base_id)

        data_sources = await DataSource.find(*conditions).skip(skip).limit(limit).to_list()

        # Batch-load linked OAuth apps — Mongo has no relationship eager-load.
        oauth_app_ids = {ds.oauth_app_id for ds in data_sources if ds.oauth_app_id}
        oauth_apps_by_id = {}
        if oauth_app_ids:
            apps = await OAuthApp.find(In(OAuthApp.id, list(oauth_app_ids))).to_list()
            oauth_apps_by_id = {a.id: a for a in apps}

        return [build_data_source_response(ds, oauth_apps_by_id.get(ds.oauth_app_id)) for ds in data_sources]

    except Exception as e:
        logger.error(f"Error listing data sources: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{ds_id}", response_model=DataSourceResponse)
async def get_data_source(
    ds_id: str,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """Get a specific data source.

    SECURITY: Requires authentication and verifies data source belongs to tenant.
    """
    try:
        # SECURITY: Filter by tenant_id to prevent IDOR attacks
        ds = await DataSource.find_one(DataSource.id == ds_id, DataSource.tenant_id == str(tenant_id))

        if not ds:
            raise HTTPException(status_code=404, detail="Data source not found")

        oauth_app = await _fetch_oauth_app(ds.oauth_app_id)
        return build_data_source_response(ds, oauth_app)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting data source: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/{ds_id}", response_model=DataSourceResponse)
async def update_data_source(
    ds_id: str,
    request: UpdateDataSourceRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """Update a data source.

    SECURITY: Requires authentication and verifies data source belongs to tenant.
    """
    try:
        # SECURITY: Filter by tenant_id to prevent IDOR attacks
        ds = await DataSource.find_one(DataSource.id == ds_id, DataSource.tenant_id == str(tenant_id))

        if not ds:
            raise HTTPException(status_code=404, detail="Data source not found")

        # Update fields
        if request.name is not None:
            ds.name = request.name
        if request.config is not None:
            ds.config = request.config
        if request.sync_enabled is not None:
            ds.sync_enabled = request.sync_enabled

        await ds.save()

        logger.info(f"Updated data source: {ds.name} (ID: {ds.id})")

        oauth_app = await _fetch_oauth_app(ds.oauth_app_id)
        return build_data_source_response(ds, oauth_app)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating data source: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/{ds_id}", status_code=204)
async def delete_data_source(
    ds_id: str,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """Delete a data source.

    SECURITY: Requires authentication and verifies data source belongs to tenant.
    """
    try:
        # SECURITY: Filter by tenant_id to prevent IDOR attacks
        ds = await DataSource.find_one(DataSource.id == ds_id, DataSource.tenant_id == str(tenant_id))

        if not ds:
            raise HTTPException(status_code=404, detail="Data source not found")

        await ds.delete()

        logger.info(f"Deleted data source: {ds.name} (ID: {ds.id})")

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error deleting data source: {e}")
        raise HTTPException(status_code=500, detail=str(e))


class LinkOAuthAppRequest(BaseModel):
    """Request to link an OAuth app to a data source."""

    oauth_app_id: str


@router.post("/{ds_id}/link-oauth-app", response_model=DataSourceResponse)
async def link_oauth_app_to_data_source(
    ds_id: str,
    request: LinkOAuthAppRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
    current_account: Account = Depends(get_current_account),
):
    """
    Link an OAuth app to an existing data source.

    This allows users to connect their account to a data source that was
    created without an OAuth app, or to change the OAuth connection.
    """
    try:
        from src.models_mongo.oauth_app import OAuthApp
        from src.models_mongo.user_oauth_token import UserOAuthToken

        # SECURITY: Filter by tenant_id to prevent IDOR attacks
        ds = await DataSource.find_one(DataSource.id == ds_id, DataSource.tenant_id == str(tenant_id))

        if not ds:
            raise HTTPException(status_code=404, detail="Data source not found")

        # Verify OAuth app exists and belongs to tenant
        oauth_app = await OAuthApp.find_one(
            OAuthApp.id == request.oauth_app_id, OAuthApp.tenant_id == str(tenant_id)
        )

        if not oauth_app:
            raise HTTPException(status_code=404, detail="OAuth app not found")

        # Verify OAuth app provider matches data source type
        if oauth_app.provider.upper() != ds.type.value:
            raise HTTPException(
                status_code=400,
                detail=f"OAuth app provider ({oauth_app.provider}) does not match data source type ({ds.type.value})",
            )

        # Verify user has connected their account to this OAuth app
        user_token = await UserOAuthToken.find_one(
            UserOAuthToken.account_id == str(current_account.id),
            UserOAuthToken.oauth_app_id == request.oauth_app_id,
        )

        if not user_token:
            raise HTTPException(
                status_code=400,
                detail="You haven't connected your account to this OAuth app. Please connect first.",
            )

        # Update data source
        ds.oauth_app_id = request.oauth_app_id
        ds.config = {
            **(ds.config or {}),
            "connected_by_account_id": str(current_account.id),
        }
        ds.status = DataSourceStatus.ACTIVE

        await ds.save()

        logger.info(f"Linked OAuth app {oauth_app.app_name} to data source {ds.name} (ID: {ds.id})")

        return build_data_source_response(ds, oauth_app)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error linking OAuth app: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{ds_id}/oauth-url")
async def get_oauth_url(
    ds_id: str,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """Get OAuth authorization URL for a data source.

    SECURITY: Requires authentication and verifies data source belongs to tenant.
    """
    try:
        # SECURITY: Filter by tenant_id to prevent IDOR attacks
        ds = await DataSource.find_one(DataSource.id == ds_id, DataSource.tenant_id == str(tenant_id))

        if not ds:
            raise HTTPException(status_code=404, detail="Data source not found")

        connector = get_connector(ds)
        oauth_url = connector.get_oauth_url()

        if not oauth_url:
            raise HTTPException(status_code=400, detail="OAuth not supported for this data source type")

        return {"oauth_url": oauth_url}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting OAuth URL: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{ds_id}/oauth-callback")
async def handle_oauth_callback(
    ds_id: str,
    code: str = Query(...),
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """Handle OAuth callback for a data source.

    SECURITY: Requires authentication and verifies data source belongs to tenant.
    """
    try:
        # SECURITY: Filter by tenant_id to prevent IDOR attacks
        ds = await DataSource.find_one(DataSource.id == ds_id, DataSource.tenant_id == str(tenant_id))

        if not ds:
            raise HTTPException(status_code=404, detail="Data source not found")

        connector = get_connector(ds)
        callback_result = await connector.handle_oauth_callback(code)

        if not callback_result.get("success"):
            raise HTTPException(status_code=400, detail=callback_result.get("message"))

        return callback_result

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error handling OAuth callback: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{ds_id}/test-connection", response_model=ConnectionTestResponse)
async def test_connection(
    ds_id: str,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """Test connection to a data source.

    SECURITY: Requires authentication and verifies data source belongs to tenant.
    """
    try:
        # SECURITY: Filter by tenant_id to prevent IDOR attacks
        ds = await DataSource.find_one(DataSource.id == ds_id, DataSource.tenant_id == str(tenant_id))

        if not ds:
            raise HTTPException(status_code=404, detail="Data source not found")

        connector = get_connector(ds)
        test_result = await connector.test_connection()

        return ConnectionTestResponse(
            success=test_result["success"], message=test_result["message"], details=test_result.get("details", {})
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error testing connection: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{ds_id}/sync", response_model=SyncJobResponse, status_code=202)
async def trigger_sync(
    ds_id: str,
    incremental: bool = Query(True),
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """Trigger a sync job for a data source.

    SECURITY: Requires authentication and verifies data source belongs to tenant.
    """
    try:
        from src.models_mongo.data_source import DataSourceSyncJob, SyncStatus
        from src.tasks.data_source_tasks import sync_data_source_task

        ds = await DataSource.find_one(DataSource.id == ds_id, DataSource.tenant_id == str(tenant_id))

        if not ds:
            raise HTTPException(status_code=404, detail="Data source not found")

        if ds.status != DataSourceStatus.ACTIVE:
            raise HTTPException(status_code=400, detail="Data source is not active. Please complete OAuth first.")

        # Prevent duplicate concurrent syncs
        existing = await DataSourceSyncJob.find_one(
            DataSourceSyncJob.data_source_id == ds_id, DataSourceSyncJob.status == SyncStatus.IN_PROGRESS
        )
        if existing:
            raise HTTPException(status_code=409, detail="Sync already in progress")

        # Create sync job row so frontend can poll status immediately
        sync_job = DataSourceSyncJob(
            data_source_id=ds_id, tenant_id=ds.tenant_id, status=SyncStatus.IN_PROGRESS, started_at=datetime.now(UTC)
        )
        await sync_job.insert()

        # Dispatch to Celery — API returns immediately, worker does the heavy lifting
        sync_data_source_task.delay(data_source_id=ds_id, sync_job_id=sync_job.id, full_sync=not incremental)

        return SyncJobResponse(job_id=str(sync_job.id), status="started", message=f"Sync job started for {ds.name}")

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error triggering sync: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{ds_id}/sync-status", response_model=SyncStatusResponse)
async def get_sync_status(
    ds_id: str,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """Get sync status for a data source.

    SECURITY: Requires authentication and verifies data source belongs to tenant.
    """
    try:
        # SECURITY: Filter by tenant_id to prevent IDOR attacks
        ds = await DataSource.find_one(DataSource.id == ds_id, DataSource.tenant_id == str(tenant_id))

        if not ds:
            raise HTTPException(status_code=404, detail="Data source not found")

        return SyncStatusResponse(
            status=ds.status.value,
            total_documents=ds.total_documents,
            last_sync_at=ds.last_sync_at.isoformat() if ds.last_sync_at else None,
            last_error=ds.last_error,
            sync_enabled=ds.sync_enabled,
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting sync status: {e}")
        raise HTTPException(status_code=500, detail=str(e))


class SyncHistoryItem(BaseModel):
    """Response model for sync history item."""

    id: str
    started_at: str
    completed_at: str | None
    status: str
    documents_processed: int
    documents_added: int
    documents_updated: int
    documents_deleted: int
    documents_failed: int
    error_message: str | None

    model_config = ConfigDict(from_attributes=True)


@router.get("/{ds_id}/sync-history", response_model=list[SyncHistoryItem])
async def get_sync_history(
    ds_id: str,
    limit: int = Query(20, ge=1, le=100),
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """Get sync history for a data source.

    SECURITY: Requires authentication and verifies data source belongs to tenant.
    """
    try:
        # SECURITY: Filter by tenant_id to prevent IDOR attacks
        ds = await DataSource.find_one(DataSource.id == ds_id, DataSource.tenant_id == str(tenant_id))

        if not ds:
            raise HTTPException(status_code=404, detail="Data source not found")

        from src.models_mongo.data_source import DataSourceSyncJob

        sync_jobs = await (
            DataSourceSyncJob.find(DataSourceSyncJob.data_source_id == ds_id)
            .sort(-DataSourceSyncJob.started_at)
            .limit(limit)
            .to_list()
        )

        return [
            SyncHistoryItem(
                id=str(job.id),
                started_at=job.started_at.isoformat() if job.started_at else datetime.now(UTC).isoformat(),
                completed_at=job.completed_at.isoformat() if job.completed_at else None,
                status=job.status.value,
                documents_processed=job.documents_processed,
                documents_added=job.documents_added,
                documents_updated=job.documents_updated,
                documents_deleted=job.documents_deleted,
                documents_failed=job.documents_failed,
                error_message=job.error_message,
            )
            for job in sync_jobs
        ]

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting sync history: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ---------------------------------------------------------------------------
# Stream health — Redis Streams visibility for webhook-based sources
# ---------------------------------------------------------------------------


class StreamHealthResponse(BaseModel):
    """Real-time Redis Stream stats for a data source."""

    stream_key: str
    stream_length: int
    pending_count: int
    consumer_group: str
    consumers: int
    webhook_url: str
    is_stream_active: bool


@router.get("/{ds_id}/stream-health", response_model=StreamHealthResponse)
async def get_stream_health(
    ds_id: str,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """Return real-time Redis Stream stats for a webhook-based data source."""
    ds = await DataSource.find_one(DataSource.id == ds_id, DataSource.tenant_id == str(tenant_id))
    if not ds:
        raise HTTPException(status_code=404, detail="Data source not found")
    if not ds.knowledge_base_id:
        raise HTTPException(status_code=400, detail="Data source is not linked to a knowledge base")

    kb_id = ds.knowledge_base_id
    source_type = ds.type.value.lower()
    stream_key = f"kb_ingest:{kb_id}:{source_type}"
    group = "kb_embedder"

    from src.config.redis import get_redis_async

    r = get_redis_async()
    try:
        stream_length = await r.xlen(stream_key)
    except Exception:
        stream_length = 0

    pending_count = 0
    consumers = 0
    try:
        groups = await r.xinfo_groups(stream_key)
        for g in groups:
            name = g.get("name", b"")
            if isinstance(name, bytes):
                name = name.decode()
            if name == group:
                pending_count = int(g.get("pending", 0))
                consumers = int(g.get("consumers", 0))
                break
    except Exception:
        pass

    from src.config.settings import get_settings

    base_url = get_settings().api_base_url.rstrip("/")
    webhook_url = f"{base_url}/api/webhooks/kb/{kb_id}/{source_type}"

    return StreamHealthResponse(
        stream_key=stream_key,
        stream_length=stream_length,
        pending_count=pending_count,
        consumer_group=group,
        consumers=consumers,
        webhook_url=webhook_url,
        is_stream_active=stream_length > 0 or pending_count > 0,
    )


# ---------------------------------------------------------------------------
# Activate / deactivate webhook-based data sources
# ---------------------------------------------------------------------------


@router.post("/{ds_id}/activate", response_model=DataSourceResponse)
async def activate_data_source(
    ds_id: str,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """Activate a webhook-based data source (set status = ACTIVE)."""
    ds = await DataSource.find_one(DataSource.id == ds_id, DataSource.tenant_id == str(tenant_id))
    if not ds:
        raise HTTPException(status_code=404, detail="Data source not found")

    cfg = ds.config or {}
    if not cfg.get("signing_secret"):
        raise HTTPException(
            status_code=400,
            detail="signing_secret must be configured before activating",
        )

    ds.status = DataSourceStatus.ACTIVE
    await ds.save()
    oauth_app = await _fetch_oauth_app(ds.oauth_app_id)
    return build_data_source_response(ds, oauth_app)


@router.post("/{ds_id}/deactivate", response_model=DataSourceResponse)
async def deactivate_data_source(
    ds_id: str,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """Deactivate a data source (set status = INACTIVE)."""
    ds = await DataSource.find_one(DataSource.id == ds_id, DataSource.tenant_id == str(tenant_id))
    if not ds:
        raise HTTPException(status_code=404, detail="Data source not found")

    ds.status = DataSourceStatus.INACTIVE
    await ds.save()
    oauth_app = await _fetch_oauth_app(ds.oauth_app_id)
    return build_data_source_response(ds, oauth_app)
