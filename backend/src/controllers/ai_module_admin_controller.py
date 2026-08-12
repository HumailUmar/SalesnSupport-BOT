"""Admin Panel <-> AI_module proxy — bots (CustomerConfig), LLM configs,
Question Bank scenarios, and conversation history/summary/memory/export/
close/hand-over, per ARCHITECTURE.md §3.4/§8.

Every route here is protected by this backend's own tenant JWT auth, same as
every other Admin Panel page — AI_module's own JWT (§8.1) never reaches the
frontend; AIModuleAdminService handles it entirely server-side.
"""

import csv
import io
import logging
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse

from src.middleware.auth import get_current_tenant_id
from src.services.ai_module_admin_service import AIModuleAdminError, AIModuleAdminService
from src.services.ai_module_bridge_service import AIModuleBridgeService
from src.services.bot_scope_service import BotScopeService
from src.services.script_compiler_service import ScriptCompilerService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/engine-room/ai-module", tags=["engine-room", "ai-module-admin"])


def _raise_from(e: AIModuleAdminError) -> None:
    code = e.status_code or status.HTTP_502_BAD_GATEWAY
    # Only pass through status codes that make sense to a console caller;
    # anything else (AI_module unreachable, 5xx) surfaces as a 502.
    if code not in (400, 401, 403, 404, 409, 422):
        code = status.HTTP_502_BAD_GATEWAY
    raise HTTPException(status_code=code, detail=str(e))


# ============================================================================
# Bots (CustomerConfig)
# ============================================================================

@router.get("/bots")
async def list_bots(tenant_id: UUID = Depends(get_current_tenant_id)):
    try:
        return await AIModuleAdminService().list_bots()
    except AIModuleAdminError as e:
        _raise_from(e)


async def _with_full_script(payload: dict, tenant_id: UUID) -> dict:
    """Merge this bot's compiled full script into the outbound AI_module
    payload -- Persona (taken from this same payload, which the frontend
    already sends as the complete form) + this tenant/bot's negotiation
    stages + pricing/instalment/escalation config, so AI_module always gets
    the complete admin-configured script, not just whichever persona fields
    the form happened to submit.

    Requires `engine_room_bot_id` (the native Bot id -- already included by
    the Persona page on every create/update, see Persona.tsx) to look up
    negotiation stages/pricing config, which are keyed by that id, not by
    the AI_module CustomerConfig id. Silently skipped if absent.

    NOTE: AI_module's own CustomerConfigCreate/Response schema has no
    `full_script` field yet -- until that field is added on AI_module's own
    side (a separate repo), this value will be accepted-and-silently-dropped
    by its Pydantic model, the same way this payload's `role` field already is.
    """
    native_bot_id = payload.get("engine_room_bot_id")
    if not native_bot_id:
        return payload
    payload = dict(payload)
    payload["full_script"] = await ScriptCompilerService().compile_from_persona_payload(
        str(tenant_id), native_bot_id, payload
    )
    return payload


@router.post("/bots", status_code=status.HTTP_201_CREATED)
async def create_bot(payload: dict, tenant_id: UUID = Depends(get_current_tenant_id)):
    try:
        payload = await _with_full_script(payload, tenant_id)
        return await AIModuleAdminService().create_bot(payload)
    except AIModuleAdminError as e:
        _raise_from(e)


@router.get("/bots/{bot_id}")
async def get_bot(bot_id: str, tenant_id: UUID = Depends(get_current_tenant_id)):
    try:
        return await AIModuleAdminService().get_bot(bot_id)
    except AIModuleAdminError as e:
        _raise_from(e)


@router.put("/bots/{bot_id}")
async def update_bot(bot_id: str, payload: dict, tenant_id: UUID = Depends(get_current_tenant_id)):
    try:
        payload = await _with_full_script(payload, tenant_id)
        return await AIModuleAdminService().update_bot(bot_id, payload)
    except AIModuleAdminError as e:
        _raise_from(e)


