"""Widget/public API router (no auth required for most endpoints)."""

import asyncio
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import StreamingResponse
from loguru import logger
from pydantic import BaseModel, Field

from app.mongo.documents.customer import CustomerConfig
from app.mongo.documents.conversation import Conversation
from app.mongo.documents.message import Message
from app.mongo.documents.skill import Skill
from app.schemas.agent import CustomerConfigResponse
from app.schemas.chat import ConversationResponse, InitConversationRequest
from app.schemas.speech import SpeechConfigResponse, TranscribeResponse
from app.services.stt_service import STTError, STTService
from app.services.chat_service import ChatService
from app.api.engine_room_bridge import verify_engine_room_api_key
from app.services import (
    debounce_service,
    document_intake_service,
    escalation_service,
    mimicry_service,
    negotiation_service,
    support_client_directory,
)
from app.services.crm_client import CrmClient
from app.services.subscription_gate import (
    channel_subscription_active,
    subscription_inactive_message,
)
from app.services.widget_chat_service import (
    ensure_widget_domain_allowed,
    prepare_widget_chat,
    resolve_assistant_message,
    sse_line,
    widget_contact_info,
)
from app.utils.chat_upload import save_chat_attachment
from app.utils.request import extract_client_ip


def _conversation_belongs_to_customer(
    conversation: Conversation,
    customer_id: str,
    customer: CustomerConfig,
    visitor_token: str | None = None,
) -> bool:
    """Ensure visitor conversation belongs to this widget customer and visitor."""
    from app.services.widget_chat_service import _visitor_matches

    if conversation.user_id is not None:
        return False
    if not _visitor_matches(conversation, visitor_token):
        return False
    if conversation.product_id == customer_id:
        return True
    if conversation.contact_info == widget_contact_info(customer_id):
        return True
    return False


