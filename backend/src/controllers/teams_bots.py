"""Microsoft Teams Bot API endpoints."""

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from ..middleware.auth_middleware import get_current_tenant_id
from src.models_mongo.agent import Agent
from src.models_mongo.teams_bot import TeamsBot
from ..services.agents.security import encrypt_value
from ..services.teams import TeamsWebhookService

logger = logging.getLogger(__name__)

teams_router = APIRouter()


# Request/Response Models
class CreateTeamsBotRequest(BaseModel):
    """Request model for creating a Teams bot."""

    agent_id: str = Field(..., description="UUID of the agent")
    bot_name: str = Field(..., description="Human-readable name for the bot")
    app_id: str = Field(..., description="Microsoft App ID")
    app_password: str = Field(..., description="Microsoft App Password")
    bot_id: str = Field(..., description="Teams Bot ID")
    webhook_url: str | None = Field(None, description="Webhook URL")
    welcome_message: str | None = Field(None, description="Message sent when bot joins")


class UpdateTeamsBotRequest(BaseModel):
    """Request model for updating a Teams bot."""

    bot_name: str | None = None
    app_password: str | None = None
    webhook_url: str | None = None
    welcome_message: str | None = None
    is_active: bool | None = None


class TeamsBotResponse(BaseModel):
    """Response model for Teams bot operations."""

    success: bool
    message: str
    data: dict = Field(default_factory=dict)


@teams_router.post("/teams-bots", response_model=TeamsBotResponse, status_code=status.HTTP_201_CREATED)
async def create_teams_bot(
    request: CreateTeamsBotRequest,
    tenant_id: uuid.UUID = Depends(get_current_tenant_id),
):
    """Create a new Teams bot for an agent."""
    try:
        agent_uuid = uuid.UUID(request.agent_id)

        # Verify agent exists and belongs to tenant
        agent = await Agent.find_one(Agent.id == str(agent_uuid), Agent.tenant_id == str(tenant_id))
        if not agent:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=f"Agent with ID '{request.agent_id}' not found"
            )

        # Encrypt sensitive data
        encrypted_password = encrypt_value(request.app_password)

        # Create Teams bot
        # NOTE: request.bot_id / request.welcome_message have no corresponding
        # field on TeamsBot (never existed on the SQL model either — Bot
        # Framework identifies the bot via app_id, not a separate bot_id).
        bot = TeamsBot(
            agent_id=str(agent_uuid),
            tenant_id=agent.tenant_id,
            bot_name=request.bot_name,
            app_id=request.app_id,
            app_password_enc=encrypted_password,
            webhook_url=request.webhook_url,
            is_active=True,
        )

        await bot.insert()

        return TeamsBotResponse(
            success=True,
            message=f"Teams bot '{request.bot_name}' created successfully",
            data={
                "bot_id": str(bot.id),
                "bot_name": bot.bot_name,
                "agent_id": str(bot.agent_id),
                "agent_name": agent.agent_name,
                "app_id": bot.app_id,
                "teams_bot_id": bot.app_id,
                "webhook_url": bot.webhook_url,
                "is_active": bot.is_active,
                "created_at": bot.created_at.isoformat(),
            },
        )

    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid agent ID format")
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to create Teams bot: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to create Teams bot")


@teams_router.get("/teams-bots", response_model=TeamsBotResponse)
async def list_teams_bots(
    agent_id: str | None = None,
    tenant_id: uuid.UUID = Depends(get_current_tenant_id),
):
    """List all Teams bots, optionally filtered by agent."""
    try:
        from beanie.operators import In

        if agent_id:
            agent_uuid = uuid.UUID(agent_id)
            bots = await TeamsBot.find(
                TeamsBot.agent_id == str(agent_uuid), TeamsBot.tenant_id == str(tenant_id)
            ).to_list()
        else:
            bots = await TeamsBot.find(TeamsBot.tenant_id == str(tenant_id)).to_list()

        # Mongo has no relationship eager-load — batch-load agents.
        agent_ids = [b.agent_id for b in bots]
        agents_by_id = {}
        if agent_ids:
            agents = await Agent.find(In(Agent.id, agent_ids)).to_list()
            agents_by_id = {a.id: a for a in agents}

        bots_list = []
        for bot in bots:
            agent = agents_by_id.get(bot.agent_id)
            bots_list.append(
                {
                    "bot_id": str(bot.id),
                    "bot_name": bot.bot_name,
                    "agent_id": str(bot.agent_id),
                    "agent_name": agent.agent_name if agent else None,
                    "app_id": bot.app_id,
                    "teams_bot_id": bot.app_id,
                    "is_active": bot.is_active,
                    "last_message_at": bot.last_message_at.isoformat() if bot.last_message_at else None,
                    "created_at": bot.created_at.isoformat(),
                }
            )

        return TeamsBotResponse(success=True, message=f"Found {len(bots_list)} Teams bots", data={"bots": bots_list})

    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid agent ID format")
    except Exception as e:
        logger.error(f"Failed to list Teams bots: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to list Teams bots")


