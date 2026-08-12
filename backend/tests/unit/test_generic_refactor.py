"""Unit tests for the generic-SaaS refactor — no Docker, no database, no network.

Every other file in `tests/` drives a live deployment via `conftest.py`
(`docker exec sales-bot-api`, health check on :8000), so none of them can run on
a developer machine without the whole stack up. That made it impossible to
verify any phase of this refactor locally.

These tests deliberately touch only pure functions and model logic, so they run
anywhere `pytest` does. They cover the parts of the refactor where a silent
regression would be expensive: the legacy→generic projections (a wrong mapping
quietly changes what a live tenant's bot quotes) and the generic instalment
calculator (a wrong schedule mis-bills a customer).

`conftest.py` is not imported here — these define no fixtures and need none.
"""

from datetime import date, timedelta

import pytest

# --- pytest collects this file without the live-stack conftest fixtures -------
# The module-level imports below are all pure; nothing here opens a connection.

from src.models_mongo.instalment_plan_template import (
    Cadence,
    InstalmentPlanTemplate,
    SplitRule,
)
from src.models_mongo.product_config import ProductConfig
from src.models_mongo.question_bank_scenario import QuestionBankScenario
from src.services.crm_bridge_service import legacy_field, merge_attributes
from src.services.instalment_template_service import InstalmentTemplateService
from src.services.negotiation_stage_service import migrate_stage_shape


# ---------------------------------------------------------------------------
# Phase A — academic ProductConfig fields moved to custom_settings
# ---------------------------------------------------------------------------


def _config(**custom):
    return ProductConfig.model_construct(
        tenant_id="t", product_id="p", custom_settings=custom
    )


def test_custom_int_reads_value():
    assert _config(instalment_dba_max_monthly="7").custom_int("instalment_dba_max_monthly", 5) == 7


def test_custom_int_falls_back_when_missing():
    assert _config().custom_int("nope", 3) == 3


def test_custom_int_falls_back_on_unparseable_value():
    """Values arrive from a free-form JSON dict and a hand-edited key/value UI,
    so junk must degrade to the default rather than raising mid-negotiation."""
    assert _config(x="not a number").custom_int("x", 9) == 9


def test_custom_decimal_handles_string_input():
    from decimal import Decimal

    assert _config(failure_percentage="40.00").custom_decimal(
        "failure_percentage", Decimal("1")
    ) == Decimal("40.00")


def test_academic_fields_are_off_the_model():
    for removed in (
        "writer_meeting_base_fee",
        "instalment_dba_max_monthly",
        "failure_percentage",
        "va_engine_enabled",
    ):
        assert removed not in ProductConfig.model_fields


def test_migrated_keys_are_declared():
    assert len(ProductConfig.MIGRATED_TO_CUSTOM) == 8


# ---------------------------------------------------------------------------
# Phase C — legacy price_source projected onto generic stage fields
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "source,expected_point,expected_budget,expected_below_floor",
    [
        ("opening_price", "opening", False, False),
        ("second_offer", "second", False, False),
        ("third_offer", "third", False, False),
        ("hold", None, False, False),
        ("client_budget", None, True, False),
        ("client_budget_below_break_even", None, True, True),
    ],
)
def test_stage_shape_migration(source, expected_point, expected_budget, expected_below_floor):
    migrated = migrate_stage_shape({"id": "1", "price_source": source})
    assert migrated["price_point"] == expected_point
    assert migrated["use_client_budget"] is expected_budget
    assert migrated["allow_below_floor"] is expected_below_floor


def test_stage_shape_migration_leaves_generic_stages_alone():
    """An admin's own edit must always win over the projection."""
    original = {"id": "5", "price_point": "my_tier"}
    assert migrate_stage_shape(original) == original


# ---------------------------------------------------------------------------
# Phase E — one generic calculator reproduces the five hardcoded ones
# ---------------------------------------------------------------------------

SALE = date(2026, 1, 15)
DEADLINE = date(2026, 12, 15)