def _normalize_id_list(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    out: list[str] = []
    for item in value:
        sid = str(item).strip()
        if sid:
            out.append(sid)
    return out


async def _resolve_skill_override_ids(
    *,
    user_id: str,
    skill_id: str | None,
) -> list[str] | None:
    sid = (skill_id or "").strip()
    if not sid:
        return None

    skill = await Skill.find_one(
        Skill.id == sid,
        Skill.user_id == user_id,
        Skill.enabled == True,  # noqa: E712
    )
    if skill is None:
        raise HTTPException(status_code=400, detail="指定技能不存在或已禁用")
    return [skill.id]


async def _recent_client_messages(
    conversation_id: str, *, limit: int = mimicry_service.PACE_SAMPLE_SIZE
) -> list[Message]:
    """Last ``limit`` client (user-role) messages, oldest -> newest -- feeds
    ``mimicry_service.compute_typing_delay`` so the widget demo shows the
    same adaptive human-like typing delay WhatsApp already gets
    (``whatsapp_channel_service.py``), instead of responding instantly."""
    rows = (
        await Message.find(
            Message.conversation_id == conversation_id, Message.role == "USER"
        )
        .sort(-Message.created_at)
        .limit(limit)
        .to_list()
    )
    return list(reversed(rows))


async def _latest_user_message(conversation_id: str) -> Message | None:
    """Newest USER-role row for a conversation -- used after the debounce
    wait below, since a fragment sent moments after ``ctx.user_message`` may
    have landed (and be the one we actually want the LLM replying to) while
    this call was asleep."""
    return (
        await Message.find(
            Message.conversation_id == conversation_id, Message.role == "USER"
        )
        .sort(-Message.created_at)
        .first_or_none()
    )


class WidgetChatRequest(BaseModel):
    """Request body for widget chat endpoint."""
    message: str = Field(..., min_length=1, max_length=4000)
    conversation_id: str | None = Field(None, alias="conversationId")
    visitor_token: str | None = Field(
        None,
        alias="visitorToken",
        max_length=64,
        description="Per-browser-tab visitor id; must match conversation owner",
    )
    skill_id: str | None = Field(None, alias="skillId")
    # DSS Script S1 step 2 (`B2`): the mobile app knows who its user is, so
    # it passes the CRM client id it already authenticated instead of making
    # the bot infer identity from a phone number. Optional -- the web widget
    # never sends it and the phone ladder still applies there.
    authenticated_client_id: str | None = Field(
        None,
        alias="authenticatedClientId",
        max_length=128,
        description="CRM client id already authenticated by the app channel",
    )

    model_config = {"populate_by_name": True}


class WidgetChatResponse(BaseModel):
    """Response for widget chat."""
    response: str = Field(..., alias="response")
    conversation_id: str = Field(..., alias="conversationId")
    message_id: str = Field(..., alias="messageId")
    user_attachments: list[dict] | None = Field(None, alias="userAttachments")
    # TRD §4.5: what was read out of an uploaded file, so a caller (the demo
    # UI, an embedding widget) can show the client what the bot picked up
    # instead of leaving the extraction invisible. Only ever set on the
    # upload endpoint; null everywhere else.
    document: dict | None = Field(None, alias="document")
    # Per-file detail when a turn carried several files (one task split across
    # a brief, a screenshot of the deadline and an enrolment letter is the case
    # this exists for). `document` above stays the turn's COMBINED result, so
    # existing callers are unaffected.
    documents: list[dict] | None = Field(None, alias="documents")
    superseded: bool = Field(
        False,
        alias="superseded",
        description=(
            "True when this message was folded into a later message's reply "
            "instead of getting its own -- same reset-on-activity debounce "
            "WhatsApp already uses (see debounce_service.py). The caller "
            "should not render `response` (it is empty) for this message; "
            "the reply covering it arrives as the response to whichever "
            "message in the same burst is sent last."
        ),
    )
    # A deliberately silent turn (the conversation is escalated/handed over
    # to a human) looked identical, on the wire, to a genuinely broken
    # reply: `response` empty (or the generic "unable to reply" fallback
    # text) either way, with nothing to tell a caller which happened. The
    # streaming endpoint had it worse -- zero token events either way, no
    # fallback text at all -- so a caller (the admin panel's own test chat,
    # reported live) rendered a permanently blank bubble with no way to
    # show "handed over to a human" instead. Additive fields, default
    # False/None, so existing callers reading only `response` are
    # unaffected.
    silent: bool = Field(
        False,
        alias="silent",
        description="True when the conversation is escalated and the bot is deliberately not replying -- not an error.",
    )
    escalation_reason: str | None = Field(
        None,
        alias="escalationReason",
        description="Set alongside silent=true: the reason this conversation was handed over to a human.",
    )

    model_config = {"populate_by_name": True}


async def _silent_escalation_fields(conversation_id: str, full_response: str) -> tuple[bool, str | None]:
    """``(silent, escalation_reason)`` for a turn that produced no reply text.

    A no-op (``False, None``) whenever there IS a real reply -- only a
    genuinely empty turn is worth the extra lookup. Lets a caller tell a
    deliberate hand-over (the conversation is escalated, staying silent by
    design) apart from an actual failure, which looked identical on the
    wire before this existed.
    """
    if full_response:
        return False, None
    event = await escalation_service.is_conversation_escalated(conversation_id)
    if event is not None:
        return True, event.reason
    return False, None


router = APIRouter()


@router.get("/config/{customer_id}", response_model=CustomerConfigResponse)
async def get_widget_config(
    customer_id: str,
    request: Request,
):
    """Get widget configuration for embedding (no auth)."""
    config = await CustomerConfig.find_one(
        CustomerConfig.id == customer_id,
        CustomerConfig.enabled == True,  # noqa: E712
    )
    if config is None:
        raise HTTPException(status_code=404, detail="Widget config not found")
    ensure_widget_domain_allowed(config, request)
    return config


@router.get("/config/{customer_id}/full")
async def get_widget_config_full(
    customer_id: str,
    request: Request,
):
    """Get full widget configuration including theme, welcome message, etc."""
    config = await CustomerConfig.find_one(
        CustomerConfig.id == customer_id,
        CustomerConfig.enabled == True,  # noqa: E712
    )
    if config is None:
        raise HTTPException(status_code=404, detail="Widget config not found")

    ensure_widget_domain_allowed(config, request)

    sub_active = channel_subscription_active(config)
    theme = config.theme or {}
    return {
        "id": config.id,
        "name": config.name,
        "welcome_message": config.welcome_message or "你好！有什么可以帮助你的？",
        "offline_message": (
            config.offline_message
            if sub_active
            else subscription_inactive_message(config)
        ),
        "subscription_active": sub_active,
        "position": config.position,
        "theme": {
            "primaryColor": theme.get("primaryColor", "#3b82f6"),
            "botName": theme.get("botName", config.name),
            "widgetTitle": theme.get("widgetTitle", config.name),
            "launcherIcon": theme.get("launcherIcon", "chat"),
            "launcherText": theme.get("launcherText", ""),
            "showcaseSkillIds": _normalize_id_list(theme.get("showcaseSkillIds")),
        },
        "enabled": config.enabled,
        "pre_chat_fields": config.pre_chat_fields or [],
    }


@router.get("/config/{customer_id}/showcase")
async def get_widget_showcase_config(
    customer_id: str,
    request: Request,
):
    """Get skill showcase config for rendering multi-skill chat panels."""
    config = await CustomerConfig.find_one(
        CustomerConfig.id == customer_id,
        CustomerConfig.enabled == True,  # noqa: E712
    )
    if config is None:
        raise HTTPException(status_code=404, detail="Widget config not found")

    ensure_widget_domain_allowed(config, request)

    theme = config.theme or {}
    showcase_ids = _normalize_id_list(theme.get("showcaseSkillIds"))
    showcase_set = set(showcase_ids)

    allowed_skill_ids = set(_normalize_id_list(config.skill_ids))

    all_skills = await Skill.find(
        Skill.user_id == config.user_id,
        Skill.enabled == True,  # noqa: E712
    ).to_list()

    visible_skills = []
    for skill in all_skills:
        if skill.id not in allowed_skill_ids:
            continue
        if showcase_set and skill.id not in showcase_set:
            continue
        visible_skills.append(skill)

    return {
        "customer_id": config.id,
        "name": config.name,
        "welcome_message": config.welcome_message or "你好！有什么可以帮助你的？",
        "theme": {
            "primaryColor": theme.get("primaryColor", "#3b82f6"),
            "botName": theme.get("botName", config.name),
            "widgetTitle": theme.get("widgetTitle", config.name),
            "launcherIcon": theme.get("launcherIcon", "chat"),
            "launcherText": theme.get("launcherText", ""),
            "showcaseSkillIds": showcase_ids,
        },
        "skills": [
            {
                "id": skill.id,
                "name": skill.name,
                "description": skill.description,
            }
            for skill in visible_skills
        ],
    }


@router.get("/showcases")
async def list_public_showcases():
    """List enabled customer agents that expose at least one showcase skill."""
    configs = await CustomerConfig.find(CustomerConfig.enabled == True).to_list()  # noqa: E712

    showcases: list[dict] = []
    for config in configs:
        theme = config.theme or {}
        showcase_ids = _normalize_id_list(theme.get("showcaseSkillIds"))
        allowed_skill_ids = set(_normalize_id_list(config.skill_ids))

        all_skills = await Skill.find(
            Skill.user_id == config.user_id,
            Skill.enabled == True,  # noqa: E712
        ).to_list()

        visible_skills = []
        for skill in all_skills:
            if skill.id not in allowed_skill_ids:
                continue
            if showcase_ids and skill.id not in showcase_ids:
                continue
            visible_skills.append(skill)

        if not visible_skills:
            continue

        showcases.append(
            {
                "customer_id": config.id,
                "name": config.name,
                "welcome_message": config.welcome_message or "你好！有什么可以帮助你的？",
                "theme": {
                    "primaryColor": theme.get("primaryColor", "#3b82f6"),
                    "botName": theme.get("botName", config.name),
                    "widgetTitle": theme.get("widgetTitle", config.name),
                    "launcherIcon": theme.get("launcherIcon", "chat"),
                    "launcherText": theme.get("launcherText", ""),
                },
                "skill_count": len(visible_skills),
                "skills": [
                    {
                        "id": skill.id,
                        "name": skill.name,
                        "description": skill.description,
                    }
                    for skill in visible_skills[:6]
                ],
            }
        )

    return {"items": showcases}


@router.post("/conversation", response_model=ConversationResponse)
async def create_visitor_conversation(
    request: InitConversationRequest,
    http_request: Request,
):
    """Create a visitor conversation (no auth)."""
    chat_service = ChatService()
    conversation = await chat_service.init_visitor_conversation(
        visitor_id=request.visitor_id,
        title=request.title,
        ai_config_id=request.ai_config_id,
        contact_info=request.contact_info,
        client_ip=extract_client_ip(http_request),
    )
    return conversation


async def _record_upload_reply(ctx, reply: str) -> None:
    """Persist a reply the upload path composed itself.

    §4.5's unsupported-type message never reaches ``process_message`` (there
    is nothing for the funnel to do with an unreadable file), so it would
    otherwise be returned to the client and vanish -- absent from the
    conversation history the Admin Panel and the rolling summary both read.
    """
    from app.bot.reply_persist import persist_assistant_reply

    try:
        await persist_assistant_reply(ctx.conversation, reply, ai_config=ctx.ai_config)
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("could not persist upload reply: {}", exc)


def _document_detail(item) -> dict:
    """One file's reading, for the API response (the demo UI, an embedding
    widget). Per-file rather than aggregate-only because a five-file paste's
    interesting question is always *which* file something came from."""
    return {
        "document_id": item.document_id,
        "filename": item.filename,
        "text_chars": item.text_chars,
        "unsupported": item.unsupported,
        "read": item.read_ok,
        "reason": item.reason or None,
        "accepted": item.merge.accepted,
        "rejected": item.merge.rejected,
        "extracted": {key: value.value for key, value in item.extraction.values.items()},
    }


@router.post("/{customer_id}/upload", response_model=WidgetChatResponse)
async def widget_upload_attachment(
    customer_id: str,
    http_request: Request,
    # A repeated `file` form field, so one file and five arrive through the
    # same parameter and every existing single-file caller is unchanged.
    # `files` is accepted as an alias for clients that name the field that way.
    file: list[UploadFile] | None = File(None),
    files: list[UploadFile] | None = File(None),
    conversation_id: str | None = Form(None, alias="conversationId"),
    visitor_token: str | None = Form(None, alias="visitorToken"),
    skill_id: str | None = Form(None, alias="skillId"),
    content: str | None = Form(None),
):
    """Upload one or more images/files from the widget and get one AI reply.

    TRD §4.5: every file is read, its sales fields extracted and merged into
    the conversation BEFORE the reply pipeline runs, so the funnel's own
    S1/S2 gates simply find fewer gaps and ask only for what is missing.

    Several files are ONE turn, not several: a client routinely splits a single
    enquiry across a brief, a screenshot of the deadline and an enrolment
    letter, so they are read together, merged in upload order, and answered
    with one message.
    """
    incoming = [
        item
        for item in list(file or []) + list(files or [])
        if item is not None and (item.filename or "").strip()
    ]
    if not incoming:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="No file uploaded",
        )

    uploads: list[document_intake_service.UploadedFile] = []
    attachments: list[dict] = []
    for item in incoming:
        raw_bytes = await item.read()
        await item.seek(0)
        # Stored once here; `process_uploads` reuses this record rather than
        # writing the same bytes a second time under a different name.
        attachment = await save_chat_attachment(item)
        attachments.append(attachment)
        uploads.append(
            document_intake_service.UploadedFile(
                data=raw_bytes,
                filename=attachment["name"],
                mime_type=attachment["mime"],
                storage=attachment,
            )
        )

    display = (content or "").strip() or ", ".join(a["name"] for a in attachments)
    try:
        ctx = await prepare_widget_chat(
            customer_id,
            display,
            conversation_id,
            http_request,
            visitor_token=visitor_token,
            extra_data={"attachments": attachments},
        )

        # ── §4.5 File & Image Reading ───────────────────────────────────
        # Gated on the product's own feature flag. A turn whose files are ALL
        # unsupported is answered here with §4.5's configurable message and
        # never reaches the reply pipeline -- there is nothing for the funnel
        # to do with a .zip, and running a turn on it would produce an
        # improvised reply about a file the bot cannot read. A mixed batch is
        # processed for whatever IS readable and says which file it skipped.
        upload_outcome = None
        if getattr(ctx.customer, "feature_file_reading_enabled", False):
            upload_outcome = await document_intake_service.process_uploads(
                conversation=ctx.conversation,
                customer_config=ctx.customer,
                ai_config=ctx.ai_config,
                uploads=uploads,
            )
            if upload_outcome.unsupported:
                await _record_upload_reply(ctx, upload_outcome.reply)
                return WidgetChatResponse(
                    response=upload_outcome.reply,
                    conversation_id=ctx.conversation.id,
                    message_id=ctx.user_message.id,
                    user_attachments=attachments,
                    documents=[
                        _document_detail(item) for item in upload_outcome.files
                    ] or None,
                )
            if upload_outcome.multi_project:
                # The files describe DIFFERENT pieces of work, so nothing was
                # merged: merging would price one project against the other's
                # deadline. Ask which one and hold the candidates -- the pick
                # is resolved by `support_pipeline.route_message` on the next
                # turn, which then merges that project's fields and carries on
                # with the ordinary funnel. The funnel is not run now: "which
                # of these two?" has to be the whole reply.
                ctx.conversation.pending_document_projects = [
                    group.as_dict() for group in upload_outcome.projects
                ]
                ctx.conversation.document_project_reasks = 0
                await ctx.conversation.save()
                await _record_upload_reply(ctx, upload_outcome.reply)
                return WidgetChatResponse(
                    response=upload_outcome.reply,
                    conversation_id=ctx.conversation.id,
                    message_id=ctx.user_message.id,
                    user_attachments=attachments,
                    document={
                        "document_id": upload_outcome.document_id,
                        "file_count": len(upload_outcome.files),
                        "text_chars": upload_outcome.text_chars,
                        "multi_project": True,
                        "projects": [
                            group.label for group in upload_outcome.projects
                        ],
                    },
                    documents=[
                        _document_detail(item) for item in upload_outcome.files
                    ] or None,
                )
            # Prefixed onto whatever the funnel says next, so the client gets
            # the acknowledgement and the next question in one message.
            ctx.conversation.pending_document_notice = upload_outcome.notice or None
            await ctx.conversation.save()

        from app.bot.engine import process_message

        skill_ids_override = await _resolve_skill_override_ids(
            user_id=ctx.customer.user_id,
            skill_id=skill_id,
        )

        full_response = ""
        async for token in process_message(
            ctx.conversation,
            ctx.user_message,
            ctx.ai_config,
            customer_config=ctx.customer,
            skill_ids_override=skill_ids_override,
            # §4.5: route on what the FILE said, not on its filename. The
            # message row still stores the filename (that is what the client
            # sees in their transcript); only this turn's routing uses the
            # restatement, exactly as the debounce fragment-folding path
            # already does.
            effective_text=(
                upload_outcome.routing_text
                if upload_outcome is not None and upload_outcome.routing_text
                else None
            ),
        ):
            full_response += token

        # This endpoint used to skip persistence entirely here (unlike the
        # sibling /chat endpoint, which always calls this) -- the reply the
        # client saw was returned in the HTTP response but never written to
        # the messages collection, so it was invisible to every later turn's
        # own history load. A live transcript showed the exact symptom: the
        # client answered the upload-turn's own question next ("abdul
        # moiz"), and with no assistant turn in history to make sense of it,
        # the model treated it as a non-sequitur and replied with a blank
        # greeting -- total context loss for the rest of the conversation.
        from app.bot.reply_persist import ensure_assistant_reply_persisted

        assistant_msg = await ensure_assistant_reply_persisted(
            ctx.conversation, ctx.user_message, full_response, ctx.ai_config,
        )
        if assistant_msg is None:
            assistant_msg = await resolve_assistant_message(ctx.conversation.id)

        silent, escalation_reason = await _silent_escalation_fields(ctx.conversation.id, full_response)
        return WidgetChatResponse(
            response=full_response or "Sorry, I'm unable to reply right now. Please try again shortly.",
            conversation_id=ctx.conversation.id,
            message_id=assistant_msg.id if assistant_msg else ctx.user_message.id,
            silent=silent,
            escalation_reason=escalation_reason,
            user_attachments=attachments,
            document=(
                {
                    "document_id": upload_outcome.document_id,
                    "file_count": len(upload_outcome.files),
                    "text_chars": upload_outcome.text_chars,
                    "accepted": upload_outcome.merge.accepted,
                    "rejected": upload_outcome.merge.rejected,
                    "extracted": {
                        key: item.value
                        for key, item in upload_outcome.extraction.values.items()
                    },
                }
                if upload_outcome is not None and upload_outcome.handled
                else None
            ),
            documents=(
                [_document_detail(item) for item in upload_outcome.files] or None
                if upload_outcome is not None and upload_outcome.handled
                else None
            ),
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Widget upload error: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"Upload failed: {str(e)}",
        ) from e


