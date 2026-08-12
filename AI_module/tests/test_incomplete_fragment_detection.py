"""Incomplete-message ("still typing") fragment detection — `services/
debounce_service.py::looks_like_incomplete_fragment` and its two callers.

Live-issue fix: a real client sent "Can you help me with a" then "report on
digital marketing trends" as two separate messages, and the bot replied
after the first — a 6-word message ending on a dangling article ("a") was
never checked against `_DANGLING_TRAILING_WORD_RE` at all, because that
check was gated behind `len(words) <= 4`. Fixed by promoting the "ends on a
closed-class word" check (articles/prepositions/conjunctions/auxiliary-
modal verbs — a fixed, exhaustive set, not a curated phrase list) to apply
regardless of message length, and extended `_DANGLING_RELATIVE_CLAUSE_RE`
to also cover subordinating conjunctions (not just relative pronouns)
immediately followed by a personal pronoun ("wondering if you").

Pure functions, no DB/network involved — no Mongo fixture needed, except
the one end-to-end test at the bottom that drives the real WhatsApp webhook
path (`services/whatsapp_channel_service.py::handle_whatsapp_webhook`,
phone-number-keyed -- no conversation-id continuity concerns the widget
endpoint has), same pattern as `tests/test_phase2_message_pipeline.py`'s
own debounce-batching tests.
"""

from __future__ import annotations

import asyncio
import json
import uuid

import pytest

from app.services import debounce_service, whatsapp_channel_service
from app.services.debounce_service import (
    INCOMPLETE_FRAGMENT_WAIT_SECONDS,
    combine_recent_fragments,
    effective_debounce_window,
    looks_like_incomplete_fragment,
)

# ─── The exact live-issue report ────────────────────────────────────────

INCOMPLETE_CASES = [
    # The exact reported bug: a longer message ending on a dangling article.
    "Can you help me with a",
    # Pre-existing working cases from the bug report (must not regress).
    "I have",
    "I want",
    "About us",
    "Could be",
    # Intent verb + dangling FUNCTION word stays flagged (closed-class
    # check) even though "verb + one content word" no longer is.
    "i need a",
    "i want to",
    "hi i want",
    # Ends on an article, any length.
    "I would like to know the",
    "please tell me the price of the",
    "send me the",
    # Ends on a preposition, any length.
    "can you check the price for",
    "this is going to be about",
    # Ends on a conjunction, any length.
    "I have a question and",
    "I really need this because",
    # Ends on an auxiliary/modal verb.
    "I was wondering if I should",
    "let me know if you can",
    # Subordinating conjunction + pronoun, nothing after (the verb is missing).
    "I was wondering if you",
    "let me know when we",
    "an assignment that I",
    "the report which we",
]


@pytest.mark.parametrize("text", INCOMPLETE_CASES)
def test_flags_incomplete_messages_regardless_of_length(text):
    assert looks_like_incomplete_fragment(text) is True


# ─── Complete messages that must NOT be delayed (false-positive guards) ──

COMPLETE_CASES = [
    # The reported bug's own follow-up, once combined, is complete.
    "Can you help me with a report on digital marketing trends",
    "I need help with an essay on renewable energy",
    "report on digital marketing trends",
    # Real sales/negotiation phrases from this session's own live testing --
    # must keep replying immediately, not get delayed by this fix.
    "this is too much",
    "but price is high",
    # Intent verb + ONE complete object word IS a complete statement -- the
    # old `\S{0,30}$` tail held "no i need discount" for 90s mid-negotiation
    # (live transcript: the bot appeared to stop replying, the client sent
    # "?", and the superseded turn produced a generic LLM reply instead of
    # the next ladder stage). A genuinely dangling trailing word after the
    # verb is a function word ("i need a", "i want to") and stays flagged
    # via the closed-class check.
    "no i need discount",
    "i need discount",
    "i want refund",
    "i need help",
    "my order ABC-123",
    "it's about marketing",
    "my budget is $1000",
    "no my budget is $50",
    "is there any discount on it",
    "are you a bot",
    "you are a bot",
    "what is my order status",
    "what time does it close",
    "let me think about it",
    "the report should cover",
    # Trailing punctuation always means "intentionally complete".
    "I want a refund.",
    # Personal pronouns legitimately end plenty of complete sentences.
    "I trust you",
    "I love you",
    # Known-complete short replies / order-id-like tokens.
    "hi",
    "yes",
    "ok",
    "stripe",
    "ORD-2001",
]