def _template(**overrides):
    base = dict(
        tenant_id="t",
        bot_id=None,
        code="c",
        name="n",
        split_rule=SplitRule.EQUAL,
        cadence=Cadence.MONTHLY,
        instalment_count=None,
        max_instalments=None,
        percentages=None,
        first_due_on_sale=True,
        due_buffer_days=3,
        max_months_span=12,
        milestone_labels=None,
        is_active=True,
    )
    base.update(overrides)
    return InstalmentPlanTemplate.model_construct(**base)


def test_monthly_plan_matches_legacy_dba_monthly():
    from src.services.instalment_service import InstalmentService

    generic = InstalmentTemplateService().build_schedule(
        _template(max_instalments=5), 10000, SALE, DEADLINE
    )
    legacy = InstalmentService()._calculate_dba_monthly(10000, SALE, DEADLINE, max_instalments=5)
    assert generic == legacy


def test_monthly_plan_matches_legacy_mba_monthly():
    from src.services.instalment_service import InstalmentService

    generic = InstalmentTemplateService().build_schedule(
        _template(max_instalments=3), 9000, SALE, DEADLINE
    )
    legacy = InstalmentService()._calculate_mba_monthly(9000, SALE, DEADLINE, max_instalments=3)
    assert generic == legacy


def test_percentage_plan_matches_legacy_5050_split():
    from src.services.instalment_service import InstalmentService

    deadline = date(2026, 3, 15)
    generic = InstalmentTemplateService().build_schedule(
        _template(
            split_rule=SplitRule.PERCENTAGES,
            percentages=[50.0, 50.0],
            cadence=Cadence.SPREAD_TO_DEADLINE,
        ),
        1000,
        SALE,
        deadline,
    )
    legacy = InstalmentService()._calculate_single_split(1000, SALE, deadline)
    assert [(i["amount"], i["due_date"]) for i in generic] == [
        (i["amount"], i["due_date"]) for i in legacy
    ]


def test_supplied_dates_plan_matches_legacy_chapter_wise():
    from src.services.instalment_service import InstalmentService

    milestones = [date(2026, 3, 1), date(2026, 5, 1), date(2026, 7, 1)]
    generic = InstalmentTemplateService().build_schedule(
        _template(instalment_count=4, cadence=Cadence.ON_SUPPLIED_DATES),
        8000,
        SALE,
        DEADLINE,
        milestones,
    )
    legacy = InstalmentService()._calculate_dba_chapter_wise(8000, SALE, milestones)
    assert [(i["amount"], i["due_date"]) for i in generic] == [
        (i["amount"], i["due_date"]) for i in legacy
    ]


def test_schedule_always_sums_to_the_total():
    """Rounding must land on the final instalment — under- or over-billing a
    customer by a cent per instalment is a real defect."""
    schedule = InstalmentTemplateService().build_schedule(
        _template(instalment_count=3), 1000.00, SALE, DEADLINE
    )
    assert round(sum(i["amount"] for i in schedule), 2) == 1000.00


def test_milestone_labels_applied_in_order():
    schedule = InstalmentTemplateService().build_schedule(
        _template(instalment_count=2, milestone_labels=["Deposit", "Balance"]),
        500,
        SALE,
        DEADLINE,
    )
    assert [i["milestone_label"] for i in schedule] == ["Deposit", "Balance"]


def test_percentages_must_sum_to_100():
    with pytest.raises(ValueError, match="sum to 100"):
        InstalmentPlanTemplate(
            tenant_id="t", code="x", name="x", percentages=[50.0, 30.0]
        )


# ---------------------------------------------------------------------------
# Phase D — tenant-defined scenario keyword matching
# ---------------------------------------------------------------------------


def test_scenario_scores_by_keyword_count():
    scenario = QuestionBankScenario.model_construct(keywords=["refund", "charged twice"])
    assert scenario.matches("I was charged twice, I want a refund") == 2
    assert scenario.matches("where is my order") == 0


def test_scenario_matching_is_case_insensitive():
    scenario = QuestionBankScenario.model_construct(keywords=["Refund"])
    assert scenario.matches("REFUND please") == 1


def test_scenario_with_no_keywords_never_matches():
    assert QuestionBankScenario.model_construct(keywords=[]).matches("anything") == 0