@router.post("/{customer_id}/chat", response_model=WidgetChatResponse)
async def widget_chat(
    customer_id: str,
    body: WidgetChatRequest,
    http_request: Request,
):
    """Send a message from widget and get AI reply (no auth, non-streaming fallback)."""
    try:
        ctx = await prepare_widget_chat(
            customer_id,
            body.message,
            body.conversation_id,
            http_request,
            visitor_token=body.visitor_token,
        )

        # `B2`: record the app-authenticated identity before routing, so
        # `support_pipeline` resolves new-vs-recurring from the login rather
        # than from the phone number (and never asks "have you ordered
        # before?" of someone who is signed in). Set once and never
        # overwritten by a later turn that omits it.
        if body.authenticated_client_id and not ctx.conversation.authenticated_client_id:
            ctx.conversation.authenticated_client_id = body.authenticated_client_id
            await ctx.conversation.save()

        # ── Reset-on-activity debounce (same mechanism/window as
        # whatsapp_channel_service.py -- see debounce_service.py) ──────────
        # A real person often types a thought across several quick messages
        # ("I want" ... "to order pizza") instead of one complete one. The
        # message is already persisted above regardless of outcome; only the
        # call backing the *last* message of a burst -- observed after a
        # full quiet window with nothing newer -- actually generates a
        # reply. Earlier calls in the same burst return immediately with
        # `superseded=True` and no reply text; the caller should not render
        # anything for them.
        # A continuation fragment ("to do an assignment") often still reads
        # as incomplete in isolation even though it *finishes* the client's
        # actual thought together with the message(s) just before it ("hi i
        # want") -- combine with those first so completeness is judged on
        # the whole thought, not each half separately (see
        # debounce_service.combine_recent_fragments's own docstring).
        preceding_messages = (
            await Message.find(
                Message.conversation_id == ctx.conversation.id, Message.role == "USER"
            )
            .sort(-Message.created_at)
            .skip(1)
            .limit(5)
            .to_list()
        )
        completeness_text = debounce_service.combine_recent_fragments(
            body.message, [m.content or "" for m in preceding_messages]
        )
        window = debounce_service.effective_debounce_window(
            ctx.customer.debounce_window_seconds, completeness_text
        )
        proceed = await debounce_service.should_process(ctx.conversation.id, window)
        if not proceed:
            return WidgetChatResponse(
                response="",
                conversation_id=ctx.conversation.id,
                message_id=ctx.user_message.id,
                superseded=True,
            )

        from app.bot.engine import process_message
        from app.bot.reply_persist import ensure_assistant_reply_persisted

        skill_ids_override = await _resolve_skill_override_ids(
            user_id=ctx.customer.user_id,
            skill_id=body.skill_id,
        )

        # Reload conversation/latest message: more fragments may have landed
        # (and been persisted by their own request) while this call was
        # asleep in the debounce wait above.
        conversation = await Conversation.get(ctx.conversation.id) or ctx.conversation
        latest_user_message = (
            await _latest_user_message(ctx.conversation.id) or ctx.user_message
        )

        # Fold immediately-preceding still-incomplete fragments into this
        # turn's EFFECTIVE text, recomputed against the post-wait state --
        # exactly what the WhatsApp path already does. Without this, when a
        # held fragment was superseded by a short follow-up, routing ran on
        # the follow-up ALONE: a live transcript's "no i need discount" (held
        # as incomplete) followed by "?" was processed as just "?" -- the
        # deterministic pipeline never saw the discount objection and the
        # turn fell to a generic LLM reply mid-negotiation.
        preceding_after_wait = (
            await Message.find(
                Message.conversation_id == ctx.conversation.id, Message.role == "USER"
            )
            .sort(-Message.created_at, -Message.id)
            .skip(1)
            .limit(5)
            .to_list()
        )
        combined_text, folded_ids = debounce_service.combine_recent_fragments_with_ids(
            latest_user_message.content or "",
            [(m.id, m.content or "") for m in preceding_after_wait],
        )

        full_response = ""
        async for token in process_message(
            conversation,
            latest_user_message,
            ctx.ai_config,
            customer_config=ctx.customer,
            skill_ids_override=skill_ids_override,
            effective_text=combined_text if folded_ids else None,
            folded_message_ids=folded_ids or None,
        ):
            full_response += token

        # Adaptive human-like typing delay (Sales & Support Agent Script's
        # "adaptive response speed" -- matches the client's own recent
        # messaging pace, same mechanism whatsapp_channel_service.py already
        # uses) so the widget/Streamlit demo doesn't respond instantly
        # regardless of how quickly or slowly the client is typing.
        recent_client_messages = await _recent_client_messages(ctx.conversation.id)
        await asyncio.sleep(mimicry_service.compute_typing_delay(recent_client_messages))

        assistant_msg = await ensure_assistant_reply_persisted(
            conversation,
            latest_user_message,
            full_response,
            ctx.ai_config,
        )
        if assistant_msg is None:
            assistant_msg = await resolve_assistant_message(ctx.conversation.id)

        silent, escalation_reason = await _silent_escalation_fields(ctx.conversation.id, full_response)
        return WidgetChatResponse(
            response=full_response or "Sorry, I'm unable to reply right now. Please try again shortly.",
            conversation_id=ctx.conversation.id,
            message_id=assistant_msg.id if assistant_msg else latest_user_message.id,
            silent=silent,
            escalation_reason=escalation_reason,
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Widget chat error: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"AI processing error: {str(e)}",
        ) from e


