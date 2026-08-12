"""FastAPI dependency for verifying a bot_id belongs to the authenticated tenant.

Every Engine Room route that reads/writes bot-scoped data (pricing,
negotiation, instalments, payments, CRM, automation, product config) depends
on this instead of trusting a raw `bot_id` query param directly -- bot_id is
a plain client-supplied value the JWT cannot vouch for the way tenant_id can,
so it must be checked against BotService on every request.
"""

from uuid import UUID

from fastapi import Depends, HTTPException, Query, status

from src.middleware.auth import get_current_tenant_id
from src.services.bot_service import BotService


async def get_verified_bot_id(
    bot_id: str | None = Query(None, description="Bot to scope this request to"),
    tenant_id: UUID = Depends(get_current_tenant_id),
) -> str | None:
    """Verify bot_id belongs to the authenticated tenant and return it.

    Optional, not required: some callers of these Engine Room APIs (e.g. the
    external AI_module service driving live customer conversations) predate
    the multi-bot concept and may not send bot_id yet. When it's omitted,
    callers must treat that as "no bot filter" (matching every bot under the
    tenant) rather than reject the request -- for a tenant with only its
    original migrated bot, that is identical to today's behavior. Passing an
    explicit bot_id is required to get real per-bot isolation once a tenant
    has more than one bot; the admin dashboard always sends it.

    Raises 404 (not 403) when a bot_id IS given but doesn't belong to this
    tenant -- indistinguishable from one that doesn't exist, no enumeration signal.
    """
    if bot_id is None:
        return None
    bot = await BotService.get_bot(bot_id, str(tenant_id))
    if not bot:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"No bot '{bot_id}' for this tenant")
    return bot_id
