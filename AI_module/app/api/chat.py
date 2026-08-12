"""Chat API router."""

import csv
import io
import json

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, Response, UploadFile, status

from app.middleware.auth import get_current_user, has_global_scope
from app.mongo.documents.conversation import Conversation
from app.mongo.documents.conversation_summary import ConversationSummary
from app.mongo.documents.customer import CustomerConfig
from app.mongo.documents.message import Message
from app.mongo.documents.user import User
from app.schemas.chat import (
    ConversationList,
    ConversationMemoryResponse,
    ConversationResponse,
    ConversationStatsResponse,
    ConversationSummaryResponse,
    CreateConversationRequest,
    InitConversationRequest,
    MessageCreate,
    MessageResponse,
)
from app.services import memory_service
from app.services.chat_service import ChatService
from app.utils.chat_upload import save_chat_attachment
from app.utils.request import extract_client_ip

router = APIRouter()


@router.post("/upload", response_model=MessageResponse)
async def upload_chat_attachment(
    conversation_id: str = Form(...),
    file: UploadFile = File(...),
    content: str | None = Form(None),
    role: str = Form("user"),
    extra_data_raw: str | None = Form(None, alias="extraData"),
    current_user: User = Depends(get_current_user),
):
    """Upload an image or file and send it as a user message."""
    if role not in {"user", "assistant", "system"}:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Invalid role",
        )

    parsed_extra_data: dict | None = None
    if extra_data_raw and extra_data_raw.strip():
        try:
            parsed_extra_data = json.loads(extra_data_raw)
        except json.JSONDecodeError as e:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Invalid extraData JSON: {e.msg}",
            ) from e
        if not isinstance(parsed_extra_data, dict):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="extraData must be a JSON object",
            )

    attachment = await save_chat_attachment(file)
    display = (content or "").strip() or attachment["name"]
    chat_service = ChatService()
    extra_data = dict(parsed_extra_data or {})
    attachments = list(extra_data.get("attachments") or [])
    attachments.append(attachment)
    extra_data["attachments"] = attachments

    try:
        return await chat_service.send_message(
            conversation_id=conversation_id,
            content=display,
            role=role,
            user=current_user,
            extra_data=extra_data,
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to send attachment: {e}",
        ) from e


@router.post("/send", response_model=MessageResponse)
async def send_message(
    request: MessageCreate,
    current_user: User | None = Depends(get_current_user),
):
    """Send a message and get AI response."""
    chat_service = ChatService()
    try:
        result = await chat_service.send_message(
            conversation_id=request.conversation_id,
            content=request.content,
            role=request.role,
            user=current_user,
            extra_data=request.extra_data,
        )
        return result
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to send message: {e}",
        )


@router.get("/conversations", response_model=ConversationList)
async def list_conversations(
    skip: int = 0,
    limit: int = 50,
    status_filter: str | None = None,
    search: str | None = None,
    customer_id: str | None = None,
    current_user: User = Depends(get_current_user),
):
    """List conversations (admin sees all, agent sees own)."""
    chat_service = ChatService()
    user_id = None if await has_global_scope(current_user) else current_user.id
    conversations, total = await chat_service.list_conversations(
        user_id=user_id,
        skip=skip,
        limit=limit,
        status=status_filter,
        search=search,
        customer_id=customer_id,
    )
    return ConversationList(items=conversations, total=total)


@router.get("/conversations/stats", response_model=ConversationStatsResponse)
async def get_conversation_stats(
    current_user: User = Depends(get_current_user),
):
    """Get aggregate conversation stats for admin/agent scope."""
    chat_service = ChatService()
    user_id = None if await has_global_scope(current_user) else current_user.id
    stats = await chat_service.get_conversation_stats(user_id=user_id)
    return ConversationStatsResponse(**stats)


@router.post("/conversations", response_model=ConversationResponse, status_code=status.HTTP_201_CREATED)
async def create_conversation(
    request: CreateConversationRequest,
    current_user: User = Depends(get_current_user),
):
    """Create a new conversation."""
    chat_service = ChatService()
    conversation = await chat_service.create_conversation(
        user_id=current_user.id,
        title=request.title,
        ai_config_id=request.ai_config_id,
        visitor_id=request.visitor_id,
        customer_id=request.customer_id,
    )
    return conversation


@router.get("/conversations/{conversation_id}", response_model=ConversationResponse)
async def get_conversation(
    conversation_id: str,
    current_user: User = Depends(get_current_user),
):
    """Get conversation with messages."""
    chat_service = ChatService()
    user_id = None if await has_global_scope(current_user) else current_user.id
    conversation = await chat_service.get_conversation(
        conversation_id=conversation_id,
        user_id=user_id,
    )
    if conversation is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found",
        )
    return conversation


async def _get_conversation_for_user(
    conversation_id: str, current_user: User
) -> Conversation:
    user_id = None if await has_global_scope(current_user) else current_user.id
    criteria = [Conversation.id == conversation_id]
    if user_id:
        criteria.append(Conversation.user_id == user_id)
    conversation = await Conversation.find_one(*criteria)
    if conversation is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found",
        )
    return conversation


