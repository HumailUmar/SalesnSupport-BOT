"""Chat service - business logic for conversations and messages."""

import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException, status

from app.core.event_bus import event_bus
from app.mongo.documents.conversation import Conversation
from app.mongo.documents.message import Message
from app.mongo.documents.user import User
from app.schemas.chat import (
    ConversationResponse,
    MessageResponse,
    ModelCapabilitiesResponse,
)
from app.services.model_capabilities import model_capabilities
from app.utils.outbound_assets import enrich_message_extra_data


class ChatService:
    """Handles chat business logic.

    Mongo cutover note: no session object is held anymore -- Beanie documents
    talk to the database directly. Kept as a class (rather than flattening to
    module functions) only because every API router already does
    ``ChatService(db)``/``chat_service.method(...)``; the constructor is now a
    no-op placeholder so those call sites don't all need to change shape too.
    """

    def __init__(self, db: Any = None) -> None:
        # `db` accepted-and-ignored for call-site compatibility during the
        # cutover; remove once every caller stops passing one.
        pass

    async def init_visitor_conversation(
        self,
        visitor_id: str | None = None,
        title: str | None = None,
        ai_config_id: str | None = None,
        contact_info: str | None = None,
        client_ip: str | None = None,
    ) -> ConversationResponse:
        """Initialize a conversation for a visitor (no auth)."""
        conversation = Conversation(
            id=str(uuid.uuid4()),
            client_id=visitor_id or f"visitor_{uuid.uuid4().hex[:8]}",
            ai_config_id=ai_config_id,
            title=title or "Visitor Chat",
            contact_info=contact_info,
            client_ip=client_ip,
            status="ACTIVE",
        )
        await conversation.insert()

        await event_bus.publish("conversation_created", conversation=conversation)

        return ConversationResponse.model_validate(conversation)

    async def send_message(
        self,
        conversation_id: str | None,
        content: str,
        role: str = "user",
        user: User | None = None,
        extra_data: dict | None = None,
    ) -> MessageResponse:
        """Send a message and trigger AI response processing."""
        normalized_extra_data = enrich_message_extra_data(content, extra_data)
        # Message.role is the unified schema's uppercase enum
        # (USER/ASSISTANT/SYSTEM/OPERATOR/TOOL) -- normalize here, the one
        # canonical message-creation entrypoint, so every existing caller
        # still passing the old lowercase convention keeps working correctly
        # (the sender mirror-sync hook on Message compares against "USER"
        # exactly, so an un-normalized lowercase value would silently break it).
        normalized_role = (role or "user").strip().upper()

        # Find or create conversation
        if conversation_id:
            conversation = await Conversation.find_one(
                Conversation.id == conversation_id,
                Conversation.status == "ACTIVE",
            )
            if conversation is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Active conversation not found",
                )
        else:
            conversation = Conversation(
                id=str(uuid.uuid4()),
                user_id=user.id if user else None,
                title=content[:100] if content else "New Chat",
                status="ACTIVE",
            )
            await conversation.insert()

        # Save user message
        message = Message(
            conversation_id=conversation.id,
            user_id=user.id if user else None,
            role=normalized_role,
            content=content,
            extra_data=normalized_extra_data,
            message_type=self._infer_message_type(normalized_extra_data),
        )
        await message.insert()

        # Update conversation timestamps
        conversation.last_activity_at = datetime.now(timezone.utc)
        await conversation.save()

        # Increment usage only when conversation is bound to a specific channel
        if user is not None and normalized_role == "USER":
            from app.mongo.documents.customer import CustomerConfig

            product_id = conversation.product_id
            if product_id:
                config = await CustomerConfig.find_one(
                    CustomerConfig.id == product_id,
                    CustomerConfig.user_id == user.id,
                )
                if config is not None:
                    config.usage_messages_month = (
                        config.usage_messages_month or 0
                    ) + 1
                    await config.save()

        # Only user messages should trigger the bot engine.
        if normalized_role == "USER":
            await event_bus.publish(
                "message_created",
                message=message,
                conversation=conversation,
                user=user,
            )

        return MessageResponse.model_validate(message)

    async def list_conversations(
        self,
        user_id: str | None = None,
        skip: int = 0,
        limit: int = 20,
        status: str | None = None,
        search: str | None = None,
        customer_id: str | None = None,
    ) -> tuple[list[ConversationResponse], int]:
        """List conversations (optionally filtered by user)."""
        criteria: list[Any] = []
        if user_id:
            criteria.append(Conversation.user_id == user_id)
        if customer_id:
            criteria.append(Conversation.product_id == customer_id)
        if status:
            criteria.append(Conversation.status == status.upper())

        normalized_search = (search or "").strip()
        if normalized_search:
            search_filter = await self._conversation_search_filter(normalized_search)
            criteria.append(search_filter)

        total = await Conversation.find(*criteria).count()
        conversations = (
            await Conversation.find(*criteria)
            .sort(-Conversation.updated_at)
            .skip(skip)
            .limit(limit)
            .to_list()
        )

        counts = await self._message_counts_by_conversation(
            [c.id for c in conversations]
        )
        previews = await self._first_user_message_previews(
            [c.id for c in conversations]
        )

        # Batch-fetch usernames for display
        user_ids = list({c.user_id for c in conversations if c.user_id})
        usernames: dict[str, str] = {}
        if user_ids:
            from beanie.operators import In

            users = await User.find(In(User.id, user_ids)).to_list()
            usernames = {u.id: u.username for u in users}

        # Batch-fetch AI capabilities too -- see `_ai_capabilities_batch`'s own
        # docstring. Without this, `_conversation_response_with_counts` calls
        # `_ai_capabilities_for_conversation` once PER conversation in the loop
        # below, each doing up to 3 sequential CustomerConfig/AIConfig round
        # trips: at `limit=100` that's up to ~300 unbatched Atlas calls in one
        # request, measured at ~16s response time (vs. ~1.7s at `limit=5`,
        # scaling linearly) -- slow enough to 502 against Engine Room's Admin
        # Panel, which calls this endpoint with `limit=100` and a 10s timeout.
        capabilities_by_id = await self._ai_capabilities_batch(conversations)

        items: list[ConversationResponse] = []
        for conversation in conversations:
            items.append(
                await self._conversation_response_with_counts(
                    conversation, counts, previews, usernames, capabilities_by_id
                )
            )
        return items, total

    def _infer_message_type(self, extra_data: dict | None) -> str:
        """TRD §4.2.4 schema parity: text/voice/file/image, inferred from the
        first attachment's mime type (``utils/outbound_assets.py`` already
        normalizes uploads into ``extra_data["attachments"]``)."""
        attachments = (extra_data or {}).get("attachments") or []
        if not attachments:
            return "text"
        first = attachments[0] if isinstance(attachments[0], dict) else {}
        mime = str(first.get("mime") or "").strip().lower()
        if mime.startswith("image/"):
            return "image"
        if mime.startswith("audio/"):
            return "voice"
        return "file"

    async def _conversation_search_filter(self, search: str) -> dict:
        """Returns a raw Mongo filter dict (Beanie's ``.find()`` accepts these
        alongside field expressions) -- Mongo has no ``ilike``, so this uses
        a case-insensitive ``$regex`` instead."""
        import re

        pattern = re.escape(search)
        regex = {"$regex": pattern, "$options": "i"}
        lowered = search.lower()

        # Beanie's `FindMany` has no `.distinct()` -- go through the raw
        # Motor collection instead (verified against a real local Mongo
        # instance that the Beanie query-builder method doesn't exist here).
        matching_conversation_ids = await Message.get_motor_collection().distinct(
            "conversation_id", {"role": "USER", "content": regex}
        )

        or_clauses: list[dict] = [
            {"title": regex},
            {"client_id": regex},
            {"contact_info": regex},
            {"_id": {"$in": matching_conversation_ids}},
        ]

        if lowered in {"widget", "网站", "网站widget", "website", "site"}:
            or_clauses.append({"contact_info": {"$regex": "^widget_customer:", "$options": "i"}})
            or_clauses.append({"title": {"$regex": "^Widget:", "$options": "i"}})
        if lowered in {"wechat", "微信", "公众号", "微信公众号"}:
            or_clauses.append({"contact_info": {"$regex": "^wechat_channel:", "$options": "i"}})
        if lowered in {"visitor", "访客"}:
            or_clauses.append({"client_id": {"$ne": None}})
        if lowered in {"admin", "后台"}:
            or_clauses.append({"user_id": {"$ne": None}})

        return {"$or": or_clauses}

    async def get_conversation_stats(
        self,
        user_id: str | None = None,
    ) -> dict[str, int]:
        """Return aggregate conversation counts."""
        base_criteria: list[Any] = []
        if user_id:
            base_criteria.append(Conversation.user_id == user_id)

        total = await Conversation.find(*base_criteria).count()
        active = await Conversation.find(*base_criteria, Conversation.status == "ACTIVE").count()
        closed = await Conversation.find(*base_criteria, Conversation.status == "CLOSED").count()

        return {
            "total": total,
            "active": active,
            "closed": closed,
        }

    async def get_conversation(
        self,
        conversation_id: str,
        user_id: str | None = None,
    ) -> ConversationResponse | None:
        """Get a conversation with its messages."""
        criteria: list[Any] = [Conversation.id == conversation_id]
        if user_id:
            criteria.append(Conversation.user_id == user_id)

        conversation = await Conversation.find_one(*criteria)
        if conversation is None:
            return None
        counts = await self._message_counts_by_conversation([conversation.id])
        previews = await self._first_user_message_previews([conversation.id])
        response = await self._conversation_response_with_counts(
            conversation, counts, previews
        )
        messages_rows = (
            await Message.find(Message.conversation_id == conversation_id)
            .sort(+Message.created_at, +Message.id)
            .to_list()
        )
        messages = [MessageResponse.model_validate(m) for m in messages_rows]
        return response.model_copy(update={"messages": messages})

    async def _message_counts_by_conversation(
        self, conversation_ids: list[str]
    ) -> dict[str, dict[str, int]]:
        if not conversation_ids:
            return {}

        pipeline = [
            {"$match": {"conversation_id": {"$in": conversation_ids}}},
            {
                "$group": {
                    "_id": "$conversation_id",
                    "total_count": {"$sum": 1},
                    "user_count": {"$sum": {"$cond": [{"$eq": ["$role", "USER"]}, 1, 0]}},
                    "ai_count": {"$sum": {"$cond": [{"$eq": ["$role", "ASSISTANT"]}, 1, 0]}},
                }
            },
        ]
        # Beanie's own `Document.aggregate(...).to_list()` wrapper raised
        # `TypeError: 'AsyncIOMotorLatentCommandCursor' object can't be
        # awaited` against the pinned motor/beanie versions here (verified
        # against a real local Mongo instance) -- going straight through the
        # raw Motor collection and iterating the cursor directly sidesteps
        # whatever the version mismatch is in Beanie's wrapper.
        counts: dict[str, dict[str, int]] = {}
        cursor = Message.get_motor_collection().aggregate(pipeline)
        async for row in cursor:
            counts[str(row["_id"])] = {
                "user": int(row.get("user_count") or 0),
                "ai": int(row.get("ai_count") or 0),
                "total": int(row.get("total_count") or 0),
            }
        return counts

    async def _ai_capabilities_for_conversation(
        self, conversation: Conversation
    ) -> ModelCapabilitiesResponse | None:
        from app.mongo.documents.ai_config import AIConfig
        from app.mongo.documents.customer import CustomerConfig

        ai_config_id = conversation.ai_config_id
        if conversation.product_id:
            channel = await CustomerConfig.get(conversation.product_id)
            if channel is not None and channel.ai_config_id:
                ai_config_id = channel.ai_config_id

        cfg = None
        if ai_config_id:
            cfg = await AIConfig.get(ai_config_id)
        if cfg is None:
            cfg = await AIConfig.find_one(AIConfig.is_default == True)  # noqa: E712

        if cfg is None:
            return None
        caps = model_capabilities(cfg.provider, cfg.model)
        return ModelCapabilitiesResponse(
            supports_attachments=caps.supports_attachments,
            supports_vision=caps.supports_vision,
        )

    async def _ai_capabilities_batch(
        self, conversations: list[Conversation]
    ) -> dict[str, ModelCapabilitiesResponse | None]:
        """Batch equivalent of ``_ai_capabilities_for_conversation``, resolving
        a whole page of conversations' capabilities in a small constant number
        of queries instead of up to 3 sequential ones PER conversation.

        Mirrors that method's own resolution rule exactly (per conversation:
        the channel's ``CustomerConfig.ai_config_id`` if the product has one
        and it names an ``AIConfig``, else the conversation's own
        ``ai_config_id``, else the product-wide default ``AIConfig``) -- only
        the fetching is batched, not the logic.
        """
        from beanie.operators import In

        from app.mongo.documents.ai_config import AIConfig
        from app.mongo.documents.customer import CustomerConfig

        product_ids = list({c.product_id for c in conversations if c.product_id})
        configs: dict[str, CustomerConfig] = {}
        if product_ids:
            rows = await CustomerConfig.find(In(CustomerConfig.id, product_ids)).to_list()
            configs = {c.id: c for c in rows}

        def _resolve_ai_config_id(conversation: Conversation) -> str | None:
            channel = configs.get(conversation.product_id) if conversation.product_id else None
            if channel is not None and channel.ai_config_id:
                return channel.ai_config_id
            return conversation.ai_config_id

        ai_config_ids = list({
            resolved
            for conversation in conversations
            if (resolved := _resolve_ai_config_id(conversation))
        })
        ai_configs: dict[str, AIConfig] = {}
        if ai_config_ids:
            rows = await AIConfig.find(In(AIConfig.id, ai_config_ids)).to_list()
            ai_configs = {c.id: c for c in rows}

        # One fallback lookup, reused wherever a conversation's own resolved
        # id misses -- this is the SAME fallback `_ai_capabilities_for_
        # conversation` does per conversation; here it happens once.
        default_config = await AIConfig.find_one(AIConfig.is_default == True)  # noqa: E712

        result: dict[str, ModelCapabilitiesResponse | None] = {}
        for conversation in conversations:
            resolved_id = _resolve_ai_config_id(conversation)
            cfg = (ai_configs.get(resolved_id) if resolved_id else None) or default_config
            if cfg is None:
                result[conversation.id] = None
                continue
            caps = model_capabilities(cfg.provider, cfg.model)
            result[conversation.id] = ModelCapabilitiesResponse(
                supports_attachments=caps.supports_attachments,
                supports_vision=caps.supports_vision,
            )
        return result

    async def _conversation_response_with_counts(
        self,
        conversation: Conversation,
        counts: dict[str, dict[str, int]],
        previews: dict[str, str],
        usernames: dict[str, str] | None = None,
        capabilities_by_id: dict[str, ModelCapabilitiesResponse | None] | None = None,
    ) -> ConversationResponse:
        payload = ConversationResponse.model_validate(conversation).model_dump()
        metrics = counts.get(conversation.id, {"user": 0, "ai": 0, "total": 0})
        payload["user_message_count"] = metrics["user"]
        payload["ai_message_count"] = metrics["ai"]
        payload["total_message_count"] = metrics["total"]
        payload["conversation_type"] = self._conversation_type(conversation)
        payload["first_user_message_preview"] = previews.get(conversation.id)
        if conversation.user_id:
            payload["user_id"] = conversation.user_id
            if usernames:
                payload["username"] = usernames.get(conversation.user_id)
        if conversation.product_id:
            payload["customer_id"] = conversation.product_id
        # `list_conversations` passes the batch it already computed for the
        # whole page; `get_conversation` (one conversation, no loop) passes
        # nothing and this falls back to the original per-conversation call --
        # that call site is fine as-is and is deliberately unchanged.
        if capabilities_by_id is not None:
            payload["ai_capabilities"] = capabilities_by_id.get(conversation.id)
        else:
            payload["ai_capabilities"] = await self._ai_capabilities_for_conversation(
                conversation
            )
        return ConversationResponse(**payload)

    async def _first_user_message_previews(
        self, conversation_ids: list[str]
    ) -> dict[str, str]:
        if not conversation_ids:
            return {}

        from beanie.operators import In

        rows = (
            await Message.find(
                In(Message.conversation_id, conversation_ids),
                Message.role == "USER",
            )
            .sort(+Message.conversation_id, +Message.created_at)
            .to_list()
        )

        previews: dict[str, str] = {}
        for message in rows:
            conversation_id = str(message.conversation_id)
            if conversation_id in previews:
                continue
            previews[conversation_id] = self._message_preview(message)
        return previews

    def _message_preview(self, message: Message) -> str:
        content = (message.content or "").strip()
        extra_data = message.extra_data or {}
        attachments = extra_data.get("attachments") or []
        if attachments:
            attachment = attachments[0] if isinstance(attachments[0], dict) else {}
            name = str(attachment.get("name") or "").strip() or "attachment"
            mime = str(attachment.get("mime") or "").strip().lower()
            if mime.startswith("image/"):
                return content or f"[图片] {name}"
            if mime.startswith("video/"):
                return content or f"[视频] {name}"
            return content or f"[文件] {name}"
        return content or "-"

    def _conversation_type(self, conversation: Conversation) -> str:
        contact = (conversation.contact_info or "").strip().lower()
        title = (conversation.title or "").strip().lower()

        if contact.startswith("widget_customer:") or title.startswith("widget:"):
            return "widget"
        if contact.startswith("wechat_channel:"):
            return "wechat"
        if conversation.client_id:
            return "visitor"
        if conversation.user_id:
            return "admin"
        return "chat"

    async def create_conversation(
        self,
        user_id: str,
        title: str | None = None,
        ai_config_id: str | None = None,
        visitor_id: str | None = None,
        customer_id: str | None = None,
    ) -> ConversationResponse:
        """Create a new conversation for an authenticated user."""
        from app.mongo.documents.customer import CustomerConfig

        resolved_customer_id = customer_id
        resolved_ai_config_id = ai_config_id
        if customer_id:
            channel = await CustomerConfig.find_one(
                CustomerConfig.id == customer_id,
                CustomerConfig.user_id == user_id,
                CustomerConfig.enabled == True,  # noqa: E712
            )
            if channel is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Channel not found",
                )
            resolved_ai_config_id = channel.ai_config_id or ai_config_id

        conversation = Conversation(
            id=str(uuid.uuid4()),
            user_id=user_id,
            product_id=resolved_customer_id,
            ai_config_id=resolved_ai_config_id,
            client_id=visitor_id,
            title=title or "New Chat",
            status="ACTIVE",
        )
        await conversation.insert()
        return ConversationResponse.model_validate(conversation)

    async def close_conversation(
        self,
        conversation_id: str,
        user_id: str | None = None,
    ) -> bool:
        """Close a conversation."""
        criteria: list[Any] = [Conversation.id == conversation_id]
        if user_id:
            criteria.append(Conversation.user_id == user_id)

        conversation = await Conversation.find_one(*criteria)
        if conversation is None:
            return False

        conversation.status = "CLOSED"
        await conversation.save()

        await event_bus.publish(
            "conversation_closed", conversation=conversation
        )

        return True
