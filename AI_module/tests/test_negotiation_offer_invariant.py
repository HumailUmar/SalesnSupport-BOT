"""Negotiation-offer monotonicity invariant -- an offer never INCREASES
within the same quote version.

Live transcript: an operations-management quote of AED 2200 was negotiated to
AED 1,980 (a "10% loyalty discount" = extra1*0.9), and the very next stage
came back HIGHER at AED 2,000 (the flat extra2). Engine Room's six price
points (extra1/extra2/fixed_cost/discount1/discount2) are not guaranteed to
decrease monotonically, so a percentage stage can undercut a later flat one.

The fix is contract-based (``services/negotiation_service.py``): every offer
Engine Room's ``/negotiation/advance`` returns (``current_price`` +
``script_text``) is clamped to ``Conversation.lowest_offered_price`` -- state
AND the number displayed in the script -- so the client is never quoted a
higher figure than one already offered in the same quote version. A new quote
(task/deadline/scope change) resets the floor via the negotiation node in
``services/sales_state.py``.

Pure functions -- no Mongo needed (``Conversation`` is a plain pydantic
model here).
"""

from __future__ import annotations

import uuid

import pytest

from app.mongo.documents.conversation import Conversation
from app.services import negotiation_service, sales_state


def _conv() -> Conversation:
    return Conversation(id=str(uuid.uuid4()), status="ACTIVE")


# ─── _rewrite_offer_in_text ────────────────────────────────────────────────


@pytest.mark.parametrize(
    "text, frm, to, expected",
    [
        # Preserves currency word, thousands comma, and decimals.
        (
            "I can offer a revised rate at AED 2,000.00. This reflects our best value.",
            2000.0, 1980.0,
            "I can offer a revised rate at AED 1,980.00. This reflects our best value.",
        ),
        # Dollar, no comma, no decimals.
        ("revised rate at $2000", 2000.0, 1980.0, "revised rate at $1980"),
        # Only the matching token is touched (a stray other number survives).
        (
            "over 24 hours, the price is AED 2,000.00 now",
            2000.0, 1980.0,
            "over 24 hours, the price is AED 1,980.00 now",
        ),
        # No token matches from_price -> unchanged.
        ("the price is AED 2,000.00", 999.0, 800.0, "the price is AED 2,000.00"),
        ("", 2000.0, 1980.0, ""),
    ],
)
def test_rewrite_offer_in_text(text, frm, to, expected):
    assert negotiation_service._rewrite_offer_in_text(text, frm, to) == expected


# ─── note_offered_price (the running floor) ────────────────────────────────


def test_note_offered_price_tracks_running_minimum():
    conv = _conv()
    negotiation_service.note_offered_price(conv, 2200.0)
    assert conv.lowest_offered_price == 2200.0
    negotiation_service.note_offered_price(conv, 1980.0)  # lower -> updates
    assert conv.lowest_offered_price == 1980.0
    negotiation_service.note_offered_price(conv, 2000.0)  # higher -> ignored
    assert conv.lowest_offered_price == 1980.0
    negotiation_service.note_offered_price(conv, None)  # no-op
    assert conv.lowest_offered_price == 1980.0


# ─── _enforce_offer_invariant ──────────────────────────────────────────────


def test_enforce_offer_invariant_clamps_a_higher_next_offer():
    """The exact live bug: floor already at 1980, backend's next stage returns
    2000 -- must hold at 1980 in state AND rewrite the displayed number."""
    conv = _conv()
    conv.lowest_offered_price = 1980.0
    response = {
        "next_stage": 6,
        "current_price": 2000.0,
        "script_text": "I can offer a revised rate at AED 2,000.00. This reflects our best value.",
    }
    out = negotiation_service._enforce_offer_invariant(conv, response)
    assert conv.negotiated_price == 1980.0  # never increased
    assert conv.lowest_offered_price == 1980.0
    assert "1,980.00" in out["script_text"]
    assert "2,000.00" not in out["script_text"]


def test_enforce_offer_invariant_allows_a_lower_next_offer():
    conv = _conv()
    conv.lowest_offered_price = 1980.0
    response = {
        "next_stage": 8,
        "current_price": 1800.0,
        "script_text": "For a final structured offer, the price comes down to AED 1,800.00.",
    }
    out = negotiation_service._enforce_offer_invariant(conv, response)
    assert conv.negotiated_price == 1800.0  # a real reduction is kept
    assert conv.lowest_offered_price == 1800.0
    assert out["script_text"] == response["script_text"]  # untouched


