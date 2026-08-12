"""Bot API Controller

Admin-facing CRUD surface for the native Bot entity -- the top-level
scoping unit for a tenant's independent bots. Every other Engine Room
controller (pricing, negotiation, instalments, payments, CRM, automation,
dashboard/settings) accepts a `bot_id` path/query param and uses
`BotService.get_bot()` to verify that id actually belongs to the
authenticated tenant before trusting it.
"""

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status

from src.middleware.auth import get_current_account, get_current_tenant_id
from src.schemas.bot import (
    BotCreateRequest,
    BotListResponse,
    BotResponse,
    BotUpdateRequest,
    FullScriptSaveRequest,
)
from src.services.bot_service import BotService
from src.services.script_compiler_service import ScriptCompilerService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/engine-room/bots", tags=["engine-room", "bots"])


@router.get("", response_model=BotListResponse, status_code=status.HTTP_200_OK)
async def list_bots(
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """List every bot belonging to this tenant, most recently created first."""
    bots = await BotService.list_bots(str(tenant_id))
    return BotListResponse(bots=[BotResponse(**b.model_dump()) for b in bots], total=len(bots))


@router.post("", response_model=BotResponse, status_code=status.HTTP_201_CREATED)
async def create_bot(
    request: BotCreateRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
    current_account=Depends(get_current_account),
):
    """Create a new bot. Starts in DRAFT status with every setting (persona,
    pricing, negotiation stages, question bank, instalments, payments, CRM,
    automation) empty -- nothing is copied from any other bot."""
    bot = await BotService.create_bot(
        tenant_id=str(tenant_id), name=request.name, created_by=str(current_account.id)
    )
    return BotResponse(**bot.model_dump())


@router.get("/{bot_id}", response_model=BotResponse, status_code=status.HTTP_200_OK)
async def get_bot(
    bot_id: str,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    bot = await BotService.get_bot(bot_id, str(tenant_id))
    if not bot:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"No bot '{bot_id}' for this tenant")
    return BotResponse(**bot.model_dump())


@router.patch("/{bot_id}", response_model=BotResponse, status_code=status.HTTP_200_OK)
async def update_bot(
    bot_id: str,
    request: BotUpdateRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    bot = await BotService.update_bot(
        bot_id,
        str(tenant_id),
        name=request.name,
        status=request.status,
        ai_customer_config_id=request.ai_customer_config_id,
    )
    if not bot:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"No bot '{bot_id}' for this tenant")
    return BotResponse(**bot.model_dump())


@router.get("/{bot_id}/full-script", status_code=status.HTTP_200_OK)
async def get_full_script(
    bot_id: str,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """The script this bot runs on -- Persona/Identity, the full negotiation
    stage ladder, and Pricing/Instalment/Escalation config, combined into one
    document. The AI Engine holds no separate hardcoded script of its own.

    Returns the admin's saved edit when one exists, plus the generated version
    alongside it so the page can show what reverting would restore.
    """
    bot = await BotService.get_bot(bot_id, str(tenant_id))
    if not bot:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"No bot '{bot_id}' for this tenant")

    compiler = ScriptCompilerService()
    override = await compiler.get_override(str(tenant_id), bot_id)
    generated = await compiler.generate(str(tenant_id), bot_id, bot.ai_customer_config_id)
    saved_at = await compiler.get_override_meta(str(tenant_id), bot_id)

    return {
        "script": override if override else generated,
        "generated_script": generated,
        "is_edited": bool(override),
        "edited_at": saved_at.isoformat() if saved_at else None,
    }


@router.put("/{bot_id}/full-script", status_code=status.HTTP_200_OK)
async def save_full_script(
    bot_id: str,
    request: FullScriptSaveRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """Save a hand-edited script for this bot.

    What is saved here is what the bot actually runs on — it replaces the
    generated document in the payload sent to AI_module, not just in this
    page's preview.

    The consequence is worth stating plainly: while an edit is saved, the
    script stops tracking the Persona, Negotiation Stages and Pricing pages.
    Changing a stage will not change what the bot says until the edit is
    reverted. Sending an empty body reverts.
    """
    bot = await BotService.get_bot(bot_id, str(tenant_id))
    if not bot:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"No bot '{bot_id}' for this tenant")

    compiler = ScriptCompilerService()
    await compiler.save_override(str(tenant_id), bot_id, request.script)

    override = await compiler.get_override(str(tenant_id), bot_id)
    generated = await compiler.generate(str(tenant_id), bot_id, bot.ai_customer_config_id)
    saved_at = await compiler.get_override_meta(str(tenant_id), bot_id)
    effective = override if override else generated

    # Push immediately. The local save alone would leave AI_module running the
    # previous script until somebody next saved the Persona page — an admin
    # could edit, see "Saved", and have nothing actually change.
    sync = await compiler.push_to_ai_module(bot.ai_customer_config_id, effective)

    return {
        "script": effective,
        "generated_script": generated,
        "is_edited": bool(override),
        "edited_at": saved_at.isoformat() if saved_at else None,
        **sync,
    }


@router.post("/{bot_id}/full-script/sync", status_code=status.HTTP_200_OK)
async def sync_full_script(
    bot_id: str,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """Push this bot's current script to AI_module now.

    Saving an edit pushes automatically. This is for the other direction: the
    *generated* script changes whenever Persona, Negotiation Stages or Pricing
    change, and those pages don't push on their own — so without this an admin
    would have to re-save the Persona page to make a stage edit take effect.
    """
    bot = await BotService.get_bot(bot_id, str(tenant_id))
    if not bot:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"No bot '{bot_id}' for this tenant")

    compiler = ScriptCompilerService()
    script = await compiler.compile(str(tenant_id), bot_id, bot.ai_customer_config_id)
    sync = await compiler.push_to_ai_module(bot.ai_customer_config_id, script)

    return {"script": script, **sync}


@router.delete("/{bot_id}/full-script", status_code=status.HTTP_200_OK)
async def revert_full_script(
    bot_id: str,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """Discard the hand-edited script and go back to the generated one.

    Destructive for the edit itself — the hand-written text is not kept — so
    the UI confirms before calling this.
    """
    bot = await BotService.get_bot(bot_id, str(tenant_id))
    if not bot:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"No bot '{bot_id}' for this tenant")

    compiler = ScriptCompilerService()
    await compiler.clear_override(str(tenant_id), bot_id)
    generated = await compiler.generate(str(tenant_id), bot_id, bot.ai_customer_config_id)

    # Reverting is a change of script too — push it, or AI_module would keep
    # running the discarded edit.
    sync = await compiler.push_to_ai_module(bot.ai_customer_config_id, generated)

    return {
        "script": generated,
        "generated_script": generated,
        "is_edited": False,
        "edited_at": None,
        **sync,
    }


@router.delete("/{bot_id}", status_code=status.HTTP_200_OK)
async def delete_bot(
    bot_id: str,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    deleted = await BotService.delete_bot(bot_id, str(tenant_id))
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"No bot '{bot_id}' for this tenant")
    return {"success": True}
