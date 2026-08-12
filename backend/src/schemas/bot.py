"""Request/response schemas for the Bot API."""

from datetime import datetime

from pydantic import BaseModel, Field

from src.models_mongo.bot import BotStatus


class BotCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)


class BotUpdateRequest(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=200)
    status: BotStatus | None = None
    ai_customer_config_id: str | None = None


class BotResponse(BaseModel):
    id: str
    tenant_id: str
    name: str
    status: BotStatus
    ai_customer_config_id: str | None = None
    created_at: datetime
    updated_at: datetime


class BotListResponse(BaseModel):
    bots: list[BotResponse]
    total: int


class FullScriptSaveRequest(BaseModel):
    """A hand-edited replacement for this bot's generated Full Script.

    Whatever is saved here becomes what the bot runs on — it replaces the
    generated document in the payload sent to AI_module, not just in the Admin
    Panel preview. An empty or whitespace-only script reverts to generated
    rather than pinning a blank document.
    """

    script: str = Field(
        ...,
        description="The full script text. Empty or whitespace-only reverts to the generated version.",
    )
