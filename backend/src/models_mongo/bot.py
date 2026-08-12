"""Native Bot entity -- the top-level scoping unit for a tenant's independent bots.

Each Bot owns its own slice of Engine Room data (pricing rules, negotiation
state, instalment plans, payments, CRM clients, automation sequences -- all
tagged with a `bot_id` field pointing at this document's id) plus a link to
the external AI_module `CustomerConfig` that owns persona/LLM config/
question-bank content for this bot. `Bot.id` doubles as `ProductConfig.
product_id` for this bot's Engine Room settings row, so `Bot.id` is the one
identifier threaded through every Engine Room collection and route.
"""

from enum import Enum

from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument


class BotStatus(str, Enum):
    DRAFT = "draft"  # created, persona/settings not fully configured yet
    ACTIVE = "active"
    ARCHIVED = "archived"


class Bot(MongoBaseDocument):
    """One independent bot belonging to a tenant."""

    tenant_id: str
    name: str
    status: BotStatus = BotStatus.DRAFT
    # Links to the external AI_module CustomerConfig that owns this bot's
    # persona/LLM config/question-bank content. Null until the admin sets up
    # (or links) a persona from the bot workspace's Persona tab.
    ai_customer_config_id: str | None = None
    created_by: str | None = None  # account id that created this bot

    class Settings:
        name = "bots"
        indexes = [
            IndexModel(["tenant_id"], name="bots_by_tenant"),
        ]