@teams_router.get("/teams-bots/{bot_id}", response_model=TeamsBotResponse)
async def get_teams_bot(
    bot_id: str, tenant_id: uuid.UUID = Depends(get_current_tenant_id)
):
    """Get details of a specific Teams bot."""
    try:
        bot_uuid = uuid.UUID(bot_id)
        bot = await TeamsBot.find_one(TeamsBot.id == str(bot_uuid), TeamsBot.tenant_id == str(tenant_id))

        if not bot:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Teams bot with ID '{bot_id}' not found")

        agent = await Agent.get(bot.agent_id)

        return TeamsBotResponse(
            success=True,
            message="Teams bot details retrieved",
            data={
                "bot_id": str(bot.id),
                "bot_name": bot.bot_name,
                "agent_id": str(bot.agent_id),
                "agent_name": agent.agent_name if agent else None,
                "app_id": bot.app_id,
                "teams_bot_id": bot.app_id,
                "webhook_url": bot.webhook_url,
                "is_active": bot.is_active,
                "last_message_at": bot.last_message_at.isoformat() if bot.last_message_at else None,
                "created_at": bot.created_at.isoformat(),
                "updated_at": bot.updated_at.isoformat(),
            },
        )

    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid bot ID format")
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get Teams bot: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to get Teams bot details")


@teams_router.put("/teams-bots/{bot_id}", response_model=TeamsBotResponse)
async def update_teams_bot(
    bot_id: str,
    request: UpdateTeamsBotRequest,
    tenant_id: uuid.UUID = Depends(get_current_tenant_id),
):
    """Update a Teams bot's configuration."""
    try:
        bot_uuid = uuid.UUID(bot_id)
        bot = await TeamsBot.find_one(TeamsBot.id == str(bot_uuid), TeamsBot.tenant_id == str(tenant_id))

        if not bot:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Teams bot with ID '{bot_id}' not found")

        # Update fields
        # NOTE: request.welcome_message has no corresponding field on TeamsBot.
        if request.bot_name is not None:
            bot.bot_name = request.bot_name
        if request.app_password is not None:
            bot.app_password_enc = encrypt_value(request.app_password)
        if request.webhook_url is not None:
            bot.webhook_url = request.webhook_url
        if request.is_active is not None:
            bot.is_active = request.is_active

        await bot.save()

        return TeamsBotResponse(
            success=True,
            message=f"Teams bot '{bot.bot_name}' updated successfully",
            data={
                "bot_id": str(bot.id),
                "bot_name": bot.bot_name,
                "is_active": bot.is_active,
                "updated_at": bot.updated_at.isoformat(),
            },
        )

    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid bot ID format")
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to update Teams bot: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to update Teams bot")


@teams_router.delete("/teams-bots/{bot_id}", response_model=TeamsBotResponse)
async def delete_teams_bot(
    bot_id: str, tenant_id: uuid.UUID = Depends(get_current_tenant_id)
):
    """Delete a Teams bot."""
    try:
        bot_uuid = uuid.UUID(bot_id)
        bot = await TeamsBot.find_one(TeamsBot.id == str(bot_uuid), TeamsBot.tenant_id == str(tenant_id))

        if not bot:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Teams bot with ID '{bot_id}' not found")

        bot_name = bot.bot_name
        await bot.delete()

        return TeamsBotResponse(success=True, message=f"Teams bot '{bot_name}' deleted successfully")

    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid bot ID format")
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to delete Teams bot: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to delete Teams bot")


# Webhook endpoint
@teams_router.post("/teams-bots/{bot_id}/webhook")
async def handle_teams_webhook(bot_id: str, activity: dict):
    """Handle incoming Teams activity (called by Bot Framework)."""
    try:
        bot_uuid = uuid.UUID(bot_id)
        service = TeamsWebhookService()

        await service.handle_activity(bot_uuid, activity)

        return {"status": "ok"}

    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid bot ID format")
    except Exception as e:
        logger.error(f"Webhook handling error: {e}", exc_info=True)
        # Return 200 to Teams even on error to prevent retries
        return {"status": "error"}