@router.post("/{customer_id}/chat/stream")
async def widget_chat_stream(
    customer_id: str,
    body: WidgetChatRequest,
    http_request: Request,
):
    """Stream AI reply as Server-Sent Events (no auth)."""

    async def event_generator():
        from app.bot.engine import process_message
        from app.bot.reply_persist import ensure_assistant_reply_persisted

        try:
            ctx = await prepare_widget_chat(
                customer_id,
                body.message,
                body.conversation_id,
                http_request,
                visitor_token=body.visitor_token,
            )
            skill_ids_override = await _resolve_skill_override_ids(
                user_id=ctx.customer.user_id,
                skill_id=body.skill_id,
            )
            full_response = ""
            async for token in process_message(
                ctx.conversation,
                ctx.user_message,
                ctx.ai_config,
                customer_config=ctx.customer,
                skill_ids_override=skill_ids_override,
            ):
                full_response += token
                yield sse_line("token", {"content": token})

            assistant_msg = await ensure_assistant_reply_persisted(
                ctx.conversation,
                ctx.user_message,
                full_response,
                ctx.ai_config,
            )
            if assistant_msg is None:
                assistant_msg = await resolve_assistant_message(ctx.conversation.id)

            # A conversation the bot deliberately stays silent on (escalated
            # to a human) streams ZERO token events, same as a genuinely
            # broken turn -- there was no way for a client to tell them
            # apart on the wire. Additive fields on the existing `done`
            # event so current consumers reading only `content` are
            # unaffected; a client that wants to render "handed over to a
            # human" instead of a blank bubble can check `silent`.
            silent, escalation_reason = await _silent_escalation_fields(ctx.conversation.id, full_response)
            yield sse_line(
                "done",
                {
                    "content": full_response,
                    "conversationId": ctx.conversation.id,
                    "messageId": assistant_msg.id
                    if assistant_msg
                    else ctx.user_message.id,
                    "silent": silent,
                    "escalationReason": escalation_reason,
                },
            )
        except HTTPException as e:
            yield sse_line("error", {"message": e.detail})
        except BaseException as e:
            logger.error(f"Widget stream error: {e}", exc_info=True)
            yield sse_line("error", {"message": str(e)})

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get(
    "/{customer_id}/conversation/{conversation_id}",
    response_model=ConversationResponse,
)
async def get_widget_conversation(
    customer_id: str,
    conversation_id: str,
    request: Request,
    visitor_token: str | None = None,
):
    """Load widget conversation history (no auth)."""
    customer = await CustomerConfig.find_one(
        CustomerConfig.id == customer_id,
        CustomerConfig.enabled == True,  # noqa: E712
    )
    if customer is None:
        raise HTTPException(status_code=404, detail="Customer not found or disabled")

    ensure_widget_domain_allowed(customer, request)

    conversation = await Conversation.find_one(
        Conversation.id == conversation_id,
        Conversation.status == "ACTIVE",
    )
    if conversation is None:
        raise HTTPException(status_code=404, detail="Conversation not found")

    if not _conversation_belongs_to_customer(
        conversation, customer_id, customer, visitor_token
    ):
        raise HTTPException(status_code=403, detail="Conversation access denied")

    return ConversationResponse.model_validate(conversation)