def test_enforce_offer_invariant_ignores_a_stage_with_no_price():
    """Value-prop / process stages carry no structured price -- nothing to
    enforce, negotiated_price left exactly as it was."""
    conv = _conv()
    conv.lowest_offered_price = 1980.0
    conv.negotiated_price = 1980.0
    response = {"next_stage": 7, "script_text": "Our team also handles portal management."}
    negotiation_service._enforce_offer_invariant(conv, response)
    assert conv.negotiated_price == 1980.0


def test_enforce_offer_invariant_first_offer_sets_the_floor():
    conv = _conv()  # no floor yet
    response = {"next_stage": 5, "current_price": 1980.0, "script_text": "down to AED 1,980.00."}
    negotiation_service._enforce_offer_invariant(conv, response)
    assert conv.negotiated_price == 1980.0
    assert conv.lowest_offered_price == 1980.0


def test_enforce_offer_invariant_unfindable_token_does_not_desync_display_and_charge():
    """If the backend's price can't be located in its own script (unexpected
    formatting), relay the backend offer unchanged rather than clamp state and
    leave the displayed number higher -- display and charge must never
    diverge."""
    conv = _conv()
    conv.lowest_offered_price = 1980.0
    response = {
        "next_stage": 6,
        "current_price": 2000.0,
        "script_text": "I can offer a better rate. This reflects our best value.",  # no number
    }
    out = negotiation_service._enforce_offer_invariant(conv, response)
    assert conv.negotiated_price == 2000.0  # not clamped (would desync)
    assert out["script_text"] == response["script_text"]


# ─── quote-version reset (sales_state negotiation node) ─────────────────────


def test_lowest_offered_price_is_in_the_negotiation_node():
    assert "lowest_offered_price" in sales_state.NODE_FIELDS["negotiation"]
    # And therefore reset whenever a new quote invalidates negotiation.
    assert "lowest_offered_price" in sales_state.downstream_fields("quote")
    assert "lowest_offered_price" in sales_state.downstream_fields("deadline")


def test_new_quote_resets_the_offer_floor():
    conv = _conv()
    conv.lowest_offered_price = 1980.0
    conv.negotiated_price = 1980.0
    conv.last_quoted_price = {"extra1": 2200.0, "break_even": 1500.0}
    # A new quote version (task/deadline change) invalidates the negotiation
    # node -- the floor from the old quote must not constrain the new one.
    sales_state.invalidate_downstream(conv, "quote")
    assert conv.lowest_offered_price is None
    assert conv.negotiated_price is None


# ─── End-to-end through advance_negotiation_for_conversation (real contract) ─


class _FakeAdvanceCrmClient:
    """Returns the real ``/negotiation/advance`` contract shape (next_stage,
    script_text, current_price) with a caller-scripted price -- no mock engine
    involved."""

    def __init__(self, *, next_stage: int, current_price: float, script_text: str):
        self._payload = {
            "next_stage": next_stage,
            "current_price": current_price,
            "script_text": script_text,
        }
        self.calls: list[dict] = []

    async def advance_negotiation(self, **kwargs):
        self.calls.append(kwargs)
        return dict(self._payload)


@pytest.mark.asyncio
async def test_advance_clamps_a_backend_offer_that_would_increase():
    """The whole path: floor already at 1980 (the loyalty-discount stage),
    Engine Room's next stage returns a HIGHER 2000 -- the relayed script and
    the stored price are both held at 1980."""
    conv = _conv()
    conv.negotiation_stage = 5
    conv.lowest_offered_price = 1980.0
    conv.negotiated_price = 1980.0
    conv.last_quoted_price = {"extra1": 2200.0, "extra2": 2000.0, "break_even": 1500.0}

    fake = _FakeAdvanceCrmClient(
        next_stage=6,
        current_price=2000.0,
        script_text="I can offer a revised rate at AED 2,000.00. This reflects our best value.",
    )
    response = await negotiation_service.advance_negotiation_for_conversation(conv, crm_client=fake)

    assert conv.negotiation_stage == 6
    assert conv.negotiated_price == 1980.0  # never increased
    assert "1,980.00" in response["script_text"]
    assert "2,000.00" not in response["script_text"]


@pytest.mark.asyncio
async def test_advance_keeps_a_genuine_reduction():
    conv = _conv()
    conv.negotiation_stage = 6
    conv.lowest_offered_price = 1980.0
    conv.negotiated_price = 1980.0
    conv.last_quoted_price = {"extra1": 2200.0, "break_even": 1500.0}

    fake = _FakeAdvanceCrmClient(
        next_stage=8,
        current_price=1800.0,
        script_text="For a final structured offer, the price comes down to AED 1,800.00.",
    )
    response = await negotiation_service.advance_negotiation_for_conversation(conv, crm_client=fake)
    assert conv.negotiated_price == 1800.0
    assert conv.lowest_offered_price == 1800.0
    assert "1,800.00" in response["script_text"]


