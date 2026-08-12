"""WhatsApp Cloud API webhook — dedupe/debounce/filter, then run AI, reply via Graph API.

Phase 2 pipeline order (STRUCTURE.md §3.2/§3.3): parse -> dedupe check ->
unsupported-type short-circuit -> persist -> debounce -> bot engine. The
actual reply is generated and sent from a detached background task (see
`_generate_and_send_reply`) so the webhook response is never held open for
the debounce window — mirrors the fire-and-forget event pattern in
`app/bot/handler.py`. Mongo cutover: no more separate `async_session_factory`
session for that background task either -- Beanie documents talk to the
database directly regardless of which coroutine/task is running.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone
from typing import Any, Coroutine

from loguru import logger

from app.bot.engine import process_message
from app.channels.whatsapp_adapter import WhatsAppAdapter, extract_media_ref
from app.mongo.documents.channel import Channel
from app.mongo.documents.conversation import Conversation
from app.mongo.documents.customer import CustomerConfig
from app.mongo.documents.message import Message
from app.services import (
    debounce_service,
    dedupe_service,
    escalation_service,
    file_reading_service,
    mimicry_service,
    response_chunking,
    unsupported_message_service,
)
from app.services.channel_service import (
    channel_get_or_create_conversation,
    channel_resolve_ai_config,
)
from app.services.crm_client import CrmClientError
from app.services.stt_service import STTService

WHATSAPP_CONTACT_PREFIX = "whatsapp_channel:"

# WhatsApp voice notes are almost always `audio/ogg; codecs=opus`; map the
# mime types the Cloud API actually sends to an extension `stt_service.py`
# accepts (its `_ALLOWED_EXTENSIONS` set), falling back to `.ogg`.
_AUDIO_MIME_EXT = {
    "audio/ogg": ".ogg",
    "audio/opus": ".ogg",
    "audio/mpeg": ".mp3",
    "audio/mp3": ".mp3",
    "audio/mp4": ".mp4",
    "audio/aac": ".m4a",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/webm": ".webm",
}

VOICE_NOT_ENABLED_MESSAGE = (
    "Voice messages aren't supported for this assistant yet. Please type your message."
)
# TRD §4.9.2 "Voice transcription failure" -- exact quoted wording (not
# marked "configurable" like the file/type-mismatch messages below it).
VOICE_TRANSCRIPTION_FAILED_MESSAGE = (
    "I'm having trouble understanding your voice message. Could you please "
    "type your message?"
)
FILE_READING_NOT_ENABLED_MESSAGE = (
    "File sharing isn't enabled for this assistant yet. Please describe what you need in text."
)
FILE_UNREADABLE_MESSAGE = (
    "I received your file but couldn't read its contents. Could you describe what you "
    "need, or send it as a text/PDF/Word document?"
)


# TRD §4.2.4 schema parity: Message.message_type is text/voice/file/image.
# WhatsApp's own msg_type vocabulary (audio/image/document/text/...) maps
# onto that narrower set; anything unmapped (e.g. "location", "contacts" --
# already short-circuited by the unsupported-message branch above and never
# reaches this point) falls back to "text".
_MESSAGE_TYPE_BY_MSG_TYPE = {
    "audio": "voice",
    "image": "image",
    "document": "file",
    "text": "text",
}


def _ext_for_audio_mime(mime_type: str) -> str:
    base = (mime_type or "").split(";")[0].strip().lower()
    return _AUDIO_MIME_EXT.get(base, ".ogg")

# Hold references so fire-and-forget debounce tasks aren't garbage-collected
# mid-flight (asyncio only keeps a weak reference to scheduled tasks).
_background_tasks: set[asyncio.Task] = set()


def whatsapp_contact_info(channel_id: str) -> str:
    return f"{WHATSAPP_CONTACT_PREFIX}{channel_id}"


def _spawn(coro: Coroutine[Any, Any, None]) -> asyncio.Task:
    task = asyncio.create_task(coro)
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
    return task


async def _reply_and_commit(
    adapter: WhatsAppAdapter,
    channel_config: dict[str, Any],
    sender_id: str,
    text: str,
) -> None:
    """Send a synchronous reply — used by the gate-off/failure short-circuits
    below, mirroring the existing unsupported-message-type pattern. (Named
    "_and_commit" from the SQLAlchemy original; nothing to commit anymore
    with Beanie, since each mutation up to this point already persisted
    itself immediately.)"""
    try:
        await adapter.send_reply(channel_config, sender_id, text)
    except Exception as e:
        logger.error(f"WhatsApp send failed: {e}", exc_info=True)


async def handle_whatsapp_webhook(
    channel: Channel,
    *,
    body: bytes,
    client_ip: str | None,
) -> dict[str, Any]:
    """Process WhatsApp webhook event; schedule a debounced AI reply."""
    adapter = WhatsAppAdapter()
    config = channel.config or {}

    try:
        msg = await adapter.parse_message(body, {})
    except Exception as e:
        logger.error(f"WhatsApp parse failed: {e}", exc_info=True)
        return {"ok": True}

    if msg.msg_type in ("status", "event"):
        return {"ok": True}

    customer_id = str(config.get("customer_id") or "").strip()
    if not customer_id:
        await adapter.send_reply(config, msg.sender_id,
                                "This bot is not yet linked to a customer agent.")
        return {"ok": True}

    customer = await CustomerConfig.find_one(
        CustomerConfig.id == customer_id, CustomerConfig.enabled == True  # noqa: E712
    )
    if customer is None:
        await adapter.send_reply(config, msg.sender_id, "Linked customer config not found.")
        return {"ok": True}

    if msg.message_id:
        try:
            duplicate = await dedupe_service.is_duplicate_message(customer.id, msg.message_id)
        except Exception as e:
            logger.error(f"WhatsApp dedupe check failed: {e}", exc_info=True)
            duplicate = False
        if duplicate:
            logger.info(f"Discarding duplicate WhatsApp message {msg.message_id}")
            return {"ok": True}

    conversation = await channel_get_or_create_conversation(
        msg.sender_id, customer,
        contact_info=whatsapp_contact_info(channel.id),
        title=f"WhatsApp: {customer.name}",
        client_ip=client_ip,
    )

    if unsupported_message_service.is_unsupported_type(msg.msg_type):
        try:
            await unsupported_message_service.log_unsupported_message(
                product_id=customer.id,
                conversation_id=conversation.id,
                message_type=msg.msg_type,
                raw_payload=msg.raw,
            )
        except Exception as e:
            logger.error(f"Failed to log unsupported message: {e}", exc_info=True)
        try:
            await adapter.send_reply(
                config,
                msg.sender_id,
                unsupported_message_service.resolve_fallback_message(customer),
            )
        except Exception as e:
            logger.error(f"WhatsApp send failed: {e}", exc_info=True)
        return {"ok": True}

    # ── Phase 7: voice notes (feature_flags.voice) ────────────────────────
    if msg.msg_type == "audio":
        if not customer.feature_voice_enabled:
            await _reply_and_commit(adapter, config, msg.sender_id, VOICE_NOT_ENABLED_MESSAGE)
            return {"ok": True}
        media_ref = extract_media_ref(msg)
        transcribed = ""
        if media_ref is not None:
            try:
                data, mime_type = await adapter.download_media(config, media_ref["id"])
                transcribed, _provider = await STTService().transcribe(
                    data,
                    filename=f"voice{_ext_for_audio_mime(mime_type or media_ref.get('mime_type', ''))}",
                    content_type=mime_type or media_ref.get("mime_type"),
                )
            except Exception as e:
                logger.warning(f"WhatsApp voice transcription failed: {e}")
        if not transcribed.strip():
            await _reply_and_commit(adapter, config, msg.sender_id, VOICE_TRANSCRIPTION_FAILED_MESSAGE)
            return {"ok": True}
        msg.content = transcribed

    # ── Phase 7: shared files/images (feature_flags.file_reading) ─────────
    elif msg.msg_type in ("image", "document"):
        if not customer.feature_file_reading_enabled:
            await _reply_and_commit(adapter, config, msg.sender_id, FILE_READING_NOT_ENABLED_MESSAGE)
            return {"ok": True}
        media_ref = extract_media_ref(msg)
        caption = (media_ref or {}).get("caption", "").strip()
        extracted = ""
        if media_ref is not None:
            try:
                data, mime_type = await adapter.download_media(config, media_ref["id"])
                extracted = await file_reading_service.extract_text(
                    data,
                    filename=media_ref.get("filename", ""),
                    mime_type=mime_type or media_ref.get("mime_type", ""),
                )
            except Exception as e:
                logger.warning(f"WhatsApp file download/extraction failed: {e}")
        if not caption and not extracted:
            await _reply_and_commit(adapter, config, msg.sender_id, FILE_UNREADABLE_MESSAGE)
            return {"ok": True}
        msg.content = "\n\n".join(part for part in (caption, extracted) if part)

    if not msg.content.strip():
        return {"ok": True}

    user_message = Message(
        id=str(uuid.uuid4()),
        conversation_id=conversation.id,
        role="USER",
        content=msg.content,
        message_type=_MESSAGE_TYPE_BY_MSG_TYPE.get(msg.msg_type, "text"),
        external_message_id=msg.message_id or None,
    )
    await user_message.insert()
    conversation.last_activity_at = datetime.now(timezone.utc)
    await conversation.save()

    conversation_id = conversation.id
    # A continuation fragment ("to do an assignment") often still reads as
    # incomplete in isolation even though it *finishes* the client's actual
    # thought together with the message(s) just before it ("hi i want") --
    # combine with those first so completeness is judged on the whole
    # thought, not each half separately (see
    # debounce_service.combine_recent_fragments's own docstring).
    preceding_messages = (
        await Message.find(
            Message.conversation_id == conversation_id, Message.role == "USER"
        )
        .sort(-Message.created_at)
        .skip(1)
        .limit(5)
        .to_list()
    )
    completeness_text = debounce_service.combine_recent_fragments(
        msg.content, [m.content or "" for m in preceding_messages]
    )
    debounce_window = debounce_service.effective_debounce_window(
        customer.debounce_window_seconds, completeness_text
    )
    _spawn(
        debounce_service.debounce(
            conversation_id,
            debounce_window,
            lambda: _generate_and_send_reply(
                conversation_id=conversation_id,
                customer_id=customer.id,
                channel_config=config,
                sender_id=msg.sender_id,
            ),
        )
    )

    return {"ok": True}


async def _generate_and_send_reply(
    *,
    conversation_id: str,
    customer_id: str,
    channel_config: dict[str, Any],
    sender_id: str,
) -> None:
    """Debounce winner: generate one reply covering everything buffered during
    the debounce window (already persisted as separate Message rows by each
    webhook call) and send it. Runs detached from the originating request.
    """
    adapter = WhatsAppAdapter()
    conversation = await Conversation.get(conversation_id)
    if conversation is None:
        return

    customer = await CustomerConfig.get(customer_id)
    if customer is None:
        return

    latest_user_message = (
        await Message.find(
            Message.conversation_id == conversation_id, Message.role == "USER"
        )
        .sort(-Message.created_at, -Message.id)
        .first_or_none()
    )
    if latest_user_message is None:
        return

    # A continuation fragment ("on pollution in pakistan") often reads as an
    # unrelated/incomplete message in isolation even though it *completes*
    # the client's actual thought together with the message(s) sent just
    # before it ("i have assignment") -- combine with those first (same
    # fragment-detection logic already used to size the debounce window in
    # the webhook handler above) so escalation detection, routing, and the
    # LLM's own current turn all see the whole thought, not just its last
    # fragment. A live-issue report: without this, the deterministic sales
    # pipeline (which only ever inspects the single triggering message) never
    # saw the task/topic at all when it arrived split across two messages.
    preceding_messages = (
        await Message.find(
            Message.conversation_id == conversation_id, Message.role == "USER"
        )
        .sort(-Message.created_at, -Message.id)
        .skip(1)
        .limit(5)
        .to_list()
    )
    combined_text, folded_ids = debounce_service.combine_recent_fragments_with_ids(
        latest_user_message.content or "",
        [(m.id, m.content or "") for m in preceding_messages],
    )
    effective_text = combined_text if folded_ids else None

    # ── Phase 7: escalation — already escalated -> stay silent ────────
    # Runs here (the debounce winner), not in the webhook handler, so a
    # trigger detected on the *last* message of a burst always wins the
    # race against an earlier message's already-scheduled flush — a new
    # `debounce()` call per message supersedes the previous generation
    # (see `debounce_service.py`), but only the winning call ever reaches
    # this function.
    active_escalation = await escalation_service.is_conversation_escalated(conversation_id)
    if active_escalation is not None:
        logger.info(
            f"Conversation {conversation_id} is escalated "
            f"({active_escalation.reason}); staying silent."
        )
        return

    trigger = escalation_service.detect_trigger(
        effective_text or latest_user_message.content,
        extra_keywords=getattr(customer, "escalation_keywords", None),
    )
    if trigger is not None:
        reason, _matched_signal = trigger
        try:
            await escalation_service.trigger_escalation(
                conversation=conversation,
                product_id=customer.id,
                reason=reason,
                trigger_text=effective_text or latest_user_message.content,
            )
        except CrmClientError as e:
            logger.warning(
                f"Escalation trigger call failed, continuing with a normal "
                f"reply instead of going silent: {e}"
            )
        else:
            try:
                await adapter.send_reply(
                    channel_config, sender_id, escalation_service.holding_message(customer)
                )
            except Exception as e:
                logger.error(f"WhatsApp send failed (escalation holding message): {e}")
            return

    ai_config = await channel_resolve_ai_config(customer)

    async def _generate_reply() -> str:
        full = ""
        async for token in process_message(
            conversation,
            latest_user_message,
            ai_config,
            customer_config=customer,
            effective_text=effective_text,
            folded_message_ids=folded_ids or None,
        ):
            full += token
        return full

    try:
        full_response = await asyncio.wait_for(_generate_reply(), timeout=15.0)
    except asyncio.TimeoutError:
        await adapter.send_reply(channel_config, sender_id, "Message received. Processing...")
        return
    except Exception as e:
        logger.error(f"WhatsApp AI reply failed: {e}", exc_info=True)
        return

    # ── Phase 3: outbound uses client_content when available ─────────
    # engine now stores English in ``Message.content`` and keeps the
    # client-language rendering in ``extra_data.client_content``. Send
    # the client-facing text if present so Arabic clients get Arabic.
    reply_text = (full_response or "").strip()
    assistant_row = (
        await Message.find(
            Message.conversation_id == conversation_id,
            Message.role == "ASSISTANT",
        )
        .sort(-Message.created_at, -Message.id)
        .first_or_none()
    )
    if assistant_row is not None and isinstance(assistant_row.extra_data, dict):
        client_text = (assistant_row.extra_data.get("client_content") or "").strip()
        if client_text:
            reply_text = client_text

    reply = reply_text or "Sorry, I cannot reply right now."

    # ── Phase 3: adaptive typing-delay mimicry ───────────────────────
    # Match the client's recent messaging pace. Fast bursts → short
    # delay; long, considered messages → longer delay. Computed on the
    # last few user messages only (Support Bot Script "last 3-4").
    # TRD §4.3.2 -- Admin Panel-configurable typing/response delay tuning
    # (CustomerConfig.typing_delay_enabled / typing_speed_min_ms /
    # typing_speed_max_ms / response_delay_min_ms / response_delay_max_ms).
    typing_kwargs = dict(
        typing_delay_enabled=bool(getattr(customer, "typing_delay_enabled", True)),
        typing_speed_min_ms=getattr(customer, "typing_speed_min_ms", None),
        typing_speed_max_ms=getattr(customer, "typing_speed_max_ms", None),
        response_delay_min_ms=getattr(customer, "response_delay_min_ms", None),
        response_delay_max_ms=getattr(customer, "response_delay_max_ms", None),
    )

    recent_client_msgs: list[Message] = []
    try:
        recent_client_msgs = list(
            reversed(
                await Message.find(
                    Message.conversation_id == conversation_id,
                    Message.role == "USER",
                )
                .sort(-Message.created_at, -Message.id)
                .limit(mimicry_service.PACE_SAMPLE_SIZE)
                .to_list()
            )
        )
        typing_delay = mimicry_service.compute_typing_delay(recent_client_msgs, reply, **typing_kwargs)
    except Exception as pace_err:
        logger.warning(f"Mimicry pace computation failed: {pace_err}")
        typing_delay = 0.0
    if typing_delay > 0:
        await asyncio.sleep(typing_delay)

    # ── TRD §4.1.2/§4.3.2: chunked responses ──────────────────────────
    # Break a long reply into several smaller sequential messages
    # instead of one long block, each with a brief human-feeling gap.
    chunk_size = int(getattr(customer, "chunk_size", 0) or 0)
    chunks = response_chunking.chunk_reply(reply, chunk_size) or [reply]
    try:
        for index, chunk in enumerate(chunks):
            if index > 0:
                await asyncio.sleep(
                    mimicry_service.compute_typing_delay(recent_client_msgs, chunk, **typing_kwargs)
                )
            await adapter.send_reply(channel_config, sender_id, chunk)
    except Exception as e:
        logger.error(f"WhatsApp send failed: {e}", exc_info=True)
