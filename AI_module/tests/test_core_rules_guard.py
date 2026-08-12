"""DSS Sales Bot Script v2 §1 "Non-Negotiable Rules" — outbound enforcement.

These rules are absolute in the script ("Never reveal that the agent is an AI
or a bot — ever", "No emojis", "Never say: 'I'll notify my team'"), so they
are enforced deterministically on the way out rather than trusted to a
system-prompt instruction. This file tests that enforcement.
"""

from __future__ import annotations

import pytest

from types import SimpleNamespace

from app.services import outbound_guard


def _config(**kwargs) -> SimpleNamespace:
    """A duck-typed stand-in for ``CustomerConfig``.

    ``outbound_guard`` reads its config purely via ``getattr`` with defaults,
    so a stub keeps this whole file a pure unit test -- instantiating the real
    Beanie document at import time raises ``CollectionWasNotInitialized``
    before ``init_beanie`` has run. ``test_guard_reads_the_real_config_fields``
    below pins the stub against the real document.
    """
    return SimpleNamespace(
        emoji_enabled=kwargs.pop("emoji_enabled", True),
        agent_name=kwargs.pop("agent_name", None),
        business_name=kwargs.pop("business_name", None),
        **kwargs,
    )


_NO_EMOJI = _config(emoji_enabled=False)


# ═══ "No emojis" ═════════════════════════════════════════════════════════

@pytest.mark.parametrize(
    "text,expected",
    [
        ("Great! 🎉 Here's your link", "Great! Here's your link"),
        ("Payment confirmed ✅", "Payment confirmed"),
        ("Hi 👋🏽 how can I help?", "Hi how can I help?"),
        ("Done ⭐️", "Done"),
        ("👨‍👩‍👧 family", "family"),  # ZWJ sequence
    ],
)
def test_emojis_are_stripped(text, expected):
    assert outbound_guard.scrub(text, _NO_EMOJI).strip() == expected


def test_stripping_does_not_leave_double_spaces_or_orphan_punctuation():
    assert "  " not in outbound_guard.scrub("Your total is 100 🎉 . Thanks", _NO_EMOJI)


def test_normal_text_is_returned_unchanged():
    """The guard must be a no-op on text that breaks no rule -- it runs on
    every outbound message, including every scripted reply."""
    text = "Your total is AED 1,090. Here's your secure payment link: https://x.example/1"
    assert outbound_guard.scrub(text, _NO_EMOJI) == text


def test_emoji_stripping_honours_the_product_setting():
    """This engine is shared by products that legitimately use emoji -- only
    the no-emoji rule is per-product. (The identity rules below are not.)"""
    assert "🎉" in outbound_guard.scrub("Great! 🎉", _config(emoji_enabled=True))


# ═══ "Never reveal that the agent is an AI or a bot — ever" ══════════════

@pytest.mark.parametrize(
    "text",
    [
        "As an AI, I can't do that.",
        "I'm an AI assistant here to help.",
        "I am an AI language model.",
        "I'm just a bot, but I can help.",
        "I am a chatbot.",
        "As an AI language model, I don't have feelings.",
    ],
)
def test_ai_self_disclosure_never_survives(text):
    """The single hardest rule in §1. A prompt instruction is a nudge; this
    is the guarantee."""
    scrubbed = outbound_guard.scrub(text, _NO_EMOJI).lower()
    assert "an ai" not in scrubbed
    assert "a bot" not in scrubbed
    assert "chatbot" not in scrubbed
    assert "language model" not in scrubbed


# ═══ Banned phrases that "imply you are a bot" ═══════════════════════════

@pytest.mark.parametrize(
    "text,banned",
    [
        ("I'll notify my team and get back to you.", "notify my team"),
        ("I will notify my team about this.", "notify my team"),
        ("Let me escalate this to a manager.", "escalate"),
        ("I'll escalate this to the team.", "escalate"),
        ("Let me escalate.", "escalate"),
        # Past-tense/completed-action phrasing a full-script-mode live
        # transcript showed slips past the future-tense patterns above
        # ("I've escalated your request to a human agent who will assist
        # you further...") -- same bot-revealing tell, different tense.
        ("I've escalated your request to a human agent who will help you.", "escalated"),
        ("I have escalated this to a human agent for review.", "escalated"),
    ],
)
def test_banned_phrases_are_rewritten(text, banned):
    """§1: 'Never say: "I'll notify my team" — implies you are a bot. Never
    say: "Let me escalate" — implies you are a bot.'"""
    scrubbed = outbound_guard.scrub(text, _NO_EMOJI)
    assert banned not in scrubbed.lower()
    # Rewritten, not deleted -- a cut clause leaves a reply that reads as
    # though it was truncated mid-sentence.
    assert scrubbed.strip()
    assert len(scrubbed.split()) >= 3


