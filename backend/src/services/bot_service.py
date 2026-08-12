"""Bot Service

Manages the native Bot entity -- the top-level scoping unit for a tenant's
independent bots. Every other Engine Room service (pricing, negotiation,
instalments, payments, CRM, automation) filters its own collection by the
bot_id this service hands out, and reuses Bot.id as ProductConfig.product_id
for that bot's own settings row.
"""

import logging

from src.models_mongo.bot import Bot, BotStatus

logger = logging.getLogger(__name__)


class BotService:
    """Service for creating and managing Bot entities."""

    @staticmethod
    async def create_bot(tenant_id: str, name: str, created_by: str | None = None) -> Bot:
        """Create a new bot in DRAFT status. Every other bot-scoped collection
        (pricing, negotiation stages, question bank, etc.) starts empty for
        this bot's id -- there is nothing to seed."""
        bot = Bot(tenant_id=tenant_id, name=name, status=BotStatus.DRAFT, created_by=created_by)
        await bot.insert()
        logger.info(f"Created bot '{name}' ({bot.id}) for tenant {tenant_id}")
        return bot

    @staticmethod
    async def list_bots(tenant_id: str) -> list[Bot]:
        """List every bot belonging to a tenant, most recently created first."""
        return await Bot.find(Bot.tenant_id == tenant_id).sort(-Bot.created_at).to_list()

    @staticmethod
    async def get_bot(bot_id: str, tenant_id: str) -> Bot | None:
        """Ownership-checked lookup -- returns None if bot_id doesn't belong
        to tenant_id. Every controller that accepts bot_id as a path param
        must go through this (never `Bot.get(bot_id)` alone), since bot_id is
        a plain path segment the JWT cannot vouch for the way tenant_id can."""
        return await Bot.find_one(Bot.id == bot_id, Bot.tenant_id == tenant_id)

    @staticmethod
    async def update_bot(
        bot_id: str,
        tenant_id: str,
        name: str | None = None,
        status: BotStatus | None = None,
        ai_customer_config_id: str | None = None,
    ) -> Bot | None:
        """Partial update. Returns None if the bot doesn't exist/isn't owned by tenant_id."""
        bot = await BotService.get_bot(bot_id, tenant_id)
        if not bot:
            return None
        if name is not None:
            bot.name = name
        if status is not None:
            bot.status = status
        if ai_customer_config_id is not None:
            bot.ai_customer_config_id = ai_customer_config_id
        await bot.save()
        return bot

    @staticmethod
    async def delete_bot(bot_id: str, tenant_id: str) -> bool:
        """Hard-delete the Bot document itself. Does NOT cascade-delete the
        bot's pricing/negotiation/instalment/payment/CRM/automation rows --
        those stay in place (tagged with a now-orphaned bot_id) for audit/
        billing history, matching how pricing rules are soft-deleted rather
        than purged elsewhere in Engine Room."""
        bot = await BotService.get_bot(bot_id, tenant_id)
        if not bot:
            return False
        await bot.delete()
        logger.info(f"Deleted bot {bot_id} for tenant {tenant_id}")
        return True