@router.delete("/bots/{bot_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_bot(bot_id: str, tenant_id: UUID = Depends(get_current_tenant_id)):
    try:
        await AIModuleAdminService().delete_bot(bot_id)
    except AIModuleAdminError as e:
        _raise_from(e)


# ============================================================================
# LLM Configs
# ============================================================================

@router.get("/llm-configs")
async def list_llm_configs(tenant_id: UUID = Depends(get_current_tenant_id)):
    try:
        return await AIModuleAdminService().list_llm_configs()
    except AIModuleAdminError as e:
        _raise_from(e)


@router.post("/llm-configs", status_code=status.HTTP_201_CREATED)
async def create_llm_config(payload: dict, tenant_id: UUID = Depends(get_current_tenant_id)):
    try:
        return await AIModuleAdminService().create_llm_config(payload)
    except AIModuleAdminError as e:
        _raise_from(e)


@router.get("/llm-configs/{config_id}")
async def get_llm_config(config_id: str, tenant_id: UUID = Depends(get_current_tenant_id)):
    try:
        return await AIModuleAdminService().get_llm_config(config_id)
    except AIModuleAdminError as e:
        _raise_from(e)


@router.put("/llm-configs/{config_id}")
async def update_llm_config(
    config_id: str, payload: dict, tenant_id: UUID = Depends(get_current_tenant_id)
):
    try:
        return await AIModuleAdminService().update_llm_config(config_id, payload)
    except AIModuleAdminError as e:
        _raise_from(e)


@router.delete("/llm-configs/{config_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_llm_config(config_id: str, tenant_id: UUID = Depends(get_current_tenant_id)):
    try:
        await AIModuleAdminService().delete_llm_config(config_id)
    except AIModuleAdminError as e:
        _raise_from(e)


@router.post("/llm-configs/test")
async def test_llm_connection(payload: dict, tenant_id: UUID = Depends(get_current_tenant_id)):
    try:
        return await AIModuleAdminService().test_llm_connection(payload)
    except AIModuleAdminError as e:
        _raise_from(e)


@router.post("/llm-configs/models")
async def fetch_llm_models(payload: dict, tenant_id: UUID = Depends(get_current_tenant_id)):
    try:
        return await AIModuleAdminService().fetch_llm_models(payload)
    except AIModuleAdminError as e:
        _raise_from(e)


# ============================================================================
# Question Bank (per bot)
# ============================================================================

@router.get("/bots/{bot_id}/question-bank")
async def list_question_bank(
    bot_id: str,
    active_only: bool = False,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    try:
        return await AIModuleAdminService().list_question_bank(bot_id, active_only)
    except AIModuleAdminError as e:
        _raise_from(e)


@router.post("/bots/{bot_id}/question-bank", status_code=status.HTTP_201_CREATED)
async def create_question_bank_scenario(
    bot_id: str, payload: dict, tenant_id: UUID = Depends(get_current_tenant_id)
):
    try:
        return await AIModuleAdminService().create_question_bank_scenario(bot_id, payload)
    except AIModuleAdminError as e:
        _raise_from(e)


@router.get("/bots/{bot_id}/question-bank/{scenario_id}")
async def get_question_bank_scenario(
    bot_id: str, scenario_id: str, tenant_id: UUID = Depends(get_current_tenant_id)
):
    try:
        return await AIModuleAdminService().get_question_bank_scenario(bot_id, scenario_id)
    except AIModuleAdminError as e:
        _raise_from(e)


@router.patch("/bots/{bot_id}/question-bank/{scenario_id}")
async def update_question_bank_scenario(
    bot_id: str, scenario_id: str, payload: dict, tenant_id: UUID = Depends(get_current_tenant_id)
):
    try:
        return await AIModuleAdminService().update_question_bank_scenario(bot_id, scenario_id, payload)
    except AIModuleAdminError as e:
        _raise_from(e)


@router.delete("/bots/{bot_id}/question-bank/{scenario_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_question_bank_scenario(
    bot_id: str, scenario_id: str, tenant_id: UUID = Depends(get_current_tenant_id)
):
    try:
        await AIModuleAdminService().delete_question_bank_scenario(bot_id, scenario_id)
    except AIModuleAdminError as e:
        _raise_from(e)


@router.post("/bots/{bot_id}/question-bank/reseed-defaults")
async def reseed_question_bank(bot_id: str, tenant_id: UUID = Depends(get_current_tenant_id)):
    try:
        return await AIModuleAdminService().reseed_question_bank(bot_id)
    except AIModuleAdminError as e:
        _raise_from(e)


# ============================================================================
# Conversations (AI_module's own history/summary/memory/export/close)
# ============================================================================

async def _assert_bot_owns(conversation_id: str, bot_id: str, tenant_id: UUID) -> None:
    """Guard every per-conversation route against cross-bot access.

    AI_module's own conversation endpoints are global -- given an id they return
    it regardless of which bot (or which tenant) it belongs to. Ownership is
    therefore checked here, against the shared `conversations` collection, before
    anything is proxied. A conversation belonging to another bot is reported as
    404 rather than 403: the caller has no business knowing it exists.
    """
    from src.models_mongo.conversation import Conversation

    conversation = await Conversation.get(conversation_id)
    if (
        conversation is None
        or (conversation.tenant_id or str(tenant_id)) != str(tenant_id)
        or not await BotScopeService.owns_conversation(bot_id, conversation)
    ):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Conversation not found for this bot: {conversation_id}",
        )


@router.get("/conversations")
async def list_conversations(
    bot_id: str = Query(..., description="Native Bot id -- scopes the list to this bot"),
    skip: int = 0,
    limit: int = 50,
    status_filter: Optional[str] = None,
    search: Optional[str] = None,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """Conversation history for ONE bot.

    Served from the shared `conversations`/`messages` collections rather than
    proxied to AI_module: AI_module's `/api/chat/conversations` has no bot
    dimension, so proxying it returned every bot's conversations on every bot's
    page. Filtering its response client-side isn't an option either -- pagination
    and totals would be computed over the unfiltered set.

    Rows are matched on `product_id` against this bot's CustomerConfig ids (see
    `BotScopeService`). The response shape mirrors what AI_module returned, so
    the Admin Panel's list rendering is unchanged.
    """
    from beanie.operators import In, Or, RegEx

    from src.models_mongo.conversation import Conversation
    from src.models_mongo.message import Message

    product_ids = await BotScopeService.customer_config_ids(bot_id)

    filters: list = [
        Conversation.tenant_id == str(tenant_id),
        In(Conversation.product_id, product_ids),
    ]
    if status_filter:
        filters.append(Conversation.status == status_filter.upper())
    if search:
        filters.append(
            Or(
                RegEx(Conversation.client_name, search, "i"),
                RegEx(Conversation.client_phone, search, "i"),
                RegEx(Conversation.title, search, "i"),
            )
        )

    total = await Conversation.find(*filters).count()
    conversations = await (
        Conversation.find(*filters)
        .sort(-Conversation.last_activity_at)
        .skip(max(skip, 0))
        .limit(min(max(limit, 1), 200))
        .to_list()
    )

    # Per-conversation message counts and the first-client-message preview, in
    # two aggregations over just this page's ids rather than a query per row.
    conversation_ids = [c.id for c in conversations]
    counts: dict[str, dict[str, int]] = {}
    previews: dict[str, str] = {}
    if conversation_ids:
        rows = await Message.get_motor_collection().aggregate([
            {"$match": {"conversation_id": {"$in": conversation_ids}}},
            {"$group": {"_id": {"c": "$conversation_id", "r": "$role"}, "n": {"$sum": 1}}},
        ]).to_list(length=None)
        for row in rows:
            bucket = counts.setdefault(row["_id"]["c"], {})
            bucket[str(row["_id"]["r"]).upper()] = row["n"]

        first_user = await Message.get_motor_collection().aggregate([
            {"$match": {"conversation_id": {"$in": conversation_ids}, "role": "USER"}},
            {"$sort": {"created_at": 1}},
            {"$group": {"_id": "$conversation_id", "content": {"$first": "$content"}}},
        ]).to_list(length=None)
        for row in first_user:
            if row.get("content"):
                previews[row["_id"]] = str(row["content"])[:200]

    items = []
    for conv in conversations:
        by_role = counts.get(conv.id, {})
        user_count = by_role.get("USER", 0)
        ai_count = by_role.get("ASSISTANT", 0)
        items.append({
            "id": conv.id,
            "title": conv.title,
            # Lower-cased to match what AI_module's API returned -- the Admin
            # Panel styles the status badge off the lowercase value.
            "status": (conv.status.value if hasattr(conv.status, "value") else str(conv.status)).lower(),
            "client_id": conv.client_id,
            "client_name": conv.client_name,
            "client_phone": conv.client_phone,
            "product_id": conv.product_id,
            "order_id": conv.order_id,
            "mode": conv.mode,
            "created_at": conv.created_at.isoformat() if conv.created_at else None,
            "last_activity_at": conv.last_activity_at.isoformat() if conv.last_activity_at else None,
            "user_message_count": user_count,
            "ai_message_count": ai_count,
            "total_message_count": sum(by_role.values()) or conv.message_count,
            "first_user_message_preview": previews.get(conv.id),
        })

    return {"items": items, "total": total}


@router.get("/conversations/stats")
async def get_conversation_stats(tenant_id: UUID = Depends(get_current_tenant_id)):
    try:
        return await AIModuleAdminService().get_conversation_stats()
    except AIModuleAdminError as e:
        _raise_from(e)


@router.get("/conversations/{conversation_id}")
async def get_conversation(
    conversation_id: str,
    bot_id: str = Query(..., description="Native Bot id -- must own this conversation"),
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    await _assert_bot_owns(conversation_id, bot_id, tenant_id)
    try:
        return await AIModuleAdminService().get_conversation(conversation_id)
    except AIModuleAdminError as e:
        _raise_from(e)


@router.get("/conversations/{conversation_id}/summary")
async def get_conversation_summary(
    conversation_id: str,
    bot_id: str = Query(..., description="Native Bot id -- must own this conversation"),
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    await _assert_bot_owns(conversation_id, bot_id, tenant_id)
    try:
        return await AIModuleAdminService().get_conversation_summary(conversation_id)
    except AIModuleAdminError as e:
        _raise_from(e)


@router.get("/conversations/{conversation_id}/memory")
async def get_conversation_memory(
    conversation_id: str,
    bot_id: str = Query(..., description="Native Bot id -- must own this conversation"),
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    await _assert_bot_owns(conversation_id, bot_id, tenant_id)
    try:
        return await AIModuleAdminService().get_conversation_memory(conversation_id)
    except AIModuleAdminError as e:
        _raise_from(e)


@router.post("/conversations/{conversation_id}/close")
async def close_conversation(
    conversation_id: str,
    bot_id: str = Query(..., description="Native Bot id -- must own this conversation"),
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    await _assert_bot_owns(conversation_id, bot_id, tenant_id)
    try:
        return await AIModuleAdminService().close_conversation(conversation_id)
    except AIModuleAdminError as e:
        _raise_from(e)


@router.get("/conversations/{conversation_id}/export")
async def export_conversation(
    conversation_id: str,
    bot_id: str = Query(..., description="Native Bot id -- must own this conversation"),
    format: str = Query("csv", pattern="^(csv|json)$"),
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """TRD §4.2.3 "full history available for Admin Panel review and export".

    Built here rather than proxied — AI_module's own API doesn't expose an
    export endpoint (only list/get/summary/memory/close), so this derives the
    transcript from the same `get_conversation` response the detail view uses.
    """
    await _assert_bot_owns(conversation_id, bot_id, tenant_id)
    try:
        conversation = await AIModuleAdminService().get_conversation(conversation_id)
    except AIModuleAdminError as e:
        _raise_from(e)
        return

    if format == "json":
        return conversation

    messages = conversation.get("messages", [])
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["timestamp", "sender", "role", "message_type", "language", "content", "content_english"])
    for m in messages:
        writer.writerow([
            m.get("created_at", ""),
            "client" if m.get("role") == "user" else "bot",
            m.get("role", ""),
            m.get("message_type", ""),
            m.get("language", ""),
            m.get("content", ""),
            m.get("content", ""),
        ])
    buffer.seek(0)
    return StreamingResponse(
        iter([buffer.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename=conversation-{conversation_id}.csv"},
    )


# ============================================================================
# Hand-Over — Human -> Bot (direct AI_module proxy, ARCHITECTURE.md §8.6)
# ============================================================================

@router.post("/conversations/{conversation_id}/hand-over")
async def hand_over_to_bot(
    conversation_id: str,
    bot_id: str = Query(..., description="Native Bot id -- must own this conversation"),
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """Direct proxy to AI_module's `POST /api/bot/mode/force-support` (shared-
    secret auth, already implemented in AIModuleBridgeService.force_support).
    Distinct from `/escalation/handover-to-bot` (which also cancels this
    backend's own 15-minute auto-release timer and logs a CRM note) — this is
    the plain spec-literal call for when the Admin Panel just needs to hand a
    conversation back regardless of whether it went through that flow."""
    await _assert_bot_owns(conversation_id, bot_id, tenant_id)
    ok = await AIModuleBridgeService().force_support(conversation_id)
    if not ok:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="AI_module did not accept the hand-over (unreachable or conversation not found)",
        )
    return {"success": True, "conversation_id": conversation_id}
