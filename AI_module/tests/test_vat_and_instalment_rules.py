"""DSS Sales Bot Script v2 §S3 (VAT & transaction fee), §S11 (instalment
plans per order type) and §S12 (whole-module pricing).

Pure unit tests -- no Mongo. The integration side (a link actually being
issued for the gross amount) lives in ``test_sales_payment_flow.py``.
"""

from __future__ import annotations

import uuid

import pytest

from app.mongo.documents.conversation import Conversation
from app.mongo.documents.customer import CustomerConfig
from app.services import negotiation_service as ns


def _conv(**kwargs) -> Conversation:
    return Conversation(id=str(uuid.uuid4()), status="ACTIVE", **kwargs)


def _config(**kwargs) -> CustomerConfig:
    return CustomerConfig(name="test", user_id="u1", **kwargs)


# ═══ S3 — VAT & transaction fee ══════════════════════════════════════════

def test_script_worked_example_exactly():
    """S3's own worked example, pinned to the digit:

        "AED 1,000 agreed -> +5% VAT (AED 50) + 4% fee (AED 40) = AED 1,090"
    """
    breakdown = ns.compute_price_breakdown(1000.0, vat_percent=5.0, transaction_fee_percent=4.0)
    assert breakdown.net == 1000.0
    assert breakdown.vat == 50.0
    assert breakdown.fee == 40.0
    assert breakdown.gross == 1090.0


def test_charges_are_not_compounded():
    """Both are computed off the NET agreed price (4% of 1000), never
    stacked (4% of 1050) -- that is what the script's example says and what
    a client checking the arithmetic will expect."""
    breakdown = ns.compute_price_breakdown(1000.0, vat_percent=5.0, transaction_fee_percent=4.0)
    assert breakdown.gross == breakdown.net + breakdown.vat + breakdown.fee


def test_components_always_re_add_to_the_displayed_gross():
    """Rounding at every step, so a client can never find the shown parts
    disagreeing with the shown total."""
    for amount in (333.33, 1234.56, 99.99, 0.01, 787.77):
        b = ns.compute_price_breakdown(amount, vat_percent=5.0, transaction_fee_percent=4.0)
        assert round(b.net + b.vat + b.fee, 2) == b.gross


def test_unconfigured_product_is_a_no_op():
    """Both percentages default to 0.0 on CustomerConfig, so every existing
    product and the whole legacy test contract is unchanged until a product
    actually configures them."""
    breakdown = ns.breakdown_for(_conv(), 100.0, _config())
    assert breakdown == ns.PriceBreakdown(net=100.0, vat=0.0, fee=0.0, gross=100.0)


def test_breakdown_is_rendered_clearly_when_charges_apply():
    """BRD §04(a) Function 5: the final amount is "shown clearly" -- a bare
    gross number the client cannot reconcile against their negotiated price
    is not good enough."""
    conversation = _conv(last_quoted_price={"extra1": 1000.0, "currency": "AED"})
    breakdown = ns.compute_price_breakdown(1000.0, vat_percent=5.0, transaction_fee_percent=4.0)
    rendered = ns.format_price_breakdown(conversation, breakdown)
    assert "AED 1090.00" in rendered
    assert "AED 1000.00 agreed" in rendered
    assert "AED 50.00 VAT" in rendered
    assert "AED 40.00 transaction fee" in rendered


def test_breakdown_renders_a_bare_amount_when_nothing_applies():
    conversation = _conv(last_quoted_price={"extra1": 100.0, "currency": "AED"})
    breakdown = ns.compute_price_breakdown(100.0)
    assert ns.format_price_breakdown(conversation, breakdown) == "AED 100.00"


# ═══ S11/S12 — order type drives the instalment rules ════════════════════

@pytest.mark.parametrize(
    "task,degree,expected",
    [
        ("DBA thesis on leadership", None, ns.ORDER_TYPE_DBA_THESIS),
        ("my doctoral dissertation", None, ns.ORDER_TYPE_DBA_THESIS),
        ("MBA dissertation on fintech", None, ns.ORDER_TYPE_MBA_DISSERTATION),
        ("dissertation", "MBA", ns.ORDER_TYPE_MBA_DISSERTATION),
        # Live bug: an MBA client ordering an ordinary assignment (no
        # "dissertation"/"project" wording) was falling through to the
        # generic single-assignment default (2 instalments) instead of the
        # MBA plan (max 3) -- any MBA-degree client qualifies, not only one
        # whose task is literally called a dissertation.
        ("strategic management assignment", "MBA", ns.ORDER_TYPE_MBA_DISSERTATION),
        ("essay on climate change", None, ns.ORDER_TYPE_SINGLE_ASSIGNMENT),
        ("business management report", "MSc", ns.ORDER_TYPE_SINGLE_ASSIGNMENT),
        ("I want the whole module", None, ns.ORDER_TYPE_MODULE_BUNDLE),
        ("all assignments for this course", None, ns.ORDER_TYPE_MODULE_BUNDLE),
        ("CV creation please", None, ns.ORDER_TYPE_OTHER_SERVICE),
        ("viva bot training", None, ns.ORDER_TYPE_OTHER_SERVICE),
    ],
)
def test_classify_order_type(task, degree, expected):
    assert ns.classify_order_type(task, degree=degree) == expected


