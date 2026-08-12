"""Order ID + app credentials delivery (Onboarding Guide §19.5).

"Every single order confirmation must send the client their Order ID and app
login credentials automatically... If CRM credentials not yet generated:
retry every 30 seconds up to 5 times, then escalate." Engine Room may create
the order before its credential-generation step finishes, so a single
fetch-and-give-up isn't enough -- this module tries once inline (fast path
for the common case where credentials are already ready), and if they're
not, spawns a detached background retry loop identical in shape to
``whatsapp_channel_service.py``'s own ``_spawn``/``_background_tasks``
pattern (fresh ``async_session_factory()`` session, since the request that
triggered delivery has usually already returned by the time retries run).
"""

from __future__ import annotations

import asyncio
from typing import Any, Coroutine

from loguru import logger

from app.mongo.documents.conversation import Conversation
from app.mongo.documents.customer import CustomerConfig
from app.mongo.documents.message import Message
from app.services import channel_dispatch
from app.services.crm_client import CrmClient, CrmClientError
from app.services.escalation_service import trigger_escalation

REASON_CREDENTIALS_UNAVAILABLE = "App credentials not available after retries"

_background_tasks: set[asyncio.Task] = set()


def _spawn(coro: Coroutine[Any, Any, None]) -> asyncio.Task:
    task = asyncio.create_task(coro)
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
    return task


DEFAULT_APP_HANDOVER_TEMPLATE = (
    "Your order is confirmed. Download our app here: {app_link} — "
    "Your login: Username: {username} | Password: {password}. "
    "You can track your order status directly from the app."
)


def _credentials_message(
    *,
    order_id: str,
    credentials: dict[str, Any],
    customer_config: CustomerConfig | None = None,
) -> str:
    """DSS Script S6's app-handover message, in the script's own words.

    The wording is the script's, verbatim, because this is the message that
    turns a paid order into a client who can actually see it -- an improvised
    version costs a support ticket per order. The **download link is
    configuration, not a literal** (BRD F7): it comes from
    ``CustomerConfig.app_download_link``, so a second product ships its own
    app without a code change. Engine Room may also return an ``app_link``
    alongside the credentials; that wins, being the more specific value.

    Degrades to naming only what it actually has. If the credentials came
    back without a username or password, "Username: -" is worse than sending
    the Order ID alone and letting the retry loop fill in the rest.
    """
    app_link = credentials.get("app_link") or (
        customer_config.app_download_link if customer_config else None
    )
    username = credentials.get("username")
    password = credentials.get("password")

    if app_link and username and password:
        template = (
            getattr(customer_config, "app_handover_message", None)
            or DEFAULT_APP_HANDOVER_TEMPLATE
        )
        body = template.format(app_link=app_link, username=username, password=password)
        return f"Your Order ID is {order_id}. {body}"

    lines = [f"Your Order ID is {order_id}."]
    if app_link:
        lines.append(f"Download the app: {app_link}")
    if username or password:
        lines.append(f"Username: {username or '-'}")
        lines.append(f"Password: {password or '-'}")
    return "\n".join(lines)


async def _send_and_persist(*, conversation: Conversation, text: str) -> bool:
    """Resolve the conversation's channel and send `text`; persist what was sent.

    Returns False (but still persists) when the conversation isn't on a
    channel this resolver supports (e.g. widget) -- credentials delivery
    then falls back to being visible in conversation history only.
    """
    await Message(
        conversation_id=conversation.id, role="ASSISTANT", content=text
    ).insert()
    target = await channel_dispatch.resolve_send_target(conversation=conversation)
    if target is None:
        return False
    try:
        await target.adapter.send_reply(target.channel_config, target.sender_id, text)
    except Exception as e:
        logger.error(f"App credentials send failed: {e}", exc_info=True)
        return False
    return True


async def _attempt_delivery(
    *,
    conversation: Conversation,
    client_id: str,
    order_id: str,
    product_id: str | None = None,
    crm_client: CrmClient | None = None,
) -> bool:
    client = crm_client or CrmClient()
    credentials = await client.get_app_credentials(client_id)
    if not credentials:
        return False
    customer_config = await CustomerConfig.get(product_id) if product_id else None
    text = _credentials_message(
        order_id=order_id, credentials=credentials, customer_config=customer_config
    )
    return await _send_and_persist(conversation=conversation, text=text)


async def _retry_loop(
    conversation_id: str,
    *,
    client_id: str,
    order_id: str,
    product_id: str | None,
    retry_delay_seconds: float,
    max_retries: int,
) -> None:
    for attempt in range(max_retries):
        await asyncio.sleep(retry_delay_seconds)
        conversation = await Conversation.get(conversation_id)
        if conversation is None:
            return
        delivered = await _attempt_delivery(
            conversation=conversation, client_id=client_id, order_id=order_id,
            product_id=product_id,
        )
        if delivered:
            return
        if attempt == max_retries - 1:
            try:
                # `notify_only=True`: tell a human to deliver credentials by
                # hand, but do NOT hand the conversation over. The client has
                # already paid and the order is confirmed -- failing to fetch
                # an app login is a background delivery problem, not a reason
                # the bot should stop answering. Without this, EVERY payment
                # whose credentials fetch fails (observed live: Engine Room's
                # `/crm/credentials/{id}` failing consistently) silenced the
                # conversation completely -- the client's very next message,
                # however unrelated ("give me detail of my task"), got nothing
                # back, indistinguishable from a crash. Same pattern as
                # `REASON_REVISED_DEADLINE_MISSING` elsewhere: the bot has
                # already delivered the thing it promised (the order/payment
                # confirmation) and keeps talking; only the team is notified.
                await trigger_escalation(
                    conversation=conversation,
                    product_id=product_id,
                    reason=REASON_CREDENTIALS_UNAVAILABLE,
                    trigger_text=f"order_id={order_id} client_id={client_id}",
                    notify_only=True,
                )
            except CrmClientError as e:
                logger.error(f"Failed to escalate missing app credentials: {e}")


async def deliver_app_credentials(
    *,
    conversation: Conversation,
    client_id: str,
    order_id: str,
    product_id: str | None = None,
    crm_client: CrmClient | None = None,
    retry_delay_seconds: float = 30.0,
    max_retries: int = 5,
) -> bool:
    """Try once inline; if credentials aren't ready yet, spawn a background retry loop.

    Returns True only if delivery succeeded on this first, synchronous try --
    callers should not block waiting for the background retries.
    """
    delivered = await _attempt_delivery(
        conversation=conversation, client_id=client_id, order_id=order_id,
        product_id=product_id, crm_client=crm_client,
    )
    if delivered:
        return True

    _spawn(
        _retry_loop(
            conversation.id,
            client_id=client_id,
            order_id=order_id,
            product_id=product_id,
            retry_delay_seconds=retry_delay_seconds,
            max_retries=max_retries,
        )
    )
    return False