# ═══ Break-even is an ABSOLUTE floor (business policy, D-1) ══════════════
# Policy, which supersedes BOTH source documents: the bot never prices below
# `break_even` and never hands a budget disagreement to a human -- it holds
# and keeps negotiating until the client agrees at `break_even` or above.
# Neither the DSS Script's stage 13 ("accept as last resort") nor the BRD's
# human-in-the-loop approval path is implemented.


def _quoted_conv(*, break_even: float = 600.0, lowest: float | None = None) -> Conversation:
    conversation = _conv()
    conversation.last_quoted_price = {"extra1": 1000.0, "break_even": break_even}
    conversation.lowest_offered_price = lowest
    return conversation


def test_backend_offer_below_break_even_is_clamped_up_to_the_floor():
    """The hole this closes: stage 13's script is *"Given your situation, I
    will do my best to accommodate. Let me confirm [client budget] and
    proceed."* and the client's budget is passed to `/negotiation/advance`
    by the stage-11 branch -- so Engine Room can echo a below-floor number
    straight back as `current_price`. Relayed verbatim, the policy would be
    enforced everywhere in `support_pipeline` and bypassed entirely here."""
    conversation = _quoted_conv(break_even=600.0, lowest=700.0)
    response = negotiation_service._enforce_offer_invariant(
        conversation,
        {"current_price": 450.0, "script_text": "Let me confirm 450 and proceed."},
    )
    assert conversation.negotiated_price == 600.0
    assert "600" in response["script_text"]
    assert "450" not in response["script_text"]


def test_break_even_floor_wins_over_the_monotonic_floor():
    """Applied last on purpose: a legacy `lowest_offered_price` sitting below
    `break_even` must not drag a new offer under the floor."""
    conversation = _quoted_conv(break_even=600.0, lowest=500.0)
    negotiation_service._enforce_offer_invariant(
        conversation,
        {"current_price": 550.0, "script_text": "I can do 550."},
    )
    assert conversation.negotiated_price == 600.0


def test_below_floor_is_charged_at_the_floor_even_if_the_text_cannot_be_rewritten():
    """Display and charge diverging is bad; charging below the floor the
    business can afford is worse, and it is the one the client would hold us
    to. (Contrast the monotonic-only clamp, which relays as-is.)"""
    conversation = _quoted_conv(break_even=600.0)
    negotiation_service._enforce_offer_invariant(
        conversation,
        {"current_price": 450.0, "script_text": "A special rate, just for you."},
    )
    assert conversation.negotiated_price == 600.0


def test_an_offer_at_or_above_break_even_is_untouched():
    """The floor must not disturb ordinary ladder stages."""
    conversation = _quoted_conv(break_even=600.0)
    response = negotiation_service._enforce_offer_invariant(
        conversation,
        {"current_price": 800.0, "script_text": "I can offer 800."},
    )
    assert conversation.negotiated_price == 800.0
    assert response["script_text"] == "I can offer 800."

    exactly_at_floor = _quoted_conv(break_even=600.0)
    negotiation_service._enforce_offer_invariant(
        exactly_at_floor, {"current_price": 600.0, "script_text": "600 it is."}
    )
    assert exactly_at_floor.negotiated_price == 600.0


def test_quote_without_a_break_even_is_unaffected():
    """The mock/legacy contract carries no `break_even` -- the floor is then
    simply not applied, exactly as before."""
    conversation = _conv()
    conversation.last_quoted_price = {"extra1": 1000.0}
    negotiation_service._enforce_offer_invariant(
        conversation, {"current_price": 120.0, "script_text": "I can do 120."}
    )
    assert conversation.negotiated_price == 120.0


def test_lowest_offered_price_never_records_a_below_floor_number():
    """`lowest_offered_price` is the running minimum the monotonic clamp
    reads; if a below-floor number ever landed in it, every later stage would
    be clamped beneath the floor too."""
    conversation = _quoted_conv(break_even=600.0, lowest=700.0)
    negotiation_service._enforce_offer_invariant(
        conversation, {"current_price": 300.0, "script_text": "How about 300?"}
    )
    assert conversation.lowest_offered_price == 600.0
    assert conversation.lowest_offered_price >= 600.0


def test_no_below_floor_approval_state_exists():
    """Regression guard for the rejected design: because no below-floor price
    is ever accepted, there is nothing to hold pending a human approval. If
    a `pending_below_floor_*` field ever reappears, the policy has drifted."""
    assert not any(
        name.startswith("pending_below_floor") for name in Conversation.model_fields
    )
    assert not any(
        field.startswith("pending_below_floor")
        for fields in sales_state.NODE_FIELDS.values()
        for field in fields
    )