# ---------------------------------------------------------------------------
# Phase F — university/degree folded into a generic attributes map
# ---------------------------------------------------------------------------


def test_merge_attributes_promotes_legacy_fields():
    assert merge_attributes(None, university="Leicester", degree="DBA") == {
        "university": "Leicester",
        "degree": "DBA",
    }


def test_merge_attributes_prefers_explicit_map():
    """A caller that has migrated must not be overridden by a stale legacy
    field on the same request."""
    assert merge_attributes({"university": "New"}, university="Old") == {"university": "New"}


def test_merge_attributes_ignores_empty_legacy_values():
    assert merge_attributes({"a": "1"}, university=None, degree="") == {"a": "1"}


def test_legacy_field_reads_back_out_of_attributes():
    assert legacy_field({"degree": "MBA"}, "degree") == "MBA"
    assert legacy_field(None, "degree") is None


# ---------------------------------------------------------------------------
# Phase H — the negotiation motion is optional
# ---------------------------------------------------------------------------


def test_negotiation_can_be_disabled_per_bot():
    assert "negotiation_enabled" in ProductConfig.model_fields
    assert ProductConfig.model_fields["negotiation_enabled"].default is True


# ---------------------------------------------------------------------------
# Phase G — every settings name the credential resolver falls back to must exist
# ---------------------------------------------------------------------------


def test_credential_resolver_settings_names_all_exist():
    """`getattr(settings, name, default)` fails silently on a typo.

    `get_ai_module_credentials` originally looked up `ai_module_url`, but the
    real setting is `ai_module_base_url` — so the environment fallback returned
    None and every AI_module call would have gone nowhere, with no error. Only a
    name-by-name check catches that class of bug.
    """
    import re

    from src.core.config import settings

    source = open("src/services/integrations/tenant_credentials.py", encoding="utf-8").read()
    names = sorted(set(re.findall(r'getattr\(settings, "([a-z_]+)"', source)))

    assert names, "expected the resolver to reference some settings"
    missing = [n for n in names if not hasattr(settings, n)]
    assert not missing, f"settings names referenced but not defined: {missing}"


# ---------------------------------------------------------------------------
# Naming a plan the way a person does — the live "50/50 doesn't work" bug
# ---------------------------------------------------------------------------
# Every one of these strings was sent by the bot against this exact set of
# templates and rejected, so a client who had agreed a price and asked to pay
# in instalments simply could not: "No instalment plan '50/50' is available
# for 'Single Assignment'. Available: 'Single Assignment — 50/50'
# (single_assignment_50_50)". The caller is naming the plan it was shown,
# shortened the way anybody would.


def _plan_templates():
    return [
        _template(
            code="dba_chapter_wise", name="DBA — Chapter-Wise", task_name="DBA Thesis",
            cadence=Cadence.ON_SUPPLIED_DATES, instalment_count=4, due_buffer_days=0,
            milestone_labels=[
                "Before Chapter 1", "On Chapter 1 delivery",
                "On Chapter 2 delivery", "On Chapter 3 delivery",
            ],
        ),
        _template(
            code="dba_month_wise", name="DBA — Month-Wise",
            task_name="DBA Thesis", max_instalments=5,
        ),
        _template(
            code="marketing_3_monthly", name="3 monthly payments",
            task_name="Marketing Assignment", instalment_count=3,
        ),
        _template(
            code="mba_monthly", name="MBA — Monthly",
            task_name="MBA Dissertation Project", max_instalments=3,
        ),
        _template(
            code="single_assignment_50_50", name="Single Assignment — 50/50",
            cadence=Cadence.SPREAD_TO_DEADLINE,
            split_rule=SplitRule.PERCENTAGES, percentages=[50.0, 50.0],
        ),
    ]


