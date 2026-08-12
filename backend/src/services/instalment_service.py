"""
Instalment Plan Manager Service

Manages instalment payment schedules for DBA, MBA, and Single Assignment orders.
Supports month-wise and chapter-wise payment plans with automated reminders.
"""

import logging
import re
from datetime import date, datetime, timedelta
from typing import Any, List, Optional, Tuple
from dateutil.relativedelta import relativedelta


from src.models_mongo.instalment_plan import InstalmentPlan, InstalmentSchedule
from src.schemas.instalment import (
    InstalmentCalculationResponse,
    InstalmentPlanCreateRequest,
    InstalmentPlanResponse,
    InstalmentScheduleItem,
    InstalmentScheduleResponse,
)

logger = logging.getLogger(__name__)


class InstalmentService:
    """Service for managing instalment payment plans."""

    async def create_instalment_plan(
        self,
        request: InstalmentPlanCreateRequest
    ) -> Tuple[InstalmentPlan, List[InstalmentSchedule]]:
        """
        Create an instalment plan with automatic schedule generation.
        
        Args:
            request: Instalment plan creation request
            
        Returns:
            Tuple of (InstalmentPlan, List[InstalmentSchedule])
        """
        # Validate plan configuration
        await self._validate_plan_configuration(request)

        # Calculate instalment schedule
        schedule_items = await self._calculate_schedule(request)

        # Hard validation (TRD S11 L4): every instalment must fall on or
        # before the actual deadline, in chronological order.
        self._validate_schedule_against_deadline(schedule_items, request.order_deadline)

        # Create instalment plan
        plan = InstalmentPlan(
            tenant_id=request.tenant_id,
            bot_id=request.bot_id,
            conversation_id=request.conversation_id,
            client_id=request.client_id,
            order_id=request.order_id,
            order_type=request.order_type,
            plan_type=request.plan_type,
            total_amount=request.total_amount,
            amount_pending=request.total_amount,  # Initially, all amount is pending
            total_instalments=len(schedule_items),
            order_deadline=request.order_deadline,
            sale_date=request.sale_date or date.today(),
            status="active"
        )
        
        await plan.insert()

        # Create schedule entries
        schedules = []
        for item in schedule_items:
            schedule = InstalmentSchedule(
                plan_id=plan.id,
                instalment_number=item["instalment_number"],
                amount=item["amount"],
                due_date=item["due_date"],
                chapter_number=item.get("chapter_number"),
                chapter_name=item.get("chapter_name") or item.get("milestone_label"),
                status="pending"
            )
            await schedule.insert()
            schedules.append(schedule)

        logger.info(
            f"Created instalment plan: plan_id={plan.id}, "
            f"order_type={request.order_type}, total_instalments={len(schedules)}, "
            f"total_amount={request.total_amount}"
        )
        
        # Sync to CRM
        try:
            from src.services.crm_bridge_service import CRMBridgeService
            from src.schemas.crm_bridge import WriteInstalmentScheduleRequest
            crm = CRMBridgeService()
            
            instalments_payload = [
                {
                    "instalment_number": s.instalment_number,
                    "amount": float(s.amount),
                    "due_date": s.due_date.isoformat() if s.due_date else None,
                    "status": s.status
                } for s in schedules
            ]
            
            await crm.write_instalment_schedule(WriteInstalmentScheduleRequest(
                tenant_id=str(request.tenant_id),
                client_id=request.client_id,
                order_id=request.order_id,
                plan_id=str(plan.id),
                total_amount=float(request.total_amount),
                order_type=request.order_type,
                instalments=instalments_payload
            ))
        except Exception as e:
            logger.error(f"Failed to sync instalment schedule to CRM for plan {plan.id}: {e}")
        
        return plan, schedules
    
    async def calculate_instalment_schedule(
        self,
        request: InstalmentPlanCreateRequest
    ) -> InstalmentCalculationResponse:
        """
        Calculate instalment schedule without creating the plan.
        
        Useful for showing the client what the payment schedule would look like.
        
        Args:
            request: Instalment plan request
            
        Returns:
            InstalmentCalculationResponse with calculated schedule
        """
        # Validate configuration
        await self._validate_plan_configuration(request)

        # Calculate schedule
        schedule_items = await self._calculate_schedule(request)

        # Hard validation (TRD S11 L4): every instalment must fall on or
        # before the actual deadline, in chronological order.
        self._validate_schedule_against_deadline(schedule_items, request.order_deadline)

        # Convert to schema objects
        instalment_items = [
            InstalmentScheduleItem(
                instalment_number=item["instalment_number"],
                amount=item["amount"],
                due_date=item["due_date"],
                status="pending",
                paid_date=None,
                chapter_number=item.get("chapter_number"),
                # A template names its instalments via `milestone_labels`
                # ("Before Chapter 1", "On Chapter 1 delivery"). Without this
                # the generic calculator's labels were computed and then
                # dropped on the floor, so the schedule the client saw was a
                # list of bare dates.
                chapter_name=item.get("chapter_name") or item.get("milestone_label"),
                reminder_sent=False,
                follow_up_count=0
            )
            for item in schedule_items
        ]
        
        first_payment = schedule_items[0]["due_date"]
        last_payment = schedule_items[-1]["due_date"]
        
        notes = self._generate_schedule_notes(request)
        
        return InstalmentCalculationResponse(
            order_type=request.order_type,
            plan_type=request.plan_type,
            total_amount=request.total_amount,
            total_instalments=len(schedule_items),
            calculated_instalments=instalment_items,
            first_payment_date=first_payment,
            last_payment_date=last_payment,
            notes=notes
        )
    
    @staticmethod
    def _normalise(value: Optional[str]) -> str:
        """Fold a plan or task identifier for comparison.

        An admin types a plan's name on one page and the bot repeats it back
        from the compiled script, so the two differ by case and spacing far
        more often than they differ in substance.
        """
        return " ".join((value or "").strip().lower().replace("_", " ").split())

    @staticmethod
    def _tokens(value: Optional[str]) -> set:
        """The identifying words of a plan or task name.

        Punctuation carries no meaning in these identifiers and is exactly
        what differs between the same plan written three ways, so it is
        dropped: "Single Assignment — 50/50", "single_assignment_50_50" and
        "50/50" reduce to {single, assignment, 50}, {single, assignment, 50}
        and {50} -- comparable, where string equality never was.
        """
        return set(re.findall(r"[a-z0-9]+", (value or "").lower()))

    async def _resolve_template(
        self,
        request: InstalmentPlanCreateRequest,
        required: bool = False,
    ):
        """Find the admin-defined plan this request is asking for.

        `plan_type` is matched against a template's `code` first and its
        display `name` second, because callers legitimately have either: the
        Instalment Manager page and the API speak in codes, while the bot
        reads the plan's *name* off the compiled Full Script (that mismatch is
        what produced `Invalid plan_type '3 monthly payments'`).

        A template scoped to a task (`task_name`) only matches that task;
        an unscoped template matches any. Returns None when the tenant has no
        templates at all, which is what keeps a pre-Instalment-Manager tenant
        on its previous behaviour instead of losing instalments overnight.
        """
        from src.services.instalment_template_service import InstalmentTemplateService

        try:
            templates = await InstalmentTemplateService().list_templates(
                request.tenant_id, request.bot_id or None, active_only=True
            )
        except Exception:
            logger.warning("Could not load instalment plan templates", exc_info=True)
            templates = []

        if not templates:
            if required:
                logger.info(
                    "No instalment plan templates for tenant=%s bot=%s -- "
                    "falling back to the legacy order-type calculators",
                    request.tenant_id, request.bot_id,
                )
            return None

        wanted = self._normalise(request.plan_type)
        task = self._normalise(request.order_type)
        wanted_tokens = self._tokens(request.plan_type)
        task_tokens = self._tokens(request.order_type)

        def scope_rank(t) -> Optional[int]:
            """How well this template's task scope fits the order, or None.

            0 = unscoped (offered for every task), 1 = the same task named
            exactly, 2 = one name contains the other's words. The looser
            rank exists because the caller names the task the way it was
            said in conversation ("MBA") while the template is scoped to
            the pricing row's full title ("MBA Dissertation Project") --
            live, that mismatch hid the only plan the client could have
            had. Exact scopes are always preferred over loose ones below.
            """
            if not t.task_name:
                return 0
            candidate = self._tokens(t.task_name)
            if self._normalise(t.task_name) == task:
                return 1
            if candidate and task_tokens and (
                candidate <= task_tokens or task_tokens <= candidate
            ):
                return 2
            return None

        def in_scope(t) -> bool:
            return scope_rank(t) is not None

        # Exact identifier first, cheapest and least surprising: the code,
        # then the display name, then any scope-compatible template at all.
        for match_field in ("code", "name"):
            for scoped_only in (True, False):
                for t in templates:
                    rank = scope_rank(t)
                    if rank is None or (scoped_only and rank not in (0, 1)):
                        continue
                    if self._normalise(getattr(t, match_field, None)) == wanted:
                        return t

        # No exact hit. Callers say "50/50" for "Single Assignment — 50/50"
        # and "Chapter-Wise" for "DBA — Chapter-Wise" -- shorthand for the
        # plan they were shown, not a different plan. Both were rejected
        # live, which meant a client who had already agreed a price and
        # asked to pay in parts simply could not. Match on the words the
        # caller actually used instead, and refuse only when that is
        # genuinely ambiguous.
        if wanted_tokens:
            scored: list[tuple[float, int, int, Any]] = []
            for t in templates:
                rank = scope_rank(t)
                if rank is None:
                    continue
                candidate = self._tokens(t.code) | self._tokens(t.name)
                if not candidate:
                    continue
                overlap = len(wanted_tokens & candidate) / len(wanted_tokens)
                if overlap < 0.5:
                    continue
                # Best overlap wins; then the tighter task scope; then the
                # plan whose own name is closest in size to what was asked
                # for, so "50/50" prefers "Single Assignment — 50/50" over a
                # longer plan that merely happens to contain those words.
                scored.append((overlap, -rank, -len(candidate), t))
            if scored:
                scored.sort(key=lambda row: row[:3], reverse=True)
                best = scored[0]
                joint_best = [row for row in scored if row[:1] == best[:1]]
                if len(joint_best) == 1 or joint_best[0][:3] != joint_best[1][:3]:
                    chosen = best[3]
                    logger.info(
                        "Matched instalment plan '%s' to template '%s' (%s) by name overlap",
                        request.plan_type, chosen.name, chosen.code,
                    )
                    return chosen
                if required:
                    names = ", ".join(f"'{row[3].name}' ({row[3].code})" for row in joint_best)
                    raise ValueError(
                        f"'{request.plan_type}' matches more than one instalment plan "
                        f"for '{request.order_type}': {names}. Ask the client which one "
                        f"they want and pass its exact name."
                    )

        if not required:
            return None

        # Every message below is built from what this bot actually has, so it
        # stays true as an admin edits the Instalment Manager page.
        offerable = [t for t in templates if in_scope(t)]
        if offerable:
            available = ", ".join(f"'{t.name}' ({t.code})" for t in offerable)
            raise ValueError(
                f"No instalment plan '{request.plan_type}' is available for "
                f"'{request.order_type}'. Available: {available}"
            )
        raise ValueError(
            f"No instalment plan is configured for '{request.order_type}'. "
            f"Configure one on the Instalment Manager page, or offer full payment."
        )

    async def _calculate_schedule(
        self,
        request: InstalmentPlanCreateRequest
    ) -> List[dict]:
        """Calculate instalment schedule from the resolved plan template."""
        sale_date = request.sale_date or date.today()

        template = await self._resolve_template(request)
        if template is not None:
            from src.services.instalment_template_service import InstalmentTemplateService

            # One generic calculator, parameterised by the template -- the
            # count, split, cadence and labels all come from what the admin
            # defined, so a new plan shape needs no branch here.
            return InstalmentTemplateService().build_schedule(
                template,
                request.total_amount,
                sale_date,
                request.order_deadline,
                supplied_dates=(
                    request.chapter_delivery_dates or request.assignment_delivery_dates or []
                ),
            )

        # Compatibility path: a tenant that has not defined any plan templates
        # yet still gets the behaviour it had before the Instalment Manager
        # existed. Delete this block once every tenant is migrated -- nothing
        # above depends on it.

        # Per-order-type maxima, admin-configurable via ProductConfig where
        # the spec calls them a "maximum" (DBA/MBA monthly). Chapter-wise
        # (DSS: "fixed 4 instalments") and single-assignment ("50/50") are
        # structural to their own definition, not a configurable cap, so
        # they stay hardcoded on purpose -- not an oversight.
        from src.services.product_config_service import ProductConfigService
        config = await ProductConfigService().get_config(
            request.tenant_id, request.bot_id or ProductConfigService.DEFAULT_PRODUCT_ID
        )
        # DBA/MBA are this tenant's order types, not universal ones, so their
        # caps live in `custom_settings` rather than as fixed ProductConfig
        # fields. Phase E replaces the whole enum with admin-defined plan
        # templates and these two lookups go away with it.
        dba_max = config.custom_int("instalment_dba_max_monthly", 5) if config else 5
        mba_max = config.custom_int("instalment_mba_max_monthly", 3) if config else 3

        if request.order_type == "dba_thesis":
            if request.plan_type == "monthly":
                return self._calculate_dba_monthly(
                    request.total_amount,
                    sale_date,
                    request.order_deadline,
                    max_instalments=dba_max,
                )
            elif request.plan_type == "chapter_wise":
                return self._calculate_dba_chapter_wise(
                    request.total_amount,
                    sale_date,
                    request.chapter_delivery_dates or []
                )

        elif request.order_type == "mba_dissertation":
            if request.plan_type == "monthly":
                return self._calculate_mba_monthly(
                    request.total_amount,
                    sale_date,
                    request.order_deadline,
                    max_instalments=mba_max,
                )

        elif request.order_type == "single_assignment":
            if request.plan_type == "split":
                return self._calculate_single_split(
                    request.total_amount,
                    sale_date,
                    request.order_deadline
                )

        elif request.order_type == "module_bundle":
            if request.plan_type == "per_assignment":
                # TRD §S12 — one instalment per assignment, due at each delivery.
                return self._calculate_module_bundle_per_assignment(
                    request.total_amount,
                    sale_date,
                    request.assignment_delivery_dates or [],
                )
        
        raise ValueError(f"Unsupported combination: {request.order_type} + {request.plan_type}")
    
    def _calculate_dba_monthly(
        self,
        total_amount: float,
        sale_date: date,
        deadline: date,
        max_instalments: int = 5,
    ) -> List[dict]:
        """
        Calculate DBA monthly instalment schedule (up to `max_instalments`,
        default 5 — ProductConfig.instalment_dba_max_monthly).

        First instalment due on sale date, remaining on same date each month.
        All instalments must complete before deadline (max 1 year spread) — TRD §4.4.2.
        """
        # TRD §4.4.2: "Maximum 1 year total" — cap the effective end date at
        # sale_date + 12 months even if the order deadline is further away.
        one_year_cap = sale_date + relativedelta(months=12)
        effective_deadline = min(deadline, one_year_cap)

        # Determine number of instalments (2-max_instalments)
        months_available = self._months_between(sale_date, effective_deadline)
        num_instalments = min(max_instalments, max(2, months_available))
        
        # Calculate instalment amount
        instalment_amount = round(total_amount / num_instalments, 2)
        
        # Adjust last instalment for rounding
        last_instalment = total_amount - (instalment_amount * (num_instalments - 1))
        
        schedule = []
        for i in range(num_instalments):
            amount = last_instalment if i == num_instalments - 1 else instalment_amount
            due_date = sale_date + relativedelta(months=i)
            
            # Ensure due date is before the effective deadline (TRD §4.4.2 — max 1yr).
            if due_date >= effective_deadline:
                due_date = effective_deadline - timedelta(days=7)  # 1 week before deadline
            
            schedule.append({
                "instalment_number": i + 1,
                "amount": amount,
                "due_date": due_date
            })
        
        return schedule
    
    def _calculate_dba_chapter_wise(
        self,
        total_amount: float,
        sale_date: date,
        chapter_delivery_dates: List[date]
    ) -> List[dict]:
        """
        Calculate DBA chapter-wise instalment schedule (4 instalments).
        
        - Instalment 1: Due on sale date (upfront)
        - Instalments 2-4: Due before each subsequent chapter delivery
        """
        if len(chapter_delivery_dates) < 3:
            raise ValueError("Chapter-wise plans require at least 3 chapter delivery dates")
        
        num_instalments = 4
        instalment_amount = round(total_amount / num_instalments, 2)
        last_instalment = total_amount - (instalment_amount * (num_instalments - 1))
        
        schedule = []
        
        # First instalment: due on sale date
        schedule.append({
            "instalment_number": 1,
            "amount": instalment_amount,
            "due_date": sale_date,
            "chapter_number": 1,
            "chapter_name": "Chapter 1 (Upfront)"
        })
        
        # Instalments 2-4: due before chapter deliveries
        for i in range(1, num_instalments):
            chapter_num = i + 1
            # Due 3 days before chapter delivery
            due_date = chapter_delivery_dates[i - 1] - timedelta(days=3)
            amount = last_instalment if i == num_instalments - 1 else instalment_amount
            
            schedule.append({
                "instalment_number": i + 1,
                "amount": amount,
                "due_date": due_date,
                "chapter_number": chapter_num,
                "chapter_name": f"Chapter {chapter_num}"
            })
        
        return schedule
    
    def _calculate_mba_monthly(
        self,
        total_amount: float,
        sale_date: date,
        deadline: date,
        max_instalments: int = 3,
    ) -> List[dict]:
        """
        Calculate MBA monthly instalment schedule (up to `max_instalments`,
        default 3 — ProductConfig.instalment_mba_max_monthly).

        Similar to DBA monthly but capped lower by default.
        """
        # Determine number of instalments (2-max_instalments)
        months_available = self._months_between(sale_date, deadline)
        num_instalments = min(max_instalments, max(2, months_available))
        
        # Calculate instalment amount
        instalment_amount = round(total_amount / num_instalments, 2)
        last_instalment = total_amount - (instalment_amount * (num_instalments - 1))
        
        schedule = []
        for i in range(num_instalments):
            amount = last_instalment if i == num_instalments - 1 else instalment_amount
            due_date = sale_date + relativedelta(months=i)
            
            # Ensure due date is before deadline
            if due_date >= deadline:
                due_date = deadline - timedelta(days=7)
            
            schedule.append({
                "instalment_number": i + 1,
                "amount": amount,
                "due_date": due_date
            })
        
        return schedule
    
    def _calculate_single_split(
        self,
        total_amount: float,
        sale_date: date,
        deadline: date
    ) -> List[dict]:
        """
        Calculate single assignment 50/50 split (2 instalments).
        
        - First instalment: 50% due on sale date
        - Second instalment: 50% due before delivery deadline
        """
        first_amount = round(total_amount * 0.5, 2)
        second_amount = total_amount - first_amount
        
        # Second instalment due 3 days before deadline
        second_due_date = deadline - timedelta(days=3)
        
        return [
            {
                "instalment_number": 1,
                "amount": first_amount,
                "due_date": sale_date
            },
            {
                "instalment_number": 2,
                "amount": second_amount,
                "due_date": second_due_date
            }
        ]

    def _calculate_module_bundle_per_assignment(
        self,
        total_amount: float,
        sale_date: date,
        assignment_delivery_dates: List[date],
    ) -> List[dict]:
        """TRD §S12 — Module bundle instalments split per assignment delivery.

        Rules (TRD §S12):
          - Total module price divided equally across the number of assignments.
          - Each instalment due when the corresponding assignment is delivered
            (with the first paid on the sale date, before assignment 1 begins).
          - Bot never guesses missing assignment prices — caller supplies the
            expected delivery dates from the client-agreed schedule.
        """
        count = len(assignment_delivery_dates)
        if count < 2:
            raise ValueError("Module bundle requires at least 2 assignment delivery dates.")

        per_instalment = round(total_amount / count, 2)
        schedule: List[dict] = []
        cumulative = 0.0
        for idx, delivery_date in enumerate(assignment_delivery_dates, start=1):
            # Absorb rounding drift into the final instalment.
            if idx == count:
                amount = round(total_amount - cumulative, 2)
            else:
                amount = per_instalment
                cumulative += amount
            due_date = sale_date if idx == 1 else delivery_date
            schedule.append({
                "instalment_number": idx,
                "amount": amount,
                "due_date": due_date,
            })
        return schedule
    
    async def _validate_plan_configuration(
        self,
        request: InstalmentPlanCreateRequest
    ) -> None:
        """Validate instalment plan configuration.

        The plan itself is validated by *resolving* it against this bot's own
        `InstalmentPlanTemplate` rows, never against a fixed table of order
        types. The fixed table is what broke every admin-defined plan: a
        request for the Instalment Manager's own "3 monthly payments" on a
        "Marketing Assignment" missed the map entirely, so `allowed_plans`
        came back empty and the plan was rejected with a blank "Allowed:"
        list. Anything an admin can define on that page is now offerable
        without a code change.
        """
        await self._resolve_template(request, required=True)

        # Validate deadline is in the future
        sale_date = request.sale_date or date.today()
        if request.order_deadline <= sale_date:
            raise ValueError("Order deadline must be after sale date")

        # Urgent-order gate (ProductConfig.urgent_deadline_days, opt-in --
        # null/absent = feature off). Enforced here, server-side, rather than
        # trusting the caller's own urgency judgement: Bot Engine has no way
        # to see this admin-configured threshold on its own, and this is the
        # one chokepoint every instalment plan (any order type) passes
        # through, unlike NegotiationService's `is_urgent` flag which only
        # gates the stage-3 50/50 negotiation lever.
        from src.services.product_config_service import ProductConfigService
        config = await ProductConfigService().get_config(
            request.tenant_id, request.bot_id or ProductConfigService.DEFAULT_PRODUCT_ID
        )
        urgent_days = config.urgent_deadline_days if config else None
        if urgent_days is not None:
            days_until_deadline = (request.order_deadline - sale_date).days
            if days_until_deadline < urgent_days:
                raise ValueError(
                    f"Order deadline is only {days_until_deadline} day(s) away, inside the "
                    f"{urgent_days}-day urgent-order threshold -- instalment plans are not "
                    f"available for urgent orders, full payment only."
                )

        # Milestone dates, whatever the plan calls them. Supplying them is
        # optional -- build_schedule estimates whichever are still unagreed --
        # so nothing here requires a count; ordering and "before the deadline"
        # are true of any plan that has them, so they are checked for every
        # plan rather than only for the one hardcoded `chapter_wise` name.
        supplied_dates = request.chapter_delivery_dates or request.assignment_delivery_dates
        if supplied_dates:
            if supplied_dates != sorted(supplied_dates):
                raise ValueError("Milestone delivery dates must be in ascending order")
            if any(d >= request.order_deadline for d in supplied_dates):
                raise ValueError("All milestone delivery dates must be before order deadline")

    def _validate_schedule_against_deadline(
        self,
        schedule_items: List[dict],
        deadline: date,
    ) -> None:
        """Hard validation, not advisory (TRD S11 L4): every instalment must
        complete on or before the actual order deadline, in strictly
        chronological order.

        The per-order-type calculators clamp individual due dates that would
        otherwise fall on/after the deadline, but that clamp can silently
        produce an out-of-order or still-post-deadline schedule when the
        window between sale date and deadline is too tight (e.g. clamping
        pushes a later instalment earlier than the one before it). Rather
        than ship a schedule that quietly violates the rule, refuse to
        create it so the caller renegotiates the dates with the client.
        """
        previous_due = None
        for item in schedule_items:
            due_date = item["due_date"]
            if due_date > deadline:
                raise ValueError(
                    f"Instalment {item['instalment_number']} due date {due_date} "
                    f"falls after the order deadline {deadline}."
                )
            if previous_due is not None and due_date < previous_due:
                raise ValueError(
                    f"Instalment {item['instalment_number']} due date {due_date} "
                    f"is earlier than the previous instalment's due date {previous_due}."
                )
            previous_due = due_date

    def _months_between(self, start_date: date, end_date: date) -> int:
        """Calculate number of months between two dates."""
        return max(1, (end_date.year - start_date.year) * 12 + (end_date.month - start_date.month))
    
    def _generate_schedule_notes(self, request: InstalmentPlanCreateRequest) -> str:
        """Generate helpful notes about the instalment schedule."""
        notes = []
        
        if request.order_type == "dba_thesis":
            if request.plan_type == "monthly":
                notes.append("Monthly instalments spread over up to 5 months")
                notes.append("All payments must be completed before delivery deadline")
            elif request.plan_type == "chapter_wise":
                notes.append("4 instalments tied to chapter delivery milestones")
                notes.append("First instalment due upfront, remaining before each chapter")
        
        elif request.order_type == "mba_dissertation":
            notes.append("Monthly instalments spread over up to 3 months")
            notes.append("All payments must be completed before delivery deadline")
        
        elif request.order_type == "single_assignment":
            notes.append("50/50 split payment plan")
            notes.append("First 50% due on sale date, remaining 50% before delivery")
        
        notes.append("Work continues even if instalment is missed")
        notes.append("Automated reminders will be sent before and after due dates")
        
        return " | ".join(notes)
    
    async def get_plan_by_id(self, plan_id: str) -> Optional[InstalmentPlan]:
        """Get instalment plan by ID."""
        return await InstalmentPlan.get(plan_id)

    async def get_plan_with_schedule(
        self,
        plan_id: str
    ) -> Optional[Tuple[InstalmentPlan, List[InstalmentSchedule]]]:
        """Get instalment plan with its schedule."""
        plan = await self.get_plan_by_id(plan_id)

        if not plan:
            return None

        schedules = await (
            InstalmentSchedule.find(InstalmentSchedule.plan_id == plan_id)
            .sort(InstalmentSchedule.instalment_number)
            .to_list()
        )

        return plan, schedules

    async def update_instalment_status(
        self,
        plan_id: str,
        instalment_number: int,
        status: str,
        payment_id: Optional[str] = None,
        tenant_id: Optional[str] = None
    ) -> InstalmentSchedule:
        """Update instalment status (mark as paid, overdue, etc.).

        `tenant_id`, when provided, scopes this to a plan actually owned by that
        tenant — the admin endpoint passes the authenticated caller's tenant_id
        so one tenant can't update another's instalment schedule by guessing a
        plan_id; the payment-webhook call site omits it (server-side, already
        trusted, no caller tenant_id to check against).
        """
        if tenant_id:
            plan = await self.get_plan_by_id(plan_id)
            if not plan or plan.tenant_id != tenant_id:
                raise ValueError(f"Instalment plan not found: {plan_id}")

        schedule = await InstalmentSchedule.find_one(
            InstalmentSchedule.plan_id == plan_id,
            InstalmentSchedule.instalment_number == instalment_number
        )

        if not schedule:
            raise ValueError(f"Instalment not found: plan={plan_id}, number={instalment_number}")

        # Guard plan-total increments against being applied twice for the same
        # instalment (e.g. a reconciliation sweep re-confirming an already-paid
        # payment) — only a genuine pending/overdue -> paid transition counts.
        was_already_paid = schedule.status == "paid"

        # Update status
        if status == "paid":
            schedule.mark_paid(payment_id)
        elif status == "overdue":
            schedule.mark_overdue()
        else:
            schedule.status = status
            schedule.updated_at = datetime.utcnow()

        await schedule.save()

        if status == "paid" and not was_already_paid:
            plan = await self.get_plan_by_id(plan_id)
            if plan:
                plan.amount_paid += schedule.amount
                plan.amount_pending = max(0.0, plan.amount_pending - schedule.amount)
                plan.instalments_paid += 1
                await plan.save()

        # Check if all instalments are paid
        await self._check_plan_completion(plan_id)

        logger.info(
            f"Updated instalment status: plan={plan_id}, "
            f"instalment={instalment_number}, status={status}"
        )

        return schedule

    async def mark_instalment_reminder_sent(
        self,
        plan_id: str,
        instalment_number: int
    ) -> None:
        """Mark that a reminder was sent for an instalment."""
        schedule = await InstalmentSchedule.find_one(
            InstalmentSchedule.plan_id == plan_id,
            InstalmentSchedule.instalment_number == instalment_number
        )

        if schedule:
            schedule.send_reminder()
            await schedule.save()
    
    async def _plans_by_id(self, plan_ids: set[str]) -> dict[str, InstalmentPlan]:
        """Batch-load InstalmentPlans by id (avoids N+1 when pairing with schedules)."""
        if not plan_ids:
            return {}
        from beanie.operators import In
        plans = await InstalmentPlan.find(In(InstalmentPlan.id, list(plan_ids))).to_list()
        return {p.id: p for p in plans}

    async def get_overdue_instalments(
        self,
        tenant_id: Optional[str] = None
    ) -> List[Tuple[InstalmentPlan, InstalmentSchedule]]:
        """Get all overdue instalments."""
        schedules = await InstalmentSchedule.find(
            InstalmentSchedule.status == "pending",
            InstalmentSchedule.due_date < date.today(),
        ).to_list()

        plans_by_id = await self._plans_by_id({s.plan_id for s in schedules})

        pairs = []
        for s in schedules:
            plan = plans_by_id.get(s.plan_id)
            if not plan or plan.status != "active":
                continue
            if tenant_id and plan.tenant_id != tenant_id:
                continue
            pairs.append((plan, s))
        return pairs

    async def get_upcoming_instalments(
        self,
        days_ahead: int = 3,
        tenant_id: Optional[str] = None
    ) -> List[Tuple[InstalmentPlan, InstalmentSchedule]]:
        """Get instalments due in the next N days."""
        today = date.today()
        future_date = today + timedelta(days=days_ahead)

        schedules = await InstalmentSchedule.find(
            InstalmentSchedule.status == "pending",
            InstalmentSchedule.due_date >= today,
            InstalmentSchedule.due_date <= future_date,
        ).to_list()

        plans_by_id = await self._plans_by_id({s.plan_id for s in schedules})

        pairs = []
        for s in schedules:
            plan = plans_by_id.get(s.plan_id)
            if not plan or plan.status != "active":
                continue
            if tenant_id and plan.tenant_id != tenant_id:
                continue
            pairs.append((plan, s))
        return pairs

    async def _check_plan_completion(self, plan_id: str) -> None:
        """Check if all instalments are paid and mark plan as completed."""
        schedules = await InstalmentSchedule.find(InstalmentSchedule.plan_id == plan_id).to_list()

        # Check if all are paid
        if all(s.status == "paid" for s in schedules):
            plan = await self.get_plan_by_id(plan_id)
            if plan:
                plan.complete_plan()
                await plan.save()
                logger.info(f"Instalment plan completed: plan_id={plan_id}")

    async def list_plans(
        self,
        tenant_id: str,
        client_id: Optional[str] = None,
        order_id: Optional[str] = None,
        status: Optional[str] = None
    ) -> List[InstalmentPlan]:
        """List instalment plans with filters."""
        filters = [InstalmentPlan.tenant_id == tenant_id]

        if client_id:
            filters.append(InstalmentPlan.client_id == client_id)
        if order_id:
            filters.append(InstalmentPlan.order_id == order_id)
        if status:
            filters.append(InstalmentPlan.status == status)

        return await InstalmentPlan.find(*filters).sort(-InstalmentPlan.created_at).to_list()