@pytest.mark.parametrize("text", COMPLETE_CASES)
def test_does_not_flag_complete_messages(text):
    assert looks_like_incomplete_fragment(text) is False


def test_empty_and_whitespace_only_are_not_flagged():
    assert looks_like_incomplete_fragment("") is False
    assert looks_like_incomplete_fragment("   ") is False
    assert looks_like_incomplete_fragment(None) is False  # type: ignore[arg-type]


# ─── Combining + debounce-window integration ────────────────────────────


def test_combine_recent_fragments_joins_the_split_sentence():
    combined = combine_recent_fragments(
        "report on digital marketing trends",
        preceding_texts_newest_first=["Can you help me with a"],
    )
    assert combined == "Can you help me with a report on digital marketing trends"
    assert looks_like_incomplete_fragment(combined) is False


def test_combine_recent_fragments_stops_at_first_complete_prior_message():
    combined = combine_recent_fragments(
        "report on digital marketing trends",
        preceding_texts_newest_first=["ok thanks", "Can you help me with a"],
    )
    # "ok thanks" already read as complete on its own -- anything further
    # back belongs to unrelated prior history, not this still-open thought.
    assert combined == "report on digital marketing trends"


def test_effective_debounce_window_extends_for_incomplete_fragment():
    assert effective_debounce_window(2.0, "Can you help me with a") == INCOMPLETE_FRAGMENT_WAIT_SECONDS
    assert effective_debounce_window(2.0, "hi there") == 2.0


def test_effective_debounce_window_never_extends_a_disabled_window():
    # base_window <= 0 is the test-suite convention for "debounce disabled".
    assert effective_debounce_window(0, "Can you help me with a") == 0


# ─── End-to-end: the exact reported bug, through the real WhatsApp webhook
# path (phone-number-keyed conversation, no id-continuity concerns) ───────


def _whatsapp_text_payload(message_id: str, sender: str, text: str) -> bytes:
    payload = {
        "entry": [
            {"changes": [{"value": {"messages": [{"id": message_id, "from": sender, "type": "text", "text": {"body": text}}]}}]}
        ]
    }
    return json.dumps(payload).encode()


@pytest.fixture
def _fast_fragment_wait(monkeypatch):
    """Shrinks the 90s incomplete-fragment wait to something a test can
    actually sleep through -- the fix under test is the *classification*
    logic, not the wait duration itself."""
    monkeypatch.setattr(debounce_service, "INCOMPLETE_FRAGMENT_WAIT_SECONDS", 2.0)


@pytest.fixture
def _patch_llm_and_send(monkeypatch):
    from app.channels.whatsapp_adapter import WhatsAppAdapter

    sent_replies: list[tuple[str, str]] = []

    async def fake_send_reply(self, channel_config, sender_id, text):
        sent_replies.append((sender_id, text))

    monkeypatch.setattr(WhatsAppAdapter, "send_reply", fake_send_reply)

    process_calls: list[str] = []

    async def fake_process_message(
        conversation,
        message,
        ai_config,
        customer_config=None,
        skill_ids_override=None,
        effective_text=None,
        folded_message_ids=None,
    ):
        process_calls.append(message.content or "")
        yield "Mocked bot reply."

    monkeypatch.setattr(whatsapp_channel_service, "process_message", fake_process_message)
    return {"sent_replies": sent_replies, "process_calls": process_calls}


async def _await_background_tasks() -> None:
    pending = list(whatsapp_channel_service._background_tasks)
    if pending:
        await asyncio.gather(*pending)


