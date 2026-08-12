"""Duplicate inbound-message detection (Phase 2 — Message Ingestion Pipeline).

WhatsApp Cloud API retries webhook delivery whenever it doesn't see a fast
2xx (e.g. our own AI-generation latency, a transient 5xx). Without a dedupe
gate, a retried delivery would re-enter the bot engine and produce a second
reply for the same inbound message. `processed_message_ids` is a 24h-TTL
ledger of message ids already handled — checked before any conversation or
message row is created.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from pymongo.errors import DuplicateKeyError

from app.mongo.documents.dedupe import ProcessedMessageId

DEDUPE_TTL = timedelta(hours=24)


async def is_duplicate_message(product_id: str, message_id: str) -> bool:
    """Return True if this message id was already processed within the TTL.

    As a side effect, records the message id as processed (or refreshes an
    expired record) when it is not a duplicate — callers should only treat
    a False result as "safe to proceed", never call this twice for the same
    message.
    """
    now = datetime.now(timezone.utc)
    existing = await ProcessedMessageId.find_one(ProcessedMessageId.message_id == message_id)

    if existing is not None:
        processed_at = existing.processed_at
        if processed_at.tzinfo is None:
            processed_at = processed_at.replace(tzinfo=timezone.utc)
        if now - processed_at < DEDUPE_TTL:
            return True
        # Expired — treat as a fresh message and refresh the ledger row.
        existing.product_id = product_id
        existing.processed_at = now
        existing.expires_at = now + DEDUPE_TTL
        await existing.save()
        return False

    try:
        await ProcessedMessageId(
            product_id=product_id,
            message_id=message_id,
            processed_at=now,
            expires_at=now + DEDUPE_TTL,
        ).insert()
    except DuplicateKeyError:
        # Concurrent webhook delivery for the same message id won the race.
        return True
    return False
