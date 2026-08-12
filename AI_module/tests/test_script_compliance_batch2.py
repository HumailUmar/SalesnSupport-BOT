"""DSS Sales Bot Script — §1 after-hours, S5 bank details, S9 language,
S10 CRM-unavailable, S12 module escalation, S4 urgent-order override.

Pure unit tests where the subject is a pure function; the integration side
of the CRM-unavailable path lives in ``test_sales_payment_flow.py``.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from app.mongo.documents.conversation import Conversation
from app.services import language_detector, negotiation_service, outbound_guard


def _conv(**kwargs) -> Conversation:
    return Conversation(id=str(uuid.uuid4()), status="ACTIVE", **kwargs)


_NO_EMOJI = SimpleNamespace(emoji_enabled=False, agent_name=None, business_name=None)


# ═══ S5/§1 — "never share bank account details manually in chat" ═════════

@pytest.mark.parametrize(
    "text",
    [
        "Send it to IBAN AE070331234567890123456",
        "Account number: 01234567890",
        "transfer to my a/c 9988776655",
        "sort code 12-34-56",
        "our SWIFT is MEZNPKKA123",
    ],
)
def test_bank_details_are_redacted(text):
    """S5: "Never share bank account details manually in chat — always via
    secure payment link only." Enforced on the way out because it is the one
    thing the model could produce that is irreversible: money leaving through
    an unofficial channel."""
    scrubbed = outbound_guard.scrub(text, _NO_EMOJI)
    assert outbound_guard.BANK_DETAILS_REPLACEMENT in scrubbed


@pytest.mark.parametrize(
    "text",
    [
        "Your link: https://pay.example.com/stripe/abc123 — total AED 1,090.00",
        "Your Order ID is ORD-1042 and the deadline is 24/07/2026",
        "Payment received. Your Order ID is DSS-2026-0042.",
        "I can take payment on account of the discount we agreed",
        "The total is AED 1,090.00 including 5% VAT and a 4% transaction fee.",
    ],
)
def test_legitimate_payment_text_is_not_redacted(text):
    """A false positive here mangles the single most important message in the
    funnel -- the one carrying the payment link."""
    assert outbound_guard.scrub(text, _NO_EMOJI) == text


def test_redaction_is_a_single_pass():
    """Two separate passes let the second pattern match the first's
    replacement and redact it again, producing a doubled sentence."""
    once = outbound_guard.redact_bank_details("Send to IBAN AE070331234567890123456 now")
    assert once.count(outbound_guard.BANK_DETAILS_REPLACEMENT) == 1
    assert outbound_guard.redact_bank_details(once) == once


# ═══ S9 — reply in the client's DOMINANT language ════════════════════════

def test_mixed_message_follows_the_dominant_script():
    """S9/BRD F11: "If client mixes Arabic and English (common in UAE) — bot
    matches the **dominant** language used."

    This used to collapse every mixed message to the product's configured
    default, which in the UAE -- where mixing is the norm -- meant a mostly
    Arabic message got an English reply on an English-default product,
    exactly the case the rule exists for.
    """
    mostly_arabic = "مرحبا انا احتاج مساعدة في assignment"
    assert language_detector.detect_language(mostly_arabic) == "mixed"
    assert language_detector.dominant_reply_language(mostly_arabic, "en") == "ar"

    mostly_english = "Hi, I need help with my assignment شكرا"
    assert language_detector.dominant_reply_language(mostly_english, "en") == "en"


def test_pure_languages_are_unaffected():
    assert language_detector.dominant_reply_language("I need an essay", "en") == "en"
    assert language_detector.dominant_reply_language("أحتاج مقالا من فضلك", "en") == "ar"


def test_default_is_only_the_tiebreak():
    """Used for a genuinely 50/50 message and for text with no letters at
    all -- never as a substitute for a language the client actually used."""
    assert language_detector.dominant_reply_language("???", "ar") == "ar"
    assert language_detector.dominant_reply_language("", "en") == "en"


@pytest.mark.asyncio
async def test_scripted_replies_are_translated_for_the_client():
    """Every scripted sales reply is written in English, so without outbound
    translation an Arabic client got English for the deadline gate, the
    quote, the payment link and the escalation notice."""
    calls: list[tuple[str, str]] = []

    async def _fake(text: str, target: str) -> str:
        calls.append((text, target))
        return "ARABIC:" + text

    out = await language_detector.translate_from_english(
        "Could you let me know your deadline for this?",
        "ar",
        ai_config=None,
        translate_fn=_fake,
    )
    assert out.startswith("ARABIC:")
    assert calls and calls[0][1] == "ar"


@pytest.mark.asyncio
async def test_outbound_translation_is_a_no_op_for_english():
    async def _fail(text: str, target: str) -> str:  # pragma: no cover
        raise AssertionError("must not translate for an English client")

    text = "Here's your secure payment link."
    assert await language_detector.translate_from_english(
        text, "en", ai_config=None, translate_fn=_fail
    ) == text


@pytest.mark.asyncio
async def test_outbound_translation_falls_back_to_english_on_failure():
    """A client seeing an English price is recoverable; a client seeing
    nothing is not."""
    async def _boom(text: str, target: str) -> str:
        raise RuntimeError("provider down")

    text = "Your total is AED 1,090.00."
    assert await language_detector.translate_from_english(
        text, "ar", ai_config=None, translate_fn=_boom
    ) == text


# ═══ S4 stage 4 — urgent orders override the 50/50 offer ════════════════

@pytest.mark.parametrize(
    "script_text",
    [
        "I can arrange a flexible 50/50 payment plan — half now, half on delivery.",
        "We could do half now and half on delivery.",
        "A 50 / 50 split works for most clients.",
    ],
)
def test_fifty_fifty_offer_is_detected_in_relayed_script(script_text):
    """Read off the script TEXT, not the stage number: stage sequencing is
    Engine Room's, and hardcoding "stage 3 is the 50/50 one" would fork this
    module's assumptions from their configuration."""
    assert negotiation_service.mentions_fifty_fifty_offer(script_text) is True