@pytest.mark.asyncio
async def test_widget_superseded_fragment_folds_into_next_turn(
    client, _fast_fragment_wait, monkeypatch
):
    """The widget-path mirror of the WhatsApp folding below -- previously
    MISSING there: when a held fragment was superseded by a follow-up, the
    widget endpoint processed the follow-up ALONE. Live transcript: "no i
    need discount" (held as incomplete under the old regex) then "?" -- the
    turn routed on just "?", the discount objection was never seen, and a
    generic LLM reply landed mid-negotiation. The endpoint must fold
    still-incomplete preceding fragments into the turn's effective text."""
    import app.bot.engine as bot_engine
    from app.mongo.documents.customer import CustomerConfig
    from tests.conftest import _make_user

    calls: list[dict] = []

    async def fake_process_message(
        conversation,
        message,
        ai_config,
        customer_config=None,
        skill_ids_override=None,
        effective_text=None,
        folded_message_ids=None,
    ):
        calls.append(
            {
                "content": message.content,
                "effective_text": effective_text,
                "folded": folded_message_ids,
            }
        )
        yield "Mocked bot reply."

    monkeypatch.setattr(bot_engine, "process_message", fake_process_message)

    user = await _make_user(f"widget-frag-{uuid.uuid4().hex[:8]}")
    product = CustomerConfig(
        name="Widget Fragment Product", user_id=user.id, enabled=True, debounce_window_seconds=1
    )
    await product.insert()
    visitor = f"visitor_{uuid.uuid4().hex[:8]}"

    r0 = await client.post(
        f"/api/widget/{product.id}/chat",
        json={"message": "hello", "visitor_token": visitor},
    )
    assert r0.status_code == 200
    conversation_id = r0.json().get("conversation_id") or r0.json().get("conversationId")
    assert conversation_id
    calls.clear()

    async def _send(text: str):
        return await client.post(
            f"/api/widget/{product.id}/chat",
            json={"message": text, "visitor_token": visitor, "conversation_id": conversation_id},
        )

    # "i need a" is held (dangling article, shrunk wait 2s); the follow-up
    # 0.3s later supersedes it and must carry the whole thought.
    first = asyncio.create_task(_send("i need a"))
    await asyncio.sleep(0.3)
    second = asyncio.create_task(_send("discount on my essay please"))
    r1, r2 = await asyncio.gather(first, second)
    payloads = [r1.json(), r2.json()]

    assert sum(1 for p in payloads if p.get("superseded")) == 1
    assert len(calls) == 1  # one reply for the burst, not one per message
    assert calls[0]["effective_text"] == "i need a discount on my essay please"
    assert calls[0]["folded"], "the held fragment's id must be folded into the turn"


@pytest.mark.asyncio
async def test_split_sentence_produces_one_reply_not_a_premature_one(
    _fast_fragment_wait, _patch_llm_and_send
):
    """The exact reported conversation: "Can you help me with a" then,
    shortly after, "report on digital marketing trends" -- must produce
    exactly ONE reply, generated from the combined text, not an immediate
    (wrong) reply to the first fragment alone."""
    from app.mongo.documents.channel import Channel
    from app.mongo.documents.customer import CustomerConfig
    from app.mongo.documents.message import Message
    from tests.conftest import _make_user

    doubles = _patch_llm_and_send
    user = await _make_user(f"fragment-user-{uuid.uuid4().hex[:8]}")
    # Non-zero base window -- 0 is the test-suite convention for "debounce
    # disabled entirely" (effective_debounce_window short-circuits and never
    # escalates to the incomplete-fragment wait in that case, see its own
    # docstring), which would defeat the point of this test.
    product = CustomerConfig(
        name="Fragment Test Product", user_id=user.id, enabled=True, debounce_window_seconds=1
    )
    await product.insert()
    channel = Channel(
        user_id=user.id,
        name="Fragment Test Channel",
        channel_type="whatsapp",
        enabled=True,
        config={"customer_id": product.id, "phone_number_id": "1234567890", "access_token": "test-token"},
    )
    await channel.insert()
    sender = "15550001234"

    await whatsapp_channel_service.handle_whatsapp_webhook(
        channel,
        body=_whatsapp_text_payload(f"wamid.{uuid.uuid4().hex}", sender, "Can you help me with a"),
        client_ip="127.0.0.1",
    )
    # Well within the (shrunk) 0.4s incomplete-fragment wait -- simulates
    # the client finishing their thought a couple of seconds later.
    await asyncio.sleep(0.1)
    await whatsapp_channel_service.handle_whatsapp_webhook(
        channel,
        body=_whatsapp_text_payload(f"wamid.{uuid.uuid4().hex}", sender, "report on digital marketing trends"),
        client_ip="127.0.0.1",
    )

    await _await_background_tasks()

    assert len(doubles["process_calls"]) == 1
    assert len(doubles["sent_replies"]) == 1
    # The reply was generated against the *combined*, now-complete thought,
    # not a premature reply to the dangling first fragment alone.
    assert doubles["process_calls"][0] == "report on digital marketing trends"

    rows = await Message.find(Message.role == "USER").to_list()
    assert len(rows) == 2