@router.get("/{customer_id}/conversations")
async def list_widget_conversations(
    customer_id: str,
    request: Request,
    limit: int = 50,
    _auth: None = Depends(verify_engine_room_api_key),
):
    """Operator/demo console listing of this product's conversations.

    **Deliberately NOT a visitor-facing route** even though it lives under
    ``/api/widget`` with the rest of the demo endpoints: it returns EVERY
    client's conversations (phone numbers, quoted prices, order IDs), so it
    is gated behind the shared Engine Room API key (``Authorization: Bearer
    <ENGINE_ROOM_API_KEY>``) exactly like ``/api/bot/*``, rather than the
    unauthenticated visitor-token scoping the sibling routes use. Powers the
    demo UI's conversation sidebar; without the key it 401s.
    """
    customer = await CustomerConfig.find_one(
        CustomerConfig.id == customer_id,
        CustomerConfig.enabled == True,  # noqa: E712
    )
    if customer is None:
        raise HTTPException(status_code=404, detail="Customer not found or disabled")

    # ACTIVE only: a closed conversation can't be resumed by the widget
    # (``_can_resume_widget_conversation``), so listing one just offers a row
    # that silently forks a new conversation when you click it.
    conversations = (
        await Conversation.find(
            Conversation.product_id == customer_id,
            Conversation.status == "ACTIVE",
        )
        .sort(-Conversation.updated_at)
        .limit(max(1, min(limit, 500)))
        .to_list()
    )

    # One aggregation for every conversation's message count -- a per-row
    # count() would be one Atlas round trip each (50+ per page load).
    counts: dict[str, int] = {}
    conv_ids = [c.id for c in conversations]
    if conv_ids:
        pipeline = [
            {"$match": {"conversation_id": {"$in": conv_ids}, "role": {"$in": ["USER", "ASSISTANT"]}}},
            {"$group": {"_id": "$conversation_id", "n": {"$sum": 1}}},
        ]
        async for row in Message.aggregate(pipeline):
            counts[row["_id"]] = row["n"]

    def _utc_iso(value: datetime | None) -> str | None:
        """Timestamps come back from Mongo as NAIVE UTC (the Motor client
        isn't tz_aware), so a plain ``.isoformat()`` produced a string with no
        offset and every UI rendered UTC as if it were local time. Stamp the
        UTC offset explicitly so the client can convert."""
        if value is None:
            return None
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.isoformat()

    out = []
    for c in conversations:
        message_count = counts.get(c.id, 0)
        price = None
        try:
            price = negotiation_service.effective_total(c)
        except Exception:
            price = None
        # "awaiting_payment" must mean a payment link is genuinely outstanding,
        # NOT merely that the payment stage was entered. Keyed on the stored
        # link rather than on payment_method, which is set the moment a
        # gateway is resolved -- treating that as awaiting payment made the
        # demo UI offer a "check for payment" affordance before any link
        # existed. (Historically payment_method also carried a "pending"
        # sentinel while the bot ASKED which gateway to use; DSS Script S5
        # removed that question, but the link-based check is correct either
        # way and needs no update if a sentinel ever returns.)
        payment_status = None
        if getattr(c, "payment_confirmed_at", None):
            payment_status = "payment_succeeded"
        elif getattr(c, "payment_link", None):
            payment_status = "awaiting_payment"
        out.append(
            {
                "id": c.id,
                "client_id": c.client_id,
                "status": c.status,
                "message_count": message_count,
                "updated_at": _utc_iso(c.last_activity_at or c.updated_at or c.created_at),
                "negotiation_stage": getattr(c, "negotiation_stage", None),
                "price": price,
                "payment_method": c.payment_method,
                "payment_status": payment_status,
                "order_id": c.order_id,
                # DSS Script S1/S2/S3 state, so the demo sidebar can show
                # what the bot actually has on file rather than only the
                # price. Read-only mirrors of stored fields -- nothing here
                # is computed or guessed.
                "client_type": getattr(c, "client_type", None),
                "client_name": c.client_name,
                "client_university": getattr(c, "client_university", None),
                "client_degree": getattr(c, "client_degree", None),
                "client_region": getattr(c, "client_region", None),
                "order_type": getattr(c, "order_type", None),
                "payment_plan": getattr(c, "payment_plan", None),
                # S11: a schedule has been PROPOSED and is awaiting the
                # client's confirmation -- nothing is in the CRM yet. Worth
                # surfacing separately from an agreed plan, because the demo
                # otherwise shows no difference between "we offered dates"
                # and "the client accepted them".
                "instalment_proposed": bool(
                    getattr(c, "pending_instalment_schedule", None)
                ),
                "vat_amount": getattr(c, "vat_amount", None),
                "transaction_fee_amount": getattr(c, "transaction_fee_amount", None),
                "gross_amount": getattr(c, "gross_amount", None),
            }
        )
    return {"conversations": out}