def test_semester_package_outranks_everything():
    """A UOE Masters semester is a semester package even though "masters"
    appears in it -- scope beats degree."""
    assert ns.classify_order_type(
        "masters dissertation", degree="MBA", is_semester_package=True
    ) == ns.ORDER_TYPE_SEMESTER_PACKAGE


def test_unrecognised_order_falls_to_the_most_restrictive_shape():
    """An unclassified order must never unlock a longer plan than the script
    allows, so the fallback is the 2-instalment single assignment."""
    assert ns.classify_order_type("qwertyuiop") == ns.ORDER_TYPE_SINGLE_ASSIGNMENT


def test_dba_allows_up_to_five_monthly_instalments():
    """S11: "DBA — Month-Wise Instalments (Maximum 5)"."""
    config = _config()
    assert ns.instalment_count_for(ns.ORDER_TYPE_DBA_THESIS, config) == 5
    assert ns.instalment_rules(ns.ORDER_TYPE_DBA_THESIS, config)["max_months"] == 12


def test_dba_chapter_wise_is_exactly_four():
    """S11: "DBA — Chapter-Wise Instalments (Fixed 4 Instalments)"."""
    assert ns.instalment_count_for(
        ns.ORDER_TYPE_DBA_THESIS, _config(), schedule_kind=ns.SCHEDULE_CHAPTER_WISE
    ) == 4


def test_mba_is_monthly_only_and_capped_at_three():
    """S11: "Monthly instalments only — no chapter-wise option for MBA -
    Maximum 3 instalments"."""
    config = _config()
    assert ns.instalment_count_for(ns.ORDER_TYPE_MBA_DISSERTATION, config) == 3
    rules = ns.instalment_rules(ns.ORDER_TYPE_MBA_DISSERTATION, config)
    assert ns.SCHEDULE_CHAPTER_WISE not in rules["schedule_kinds"]
    assert ns.chapter_wise_available(ns.ORDER_TYPE_MBA_DISSERTATION) is False


def test_chapter_wise_is_a_dba_only_option():
    assert ns.chapter_wise_available(ns.ORDER_TYPE_DBA_THESIS) is True
    for other in (
        ns.ORDER_TYPE_MBA_DISSERTATION,
        ns.ORDER_TYPE_SINGLE_ASSIGNMENT,
        ns.ORDER_TYPE_MODULE_BUNDLE,
        ns.ORDER_TYPE_SEMESTER_PACKAGE,
    ):
        assert ns.chapter_wise_available(other) is False


def test_single_assignment_is_a_fifty_fifty_split():
    """S11: "Single Assignment — 2 Instalments Maximum ... 50/50 split"."""
    assert ns.instalment_count_for(ns.ORDER_TYPE_SINGLE_ASSIGNMENT, _config()) == 2
    schedule = ns.build_instalment_schedule(1000.0, count=2)
    assert len(schedule) == 2
    assert schedule[0]["amount"] == schedule[1]["amount"] == 500.0


def test_a_client_asking_for_more_than_allowed_is_capped_not_refused():
    """The cap is a business rule, not something to negotiate in chat."""
    assert ns.instalment_count_for(
        ns.ORDER_TYPE_SINGLE_ASSIGNMENT, _config(), requested=6
    ) == 2
    assert ns.instalment_count_for(ns.ORDER_TYPE_MBA_DISSERTATION, _config(), requested=10) == 3


def test_module_bundle_splits_across_its_assignments():
    """S12: "Total module price is divided equally across the number of
    assignments" -- the count comes from the module, not from a cap."""
    assert ns.instalment_count_for(
        ns.ORDER_TYPE_MODULE_BUNDLE, _config(), assignment_count=3
    ) == 3
    schedule = ns.build_instalment_schedule(3600.0, count=3)
    assert [item["amount"] for item in schedule] == [1200.0, 1200.0, 1200.0]


def test_instalment_maxima_are_configurable_not_hardcoded():
    """BRD Phase 1 -> Phase 2 gate: "All settings changeable from admin panel
    -- zero hardcoded values"."""
    config = _config(instalment_max_dba_monthly=3, instalment_count_single_assignment=4)
    assert ns.instalment_count_for(ns.ORDER_TYPE_DBA_THESIS, config) == 3
    assert ns.instalment_count_for(ns.ORDER_TYPE_SINGLE_ASSIGNMENT, config) == 4


