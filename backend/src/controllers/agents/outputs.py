"""
Agent Output Configuration API endpoints.

This controller provides CRUD operations for managing agent output configurations
and viewing delivery logs.
"""

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from src.middleware.auth_middleware import get_current_account, get_current_tenant_id
from src.models_mongo.agent import Agent
from src.models_mongo.agent_output_config import AgentOutputConfig, AgentOutputDelivery, OutputProvider
from src.models_mongo.oauth_app import OAuthApp
from src.models_mongo.slack_bot import SlackBot
from src.services.agent_output_service import AgentOutputService

router = APIRouter()
logger = logging.getLogger(__name__)


# ==================== Schemas ====================


class OutputConfigBase(BaseModel):
    """Base schema for output configuration."""

    name: str = Field(..., description="User-friendly name for this output")
    description: str | None = Field(None, description="Optional description")
    provider: OutputProvider = Field(..., description="Output provider type")
    oauth_app_id: str | None = Field(None, description="OAuth app ID (for Slack/Email)")
    slack_bot_id: str | None = Field(None, description="Slack bot UUID (alternative to oauth_app_id for Slack)")
    config: dict = Field(..., description="Provider-specific configuration")
    conditions: dict | None = Field(None, description="Conditional routing rules")
    output_template: str | None = Field(None, description="Jinja2 template for formatting")
    is_enabled: bool = Field(True, description="Whether this output is enabled")
    send_on_webhook_trigger: bool = Field(True, description="Send when webhook triggers agent")
    send_on_chat_completion: bool = Field(False, description="Send when chat completes")
    retry_on_failure: bool = Field(True, description="Retry failed deliveries")
    max_retries: int = Field(3, ge=0, le=10, description="Maximum retry attempts")


class OutputConfigCreate(OutputConfigBase):
    """Schema for creating output configuration."""

    pass


class OutputConfigUpdate(BaseModel):
    """Schema for updating output configuration."""

    name: str | None = None
    description: str | None = None
    oauth_app_id: str | None = None
    slack_bot_id: str | None = None
    config: dict | None = None
    conditions: dict | None = None
    output_template: str | None = None
    is_enabled: bool | None = None
    send_on_webhook_trigger: bool | None = None
    send_on_chat_completion: bool | None = None
    retry_on_failure: bool | None = None
    max_retries: int | None = Field(None, ge=0, le=10)


class OutputConfigResponse(OutputConfigBase):
    """Schema for output configuration response."""

    id: str
    agent_id: str
    tenant_id: str
    created_at: str
    updated_at: str
    stats: dict | None = None

    model_config = ConfigDict(from_attributes=True)


class DeliveryResponse(BaseModel):
    """Schema for delivery response."""

    id: str
    output_config_id: str
    agent_id: str
    webhook_event_id: str | None
    status: str
    provider: str
    formatted_output: str | None
    attempt_count: int
    error_message: str | None
    provider_message_id: str | None
    created_at: str
    delivered_at: str | None

    model_config = ConfigDict(from_attributes=True)


def _config_stats(config: AgentOutputConfig, deliveries: list[AgentOutputDelivery] | None) -> dict:
    """Build the same lightweight stats dict the old SQLAlchemy to_dict(include_stats=True) produced."""
    deliveries = deliveries or []
    delivered = sum(1 for d in deliveries if d.status == "delivered")
    failed = sum(1 for d in deliveries if d.status == "failed")
    return {"total_deliveries": len(deliveries), "delivered": delivered, "failed": failed}


def _config_to_dict(config: AgentOutputConfig, stats: dict | None = None) -> dict:
    data = config.to_dict()
    if stats is not None:
        data["stats"] = stats
    return data


# ==================== Endpoints ====================