@router.get("/{customer_id}/support-clients")
async def list_support_clients(
    customer_id: str,
    limit: int = 50,
    refresh: bool = True,
    _auth: None = Depends(verify_engine_room_api_key),
):
    """Clients of this product who have a created order — support mode's roster.

    Support Bot Script §2 defaults to support mode when the client *has an
    existing active order*, and §3 refuses to answer any support query before
    identifying which order it is about — so support mode can only be
    exercised against a client Engine Room actually knows. This powers the
    demo UI's client picker, which previously offered two hardcoded fixtures
    that existed in no CRM (see ``services/support_client_directory.py``).

    **Operator-level data** (every client's name, phone and orders), so it is
    gated behind the shared Engine Room API key exactly like the sibling
    ``/conversations`` route, not the unauthenticated visitor-token scoping
    the client-facing widget routes use.

    ``refresh=false`` skips the per-client Engine Room round trips and answers
    from the local snapshot alone.
    """
    customer = await CustomerConfig.find_one(
        CustomerConfig.id == customer_id,
        CustomerConfig.enabled == True,  # noqa: E712
    )
    if customer is None:
        raise HTTPException(status_code=404, detail="Customer not found or disabled")

    clients = await support_client_directory.list_support_clients(
        product_id=customer_id,
        # Scoped to this product's Engine Room bot, same as every other
        # outbound call — an unlinked product simply reads tenant-wide.
        crm_client=CrmClient.for_config(customer),
        limit=limit,
        refresh=refresh,
    )
    return {"clients": clients}