@pytest.mark.parametrize(
    "text,expected",
    [
        ("chapter wise please", ns.SCHEDULE_CHAPTER_WISE),
        ("per chapter", ns.SCHEDULE_CHAPTER_WISE),
        ("monthly", ns.SCHEDULE_MONTHLY),
        ("month-wise", ns.SCHEDULE_MONTHLY),
        ("whatever works", None),
    ],
)
def test_detect_instalment_schedule_kind(text, expected):
    assert ns.detect_instalment_schedule_kind(text) == expected


def test_chapter_wise_wins_when_both_words_appear():
    """"chapter wise monthly payments" names a chapter SPLIT paid monthly --
    the split is the decision."""
    assert ns.detect_instalment_schedule_kind(
        "chapter wise monthly payments"
    ) == ns.SCHEDULE_CHAPTER_WISE


# ═══ S11 — instalments only when the client ASKS ═════════════════════════

@pytest.mark.parametrize(
    "text",
    [
        "can I pay in instalments?",
        "do you offer a payment plan?",
        "is it possible to split the payment",
        "I want to pay in parts",
        "can we do 50/50",
        "half now half later",
        "instalment plan please",
    ],
)
def test_detect_instalment_request_positive(text):
    assert ns.detect_instalment_request(text) is True


@pytest.mark.parametrize(
    "text",
    [
        "ok let's proceed",
        "send me the link",
        "no instalment plan, just send the full link",
        "I don't want a payment plan",
        "what's the monthly cost of your service",  # bare "monthly", no request
        "thanks",
    ],
)
def test_detect_instalment_request_negative(text):
    """S11: "Instalment plans are only offered when the client asks" -- so a
    false positive here produces a schedule nobody wanted."""
    assert ns.detect_instalment_request(text) is False


# ═══ S5 — gateway fallback is triggered by a PROBLEM, not a question ═════

@pytest.mark.parametrize(
    "text",
    [
        "this link is not working",
        "the payment page won't open",
        "I got an error",
        "my card was declined",
        "I don't have a Meezan account",
        "any other way to pay?",
        "can I use a different method",
    ],
)
def test_detect_gateway_problem_positive(text):
    assert ns.detect_gateway_problem(text) is True


@pytest.mark.parametrize(
    "text",
    [
        # Contractions -- found live: "this link isn't working for me" is the
        # single commonest way a client reports this, and it used to fall
        # through to a generic LLM reply because only "is not" was matched.
        "this link isn't working for me",
        "the page isn't opening",
        "the link isnt working",
        "the payment page won't load",
        "this link doesnt open",
        "it wasn't accepting my card",
        "there is a problem with the link",
        "I am having trouble paying",
    ],
)
def test_detect_gateway_problem_handles_contractions(text):
    assert ns.detect_gateway_problem(text) is True


@pytest.mark.parametrize(
    "text",
    [
        "ok thanks", "I paid it", "when will you start?", "great, got the link",
        # "problem"/"issue"/"trouble" are used at least as often to say the
        # OPPOSITE. Without the negation guard a cheerfully agreeing client
        # gets handed a second payment link.
        "no problem", "that is not an issue", "the deadline is not a problem",
        "yes that works", "this works for me",
    ],
)
def test_detect_gateway_problem_negative(text):
    assert ns.detect_gateway_problem(text) is False


# ═══ S4/S5 — "valid for 24 hours" ════════════════════════════════════════

def test_offer_validity_sentence_defaults_to_the_script_wording():
    assert ns.offer_validity_sentence(_config()) == "This offer is valid for 24 hours."


def test_offer_validity_follows_the_configured_window():
    """One source of truth for the wording and the expiry, so they cannot
    drift apart."""
    config = _config(price_validity_hours=48)
    assert ns.offer_validity_hours(config) == 48
    assert "48 hours" in ns.offer_validity_sentence(config)


# ─── The payment LINK is minted net; only the message shows gross ─────────


def test_price_breakdown_separates_what_is_shown_from_what_is_charged():
    """Live double-charge: an agreed AED 1,200 was quoted at AED 1,308 gross,
    the link was minted for 1,308, and the gateway -- which applies VAT and
    the transaction fee itself at checkout -- presented AED 1,425.72. The
    client was shown one number and charged another, 9% higher, at the exact
    moment they were trying to pay.

    So `gross` is what the client is TOLD and `net` is what the link is
    issued FOR. This asserts the two are distinct and correctly related; the
    call sites below assert each is used for the right thing.
    """
    breakdown = ns.compute_price_breakdown(
        1200.0, vat_percent=5.0, transaction_fee_percent=4.0
    )
    assert breakdown.net == 1200.0
    assert breakdown.vat == 60.0
    assert breakdown.fee == 48.0
    assert breakdown.gross == 1308.0
