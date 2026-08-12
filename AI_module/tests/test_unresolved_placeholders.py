"""No raw ``[Token]`` ever reaches a client — Support Bot Script §7.6.

A Question Bank ``bot_response`` is sent verbatim, so a placeholder whose
backing CRM field is empty used to be delivered as-is. Observed live against
the real Engine Room, on an order with no ``revised_deadline_date``:

    "Please accept my sincere apologies for the delay. Our team identified
     some points for improvement during final review and has sent the file
     back for refinement. Your updated file will be ready by [Revised Date]."

§7.6 has an exact answer for that case ("Our team will confirm the revised
delivery date with you shortly." plus a team notification), and nothing should
ship raw brackets regardless of which token is missing.

Pure unit tests — `scrub_unresolved` is a pure function of its input.
"""

from __future__ import annotations

import pytest

from app.services import order_placeholders


DELAY_SCENARIO = (
    "Please accept my sincere apologies for the delay. Our team identified "
    "some points for improvement during final review and has sent the file "
    "back for refinement. Your updated file will be ready by [Revised Date]."
)


# ─── The live case ─────────────────────────────────────────────────────


def test_the_live_leak_becomes_the_scripted_line():
    cleaned, tokens = order_placeholders.scrub_unresolved(DELAY_SCENARIO)

    assert "[" not in cleaned
    assert cleaned.endswith(order_placeholders.REVISED_DEADLINE_PENDING_MESSAGE)
    # The approved wording either side of the placeholder survives verbatim.
    assert cleaned.startswith("Please accept my sincere apologies for the delay.")
    assert "sent the file back for refinement." in cleaned
    assert tokens == ["revised date"]
    assert order_placeholders.mentions_revised_deadline(tokens) is True


def test_the_replacement_keeps_its_separating_space():
    """The sentence regex leaves the separator at the START of the following
    sentence, so a naive replacement glued "...refinement." directly onto
    "Our team will..." with no space between them."""
    cleaned, _ = order_placeholders.scrub_unresolved(DELAY_SCENARIO)

    assert "refinement. Our team will confirm" in cleaned
    assert "refinement.Our" not in cleaned


def test_both_revised_deadline_token_spellings_are_handled():
    for token in ("[Revised Date]", "[Revised Deadline Date]"):
        cleaned, tokens = order_placeholders.scrub_unresolved(
            f"Your revised file will be ready by {token}."
        )
        assert cleaned == order_placeholders.REVISED_DEADLINE_PENDING_MESSAGE
        assert order_placeholders.mentions_revised_deadline(tokens) is True


# ─── Everything else ───────────────────────────────────────────────────


def test_a_non_revised_token_drops_only_its_own_sentence():
    """A sentence built around a fact we do not have is a sentence we cannot
    honestly say — but the rest of the approved wording is fine."""
    cleaned, tokens = order_placeholders.scrub_unresolved(
        "Your order is due on [Order Deadline Date]. Let me know if you need anything else."
    )

    assert cleaned == "Let me know if you need anything else."
    assert tokens == ["order deadline date"]


def test_dropping_everything_falls_back_neutrally_not_to_the_delivery_line():
    """Answering a payment question with "we'll confirm the revised delivery
    date" is a non-sequitur — the fallback has to match what was asked."""
    cleaned, tokens = order_placeholders.scrub_unresolved(
        "Your next payment of [Amount] is due on [Due Date]."
    )

    assert cleaned == order_placeholders.MISSING_DETAIL_MESSAGE
    assert tokens == ["amount", "due date"]
    assert order_placeholders.mentions_revised_deadline(tokens) is False


def test_multi_line_shape_is_preserved():
    cleaned, _ = order_placeholders.scrub_unresolved(
        "Thank you for your feedback.\n"
        "Your revised file will be ready by [Revised Date].\n"
        "Let us know if anything else is needed."
    )

    assert cleaned == (
        "Thank you for your feedback.\n"
        + order_placeholders.REVISED_DEADLINE_PENDING_MESSAGE
        + "\nLet us know if anything else is needed."
    )


def test_only_one_revised_line_even_with_several_placeholders():
    cleaned, _ = order_placeholders.scrub_unresolved(
        "Your file will be ready by [Revised Date]. "
        "We will deliver on [Revised Deadline Date]."
    )

    assert cleaned.count(order_placeholders.REVISED_DEADLINE_PENDING_MESSAGE) == 1


# ─── The overwhelmingly common case: nothing to do ─────────────────────


@pytest.mark.parametrize(
    "text",
    [
        "Your order ORD-1 is currently in progress.",
        "Thank you for providing your feedback.",
        "",
    ],
)
def test_fully_resolved_text_is_returned_byte_identical(text: str):
    cleaned, tokens = order_placeholders.scrub_unresolved(text)

    assert cleaned == text
    assert tokens == []


def test_unresolved_tokens_is_deduplicated_and_ordered():
    assert order_placeholders.unresolved_tokens(
        "[Revised Date] then [Amount] then [Revised Date]"
    ) == ["revised date", "amount"]