def _resolve(monkeypatch, plan_type: str, order_type: str):
    import asyncio

    from src.services import instalment_template_service as its
    from src.services.instalment_service import InstalmentService
    from src.schemas.instalment import InstalmentPlanCreateRequest

    async def fake_list(self, tenant_id, bot_id, active_only=True):
        return _plan_templates()

    monkeypatch.setattr(its.InstalmentTemplateService, "list_templates", fake_list)
    request = InstalmentPlanCreateRequest.model_construct(
        tenant_id="t", bot_id="b", plan_type=plan_type, order_type=order_type,
    )
    return asyncio.run(InstalmentService()._resolve_template(request, required=True))


@pytest.mark.parametrize(
    "plan_type,order_type,expected_code",
    [
        # Exact identifiers still win, both spellings.
        ("single_assignment_50_50", "Marketing Assignment", "single_assignment_50_50"),
        ("Single Assignment — 50/50", "Marketing Assignment", "single_assignment_50_50"),
        ("DBA — Month-Wise", "DBA Thesis", "dba_month_wise"),
        # Shorthand for the plan the client was shown.
        ("50/50", "Single Assignment", "single_assignment_50_50"),
        ("50/50", "DBA Thesis", "single_assignment_50_50"),
        ("Chapter-Wise", "DBA Thesis", "dba_chapter_wise"),
        ("chapter_wise", "DBA Thesis", "dba_chapter_wise"),
        ("3 monthly payments", "Marketing Assignment", "marketing_3_monthly"),
        # The task named as it was said in conversation, not as the pricing
        # row spells it -- "MBA" for a plan scoped to "MBA Dissertation
        # Project". Hiding the only eligible plan over that is the whole bug.
        ("Monthly Instalments", "MBA", "mba_monthly"),
    ],
)
def test_a_plan_can_be_named_the_way_a_person_names_it(monkeypatch, plan_type, order_type, expected_code):
    assert _resolve(monkeypatch, plan_type, order_type).code == expected_code


def test_an_unrelated_plan_name_is_still_refused(monkeypatch):
    with pytest.raises(ValueError, match="No instalment plan"):
        _resolve(monkeypatch, "weekly direct debit", "DBA Thesis")


# ---------------------------------------------------------------------------
# Milestone plans are offerable before the milestones are agreed
# ---------------------------------------------------------------------------


def test_milestone_plan_estimates_the_dates_nobody_has_agreed_yet():
    """A client asks to pay chapter-by-chapter long before any chapter
    delivery date exists — live, that raised "needs 4 due dates but only 1
    could be derived" every single time, making the plan unofferable. The
    script's own answer is to estimate and let the client confirm."""
    template = _template(
        instalment_count=4, cadence=Cadence.ON_SUPPLIED_DATES, due_buffer_days=0,
        milestone_labels=["Before Chapter 1", "Chapter 1", "Chapter 2", "Chapter 3"],
    )
    sale, deadline = date(2026, 8, 10), date(2028, 8, 2)

    schedule = InstalmentTemplateService().build_schedule(template, 3800, sale, deadline, [])

    assert len(schedule) == 4
    assert schedule[0]["due_date"] == sale
    due_dates = [i["due_date"] for i in schedule]
    assert due_dates == sorted(due_dates)
    # The deadline is two years out; the plan's own 12-month span still binds.
    assert due_dates[-1] <= date(2027, 8, 10)
    assert schedule[1]["milestone_label"] == "Chapter 1"


def test_a_supplied_milestone_always_beats_an_estimate():
    template = _template(
        instalment_count=3, cadence=Cadence.ON_SUPPLIED_DATES, due_buffer_days=0,
    )
    sale, deadline = date(2026, 8, 10), date(2027, 2, 10)

    schedule = InstalmentTemplateService().build_schedule(
        template, 900, sale, deadline, [date(2026, 9, 15)]
    )

    assert [i["due_date"] for i in schedule][:2] == [sale, date(2026, 9, 15)]
    assert len(schedule) == 3


def test_a_deadline_too_close_to_fit_says_so_instead_of_inventing_dates():
    template = _template(instalment_count=4, cadence=Cadence.ON_SUPPLIED_DATES)
    sale = date(2026, 8, 10)

    with pytest.raises(ValueError, match="not enough time"):
        InstalmentTemplateService().build_schedule(
            template, 900, sale, sale + timedelta(days=2), []
        )
