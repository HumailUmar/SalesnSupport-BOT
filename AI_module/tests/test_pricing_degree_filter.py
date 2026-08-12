"""O4 — DSS Sales Bot Script S2 Scenario A: "Check pricing table using:
University + Degree + Task Name".

Degree joined region and university as a pricing key when S2's intake landed.
This file covers that ladder and, just as importantly, pins the existing
task-name scoring behaviour it sits next to -- the rare-word weighting and
typo tolerance that stop a client being quoted the wrong row.

Pure functions against ``crm_client.match_pricing_rule`` -- no Mongo, no
Engine Room.
"""

from __future__ import annotations

import pytest

from app.services.crm_client import ANY_DEGREE, ANY_UNIVERSITY, match_pricing_rule


def _rule(task, *, region=None, university=None, degree=None, price=1000.0, **extra):
    rule = {
        "task_name": task,
        "client_region": region,
        "university": university,
        "degree": degree,
        "opening_price": price,
        "is_active": True,
    }
    rule.update(extra)
    return rule


# ─── The degree ladder: exact -> containment -> wildcard ────────────────


def test_exact_degree_wins():
    rules = [
        _rule("Marketing Assignment", degree="MBA", price=2000.0),
        _rule("Marketing Assignment", degree="MSc", price=1000.0),
    ]
    matched = match_pricing_rule(rules, task_text="marketing assignment", degree="MSc")
    assert matched["opening_price"] == 1000.0


def test_a_longer_client_degree_still_matches_the_row():
    """Degree strings vary far more than university names ("MBA", "MBA
    Programme", "Masters of Business Administration"), so a containment
    match earns a tier rather than requiring an exact string."""
    rules = [
        _rule("Marketing Assignment", degree="MBA", price=2000.0),
        _rule("Marketing Assignment", degree=ANY_DEGREE, price=3000.0),
    ]
    matched = match_pricing_rule(
        rules, task_text="marketing assignment", degree="MBA Programme"
    )
    assert matched["opening_price"] == 2000.0


def test_wildcard_degree_row_is_the_fallback():
    rules = [
        _rule("Marketing Assignment", degree="DBA", price=5000.0),
        _rule("Marketing Assignment", degree=ANY_DEGREE, price=1200.0),
    ]
    matched = match_pricing_rule(rules, task_text="marketing assignment", degree="MSc")
    assert matched["opening_price"] == 1200.0


def test_a_degree_miss_never_refuses_to_quote():
    """Unlike the university ladder, a total degree miss must NOT return
    None: rows are degree-specific but the client's stated degree is free
    text, and turning a cosmetic mismatch into an unpriceable-task
    escalation would be far worse than a slightly less precise row."""
    rules = [_rule("Marketing Assignment", degree="DBA", price=5000.0)]
    matched = match_pricing_rule(rules, task_text="marketing assignment", degree="MSc")
    assert matched is not None


def test_degree_is_skipped_entirely_when_unknown():
    """`None` means "skip that filter", never "guess" -- this is what keeps
    every legacy caller and the whole mock contract byte-identical."""
    rules = [_rule("Marketing Assignment", degree="MBA", price=2000.0)]
    assert match_pricing_rule(rules, task_text="marketing assignment", degree=None) is not None


# ─── The degree filter must not disturb region or university ────────────


def test_region_stays_a_hard_filter():
    """A known region with no matching row means NO quote -- the bug this
    originally fixed was falling through to the highest price across
    regions."""
    rules = [_rule("Marketing Assignment", region="International", price=3000.0)]
    assert match_pricing_rule(
        rules, task_text="marketing assignment", client_region="UAE"
    ) is None


def test_university_ladder_still_applies_alongside_degree():
    rules = [
        _rule("Marketing Assignment", university="University of Bolton", degree="MBA", price=1500.0),
        _rule("Marketing Assignment", university=ANY_UNIVERSITY, degree="MBA", price=2500.0),
    ]
    matched = match_pricing_rule(
        rules, task_text="marketing assignment", university="University of Bolton", degree="MBA"
    )
    assert matched["opening_price"] == 1500.0


# ─── University-name typo tolerance ──────────────────────────────────────


def test_university_typo_still_matches_its_row():
    """Live incident: a client typed "university of lecester" (one letter
    missing) for a real "University of Leicester" row. The old university
    ladder used a strict prefix check with zero typo tolerance, so the
    ENTIRE lookup returned None even though the task name matched cleanly --
    `match_pricing_rule`'s Stage 3 university ladder returns None outright
    when a known university clears no tier at all."""
    rules = [
        _rule("Business Management Assignment", university="University of Leicester",
              region="UAE", price=1500.0),
        _rule("Business Ethics Assignment", university="University of Europe",
              region="UAE", price=1800.0),
    ]
    matched = match_pricing_rule(
        rules, task_text="business management assignment",
        client_region="UAE", university="university of lecester",
    )
    assert matched is not None
    assert matched["task_name"] == "Business Management Assignment"


