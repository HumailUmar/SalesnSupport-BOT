"""One generic instalment calculator, driven by admin-defined plan templates.

Replaces the five hand-written calculators in `InstalmentService`. Each of them
was a specific point in the same small space — how many instalments, how the
total splits, when they fall due, what they're called — so they collapse into
one function parameterised by `InstalmentPlanTemplate`.

What deliberately did *not* move here: `_validate_schedule_against_deadline` and
the urgent-order gate. Both were already domain-neutral, both still live in
`InstalmentService`, and both still apply to schedules this service produces.
"""

import logging
from datetime import date, timedelta
from typing import Any, Optional

from dateutil.relativedelta import relativedelta

from src.models_mongo.instalment_plan_template import (
    Cadence,
    InstalmentPlanTemplate,
    SplitRule,
)

logger = logging.getLogger(__name__)


class InstalmentTemplateService:
    """CRUD over plan templates, plus the single generic schedule calculator."""

    # ------------------------------------------------------------------
    # CRUD
    # ------------------------------------------------------------------

    async def list_templates(
        self, tenant_id: str, bot_id: Optional[str], active_only: bool = True
    ) -> list[InstalmentPlanTemplate]:
        query: dict[str, Any] = {"tenant_id": tenant_id, "bot_id": bot_id}
        if active_only:
            query["is_active"] = True
        return await InstalmentPlanTemplate.find(query).to_list()

    async def get_template(
        self, tenant_id: str, bot_id: Optional[str], code: str
    ) -> Optional[InstalmentPlanTemplate]:
        return await InstalmentPlanTemplate.find_one(
            InstalmentPlanTemplate.tenant_id == tenant_id,
            InstalmentPlanTemplate.bot_id == bot_id,
            InstalmentPlanTemplate.code == code,
        )

    async def create_template(
        self, tenant_id: str, bot_id: Optional[str], **fields: Any
    ) -> InstalmentPlanTemplate:
        template = InstalmentPlanTemplate(tenant_id=tenant_id, bot_id=bot_id, **fields)
        await template.insert()
        return template

    async def update_template(
        self, tenant_id: str, bot_id: Optional[str], code: str, updates: dict[str, Any]
    ) -> Optional[InstalmentPlanTemplate]:
        template = await self.get_template(tenant_id, bot_id, code)
        if not template:
            return None

        editable = {
            "name",
            "description",
            "task_name",
            "split_rule",
            "cadence",
            "instalment_count",
            "max_instalments",
            "percentages",
            "first_due_on_sale",
            "due_buffer_days",
            "max_months_span",
            "milestone_labels",
            "is_active",
        }
        for key, value in updates.items():
            if key in editable and value is not None:
                # The update path skips None (meaning "unchanged"), so clearing a
                # task scope back to "all tasks" uses the sentinel '*'.
                if key == "task_name" and value == "*":
                    value = None
                setattr(template, key, value)

        # `setattr` bypasses field validators, so the percentages guard is
        # re-applied by hand. Without this an admin could edit a plan into
        # charging 130% of the total.
        if template.percentages is not None:
            total = round(sum(template.percentages), 6)
            if abs(total - 100.0) > 0.01:
                raise ValueError(f"percentages must sum to 100, got {total}")

        await template.save()
        return template

    async def delete_template(self, tenant_id: str, bot_id: Optional[str], code: str) -> bool:
        template = await self.get_template(tenant_id, bot_id, code)
        if not template:
            return False
        await template.delete()
        return True

    # ------------------------------------------------------------------
    # The calculator
    # ------------------------------------------------------------------

    def build_schedule(
        self,
        template: InstalmentPlanTemplate,
        total_amount: float,
        sale_date: date,
        deadline: date,
        supplied_dates: Optional[list[date]] = None,
    ) -> list[dict]:
        """Produce a payment schedule from a template.

        Returns the same dict shape the legacy calculators did —
        `instalment_number`, `amount`, `due_date`, plus an optional
        `milestone_label` — so downstream persistence and validation are
        unchanged.
        """
        supplied_dates = supplied_dates or []

        count = self._resolve_count(template, sale_date, deadline, supplied_dates)
        if count < 1:
            raise ValueError(
                f"Plan '{template.code}' resolved to {count} instalments — "
                f"check its count, cap, and cadence against this order's dates."
            )

        amounts = self._split_amounts(template, total_amount, count)
        due_dates = self._due_dates(template, count, sale_date, deadline, supplied_dates)

        schedule = []
        for index in range(count):
            entry: dict[str, Any] = {
                "instalment_number": index + 1,
                "amount": amounts[index],
                "due_date": due_dates[index],
            }
            label = template.label_for(index)
            if label:
                entry["milestone_label"] = label
            schedule.append(entry)

        return schedule

    def _resolve_count(
        self,
        template: InstalmentPlanTemplate,
        sale_date: date,
        deadline: date,
        supplied_dates: list[date],
    ) -> int:
        if template.split_rule == SplitRule.PERCENTAGES and template.percentages:
            # The percentages list *is* the count — anything else would leave
            # part of the total unallocated.
            return len(template.percentages)

        if template.instalment_count:
            return template.instalment_count

        if template.cadence == Cadence.ON_SUPPLIED_DATES:
            count = len(supplied_dates)
            if template.first_due_on_sale:
                count += 1
        elif template.cadence == Cadence.MONTHLY:
            count = max(2, self._months_between(sale_date, self._capped_deadline(template, sale_date, deadline)))
        elif template.cadence == Cadence.WEEKLY:
            span = (self._capped_deadline(template, sale_date, deadline) - sale_date).days
            count = max(2, span // 7)
        else:  # SPREAD_TO_DEADLINE with no fixed count
            count = 2

        if template.max_instalments:
            count = min(count, template.max_instalments)
        return count

    def _split_amounts(
        self, template: InstalmentPlanTemplate, total_amount: float, count: int
    ) -> list[float]:
        if template.split_rule == SplitRule.PERCENTAGES and template.percentages:
            amounts = [round(total_amount * (pct / 100.0), 2) for pct in template.percentages[:count]]
        else:
            share = round(total_amount / count, 2)
            amounts = [share] * count

        # Rounding difference goes on the last instalment so the schedule always
        # sums to exactly the total — the same correction every legacy
        # calculator made by hand.
        allocated = round(sum(amounts[:-1]), 2)
        amounts[-1] = round(total_amount - allocated, 2)
        return amounts

    def _due_dates(
        self,
        template: InstalmentPlanTemplate,
        count: int,
        sale_date: date,
        deadline: date,
        supplied_dates: list[date],
    ) -> list[date]:
        effective_deadline = self._capped_deadline(template, sale_date, deadline)

        if template.cadence == Cadence.ON_SUPPLIED_DATES:
            dates: list[date] = []
            if template.first_due_on_sale:
                dates.append(sale_date)
            for supplied in supplied_dates:
                dates.append(supplied - timedelta(days=template.due_buffer_days))
            if len(dates) < count:
                dates = self._estimate_remaining_milestones(
                    template, count, dates, sale_date, effective_deadline
                )
            return dates[:count]

        if template.cadence == Cadence.SPREAD_TO_DEADLINE:
            # The last instalment lands just before the deadline and the rest
            # are spaced evenly back to the sale date. Anchoring on the deadline
            # (rather than stepping forward from the sale) is what makes a
            # two-instalment plan the familiar "half now, half on delivery".
            final = effective_deadline - timedelta(days=template.due_buffer_days)
            if count == 1:
                return [final]

            start = sale_date if template.first_due_on_sale else sale_date + timedelta(
                days=max((final - sale_date).days // count, 1)
            )
            span = (final - start).days
            return [
                start + timedelta(days=round(span * i / (count - 1))) for i in range(count)
            ]

        step_months = 1 if template.cadence == Cadence.MONTHLY else 0
        step_days = 7 if template.cadence == Cadence.WEEKLY else 0

        dates = []
        for i in range(count):
            offset = i if template.first_due_on_sale else i + 1
            due = sale_date + relativedelta(months=step_months * offset) + timedelta(
                days=step_days * offset
            )
            dates.append(self._before(due, effective_deadline))
        return dates

    @staticmethod
    def _estimate_remaining_milestones(
        template: InstalmentPlanTemplate,
        count: int,
        known: list[date],
        sale_date: date,
        effective_deadline: date,
    ) -> list[date]:
        """Fill in the milestone dates nobody has agreed yet.

        A milestone plan is due against real delivery dates -- chapter
        hand-overs, shipments, appointments -- and at the moment a client
        asks to pay in parts, those dates do not exist yet: they are agreed
        with the delivery team afterwards. Refusing to build the schedule
        until they are supplied made every such plan impossible to offer in
        conversation (live: "Plan 'dba_chapter_wise' needs 4 due dates but
        only 1 could be derived", every single time a client asked for
        chapter-wise), which is the opposite of what the plan is for.

        So the unknown ones are ESTIMATED -- spread evenly between the last
        known date and the deadline -- exactly as the sales script says they
        should be ("dates for instalments 2-4 are estimated based on
        expected chapter delivery dates; client confirms the plan before it
        is saved"). A real supplied date always wins: this only ever fills
        the tail.
        """
        dates = list(known)
        final = effective_deadline - timedelta(days=template.due_buffer_days)
        start = dates[-1] if dates else sale_date
        missing = count - len(dates)
        span = (final - start).days
        if span < missing:
            raise ValueError(
                f"Plan '{template.code}' needs {count} payments but only {max(span, 0)} "
                f"day(s) remain between the sale date and the deadline — there is not "
                f"enough time to spread them. Offer a shorter plan or full payment."
            )
        for i in range(1, missing + 1):
            dates.append(start + timedelta(days=round(span * i / missing)))
        return dates

    @staticmethod
    def _before(due: date, effective_deadline: date) -> date:
        """Pull a due date back inside the deadline.

        A payment falling due on or after the delivery deadline defeats the
        point of an instalment plan, so it lands a week earlier instead — the
        same correction `_calculate_dba_monthly` made.
        """
        if due >= effective_deadline:
            return effective_deadline - timedelta(days=7)
        return due

    @staticmethod
    def _capped_deadline(
        template: InstalmentPlanTemplate, sale_date: date, deadline: date
    ) -> date:
        if not template.max_months_span:
            return deadline
        cap = sale_date + relativedelta(months=template.max_months_span)
        return min(deadline, cap)

    @staticmethod
    def _months_between(start: date, end: date) -> int:
        return max(0, (end.year - start.year) * 12 + (end.month - start.month))
