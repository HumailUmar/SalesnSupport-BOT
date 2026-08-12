"""Admin-defined instalment plan template.

Replaces `InstalmentService`'s fixed four `order_type` values
(`dba_thesis`, `mba_dissertation`, `single_assignment`, `module_bundle`) and the
five hand-written calculators behind them (`_calculate_dba_monthly`,
`_calculate_dba_chapter_wise`, `_calculate_mba_monthly`, `_calculate_single_split`,
`_calculate_module_bundle_per_assignment`).

Those five differ in only four dimensions, all of which a tenant can express
here without a developer:

- **how many** instalments (fixed count, or as many as fit a cadence up to a cap)
- **how the total splits** across them (equally, or by explicit percentages)
- **when each is due** (a repeating cadence, or dates the caller supplies)
- **what each is called** (the "Chapter 2" labels the academic plans persisted)

So `_calculate_dba_monthly` becomes {equal, monthly, cap 5}; the 50/50 split
becomes {percentages [50, 50], first on sale, last on deadline}; chapter-wise
becomes {equal, count 4, on supplied dates, labels}. A gym membership or a
dental payment plan is expressible in the same four dimensions.

Deadline validation and the urgent-order gate are unchanged and still live in
`InstalmentService` — they were always generic.
"""

from enum import Enum

from beanie import Indexed
from pydantic import Field, field_validator
from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument


class SplitRule(str, Enum):
    """How the total divides across instalments."""

    #: Equal shares; rounding difference lands on the final instalment.
    EQUAL = "equal"
    #: Explicit per-instalment percentages. Must sum to 100.
    PERCENTAGES = "percentages"


class Cadence(str, Enum):
    """When instalments fall due."""

    MONTHLY = "monthly"
    WEEKLY = "weekly"
    #: Evenly spread between the sale date and the deadline.
    SPREAD_TO_DEADLINE = "spread_to_deadline"
    #: Due against dates the caller supplies (delivery milestones, appointments,
    #: shipment dates). Generalises the chapter/assignment delivery dates the
    #: academic plans required.
    ON_SUPPLIED_DATES = "on_supplied_dates"


class InstalmentPlanTemplate(MongoBaseDocument):
    """One payment plan a bot can offer."""

    tenant_id: Indexed(str)  # type: ignore[valid-type]
    bot_id: Indexed(str) | None = None  # type: ignore[valid-type]

    #: Tenant's own identifier. The legacy `order_type` values remain valid
    #: codes — the migration carries them across verbatim.
    code: Indexed(str)  # type: ignore[valid-type]
    name: str
    description: str | None = None

    #: Which pricing task this plan is offered for. None = available for every
    #: task. A task-specific plan lets an admin say "this dissertation can be
    #: paid in 5" while everything else stays at 2 — matched by task name
    #: against the pricing table's rows.
    task_name: str | None = None

    split_rule: SplitRule = SplitRule.EQUAL
    cadence: Cadence = Cadence.MONTHLY

    #: Fixed number of instalments. Null means "as many as the cadence fits",
    #: bounded by `max_instalments`.
    instalment_count: int | None = None
    #: Upper bound when `instalment_count` is null. Null means unbounded.
    max_instalments: int | None = None
    #: Required when `split_rule` is PERCENTAGES.
    percentages: list[float] | None = None

    #: First instalment falls due on the sale date rather than after one full
    #: cadence period. True for every legacy plan.
    first_due_on_sale: bool = True
    #: How many days *before* a milestone or the deadline a payment falls due,
    #: so money arrives ahead of the thing it pays for. Applies both to supplied
    #: milestone dates and to the final instalment of a spread plan. Both legacy
    #: plans that needed it used 3.
    due_buffer_days: int = 3
    #: Never schedule an instalment beyond this many months from the sale date.
    #: The legacy DBA plan capped at 12 ("maximum 1 year total").
    max_months_span: int | None = 12

    #: Per-instalment labels, e.g. ["Deposit", "Interim", "Final"]. Applied in
    #: order; instalments beyond the list are left unlabelled.
    milestone_labels: list[str] | None = None

    is_active: bool | None = True

    class Settings:
        name = "instalment_plan_templates"
        indexes = [
            IndexModel(
                ["tenant_id", "bot_id", "code"],
                name="unique_tenant_bot_plan_code",
                unique=True,
            ),
        ]

    @field_validator("percentages")
    @classmethod
    def _percentages_sum_to_100(cls, v: list[float] | None) -> list[float] | None:
        """A percentages split that doesn't total 100 would silently over- or
        under-charge, so it's rejected at the model rather than discovered in a
        payment schedule."""
        if v is None:
            return v
        if not v:
            raise ValueError("percentages must not be empty when provided")
        total = round(sum(v), 6)
        if abs(total - 100.0) > 0.01:
            raise ValueError(f"percentages must sum to 100, got {total}")
        return v

    def label_for(self, index: int) -> str | None:
        """Label for the instalment at `index` (0-based), if the template names it."""
        if not self.milestone_labels or index >= len(self.milestone_labels):
            return None
        return self.milestone_labels[index]
