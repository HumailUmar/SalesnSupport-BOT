"""`crm_client.match_pricing_rule` -- picking the right `pricing_rules` row
from a client's free-form task description.

Live issue this file was written for: a client who wrote "i have one
assignement business management related ... its 200 words report" was quoted
AED 2200 ("Operations Management Report") instead of AED 1500 ("Business
Management Assignment"). Both rules matched two of their three tokens, so
they tied exactly on the old unweighted score, and the tiebreak then picked
the row with the higher `opening_price`.

The two matched tokens were not equally informative: "management" appears in
four rows, "operations" in exactly one -- and "operations" is the word the
client did NOT say. Scoring now weights each of a rule's tokens by 1/(rows
containing it), so missing a rare word costs far more than missing a shared
one. Nothing is hardcoded: the weights come from whatever rows Engine Room
returns, which is why these tests build their own catalogue rather than
asserting against real prices.

Pure functions -- no DB, no network.
"""

from __future__ import annotations

import pytest

from app.services.crm_client import _token_weights, match_pricing_rule


def _rule(task_name: str, region: str, price: float, **extra) -> dict:
    return {
        "task_name": task_name,
        "client_region": region,
        "university": "Any University",
        "opening_price": price,
        "is_active": True,
        **extra,
    }


# A catalogue with the same shape as the live one: several rows sharing the
# generic words ("management", "assignment") and distinguished only by their
# subject word.
CATALOGUE = [
    _rule("Business Management Assignment", "International", 1500.0),
    _rule("Business Management Assignment", "UAE", 1200.0),
    _rule("Operations Management Report", "International", 2200.0),
    _rule("Strategic Management", "UAE", 2000.0),
    _rule("Marketing Assignment", "UAE", 900.0),
    _rule("Research Methods Assignment", "UAE", 1500.0),
    _rule("Dissertation", "International", 5000.0),
    _rule("PhD Dissertation Chapter", "UAE", 4500.0),
]


def _match(text: str, region: str | None = "International") -> str | None:
    row = match_pricing_rule(CATALOGUE, task_text=text, client_region=region)
    return row["task_name"] if row else None


def test_shared_word_weighs_less_than_a_distinctive_one():
    weights = _token_weights(CATALOGUE)
    assert weights["management"] < weights["business"]
    assert weights["management"] < weights["operations"]
    assert weights["operations"] == pytest.approx(1.0)  # unique to one row


def test_live_issue_business_management_report_is_not_priced_as_operations():
    """The exact transcript: "business management" + "report". Sharing
    "management" and "report" with the Operations row must not beat naming
    "business" outright -- that quoted AED 2200 instead of AED 1500."""
    text = "i have one assignement business management related - its 200 words report"
    assert _match(text) == "Business Management Assignment"
    assert _match(text, "UAE") == "Business Management Assignment"


@pytest.mark.parametrize(
    "text, expected",
    [
        ("business management", "Business Management Assignment"),
        ("business management assignment", "Business Management Assignment"),
        ("operations management", "Operations Management Report"),
        ("operations management report", "Operations Management Report"),
        ("dissertation", "Dissertation"),
    ],
)
def test_distinctive_word_selects_its_own_row(text, expected):
    assert _match(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "assignment",
        "i need help with an assignment",
        "report",
        "management",
        "i want a poem about my cat",
    ],
)
def test_generic_or_off_catalogue_text_matches_nothing(text):
    """A bare shared word carries too little weight to identify a specific
    multi-word row -- it must fall through to the unpriceable/clarify path
    rather than pick whichever row happens to sort first."""
    assert _match(text) is None
    assert _match(text, "UAE") is None


@pytest.mark.parametrize(
    "text, expected",
    [
        ("disertation", "Dissertation"),  # dropped letter
        ("business managment assignement", "Business Management Assignment"),
    ],
)
def test_typos_still_match(text, expected):
    """Clients typo the task they are trying to buy; losing a whole word to
    one dropped letter distorts the score."""
    assert _match(text) == expected


def test_typo_tolerance_does_not_conflate_different_words():
    """"report"/"resort" score the same similarity as a genuine transposition
    typo, so the threshold stays strict enough to keep them apart -- a near
    miss must not silently price a different task."""
    assert _match("i need a resort booking") is None


def test_region_is_still_a_hard_filter():
    # Marketing Assignment only exists for UAE.
    assert _match("marketing assignment", "UAE") == "Marketing Assignment"
    assert _match("marketing assignment", "International") is None


def test_inactive_rows_are_ignored():
    catalogue = [
        _rule("Business Management Assignment", "UAE", 1200.0, is_active=False),
        _rule("Marketing Assignment", "UAE", 900.0),
    ]
    row = match_pricing_rule(
        catalogue, task_text="business management assignment", client_region="UAE"
    )
    assert row is None


def test_no_rules_or_empty_text_returns_none():
    assert match_pricing_rule([], task_text="business management") is None
    assert match_pricing_rule(CATALOGUE, task_text="") is None
