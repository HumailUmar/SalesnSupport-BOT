"""Background LLM-outage recovery (TRD §4.9.2: "AI model unavailable -> send
holding message: 'I will be right with you.' Retry. If unresolved after 3
minutes -> escalate").

`bot/engine.py::process_message`'s own retry wrapper (`_stream_chat_with_retry`)
already covers the fast path -- silent retry with exponential backoff (~15s
total) transparent to the client within the same turn. Waiting a literal 3
minutes *inside* that same request/response cycle would violate this
module's own Non-Functional Requirements (§9: "<2s response time", "<10s LLM
latency") and leave the client's chat client hanging with no reply at all --
so persistent failure extends into a background retry loop instead, the same
shape as `app_credentials_service.py`'s: the client already has the holding
message (sent synchronously by the caller before this is invoked), and this
keeps retrying the LLM call every `retry_delay_seconds` for up to
`max_retries` attempts (default 30s x 6 = 3 minutes) before escalating.

A recovered answer is delivered as a proactive follow-up via
`channel_dispatch` when the conversation's channel supports one (WhatsApp
today); it is always persisted as a `Message` regardless, so it's visible in
conversation history even for channels with no push capability.
"""

from __future__ import annotations

import asyncio
from typing import Any, Coroutine

from loguru import logger

from app.mongo.documents.ai_config import AIConfig
from app.mongo.documents.conversation import Conversation
from app.mongo.documents.message import Message
from app.services import channel_dispatch
from app.services.crm_client import CrmClientError
from app.services.escalation_service import trigger_escalation

REASON_AI_MODEL_UNAVAILABLE = "AI model unavailable"

# ~3 minutes total (TRD §4.9.2's literal figure), tunable per call.
DEFAULT_RETRY_DELAY_SECONDS = 30.0
DEFAULT_MAX_RETRIES = 6

_background_tasks: set[asyncio.Task] = set()


def _spawn(coro: Coroutine[Any, Any, None]) -> asyncio.Task:
    task = asyncio.create_task(coro)
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
    return task


async def _attempt_reply(
    ai_config: AIConfig,
    *,
    messages_list: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None,
) -> str | None:
    """One retry attempt against the provider. Deliberately does not reuse
    `bot/engine.py`'s tool-calling/persistence/translation pipeline -- a
    background recovery reply is a plain text follow-up to whatever prompt
    was already built for the original turn, not a full replay of it."""
    from app.bot.provider import create_provider

    try:
        provider = create_provider(ai_config)
        parts: list[str] = []
        async for chunk in provider.stream_chat(
            messages=messages_list,
            tools=tools,
            temperature=ai_config.temperature,
            max_tokens=ai_config.max_tokens,
        ):
            if chunk.get("type") == "content":
                token = chunk.get("content", "") or ""
                if not token.startswith("Error:"):
                    parts.append(token)
        text = "".join(parts).strip()
        return text or None
    except Exception as e:
        logger.warning(f"LLM recovery retry failed: {e}")
        return None


async def _retry_loop(
    conversation_id: str,
    *,
    ai_config: AIConfig,
    messages_list: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None,
    product_id: str | None,
    retry_delay_seconds: float,
    max_retries: int,
) -> None:
    for attempt in range(max_retries):
        await asyncio.sleep(retry_delay_seconds)
        conversation = await Conversation.get(conversation_id)
        if conversation is None:
            return
        reply_text = await _attempt_reply(
            ai_config, messages_list=messages_list, tools=tools
        )
        if reply_text:
            await Message(
                conversation_id=conversation.id,
                role="ASSISTANT",
                content=reply_text,
                message_type="text",
            ).insert()
            target = await channel_dispatch.resolve_send_target(conversation=conversation)
            if target is not None:
                try:
                    await target.adapter.send_reply(
                        target.channel_config, target.sender_id, reply_text
                    )
                except Exception as e:
                    logger.error(f"LLM recovery send failed: {e}", exc_info=True)
            return
        if attempt == max_retries - 1:
            try:
                await trigger_escalation(
                    conversation=conversation,
                    product_id=product_id,
                    reason=REASON_AI_MODEL_UNAVAILABLE,
                    trigger_text="LLM still unavailable after extended background retry",
                )
            except CrmClientError as e:
                logger.error(f"Failed to escalate persistent LLM outage: {e}")


def spawn_retry(
    conversation_id: str,
    *,
    ai_config: AIConfig,
    messages_list: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None,
    product_id: str | None,
    retry_delay_seconds: float = DEFAULT_RETRY_DELAY_SECONDS,
    max_retries: int = DEFAULT_MAX_RETRIES,
) -> None:
    """Fire-and-forget entry point -- see module docstring for the sequence."""
    _spawn(
        _retry_loop(
            conversation_id,
            ai_config=ai_config,
            messages_list=messages_list,
            tools=tools,
            product_id=product_id,
            retry_delay_seconds=retry_delay_seconds,
            max_retries=max_retries,
        )
    )