@router.get(
    "/conversations/{conversation_id}/summary",
    response_model=ConversationSummaryResponse,
)
async def get_conversation_summary(
    conversation_id: str,
    current_user: User = Depends(get_current_user),
):
    """TRD §5.1 ``GET /api/v1/conversation/{client_id}/summary`` -- the
    rolling summary Phase 3's ``memory_service`` maintains, exposed as its
    own endpoint (previously only used internally to build the LLM prompt).
    """
    await _get_conversation_for_user(conversation_id, current_user)
    summary = await ConversationSummary.find_one(
        ConversationSummary.conversation_id == conversation_id
    )
    if summary is None:
        return ConversationSummaryResponse(conversation_id=conversation_id)
    return ConversationSummaryResponse(
        conversation_id=conversation_id,
        summary=summary.summary,
        covers_message_count=summary.covers_message_count,
        generated_at=summary.generated_at,
    )


@router.get(
    "/conversations/{conversation_id}/memory",
    response_model=ConversationMemoryResponse,
)
async def get_conversation_memory(
    conversation_id: str,
    current_user: User = Depends(get_current_user),
):
    """TRD §5.1 ``GET /api/v1/memory/{client_id}`` -- conversation memory
    state: how many raw messages are in play, whether a rolling summary
    exists, and whether the session has timed out per
    ``CustomerConfig.session_timeout_hours``.
    """
    conversation = await _get_conversation_for_user(conversation_id, current_user)

    memory_window_n = 200
    session_timeout_hours = 24
    if conversation.product_id:
        customer_config = await CustomerConfig.get(conversation.product_id)
        if customer_config is not None:
            memory_window_n = customer_config.memory_window_n
            session_timeout_hours = customer_config.session_timeout_hours

    total_message_count = await Message.find(
        Message.conversation_id == conversation_id
    ).count()

    has_summary = (
        await ConversationSummary.find_one(
            ConversationSummary.conversation_id == conversation_id
        )
        is not None
    )

    session_expired = memory_service.is_session_expired(
        conversation, session_timeout_hours=session_timeout_hours
    )

    return ConversationMemoryResponse(
        conversation_id=conversation_id,
        memory_window_n=memory_window_n,
        recent_message_count=min(total_message_count, memory_window_n),
        total_message_count=total_message_count,
        has_summary=has_summary,
        session_timeout_hours=session_timeout_hours,
        session_expired=session_expired,
        last_seen_at=conversation.last_activity_at,
    )


@router.get("/conversations/{conversation_id}/export")
async def export_conversation(
    conversation_id: str,
    format: str = "csv",
    current_user: User = Depends(get_current_user),
):
    """Admin Panel conversation export (TRD §4.2.3 "Full history available --
    Always available for Admin Panel review and export"). ``format=csv``
    (default) returns a downloadable transcript of every message; ``format=json``
    returns the same conversation+messages payload as ``GET
    /conversations/{conversation_id}`` with a download-triggering
    ``Content-Disposition`` header instead of an inline JSON body.
    """
    if format not in ("csv", "json"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="format must be 'csv' or 'json'",
        )
    filename = f"conversation_{conversation_id}.{format}"

    if format == "json":
        chat_service = ChatService()
        user_id = None if await has_global_scope(current_user) else current_user.id
        payload = await chat_service.get_conversation(
            conversation_id=conversation_id, user_id=user_id
        )
        if payload is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Conversation not found",
            )
        return Response(
            content=payload.model_dump_json(),
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    await _get_conversation_for_user(conversation_id, current_user)  # ownership/existence check
    messages = (
        await Message.find(Message.conversation_id == conversation_id)
        .sort(+Message.created_at, +Message.id)
        .to_list()
    )
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        ["created_at", "sender", "role", "message_type", "language", "content", "content_english"]
    )
    for m in messages:
        writer.writerow(
            [
                m.created_at.isoformat(),
                getattr(m, "sender", None) or m.role,
                m.role,
                getattr(m, "message_type", None) or "",
                getattr(m, "language", None) or "",
                m.content,
                getattr(m, "content_english", None) or "",
            ]
        )
    return Response(
        content=buffer.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/conversations/{conversation_id}/close")
async def close_conversation(
    conversation_id: str,
    current_user: User = Depends(get_current_user),
):
    """Close a conversation."""
    chat_service = ChatService()
    user_id = None if await has_global_scope(current_user) else current_user.id
    success = await chat_service.close_conversation(
        conversation_id=conversation_id,
        user_id=user_id,
    )
    if not success:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found",
        )
    return {"status": "closed"}


@router.post("/conversations/init", response_model=ConversationResponse)
async def init_conversation(
    request: InitConversationRequest,
    http_request: Request,
):
    """Initialize a visitor conversation (no auth required)."""
    chat_service = ChatService()
    conversation = await chat_service.init_visitor_conversation(
        visitor_id=request.visitor_id,
        title=request.title,
        ai_config_id=request.ai_config_id,
        contact_info=request.contact_info,
        client_ip=extract_client_ip(http_request),
    )
    return conversation
