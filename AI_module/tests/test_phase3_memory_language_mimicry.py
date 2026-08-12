"""Phase 3 — Conversation Memory + Language Detection + Mimicry.

Covers PROMPTS.md's Phase 3 Test Prompt:
1. In a 50-message conversation, only the last N raw messages plus one
   rolling summary reach the LLM call (mocked; the prompt payload is
   inspected directly).
2. An Arabic user message gets an Arabic reply on the client side while
   ``Message.content`` (the DB-stored record) is the English translation.
3. Rapid-fire client messages produce a shorter simulated typing delay
   than slow-paced messages (Support Bot Script "adaptive response speed").

Runs against the isolated per-test Mongo database from ``tests/conftest.py``.
The real ``bot.provider`` stack is monkeypatched — no network calls.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.bot import engine as bot_engine
from app.mongo.documents.ai_config import AIConfig
from app.mongo.documents.conversation import Conversation
from app.mongo.documents.conversation_summary import ConversationSummary
from app.mongo.documents.customer import CustomerConfig
from app.mongo.documents.message import Message
from app.services import language_detector, memory_service, mimicry_service
from tests.conftest import _make_user


# ─── shared setup helpers ──────────────────────────────────────


async def _seed_product_and_ai_config(
    *,
    memory_window_n: int = 6,
    language_default: str = "en",
    language_auto_detect: bool = True,
) -> tuple[CustomerConfig, AIConfig]:
    user = await _make_user(f"phase3-user-{uuid.uuid4().hex[:8]}")
    product = CustomerConfig(
        name="Phase 3 Product",
        user_id=user.id,
        enabled=True,
        memory_window_n=memory_window_n,
        language_default=language_default,
        language_auto_detect=language_auto_detect,
    )
    await product.insert()
    ai_config = AIConfig(
        user_id=user.id,
        name="stub",
        provider="openai",
        model="gpt-test",
        api_key="sk-test",
        system_prompt="You are a helpful assistant.",
        temperature=0.0,
        max_tokens=512,
        is_default=True,
    )
    await ai_config.insert()
    return product, ai_config


async def _seed_conversation_with_messages(
    product: CustomerConfig, *, message_count: int
) -> Conversation:
    conv = Conversation(
        user_id=product.user_id,
        product_id=product.id,
        status="ACTIVE",
    )
    await conv.insert()

    base = datetime.now(timezone.utc) - timedelta(hours=message_count)
    for i in range(message_count):
        role = "USER" if i % 2 == 0 else "ASSISTANT"
        await Message(
            conversation_id=conv.id,
            role=role,
            content=f"{role.lower()} message #{i}",
            created_at=base + timedelta(minutes=i),
        ).insert()
    return conv


class _StubProvider:
    """Minimal provider mock — captures the messages payload it receives."""

    captured_calls: list[list[dict]] = []
    reply_text: str = "assistant reply"

    async def stream_chat(self, messages, tools=None, temperature=0.0, max_tokens=0):
        _StubProvider.captured_calls.append(list(messages))
        yield {"type": "content", "content": _StubProvider.reply_text}
        yield {"type": "usage", "prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}


@pytest.fixture(autouse=True)
def _isolate_stub_provider():
    _StubProvider.captured_calls = []
    _StubProvider.reply_text = "assistant reply"
    yield
    _StubProvider.captured_calls = []


# ─── Test 1: 50-message conversation → last N + one summary ───


@pytest.mark.asyncio
async def test_only_last_n_messages_plus_summary_reach_llm(monkeypatch):
    product, ai_config = await _seed_product_and_ai_config(memory_window_n=6)
    conv = await _seed_conversation_with_messages(product, message_count=50)

    summarize_calls = {"n": 0}

    async def fake_summarize(prompt: str) -> str:
        summarize_calls["n"] += 1
        return "SUMMARY: earlier conversation covered introductions and past questions."

    # Seed a summary directly (as if a previous turn had generated one) so we
    # test the *load* path deterministically. maybe_refresh_summary is exercised
    # separately in test 4 below via monkeypatched summarize_fn.
    await ConversationSummary(
        conversation_id=conv.id,
        product_id=product.id,
        summary=await fake_summarize(""),
        covers_message_count=44,
    ).insert()

    monkeypatch.setattr(bot_engine, "create_provider", lambda _cfg: _StubProvider())

    # Skip RAG / auto-reply / skill setup for this focused prompt-payload test.
    async def no_rag(prompt, query, user_id, customer_config, chat_fn=None, conversation_id=None):
        return prompt, []

    monkeypatch.setattr(bot_engine, "_append_rag_context", no_rag)

    async def no_skills(user_id, customer_config=None, skill_ids_override=None):
        return [], []

    from app.bot import skill_context as skill_context_mod

    monkeypatch.setattr(bot_engine, "load_skills_for_chat", no_skills)
    monkeypatch.setattr(skill_context_mod, "load_skills_for_chat", no_skills)

    conv_row = await Conversation.get(conv.id)
    product_row = await CustomerConfig.get(product.id)
    ai_row = await AIConfig.get(ai_config.id)

    # Add one final user message (the one currently being processed).
    user_msg = Message(
        conversation_id=conv.id,
        role="USER",
        content="Final client question.",
    )
    await user_msg.insert()

    async for _ in bot_engine.process_message(
        conv_row, user_msg, ai_row, customer_config=product_row
    ):
        pass

    assert len(_StubProvider.captured_calls) >= 1
    prompt_payload = _StubProvider.captured_calls[0]

    system_msgs = [m for m in prompt_payload if m.get("role") == "system"]
    user_msgs = [m for m in prompt_payload if m.get("role") == "user"]
    assistant_msgs = [m for m in prompt_payload if m.get("role") == "assistant"]

    # Exactly one system-message must contain the summary marker (in addition
    # to the base system prompt).
    summary_systems = [
        m for m in system_msgs if "Earlier conversation summary" in (m.get("content") or "")
    ]
    assert len(summary_systems) == 1
    assert "SUMMARY:" in summary_systems[0]["content"]

    # Raw window = memory_window_n (6). One of those slots is the incoming
    # user message that is re-appended verbatim, so the sanitised history +
    # the trailing user message together should sum to ~6 items.
    raw_conversation_msgs = user_msgs + assistant_msgs
    assert len(raw_conversation_msgs) <= 6
    assert user_msgs[-1]["content"].endswith("Final client question.")


# ─── Test 2: Arabic user → Arabic reply, English DB record ────


@pytest.mark.asyncio
async def test_arabic_message_gets_arabic_reply_english_db_record(monkeypatch):
    product, ai_config = await _seed_product_and_ai_config(
        memory_window_n=6, language_auto_detect=True
    )
    conv = await _seed_conversation_with_messages(product, message_count=0)

    arabic_reply = "مرحبا! كيف يمكنني مساعدتك اليوم؟"
    _StubProvider.reply_text = arabic_reply
    monkeypatch.setattr(bot_engine, "create_provider", lambda _cfg: _StubProvider())

    async def no_rag(prompt, query, user_id, customer_config, chat_fn=None, conversation_id=None):
        return prompt, []

    monkeypatch.setattr(bot_engine, "_append_rag_context", no_rag)

    async def no_skills(user_id, customer_config=None, skill_ids_override=None):
        return [], []

    from app.bot import skill_context as skill_context_mod

    monkeypatch.setattr(bot_engine, "load_skills_for_chat", no_skills)
    monkeypatch.setattr(skill_context_mod, "load_skills_for_chat", no_skills)

    # Injected translator so no network call is needed.
    english_translation = "Hello! How can I help you today?"

    async def fake_translate(text, source_language, *, ai_config, translate_fn=None):
        assert source_language == "ar"
        return english_translation

    monkeypatch.setattr(language_detector, "translate_to_english", fake_translate)

    conv_row = await Conversation.get(conv.id)
    product_row = await CustomerConfig.get(product.id)
    ai_row = await AIConfig.get(ai_config.id)

    arabic_user_msg = Message(
        conversation_id=conv.id,
        role="USER",
        content="السلام عليكم، أريد معرفة سعر الخدمة.",
    )
    await arabic_user_msg.insert()

    collected: list[str] = []
    async for token in bot_engine.process_message(
        conv_row, arabic_user_msg, ai_row, customer_config=product_row
    ):
        collected.append(token)
    client_facing = "".join(collected)

    # 1. What streamed to the client was Arabic.
    assert client_facing.strip() == arabic_reply

    # 2. The stored assistant record is English.
    assistant = (
        await Message.find(
            Message.conversation_id == conv.id, Message.role == "ASSISTANT"
        )
        .sort(-Message.created_at)
        .first_or_none()
    )

    assert assistant.content == english_translation
    assert isinstance(assistant.extra_data, dict)
    assert assistant.extra_data.get("client_language") == "ar"
    assert assistant.extra_data.get("client_content") == arabic_reply

    # 3. The system prompt sent to the LLM instructed Arabic reply.
    first_call = _StubProvider.captured_calls[0]
    system_blob = "\n".join(
        m.get("content") or "" for m in first_call if m.get("role") == "system"
    )
    assert "Arabic" in system_blob


# ─── Test 3: fast client pace → shorter typing delay ──────────


@pytest.mark.asyncio
async def test_fast_pace_yields_shorter_delay_than_slow_pace():
    now = datetime.now(timezone.utc)

    def _msgs(gaps_seconds: list[float]) -> list[Message]:
        out: list[Message] = []
        t = now
        # First message at t=0, then each successive at t + gap.
        for i, gap in enumerate([0.0] + gaps_seconds):
            t = t + timedelta(seconds=gap)
            out.append(
                Message(
                    id=f"msg-{i}",
                    conversation_id="cov",
                    role="USER",
                    content=f"m{i}",
                    created_at=t,
                )
            )
        return out

    fast_msgs = _msgs([1.0, 1.5, 2.0])
    slow_msgs = _msgs([90.0, 120.0, 100.0])

    fast_estimate = mimicry_service.estimate_pace(fast_msgs)
    slow_estimate = mimicry_service.estimate_pace(slow_msgs)

    assert fast_estimate.typing_delay_seconds < slow_estimate.typing_delay_seconds
    # Fast should be at the fast anchor; slow should hit the slow anchor.
    assert fast_estimate.typing_delay_seconds == pytest.approx(
        mimicry_service.FAST_DELAY_SECONDS, abs=0.01
    )
    assert slow_estimate.typing_delay_seconds == pytest.approx(
        mimicry_service.SLOW_DELAY_SECONDS, abs=0.01
    )

    # And clamps hold in the degenerate zero-message case.
    empty_delay = mimicry_service.compute_typing_delay([])
    assert mimicry_service.MIN_TYPING_DELAY_SECONDS <= empty_delay <= mimicry_service.MAX_TYPING_DELAY_SECONDS


# ─── Test 4: memory_service refresh writes/updates the row ────


@pytest.mark.asyncio
async def test_summary_refresh_writes_and_updates_row():
    product, _ = await _seed_product_and_ai_config(memory_window_n=6)
    conv = await _seed_conversation_with_messages(product, message_count=30)

    summarize_calls: list[str] = []

    async def fake_summarize(prompt: str) -> str:
        summarize_calls.append(prompt)
        # Include a snippet of what came in so we can assert refresh behaviour.
        return f"SUMMARY_{len(summarize_calls)}"

    conv_row = await Conversation.get(conv.id)
    row = await memory_service.maybe_refresh_summary(
        conv_row,
        memory_window_n=6,
        ai_config=None,
        product_id=product.id,
        summarize_fn=fake_summarize,
    )
    assert row is not None
    assert row.summary == "SUMMARY_1"
    assert row.covers_message_count == 24  # 30 total − 6 raw window

    # A second call immediately after should NOT re-run (below refresh threshold).
    conv_row = await Conversation.get(conv.id)
    row_again = await memory_service.maybe_refresh_summary(
        conv_row,
        memory_window_n=6,
        ai_config=None,
        product_id=product.id,
        summarize_fn=fake_summarize,
    )
    assert len(summarize_calls) == 1
    assert row_again is not None
    assert row_again.summary == "SUMMARY_1"

    # Add enough new messages to cross the refresh threshold.
    base = datetime.now(timezone.utc)
    for i in range(memory_service.SUMMARY_REFRESH_THRESHOLD + 1):
        await Message(
            conversation_id=conv.id,
            role="USER",
            content=f"burst {i}",
            created_at=base + timedelta(seconds=i),
        ).insert()

    conv_row = await Conversation.get(conv.id)
    row_updated = await memory_service.maybe_refresh_summary(
        conv_row,
        memory_window_n=6,
        ai_config=None,
        product_id=product.id,
        summarize_fn=fake_summarize,
    )
    assert len(summarize_calls) == 2
    assert row_updated is not None
    assert row_updated.summary == "SUMMARY_2"
    assert row_updated.covers_message_count > 24


# ─── Test 5: language_detector heuristic ──────────────────────


def test_language_detector_heuristic():
    assert language_detector.detect_language("Hello there") == "en"
    assert language_detector.detect_language("مرحبا كيف حالك") == "ar"
    # Mixed message with both scripts represented meaningfully.
    assert language_detector.detect_language("Hello مرحبا welcome أهلا") == "mixed"
    # Empty / punctuation-only → default English.
    assert language_detector.detect_language("") == "en"
    assert language_detector.detect_language("!!! 123 ???") == "en"

    # dominant_reply_language collapses mixed to the product default.
    assert language_detector.dominant_reply_language("Hello مرحبا", "ar") == "ar"
    assert language_detector.dominant_reply_language("Hello مرحبا", "en") == "en"
