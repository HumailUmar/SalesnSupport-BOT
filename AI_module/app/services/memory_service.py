"""Rolling conversation memory manager (Phase 3).

Every turn the bot engine calls :func:`load_memory_context` to get:

* the last ``memory_window_n`` raw messages (verbatim, for the LLM prompt), and
* an optional rolling summary of everything older than that window.

After the turn, the engine calls :func:`maybe_refresh_summary` — if enough
new-but-older-than-window messages have accumulated since the last summary was
written, it regenerates the summary via the supplied LLM callback so the next
turn still has the full context without ballooning prompt tokens.

The default LLM callback (:func:`default_llm_summarize`) drives the same
``bot.provider`` stack the engine already uses; tests inject a lightweight
stub instead so no live model call is required.

Mongo cutover note: no session/db parameter is threaded through this module
anymore -- Beanie documents talk to the database directly.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable

from loguru import logger

from app.mongo.documents.ai_config import AIConfig
from app.mongo.documents.conversation import Conversation
from app.mongo.documents.conversation_summary import ConversationSummary
from app.mongo.documents.message import Message

# When more than this many not-yet-summarised messages have fallen out of the
# window since the last summary was written, regenerate. Kept modest so a
# healthy long conversation gets refreshed every couple of exchanges instead
# of running one giant terminal summarisation pass.
SUMMARY_REFRESH_THRESHOLD = 10

# Cap: never send the full raw history to the summariser — take the newest
# slice up to this many messages plus the previous summary. Prevents the
# summariser call from itself growing without bound. Kept above the default
# raw window (``CustomerConfig.memory_window_n``, 200) so a long conversation
# still has headroom between "falls out of the raw window" and "falls out of
# what the summariser itself will ever see" -- sized equal to the window
# would mean the summariser input shrinks to nothing the moment a
# conversation is exactly at the window size.
SUMMARY_INPUT_MAX_MESSAGES = 400


LLMSummarizeFn = Callable[[str], Awaitable[str]]


async def _load_summary(conversation_id: str) -> ConversationSummary | None:
    return await ConversationSummary.find_one(
        ConversationSummary.conversation_id == conversation_id
    )


async def _load_recent_messages(conversation_id: str, limit: int) -> list[Message]:
    if limit <= 0:
        return []
    rows = (
        await Message.find(Message.conversation_id == conversation_id)
        .sort(-Message.created_at, -Message.id)
        .limit(limit)
        .to_list()
    )
    return list(reversed(rows))


def is_session_expired(conversation: Conversation, *, session_timeout_hours: int) -> bool:
    """Onboarding Guide §19.2: "Session timeout configurable per product
    (default: 24 hours of inactivity)... Beyond timeout: bot starts fresh but
    retains client profile." ``session_timeout_hours <= 0`` disables the
    check entirely (never expire) rather than expiring on every message.
    """
    if session_timeout_hours <= 0:
        return False
    last_seen = conversation.last_activity_at
    if last_seen is None:
        return False
    if last_seen.tzinfo is None:
        last_seen = last_seen.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - last_seen > timedelta(hours=session_timeout_hours)


async def load_memory_context(
    conversation: Conversation,
    memory_window_n: int,
    *,
    session_timeout_hours: int | None = None,
) -> tuple[str | None, list[Message]]:
    """Return ``(summary_text_or_none, last_n_raw_messages_asc)``.

    The engine builds its prompt by prepending the summary (if any) as an extra
    system message and then appending the raw slice as normal user/assistant
    turns. Messages are ordered oldest→newest.

    When ``session_timeout_hours`` is given and the conversation has been
    idle longer than that, the raw turn-by-turn slice is dropped but the
    rolling **summary is kept**. Nothing is deleted from the database; only
    this turn's LLM context is affected.

    That split reconciles two requirements that pull in opposite directions:

    - Onboarding Guide §19.2: "Beyond timeout: bot starts fresh but retains
      client profile" -- so the stale turn-by-turn context goes.
    - DSS Sales Bot Script S7: "Bot must maintain full conversation memory
      per client across all sessions -- if a client returns days or weeks
      later, the bot remembers the entire previous conversation and continues
      accordingly."

    Returning ``(None, [])`` satisfied the first and broke the second: a
    client coming back a week later met a bot with no idea they had ever
    spoken, which is exactly the experience S7 rules out. The summary IS the
    durable memory of that conversation, so keeping it gives continuity
    without replaying a week-old exchange turn by turn. (The hard sales state
    -- task, deadline, agreed price, payment, order -- was never affected
    either way: it lives on the ``Conversation`` document and is surfaced by
    ``services/conversation_state.py``.)
    """
    if session_timeout_hours is not None and is_session_expired(
        conversation, session_timeout_hours=session_timeout_hours
    ):
        expired_summary = await _load_summary(conversation.id)
        return (expired_summary.summary if expired_summary is not None else None, [])
    summary = await _load_summary(conversation.id)
    recent = await _load_recent_messages(conversation.id, memory_window_n)
    return (summary.summary if summary is not None else None, recent)


def _format_messages_for_summary(messages: list[Message]) -> str:
    lines: list[str] = []
    for m in messages:
        role = (m.role or "user").upper()
        content = (m.content or "").strip()
        if not content:
            continue
        lines.append(f"{role}: {content}")
    return "\n".join(lines)


def _build_summary_prompt(
    previous_summary: str | None, older_messages: list[Message]
) -> str:
    transcript = _format_messages_for_summary(older_messages)
    # A fixed 6-10 bullet cap made sense against the old 20-message raw
    # window (little ever fell out of it to begin with) but silently
    # discards real history once the window covers 200 messages -- a
    # multi-order conversation's earlier orders would compress into one or
    # two vague lines, exactly the detail `conversation_state`'s hard
    # fields (task/deadline/price/order) don't duplicate for anything
    # that's since been PAID and archived. Scaled, not unbounded, so the
    # summariser still can't be prompted into an ever-growing wall of text.
    total_for_scale = len(older_messages) + (1 if previous_summary else 0)
    target_bullets = min(30, max(6, total_for_scale // 8))
    parts: list[str] = [
        "You are maintaining a rolling summary of a support/sales conversation.",
        f"Keep the summary concise but complete (target {target_bullets} short "
        "bullet points for this much history -- fewer if there is genuinely "
        "less to say, but do not compress distinct events into one vague "
        "line just to hit a smaller count). Preserve, as separate bullets "
        "when they are separate events:",
        "- Client identity signals (name, referral source, and any other",
        "  profile details mentioned)",
        "- EACH distinct order/task discussed, with its own price, deadline,",
        "  and outcome (quoted / negotiated / paid / cancelled) -- do not",
        "  merge two different orders into one bullet",
        "- Any prices, budgets, dates, or commitments agreed",
        "- Current stage / mode (sales, support, escalation)",
        "- Any open questions the client is still waiting on",
        "Write the summary as plain English regardless of the conversation language.",
    ]
    if previous_summary:
        parts.append("\nPrevious summary:\n" + previous_summary.strip())
    if transcript:
        parts.append("\nNew messages to fold in (oldest first):\n" + transcript)
    parts.append(
        "\nReturn only the updated summary bullet points, no preamble or headings."
    )
    return "\n".join(parts)


async def default_llm_summarize(
    prompt: str, ai_config: AIConfig | None
) -> str:
    """Summarise via the shared ``bot.provider`` stack.

    Kept out of :func:`maybe_refresh_summary` so callers can inject a cheap
    stub during tests (no real network call) and so multiple call sites can
    share one summariser implementation.
    """
    if ai_config is None or not (ai_config.api_key or "").strip():
        return ""

    from app.bot.provider import create_provider

    provider = create_provider(ai_config)
    messages = [
        {"role": "system", "content": "You produce concise conversation summaries."},
        {"role": "user", "content": prompt},
    ]
    collected: list[str] = []
    try:
        async for chunk in provider.stream_chat(
            messages=messages,
            tools=None,
            temperature=0.2,
            # Capped, not unbounded, but raised from the old flat 800 to fit
            # the now-scaled-up bullet target (see _build_summary_prompt)
            # for a 200-message window without truncating mid-summary.
            max_tokens=min(ai_config.max_tokens or 1500, 1500),
        ):
            if chunk.get("type") == "content":
                token = chunk.get("content", "") or ""
                if not token.startswith("Error:"):
                    collected.append(token)
    except Exception as e:  # pragma: no cover - real network failure path
        logger.warning(f"Conversation summariser LLM call failed: {e}")
        return ""
    return "".join(collected).strip()


async def maybe_refresh_summary(
    conversation: Conversation,
    *,
    memory_window_n: int,
    ai_config: AIConfig | None,
    product_id: str | None = None,
    summarize_fn: LLMSummarizeFn | None = None,
    force: bool = False,
) -> ConversationSummary | None:
    """Regenerate the rolling summary if enough new older messages accumulated.

    Returns the (possibly new) summary row when written, else None. Safe to
    call after every assistant turn; only actually invokes the LLM when the
    refresh threshold is crossed or ``force=True``.
    """
    total_count = await Message.find(Message.conversation_id == conversation.id).count()
    older_count = max(total_count - max(memory_window_n, 0), 0)
    if older_count <= 0:
        # Nothing has fallen out of the window yet; no summary needed.
        return None

    existing = await _load_summary(conversation.id)
    if not force and existing is not None:
        delta = older_count - int(existing.covers_message_count or 0)
        if delta < SUMMARY_REFRESH_THRESHOLD:
            return existing

    # Load the oldest → newest messages that live *outside* the raw window.
    # Use a slice size that keeps the summariser input bounded.
    fetch_limit = min(older_count, SUMMARY_INPUT_MAX_MESSAGES)
    older_messages = (
        await Message.find(Message.conversation_id == conversation.id)
        .sort(+Message.created_at, +Message.id)
        .limit(fetch_limit)
        .to_list()
    )
    if not older_messages:
        return existing

    prompt = _build_summary_prompt(
        existing.summary if existing is not None else None,
        older_messages,
    )
    summarize = summarize_fn or (lambda p: default_llm_summarize(p, ai_config))
    try:
        summary_text = (await summarize(prompt)) or ""
    except Exception as e:
        logger.warning(f"Conversation summary refresh failed: {e}")
        return existing
    summary_text = summary_text.strip()
    if not summary_text:
        return existing

    now = datetime.now(timezone.utc)
    covers_up_to = older_messages[-1].id
    if existing is None:
        row = ConversationSummary(
            conversation_id=conversation.id,
            product_id=product_id,
            summary=summary_text,
            covers_up_to_message_id=covers_up_to,
            covers_message_count=older_count,
            created_at=now,
            updated_at=now,
            generated_at=now,
        )
        await row.insert()
        return row

    existing.summary = summary_text
    existing.covers_up_to_message_id = covers_up_to
    existing.covers_message_count = older_count
    existing.generated_at = now
    existing.product_id = product_id or existing.product_id
    existing.updated_at = now
    await existing.save()
    return existing