def test_task_name_and_university_typos_together():
    """The exact live incident: BOTH the task name ("business managemetn")
    and the university ("university of lecester") were typo'd in the same
    message. Neither typo alone should be enough to lose the match."""
    rules = [
        _rule("Business Management Assignment", university="University of Leicester",
              region="UAE", price=1500.0),
    ]
    matched = match_pricing_rule(
        rules, task_text="business managemetn",
        client_region="UAE", university="university of lecester",
    )
    assert matched is not None
    assert matched["task_name"] == "Business Management Assignment"


def test_bare_university_name_with_no_prefix_still_matches():
    """A second, deeper live incident: asked "which university are you
    studying with?", a client simply replied "lecester" -- no "University
    of" prefix at all, common in casual speech ("I study at Leicester").
    The old tier-2 check compared tokens POSITIONALLY from index 0, which
    only ever worked when the client's wording shared the rule's LEADING
    words -- a client naming only the distinguishing word could never
    align to position 0 and scored 0 even with PERFECT spelling, let alone
    a typo. Also covers the same bug with correct spelling ("leicester")."""
    rules = [_rule("Business Management Assignment", university="University of Leicester",
                    region="UAE", price=1500.0)]
    for client_university in ("lecester", "leicester"):
        matched = match_pricing_rule(
            rules, task_text="business management assignment",
            client_region="UAE", university=client_university,
        )
        assert matched is not None, f"failed for university={client_university!r}"
        assert matched["task_name"] == "Business Management Assignment"


def test_abbreviation_expansion_still_works_order_independently():
    """Regression guard for the bare-name fix: the documented "Cardiff Met"
    -> "Cardiff Metropolitan University" abbreviation case must still work
    now that matching is order-independent rather than strictly
    positional."""
    rules = [_rule("Marketing Assignment", university="Cardiff Metropolitan University",
                    price=1500.0)]
    matched = match_pricing_rule(
        rules, task_text="marketing assignment", university="Cardiff Met",
    )
    assert matched is not None


def test_generic_only_university_words_do_not_match_anything():
    """"University" alone (no distinguishing word at all) carries no
    signal and must not match every row that happens to contain the word
    "university" -- same reasoning `_token_weights` applies to shared
    words in task names."""
    rules = [_rule("Marketing Assignment", university="University of Leicester", price=1500.0)]
    matched = match_pricing_rule(
        rules, task_text="marketing assignment", university="University",
    )
    assert matched is None


def test_genuinely_different_university_is_still_rejected():
    """The typo tolerance must not become "any university matches anything"
    -- a real, different institution name (not a typo of the row's own
    name) still clears no tier, same as before."""
    rules = [_rule("Marketing Assignment", university="University of Bolton", price=1500.0)]
    matched = match_pricing_rule(
        rules, task_text="marketing assignment", university="Cardiff Metropolitan University",
    )
    assert matched is None


def test_all_three_keys_together():
    """S2 Scenario A's full lookup: University + Degree + Task, with the
    region selecting the sheet."""
    rules = [
        _rule("Business Management Assignment", region="UAE",
              university="University of Bolton", degree="MBA", price=1500.0),
        _rule("Business Management Assignment", region="International",
              university="University of Bolton", degree="MBA", price=2500.0),
        _rule("Business Management Assignment", region="UAE",
              university="ARU", degree="MBA", price=1800.0),
    ]
    matched = match_pricing_rule(
        rules,
        task_text="business management assignment",
        client_region="UAE",
        university="University of Bolton",
        degree="MBA",
    )
    assert matched["opening_price"] == 1500.0


# ─── Task-name scoring: the behaviour the degree filter sits next to ────


def test_rare_words_outweigh_shared_ones():
    """The live bug: a client who wrote "business management ... report" was
    quoted the "Operations Management Report" row, because both rows matched
    two of three tokens and the tiebreak picked the higher price. But
    "management" is shared while "operations" -- the word the client did NOT
    say -- is rare, so missing it must cost far more."""
    rules = [
        _rule("Business Management Assignment", price=1500.0),
        _rule("Operations Management Report", price=2200.0),
        _rule("Management Essay", price=900.0),
        _rule("Healthcare Management Report", price=2000.0),
    ]
    matched = match_pricing_rule(rules, task_text="business management report")
    assert matched["task_name"] == "Business Management Assignment"


def test_typos_are_tolerated_for_longer_words():
    rules = [_rule("Marketing Assignment", price=1000.0)]
    assert match_pricing_rule(rules, task_text="marketing assignement") is not None


def test_a_bare_shared_word_does_not_match_a_specific_row():
    """The threshold is compared strictly: the client must cover MORE than
    half a rule's identifying weight, or "assignment" alone would match a
    multi-word row in a small catalogue."""
    rules = [_rule("Business Management Assignment", price=1500.0)]
    assert match_pricing_rule(rules, task_text="assignment") is None


def test_inactive_rows_are_ignored():
    rules = [
        _rule("Marketing Assignment", price=999.0, is_active=False),
        _rule("Marketing Assignment", price=1000.0),
    ]
    matched = match_pricing_rule(rules, task_text="marketing assignment")
    assert matched["opening_price"] == 1000.0


def test_no_rules_at_all_is_no_quote():
    assert match_pricing_rule([], task_text="marketing assignment") is None
    assert match_pricing_rule([_rule("Marketing Assignment")], task_text="") is None