@router.get("/{agent_id}/outputs", response_model=list[OutputConfigResponse])
async def list_output_configs(
    agent_id: str,
    include_stats: bool = False,
    account=Depends(get_current_account),
    tenant_id: int = Depends(get_current_tenant_id),
):
    """
    List all output configurations for an agent.

    Args:
        agent_id: Agent ID (UUID string or agent name)
        include_stats: Include delivery statistics
        account: Current authenticated account
        tenant_id: Current tenant ID

    Returns:
        List of output configurations
    """
    # Try to parse as UUID first, otherwise treat as agent name
    try:
        agent_uuid = UUID(agent_id)
        agent = await Agent.find_one(Agent.id == str(agent_uuid), Agent.tenant_id == str(tenant_id))
    except ValueError:
        # Not a UUID, treat as agent slug
        agent = await Agent.find_one(Agent.slug == agent_id, Agent.tenant_id == str(tenant_id))

    if not agent:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agent not found")

    configs = await AgentOutputConfig.find(AgentOutputConfig.agent_id == agent.id).to_list()

    if not include_stats:
        return [_config_to_dict(config) for config in configs]

    config_ids = [c.id for c in configs]
    deliveries_by_config: dict[str, list[AgentOutputDelivery]] = {}
    if config_ids:
        from beanie.operators import In

        all_deliveries = await AgentOutputDelivery.find(In(AgentOutputDelivery.output_config_id, config_ids)).to_list()
        for d in all_deliveries:
            deliveries_by_config.setdefault(d.output_config_id, []).append(d)

    return [
        _config_to_dict(config, _config_stats(config, deliveries_by_config.get(config.id)))
        for config in configs
    ]


@router.post("/{agent_id}/outputs", response_model=OutputConfigResponse, status_code=status.HTTP_201_CREATED)
async def create_output_config(
    agent_id: str,
    data: OutputConfigCreate,
    account=Depends(get_current_account),
    tenant_id: int = Depends(get_current_tenant_id),
):
    """
    Create a new output configuration for an agent.

    Args:
        agent_id: Agent ID (UUID string or agent name)
        data: Output configuration data
        account: Current authenticated account
        tenant_id: Current tenant ID

    Returns:
        Created output configuration
    """
    # Try to parse as UUID first, otherwise treat as agent name
    try:
        agent_uuid = UUID(agent_id)
        agent = await Agent.find_one(Agent.id == str(agent_uuid), Agent.tenant_id == str(tenant_id))
    except ValueError:
        # Not a UUID, treat as agent slug
        agent = await Agent.find_one(Agent.slug == agent_id, Agent.tenant_id == str(tenant_id))

    if not agent:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agent not found")

    # Verify OAuth app if provided
    if data.oauth_app_id:
        oauth_app = await OAuthApp.find_one(
            OAuthApp.id == data.oauth_app_id, OAuthApp.tenant_id == str(tenant_id)
        )

        if not oauth_app:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="OAuth app not found")

        # Verify provider matches
        expected_provider = oauth_app.provider.lower()
        if data.provider.value not in [expected_provider, "slack"] or (
            data.provider.value == "slack" and expected_provider != "slack"
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"OAuth app provider '{oauth_app.provider}' doesn't match output provider '{data.provider.value}'",
            )

    # Verify Slack bot if provided
    slack_bot_id = None
    if data.slack_bot_id:
        try:
            slack_bot_id = str(UUID(data.slack_bot_id))
        except ValueError:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid slack_bot_id format")
        slack_bot = await SlackBot.find_one(SlackBot.id == slack_bot_id, SlackBot.tenant_id == str(tenant_id))
        if not slack_bot:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Slack bot not found")

    # Create output config
    config_data = data.model_dump(exclude={"slack_bot_id"})
    config = AgentOutputConfig(agent_id=agent.id, tenant_id=str(tenant_id), slack_bot_id=slack_bot_id, **config_data)

    await config.insert()

    logger.info(f"Created output config {config.id} for agent {agent_id}")

    return _config_to_dict(config)


@router.get("/{agent_id}/outputs/{output_id}", response_model=OutputConfigResponse)
async def get_output_config(
    agent_id: UUID,
    output_id: UUID,
    include_stats: bool = False,
    account=Depends(get_current_account),
    tenant_id: int = Depends(get_current_tenant_id),
):
    """
    Get a specific output configuration.

    Args:
        agent_id: Agent UUID
        output_id: Output configuration UUID
        include_stats: Include delivery statistics
        account: Current authenticated account
        tenant_id: Current tenant ID

    Returns:
        Output configuration
    """
    config = await AgentOutputConfig.find_one(
        AgentOutputConfig.id == str(output_id),
        AgentOutputConfig.agent_id == str(agent_id),
        AgentOutputConfig.tenant_id == str(tenant_id),
    )

    if not config:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Output configuration not found")

    stats = None
    if include_stats:
        deliveries = await AgentOutputDelivery.find(AgentOutputDelivery.output_config_id == config.id).to_list()
        stats = _config_stats(config, deliveries)

    return _config_to_dict(config, stats)