@router.get("/{customer_id}/conversation/{conversation_id}/messages")
async def get_widget_conversation_messages(
    customer_id: str,
    conversation_id: str,
    request: Request,
    visitor_token: str | None = None,
    after: str | None = None,
):
    """Return a widget conversation's messages in chronological order
    (no auth, visitor-token scoped like ``get_widget_conversation``).

    Exists so a request/response widget/demo UI can *poll* for messages it
    didn't get as a direct chat reply -- specifically the proactive payment
    confirmation the bot creates when Engine Room calls
    ``POST /api/bot/payment/confirmed`` (that message is persisted here but,
    unlike WhatsApp, can't be pushed to a widget with no live channel). Pass
    ``after`` (an ISO timestamp) to get only messages newer than it.
    """
    customer = await CustomerConfig.find_one(
        CustomerConfig.id == customer_id,
        CustomerConfig.enabled == True,  # noqa: E712
    )
    if customer is None:
        raise HTTPException(status_code=404, detail="Customer not found or disabled")

    ensure_widget_domain_allowed(customer, request)

    conversation = await Conversation.find_one(
        Conversation.id == conversation_id,
        Conversation.status == "ACTIVE",
    )
    if conversation is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    if not _conversation_belongs_to_customer(
        conversation, customer_id, customer, visitor_token
    ):
        raise HTTPException(status_code=403, detail="Conversation access denied")

    query = Message.find(Message.conversation_id == conversation_id)
    messages = await query.sort(+Message.created_at).to_list()

    after_dt = None
    if after:
        try:
            after_dt = datetime.fromisoformat(after)
        except ValueError:
            after_dt = None

    out = []
    for m in messages:
        if m.role in ("SYSTEM", "TOOL"):
            continue
        if after_dt is not None and m.created_at is not None and m.created_at <= after_dt:
            continue
        # Prefer the client-language rendering when one was stored (Phase 3),
        # else the English backend content.
        content = (m.extra_data or {}).get("client_content") if m.extra_data else None
        out.append(
            {
                "role": "user" if m.role == "USER" else "assistant",
                "content": content or m.content,
                "created_at": m.created_at.isoformat() if m.created_at else None,
            }
        )
    return {"messages": out}