@pytest.mark.parametrize(
    "script_text",
    [
        "I can offer a revised rate at AED 2,000.",
        "Our team handles full portal management as well.",
        "For a final structured offer, the price comes down to AED 1,500.",
    ],
)
def test_ordinary_stages_are_not_mistaken_for_a_fifty_fifty_offer(script_text):
    assert negotiation_service.mentions_fifty_fifty_offer(script_text) is False


def test_urgent_note_is_the_scripted_wording():
    assert "full payment upfront" in negotiation_service.URGENT_FULL_PAYMENT_NOTE
    assert "as soon as payment is confirmed" in negotiation_service.URGENT_FULL_PAYMENT_NOTE


# ═══ S7 — "full conversation memory per client across all sessions" ═════


@pytest.mark.asyncio
async def test_expired_session_keeps_the_summary_but_drops_stale_turns():
    """Two requirements pull in opposite directions and both must hold:

    - Onboarding Guide §19.2: "Beyond timeout: bot starts fresh" — the
      week-old turn-by-turn context goes.
    - DSS Script S7: "if a client returns days or weeks later, the bot
      remembers the entire previous conversation and continues accordingly."

    Returning nothing at all satisfied the first and broke the second: a
    client coming back met a bot with no idea they had ever spoken. The
    rolling summary IS the durable memory, so it survives; the raw turns
    don't.
    """
    from datetime import datetime, timedelta, timezone

    from app.mongo.documents.conversation_summary import ConversationSummary
    from app.mongo.documents.message import Message
    from app.services import memory_service

    conversation = _conv()
    conversation.last_activity_at = datetime.now(timezone.utc) - timedelta(days=7)
    await conversation.insert()
    await Message(
        conversation_id=conversation.id, role="USER", content="an old turn"
    ).insert()
    await ConversationSummary(
        conversation_id=conversation.id,
        summary="Client Sara wanted a business management report, quoted AED 1500.",
    ).insert()

    summary, recent = await memory_service.load_memory_context(
        conversation, memory_window_n=20, session_timeout_hours=24
    )

    assert recent == []  # stale turn-by-turn context dropped
    assert summary is not None and "Sara" in summary  # but the memory survives