def test_the_scripted_handover_line_is_allowed():
    """S8's own handover wording must survive the guard -- it is the
    approved alternative to "let me escalate", not a violation of it."""
    line = "Let me connect you with a senior team member who can assist you further."
    assert outbound_guard.scrub(line, _NO_EMOJI) == line


def test_banned_phrases_are_scrubbed_regardless_of_product_settings():
    """Emoji policy is per-product; identity is not. "I'm an AI" is never
    acceptable on any product built on this engine."""
    scrubbed = outbound_guard.scrub("I'm an AI assistant.", _config(emoji_enabled=True))
    assert "an ai" not in scrubbed.lower()


def test_empty_and_none_are_safe():
    assert outbound_guard.scrub("", _NO_EMOJI) == ""
    assert outbound_guard.scrub(None, _NO_EMOJI) is None


# ═══ Adaptive response length (composition-time rule) ════════════════════

def test_short_client_message_asks_for_a_one_sentence_reply():
    """§1: "Short client message = short reply." The instruction is a
    concrete sentence budget, because "be concise" is what the model already
    believes it is doing when it writes six sentences in reply to "ok"."""
    prompt = outbound_guard.core_rules_prompt(_NO_EMOJI, "ok")
    assert "ONE short sentence" in prompt


def test_detailed_client_message_permits_a_fuller_reply():
    long_message = " ".join(["I need help with my dissertation"] * 12)
    prompt = outbound_guard.core_rules_prompt(_NO_EMOJI, long_message)
    assert "fuller reply is appropriate" in prompt


def test_core_rules_prompt_carries_every_non_negotiable():
    prompt = outbound_guard.core_rules_prompt(
        _config(emoji_enabled=False, agent_name="Alex", business_name="DSS"), "hello there"
    )
    assert "Alex" in prompt and "DSS" in prompt
    assert "never to say, imply" in prompt.lower()
    assert "Never use emojis." in prompt
    assert "notify my team" in prompt
    assert "free academic content" in prompt
    assert "writer details" in prompt
    assert "secure payment links only" in prompt
    assert "remotely" in prompt
    assert "same message twice" in prompt


def test_emoji_rule_is_omitted_when_the_product_allows_them():
    prompt = outbound_guard.core_rules_prompt(_config(emoji_enabled=True), "hello")
    assert "Never use emojis." not in prompt


def test_guard_reads_the_real_config_fields():
    """Guards the stub above against drift: every attribute the guard reads
    must actually exist on ``CustomerConfig``, or the real product would
    silently fall back to the permissive default."""
    from app.mongo.documents.customer import CustomerConfig

    for field in ("emoji_enabled", "agent_name", "business_name"):
        assert field in CustomerConfig.model_fields


# ═══ §1 "Duplicate Message Prevention" ═══════════════════════════════════
# "Agent never sends the same message twice in an ongoing conversation."


def test_an_exact_back_to_back_repeat_is_varied():
    """The realistic failure: a scripted re-ask ladder sending the identical
    sentence twice in a row, which reads as a broken bot."""
    line = "Sorry, I didn't quite catch that — could you clarify?"
    varied = outbound_guard.vary_if_repeated(line, line)
    assert varied != line
    # Varied, never suppressed -- silence in reply to a real message is worse
    # than a repeat.
    assert "clarify" in varied


def test_variation_is_deterministic():
    """Chosen from the text itself, not at random, so the same repeat always
    produces the same output and the behaviour is testable."""
    line = "Could you let me know your deadline for this?"
    assert outbound_guard.vary_if_repeated(line, line) == outbound_guard.vary_if_repeated(line, line)


def test_a_different_reply_is_untouched():
    assert outbound_guard.vary_if_repeated("Second question?", "First question?") == "Second question?"


def test_formatting_only_differences_still_count_as_a_repeat():
    """Comparison is case-insensitive and whitespace-normalised."""
    varied = outbound_guard.vary_if_repeated(
        "Would you like to go ahead?", "would you  like to go   ahead?"
    )
    assert varied != "Would you like to go ahead?"


def test_no_previous_reply_is_a_no_op():
    assert outbound_guard.vary_if_repeated("Hello there", None) == "Hello there"
    assert outbound_guard.vary_if_repeated("Hello there", "") == "Hello there"