@router.get("/{customer_id}/speech/config", response_model=SpeechConfigResponse)
async def widget_speech_config(
    customer_id: str,
    request: Request,
) -> SpeechConfigResponse:
    """STT config for widget chat (no auth)."""
    customer = await CustomerConfig.find_one(
        CustomerConfig.id == customer_id,
        CustomerConfig.enabled == True,  # noqa: E712
    )
    if customer is None:
        raise HTTPException(status_code=404, detail="Customer not found or disabled")
    ensure_widget_domain_allowed(customer, request)
    return SpeechConfigResponse(**STTService().get_public_config())


@router.post("/{customer_id}/speech/transcribe", response_model=TranscribeResponse)
async def widget_transcribe_audio(
    customer_id: str,
    request: Request,
    file: UploadFile = File(...),
) -> TranscribeResponse:
    """Upload audio from widget and return transcribed text."""
    customer = await CustomerConfig.find_one(
        CustomerConfig.id == customer_id,
        CustomerConfig.enabled == True,  # noqa: E712
    )
    if customer is None:
        raise HTTPException(status_code=404, detail="Customer not found or disabled")
    ensure_widget_domain_allowed(customer, request)

    data = await file.read()
    try:
        text, provider = await STTService().transcribe(
            data,
            filename=file.filename or "audio.webm",
            content_type=file.content_type,
        )
    except STTError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        ) from e
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"语音识别失败: {e}",
        ) from e

    if not text:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="未识别到语音内容，请重试",
        )
    return TranscribeResponse(text=text, provider=provider)


@router.get("/online-agents")
async def list_online_agents():
    """List currently online agents (simple stub)."""
    from app.customer.manager import customer_manager
    return {
        "agents": customer_manager.get_online_agents(),
        "count": customer_manager.get_online_count(),
    }