@router.patch("/{agent_id}/outputs/{output_id}", response_model=OutputConfigResponse)
async def update_output_config(
    agent_id: UUID,
    output_id: UUID,
    data: OutputConfigUpdate,
    account=Depends(get_current_account),
    tenant_id: int = Depends(get_current_tenant_id),
):
    """
    Update an output configuration.

    Args:
        agent_id: Agent UUID
        output_id: Output configuration UUID
        data: Update data
        account: Current authenticated account
        tenant_id: Current tenant ID

    Returns:
        Updated output configuration
    """
    config = await AgentOutputConfig.find_one(
        AgentOutputConfig.id == str(output_id),
        AgentOutputConfig.agent_id == str(agent_id),
        AgentOutputConfig.tenant_id == str(tenant_id),
    )

    if not config:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Output configuration not found")

    # Update fields
    update_data = data.model_dump(exclude_unset=True, exclude={"slack_bot_id"})
    for field, value in update_data.items():
        setattr(config, field, value)

    # Handle slack_bot_id separately to ensure UUID validation
    if "slack_bot_id" in data.model_fields_set:
        raw = data.slack_bot_id
        if raw is not None:
            try:
                config.slack_bot_id = str(UUID(raw))
            except ValueError:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid slack_bot_id format")
        else:
            config.slack_bot_id = None

    await config.save()

    logger.info(f"Updated output config {output_id}")

    return _config_to_dict(config)


@router.delete("/{agent_id}/outputs/{output_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_output_config(
    agent_id: UUID,
    output_id: UUID,
    account=Depends(get_current_account),
    tenant_id: int = Depends(get_current_tenant_id),
):
    """
    Delete an output configuration.

    Args:
        agent_id: Agent UUID
        output_id: Output configuration UUID
        account: Current authenticated account
        tenant_id: Current tenant ID
    """
    config = await AgentOutputConfig.find_one(
        AgentOutputConfig.id == str(output_id),
        AgentOutputConfig.agent_id == str(agent_id),
        AgentOutputConfig.tenant_id == str(tenant_id),
    )

    if not config:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Output configuration not found")

    await config.delete()

    logger.info(f"Deleted output config {output_id}")


@router.get("/{agent_id}/outputs/{output_id}/deliveries", response_model=list[DeliveryResponse])
async def list_deliveries(
    agent_id: UUID,
    output_id: UUID,
    limit: int = 50,
    offset: int = 0,
    account=Depends(get_current_account),
    tenant_id: int = Depends(get_current_tenant_id),
):
    """
    List delivery attempts for an output configuration.

    Args:
        agent_id: Agent UUID
        output_id: Output configuration UUID
        limit: Maximum number of results
        offset: Pagination offset
        account: Current authenticated account
        tenant_id: Current tenant ID

    Returns:
        List of delivery records
    """
    # Verify output config exists and user has access
    config = await AgentOutputConfig.find_one(
        AgentOutputConfig.id == str(output_id),
        AgentOutputConfig.agent_id == str(agent_id),
        AgentOutputConfig.tenant_id == str(tenant_id),
    )

    if not config:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Output configuration not found")

    # Get deliveries
    deliveries = (
        await AgentOutputDelivery.find(AgentOutputDelivery.output_config_id == str(output_id))
        .sort(-AgentOutputDelivery.created_at)
        .skip(offset)
        .limit(limit)
        .to_list()
    )

    return [delivery.to_dict() for delivery in deliveries]


@router.post("/{agent_id}/outputs/{output_id}/deliveries/{delivery_id}/retry", response_model=DeliveryResponse)
async def retry_delivery(
    agent_id: UUID,
    output_id: UUID,
    delivery_id: UUID,
    account=Depends(get_current_account),
    tenant_id: int = Depends(get_current_tenant_id),
):
    """
    Retry a failed delivery.

    Args:
        agent_id: Agent UUID
        output_id: Output configuration UUID
        delivery_id: Delivery UUID
        account: Current authenticated account
        tenant_id: Current tenant ID

    Returns:
        Updated delivery record
    """
    # Verify access
    config = await AgentOutputConfig.find_one(
        AgentOutputConfig.id == str(output_id),
        AgentOutputConfig.agent_id == str(agent_id),
        AgentOutputConfig.tenant_id == str(tenant_id),
    )

    if not config:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Output configuration not found")

    # Retry delivery
    try:
        service = AgentOutputService()
        delivery = await service.retry_failed_delivery(delivery_id)
        return delivery.to_dict()
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
