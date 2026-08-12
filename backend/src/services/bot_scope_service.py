"""Maps between a native `Bot.id` and the AI_module CustomerConfig ids that
tag rows in the shared collections.

Why this exists: AI_module writes `product_id` on the shared `conversations`
and `escalation_events` collections, and that value is its **own CustomerConfig
id** -- NOT this backend's native `Bot.id`. Anything scoping those collections
to one bot therefore has to translate first, in one direction or the other:

    conversations.product_id  ==  customer_configs._id
    customer_configs.engine_room_bot_id  ==  bots._id   (set by the Persona page)

Two traps this service exists to absorb:

1. **A bot can own more than one CustomerConfig.** `Bot.ai_customer_config_id`
   only records the most recently linked one, so filtering on that field alone
   silently hides every conversation belonging to the bot's other configs.
   The authoritative direction is the reverse lookup on `engine_room_bot_id`.
2. **`ProductConfig.product_id` is the native bot id**, so a `product_id`
   taken off a conversation can't be handed to `ProductConfigService` as-is --
   it has to come back through `native_bot_id_for_product` first.

`customer_configs` is AI_module's own collection but lives in the same
database, so both lookups are local reads -- no AI_module API call involved.
"""

import logging
from typing import Optional

from src.core.mongodb import get_mongo_database

logger = logging.getLogger(__name__)

_CUSTOMER_CONFIGS = "customer_configs"


class BotScopeService:
    """Translates between native bot ids and AI_module CustomerConfig ids."""

    @staticmethod
    async def customer_config_ids(bot_id: str) -> list[str]:
        """Every `product_id` value that means "this bot" in the shared
        collections.

        Returns the bot's own id alongside its CustomerConfig ids: rows tagged
        with the native id are unambiguously this bot's, and including it costs
        nothing while making the filter correct if AI_module ever starts
        writing the native id instead.
        """
        ids: set[str] = {bot_id}

        try:
            cursor = get_mongo_database()[_CUSTOMER_CONFIGS].find(
                {"engine_room_bot_id": bot_id}, {"_id": 1}
            )
            async for doc in cursor:
                if doc.get("_id"):
                    ids.add(str(doc["_id"]))
        except Exception as e:
            # AI_module pointed at a different database, or the collection
            # doesn't exist yet -- fall back to the single linked config below
            # rather than failing the whole request.
            logger.warning(f"customer_configs lookup failed for bot {bot_id}: {e}")

        try:
            from src.models_mongo.bot import Bot

            bot = await Bot.get(bot_id)
            if bot and bot.ai_customer_config_id:
                ids.add(str(bot.ai_customer_config_id))
        except Exception as e:
            logger.warning(f"Bot lookup failed for {bot_id}: {e}")

        return sorted(ids)

    @staticmethod
    async def native_bot_id_for_product(product_id: Optional[str]) -> Optional[str]:
        """Resolve a shared-collection `product_id` back to the native `Bot.id`.

        Falls through to returning `product_id` unchanged when it doesn't match
        a CustomerConfig -- it's then either already a native bot id or an
        orphaned tag, and callers key off it the same way either way.
        """
        if not product_id:
            return None

        try:
            doc = await get_mongo_database()[_CUSTOMER_CONFIGS].find_one(
                {"_id": product_id}, {"engine_room_bot_id": 1}
            )
            if doc and doc.get("engine_room_bot_id"):
                return str(doc["engine_room_bot_id"])
        except Exception as e:
            logger.warning(f"customer_configs lookup failed for product {product_id}: {e}")

        return product_id

    @classmethod
    async def owns_conversation(cls, bot_id: str, conversation) -> bool:
        """Whether `conversation` (a `Conversation` document) belongs to this bot.

        An untagged conversation (`product_id is None`) belongs to no bot and is
        rejected -- those pre-date per-bot tagging and showing them under an
        arbitrary bot is what this whole module exists to prevent.
        """
        if conversation is None or not conversation.product_id:
            return False
        return conversation.product_id in await cls.customer_config_ids(bot_id)