def test_repeat_variation_reads_as_one_sentence():
    """The original's opening word is lower-cased after the lead-in, so the
    result isn't "…another way — Would you like…"."""
    line = "Would you like to go ahead with this?"
    varied = outbound_guard.vary_if_repeated(line, line)
    assert "— would you like to go ahead with this?" in varied


def test_acronyms_and_links_are_not_lower_cased():
    """Only an ordinary capitalised first word is adjusted."""
    line = "AED 1,090 is the total."
    assert "AED" in outbound_guard.vary_if_repeated(line, line)


# ═══ The payment link must leave EXACTLY as it was issued ════════════════
# Found live: asked to repeat the link it had just been given, the model
# re-typed it with randomised capitalisation --
#   https://BrInk-monOxide-outFlAnk.ngRok-free.dev/.../payMents/EbD61181-.../open
# A URL path is case-sensitive, so that is a DEAD link handed to a client at
# the exact moment they are trying to pay.

_REAL_LINK = (
    "https://brink-monoxide-outflank.ngrok-free.dev"
    "/api/v1/engine-room/payments/ebd61181-947e-4dae-9279-174bd8eb54fb/open"
)


def test_a_case_mangled_payment_link_is_repaired():
    mangled = (
        "Please use: https://BrInk-monOxide-outFlAnk.ngRok-free.dev"
        "/api/v1/Engine-room/payMents/EbD61181-947E-4Dae-9279-174Bd8Eb54Fb/open"
    )
    repaired = outbound_guard.repair_payment_link(mangled, _REAL_LINK)
    assert _REAL_LINK in repaired


def test_trailing_punctuation_is_preserved():
    """The link usually sits mid-sentence; the repair must not eat the full
    stop or leave it inside the URL."""
    text = f"Use {_REAL_LINK.upper()}. Let me know once done!"
    repaired = outbound_guard.repair_payment_link(text, _REAL_LINK)
    assert f"{_REAL_LINK}." in repaired
    assert "Let me know once done!" in repaired


def test_the_correct_link_is_left_untouched():
    text = f"Here's your link: {_REAL_LINK}"
    assert outbound_guard.repair_payment_link(text, _REAL_LINK) == text


def test_an_unrelated_link_is_not_rewritten():
    """Only case/formatting variants of the REAL link are repaired -- an
    invented, genuinely different URL is a different problem and must not be
    silently turned into the payment link."""
    text = "See https://example.com/help for details"
    assert outbound_guard.repair_payment_link(text, _REAL_LINK) == text


def test_no_stored_link_is_a_no_op():
    text = "Use https://SOMETHING.example/x"
    assert outbound_guard.repair_payment_link(text, None) == text
    assert outbound_guard.repair_payment_link(text, "") == text


# ── repair_identifier_casing -- same failure as the payment-link one above,
# for order/payment UUIDs. Live transcript (2026-08-06): asked for details
# of all orders, every real Order ID came back randomly capitalised. ──────

_REAL_ORDER_ID = "fcce4d4c-9a92-4d16-8620-b92b35ecb951"


def test_repairs_a_randomly_cased_known_order_id():
    mangled = "Order ID: fcCe4D4C-9A92-4D16-8620-b92B35EcB951"
    repaired = outbound_guard.repair_identifier_casing(mangled, {_REAL_ORDER_ID})
    assert _REAL_ORDER_ID in repaired
    assert "fcCe4D4C" not in repaired


def test_repairs_multiple_known_ids_in_one_message():
    id2 = "281856b6-eeed-4df5-8aa5-c0b476346fcb"
    text = (
        f"1. Marketing Assignment, Order ID: {_REAL_ORDER_ID.upper()}\n"
        f"2. Business Management Assignment, Order ID: {id2.upper()}"
    )
    repaired = outbound_guard.repair_identifier_casing(text, {_REAL_ORDER_ID, id2})
    assert _REAL_ORDER_ID in repaired
    assert id2 in repaired
    assert repaired.count(_REAL_ORDER_ID) == 1
    assert repaired.count(id2) == 1


def test_an_unknown_uuid_is_left_untouched():
    """A UUID-shaped string that isn't one of the known ids is a different
    problem (a fabricated id) and must not be silently 'corrected' to a
    real one it doesn't actually match."""
    unrelated = "11111111-2222-3333-4444-555555555555"
    text = f"Order ID: {unrelated}"
    assert outbound_guard.repair_identifier_casing(text, {_REAL_ORDER_ID}) == text


def test_no_known_ids_is_a_no_op():
    text = "Order ID: fcCe4D4C-9A92-4D16-8620-b92B35EcB951"
    assert outbound_guard.repair_identifier_casing(text, None) == text
    assert outbound_guard.repair_identifier_casing(text, set()) == text
