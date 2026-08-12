"""
Dynamic Pricing Engine Service

Handles pricing calculations, Excel file parsing, and pricing rule management.
Supports UAE/International pricing, semester-based exceptions, and module/bundle pricing.
"""

import logging
import math
import re
from datetime import datetime
from typing import List, Optional, Tuple

import pandas as pd
import phonenumbers
from beanie.operators import Or, RegEx
from phonenumbers import NumberParseException, geocoder

from src.models_mongo.pricing_rule import PricingRule
from src.schemas.pricing import (
    ModulePricingRequest,
    ModulePricingResponse,
    PricingCalculation,
    PricingRequest,
    PricingResponse,
    PricingRuleCreate,
    PricingUploadResponse,
)

logger = logging.getLogger(__name__)


class PricingService:
    """Service for dynamic pricing calculations and management."""
    
    # UAE country codes for nationality detection
    UAE_COUNTRY_CODES = ['AE']  # United Arab Emirates
    
    # GCC country codes (treated as UAE pricing)
    GCC_COUNTRY_CODES = ['AE', 'SA', 'KW', 'BH', 'QA', 'OM']  # UAE, Saudi, Kuwait, Bahrain, Qatar, Oman
    
    # Leicester module exceptions - always use pricing table, ignore recurring logic
    LEICESTER_MODULE_CODES = ['MN3509', 'MN3510']

    # ------------------------------------------------------------------
    # TRD §4.1.2 — University of Europe (UOE) semester-based pricing.
    # Prices themselves come from the uploaded pricing table like every
    # other task now (no hardcoded AED values here) -- these constants are
    # just name normalization: recognizing which university-name variants a
    # client might type mean UOE, and which canonical University/Task Name
    # the admin should use for the semester-package row in the Excel sheet
    # (see get_price()'s is_uoe handling below).
    # ------------------------------------------------------------------
    UOE_UNIVERSITY_ALIASES = {
        "university of europe",
        "uoe",
        "u of e",
    }
    UOE_CANONICAL_UNIVERSITY_NAME = "University of Europe"
    UOE_SEMESTER_TASK_NAME = "Semester 1"

    # ------------------------------------------------------------------
    # TRD §S5 — Writer meeting fee.
    # Quote AED 600; can reduce on push-back but never below AED 300.
    # ------------------------------------------------------------------
    WRITER_MEETING_QUOTE_AED = 600.0
    WRITER_MEETING_FLOOR_AED = 300.0

    # ------------------------------------------------------------------
    # TRD §4.1.2 — "Other Services" list (per-service pricing category).
    # Used by clients / admin to look up services that are not
    # university-assignment-based.
    # ------------------------------------------------------------------
    OTHER_SERVICES = {
        "Meeting with Supervisor",
        "Meeting with Student",
        "Presentation Recording",
        "VIVA BOT",
        "Viva Bot Training",
        "Publication",
        "Reflective Paper",
        "CV Creation",
        "LinkedIn Profile Enhancement",
    }
    
    @staticmethod
    def is_leicester_module(task_name: str) -> bool:
        """
        Check if task is a Leicester module exception.
        
        Leicester modules (MN3509, MN3510) have special pricing rules:
        - Always fetch from pricing table (opening price)
        - Ignore recurring client logic
        - Do not use fixed cost for recurring clients
        
        Args:
            task_name: Task name to check
            
        Returns:
            bool: True if task is a Leicester module
        """
        if not task_name:
            return False
        
        # Check if task name contains any Leicester module code
        task_upper = task_name.upper()
        return any(code in task_upper for code in PricingService.LEICESTER_MODULE_CODES)
    
    @staticmethod
    def detect_nationality_from_phone(phone_number: str) -> str:
        """
        Detect client nationality/region from phone number country code.
        
        Uses phonenumbers library to parse international phone numbers and
        extract country code. Maps country to UAE or International pricing.
        
        Args:
            phone_number: Phone number in any format (e.g., "+971501234567", "00971501234567", "0501234567")
            
        Returns:
            str: "UAE" or "International"
            
        Examples:
            "+971501234567" -> "UAE" (UAE number)
            "+966501234567" -> "UAE" (Saudi number, GCC treated as UAE)
            "+447911123456" -> "International" (UK number)
            "+1234567890"   -> "International" (US number)
            "0501234567"    -> "UAE" (local UAE format, assumes UAE context)
        """
        try:
            # Default region hint for parsing local numbers without country code
            default_region = "AE"
            
            # Parse phone number
            parsed = phonenumbers.parse(phone_number, default_region)
            
            # Validate the number
            if not phonenumbers.is_valid_number(parsed):
                logger.warning(f"Invalid phone number: {phone_number}, defaulting to UAE")
                return "UAE"
            
            # Get country code
            country_code = phonenumbers.region_code_for_number(parsed)
            
            if not country_code:
                logger.warning(f"Could not determine country for phone: {phone_number}, defaulting to UAE")
                return "UAE"
            
            # Check if GCC country (treat as UAE pricing)
            if country_code in PricingService.GCC_COUNTRY_CODES:
                logger.info(f"Phone {phone_number} identified as GCC country: {country_code}, using UAE pricing")
                return "UAE"
            
            # All other countries use International pricing
            logger.info(f"Phone {phone_number} identified as: {country_code}, using International pricing")
            return "International"
            
        except NumberParseException as e:
            logger.warning(f"Could not parse phone number {phone_number}: {e}, defaulting to UAE")
            return "UAE"
        except Exception as e:
            logger.error(f"Error detecting nationality from phone {phone_number}: {e}", exc_info=True)
            return "UAE"  # Default to UAE on error
    
    @staticmethod
    def get_phone_country_info(phone_number: str) -> Optional[dict]:
        """
        Get detailed country information from phone number.
        
        Args:
            phone_number: Phone number to analyze
            
        Returns:
            dict: Country information (country_code, country_name, region) or None
        """
        try:
            parsed = phonenumbers.parse(phone_number, "AE")
            
            if not phonenumbers.is_valid_number(parsed):
                return None
            
            country_code = phonenumbers.region_code_for_number(parsed)
            country_name = geocoder.description_for_number(parsed, "en")
            
            return {
                "country_code": country_code,
                "country_name": country_name,
                "region": "UAE" if country_code in PricingService.GCC_COUNTRY_CODES else "International",
                "is_valid": True
            }
            
        except Exception as e:
            logger.error(f"Error getting phone country info: {e}")
            return None

    # ------------------------------------------------------------------
    # TRD §4.1.2 — UOE (University of Europe) semester pricing helpers.
    # ------------------------------------------------------------------
    @classmethod
    def is_uoe_university(cls, university: Optional[str]) -> bool:
        """Return True if university name matches University of Europe."""
        if not university:
            return False
        return university.strip().lower() in cls.UOE_UNIVERSITY_ALIASES

    # ------------------------------------------------------------------
    # TRD §S5 — Writer meeting fee.
    # ------------------------------------------------------------------
    @classmethod
    def get_writer_meeting_price(cls, requested_amount: Optional[float] = None) -> dict:
        """Return the writer-meeting fee, respecting the AED 300 floor.

        Args:
            requested_amount: Optional counter-offer from the client. If below
                the floor, it is bumped to the floor.

        Returns:
            dict with quote (initial), floor, and accepted price.
        """
        quote = cls.WRITER_MEETING_QUOTE_AED
        floor = cls.WRITER_MEETING_FLOOR_AED
        accepted = quote if requested_amount is None else max(float(requested_amount), floor)
        return {
            "quote": quote,
            "floor": floor,
            "accepted_price": accepted,
        }

    # ------------------------------------------------------------------
    # TRD §4.1.5 — Leicester recurring exception: use last order price
    # UNLESS module is MN3509 or MN3510 (always from pricing table).
    # ------------------------------------------------------------------
    async def get_leicester_recurring_price(
        self,
        client_id: str,
        task_name: str,
    ) -> Optional[float]:
        """Return the client's last order price for the given task, or None.

        Delegates to the CRM bridge; used by negotiation start for Leicester
        recurring clients.
        """
        if self.is_leicester_module(task_name):
            # MN3509/MN3510 always fetch from pricing table, not last order.
            return None
        try:
            from src.services.crm_bridge_service import CRMBridgeService
            crm = CRMBridgeService()
            orders = await crm.get_client_orders(client_id=client_id, limit=25)
        except Exception as e:
            logger.warning(f"Could not fetch last order price for Leicester recurring: {e}")
            return None
        for order in orders or []:
            if (order.get("task_name") or "").strip().lower() == task_name.strip().lower():
                price = order.get("agreed_price") or order.get("total_amount")
                if price:
                    try:
                        return float(price)
                    except (TypeError, ValueError):
                        continue
        return None

    async def get_price(self, request: PricingRequest) -> Optional[PricingResponse]:
        """
        Get pricing for a single task.
        
        Args:
            request: Pricing request with task details
            
        Returns:
            PricingResponse with all pricing stages and calculated fees
            
        Note:
            If pricing is not found, automatically escalates to human agent
            via CRM notification.
        """
        # TRD §4.1.2 — UOE semester-based pricing is the default for a
        # University of Europe client. C20 (fixed 2026-07-23): mid-semester
        # extras are priced separately at standard per-task rates, not
        # absorbed into the package. All UOE prices now live in the same
        # uploaded pricing table as every other task -- no hardcoded AED
        # values here. A UOE client is recognized by name alias
        # (is_uoe_university), then queried against the canonical
        # "University of Europe" / "Semester 1" row an admin uploads for the
        # package; a specific mid-semester task is tried first if named, and
        # falls back to that same semester-package row if it isn't in the
        # table (rather than escalating), same as the previous behaviour.
        is_uoe = self.is_uoe_university(request.university)
        query_university = self.UOE_CANONICAL_UNIVERSITY_NAME if is_uoe else request.university

        # Build query filters. task_name match is case-insensitive (exact,
        # modulo case/whitespace) -- a client typing "marketing assignment"
        # must still hit a "Marketing Assignment" row; Mongo string equality
        # is case-sensitive by default.
        normalized_task = (request.task_name or "").strip()
        if is_uoe and not normalized_task:
            normalized_task = self.UOE_SEMESTER_TASK_NAME

        def _build_filters(task_name: str) -> list:
            filters = [
                PricingRule.tenant_id == request.tenant_id,
                PricingRule.client_region == request.client_region,
                RegEx(PricingRule.task_name, f"^{re.escape(task_name)}$", "i"),
                PricingRule.is_active == True  # noqa: E712
            ]
            # bot_id is optional -- omitted, it matches every bot under the
            # tenant (today's pre-multi-bot behavior); callers that know
            # their bot (the admin dashboard) always pass it for real isolation.
            if request.bot_id:
                filters.append(PricingRule.bot_id == request.bot_id)
            if query_university:
                # Case-insensitive, whitespace-tolerant. Plain `==` here was
                # case-SENSITIVE, so "university of leicester" missed a row
                # stored as "University of Leicester" and the client was told
                # their task wasn't priced.
                filters.append(
                    Or(
                        RegEx(
                            PricingRule.university,
                            f"^{re.escape(query_university.strip())}$",
                            "i",
                        ),
                        PricingRule.university == None  # noqa: E711
                    )
                )
            if request.degree:
                filters.append(
                    Or(
                        RegEx(
                            PricingRule.degree, f"^{re.escape(request.degree.strip())}$", "i"
                        ),
                        PricingRule.degree == None  # noqa: E711
                    )
                )
            return filters

        # Query for pricing rule. Sorting descending on university/degree puts
        # populated strings before None (BSON null sorts lowest), approximating
        # the original SQL nullslast() "most specific first" ordering.
        pricing_rules = await (
            PricingRule.find(*_build_filters(normalized_task))
            .sort(-PricingRule.university, -PricingRule.degree, -PricingRule.created_at)
            .to_list()
        )

        # Fallback: the bot's own task-capture is free text ("i need a
        # marketing assignment done by friday"), not guaranteed to be the
        # bare task name -- if no exact (case-insensitive) match, look for
        # an active rule whose task_name appears as a substring anywhere in
        # what the client actually said.
        if not pricing_rules and normalized_task:
            pricing_rules = await self._find_pricing_rules_by_task_mention(
                request, normalized_task, university_override=query_university
            )

        # Second fallback, the opposite direction to the one above. That one
        # handles the client's text CONTAINING the task name ("i need a
        # marketing assignment by friday" -> "Marketing Assignment"). This one
        # handles the client naming only PART of it -- "business management"
        # for a row called "Business Management Assignment", which is how most
        # people actually refer to their coursework. Without it the bot told
        # clients their task wasn't priced when it plainly was.
        if not pricing_rules and normalized_task:
            pricing_rules = await self._find_pricing_rules_by_partial_task(
                request, normalized_task, university_override=query_university
            )

        # C20 -- a UOE client naming a mid-semester task that isn't in the
        # per-task table falls back to the semester-package row rather than
        # escalating, same as the existing behaviour for a generic UOE quote.
        if not pricing_rules and is_uoe and normalized_task != self.UOE_SEMESTER_TASK_NAME:
            pricing_rules = await (
                PricingRule.find(*_build_filters(self.UOE_SEMESTER_TASK_NAME))
                .sort(-PricingRule.university, -PricingRule.degree, -PricingRule.created_at)
                .to_list()
            )

        if not pricing_rules:
            # Say *why* it missed. "Not found" alone sent admins hunting for a
            # missing row when the row existed and only the region or degree
            # differed — a data gap and a typo need different fixes.
            diagnosis = await self.diagnose_missing_pricing(request)
            logger.warning(
                f"Pricing not found: tenant={request.tenant_id}, "
                f"region={request.client_region}, university={request.university}, "
                f"degree={request.degree}, task={request.task_name} -- {diagnosis}"
            )

            # Escalate to human agent for missing pricing
            await self._escalate_missing_pricing(request)

            return None
        
        # Check for ambiguous pricing (multiple equally specific rules)
        if len(pricing_rules) > 1:
            # Check if we have conflicting rules with same specificity
            top_rules = [
                r for r in pricing_rules
                if (r.university == pricing_rules[0].university) and
                   (r.degree == pricing_rules[0].degree)
            ]
            
            if len(top_rules) > 1:
                # Ambiguous pricing - escalate
                logger.warning(
                    f"Ambiguous pricing: {len(top_rules)} matching rules found "
                    f"for task={request.task_name}, region={request.client_region}"
                )
                
                await self.escalate_pricing_issue(
                    tenant_id=request.tenant_id,
                    issue_type="pricing_conflict",
                    details={
                        "task_name": request.task_name,
                        "client_region": request.client_region,
                        "university": request.university,
                        "degree": request.degree,
                        "conflicting_rule_ids": [str(r.id) for r in top_rules],
                        "conflicting_prices": [r.opening_price for r in top_rules]
                    },
                    priority="high"
                )
        
        # Use the first (most specific/recent) rule
        pricing_rule = pricing_rules[0]
        
        # Pre-compute every rung so the caller never has to apply a percentage
        # itself. `first_discount`/`second_discount` are percentages (0-100);
        # leaving the arithmetic to the bot meant it routinely stopped at
        # `third_offer` and treated it as the floor.
        opening_minus_10 = round(pricing_rule.opening_price * 0.9, 2)
        first_discount_price = round(
            pricing_rule.third_offer * (1 - (pricing_rule.first_discount or 0) / 100.0), 2
        )
        second_discount_price = round(
            pricing_rule.third_offer * (1 - (pricing_rule.second_discount or 0) / 100.0), 2
        )
        # Descending, deduplicated, and never below the floor — the exact
        # sequence a negotiation should walk.
        ladder: list[float] = []
        for value in (
            pricing_rule.opening_price,
            opening_minus_10,
            pricing_rule.second_offer,
            pricing_rule.third_offer,
            first_discount_price,
            second_discount_price,
            pricing_rule.break_even_cost,
        ):
            if value is None or value < pricing_rule.break_even_cost:
                continue
            if ladder and value >= ladder[-1]:
                continue  # keep it strictly decreasing
            ladder.append(round(value, 2))
        if not ladder or ladder[-1] != pricing_rule.break_even_cost:
            ladder.append(round(pricing_rule.break_even_cost, 2))

        # Build response with all pricing stages
        return PricingResponse(
            pricing_rule_id=str(pricing_rule.id),
            task_name=pricing_rule.task_name,
            client_region=pricing_rule.client_region,
            university=pricing_rule.university,
            degree=pricing_rule.degree,
            opening_price=pricing_rule.opening_price,
            second_offer=pricing_rule.second_offer,
            third_offer=pricing_rule.third_offer,
            first_discount=pricing_rule.first_discount,
            second_discount=pricing_rule.second_discount,
            break_even_cost=pricing_rule.break_even_cost,
            opening_minus_10_price=opening_minus_10,
            first_discount_price=first_discount_price,
            second_discount_price=second_discount_price,
            price_ladder=ladder,
            opening_total=pricing_rule.calculate_total_with_fees(pricing_rule.opening_price),
            second_total=pricing_rule.calculate_total_with_fees(pricing_rule.second_offer),
            third_total=pricing_rule.calculate_total_with_fees(pricing_rule.third_offer),
            break_even_total=pricing_rule.calculate_total_with_fees(pricing_rule.break_even_cost),
            is_assignment=pricing_rule.is_assignment,
            is_semester_based=pricing_rule.is_semester_based,
            service_category=pricing_rule.service_category
        )

    async def _find_pricing_rules_by_task_mention(
        self, request: PricingRequest, normalized_task: str, university_override: Optional[str] = None
    ) -> List[PricingRule]:
        """Find active rules whose task_name is mentioned somewhere inside
        the client's free-text task description, e.g. ``task_name="Marketing
        Assignment"`` matches a request task of "i need a marketing
        assignment done by friday". Only tenant/region are queried in Mongo
        (cheap, small result set); the substring check and
        university/degree-conflict filtering happen in Python since Mongo
        can't natively express "is this field a substring of a given
        string" (only the reverse). Longest task_name wins when several
        match, so a more specific name ("MBA Full Module Bundle") is
        preferred over a shorter one that also happens to appear ("MBA").
        ``university_override`` lets a UOE alias ("UOE", "U of E") still
        match rows uploaded under the canonical "University of Europe"
        name, instead of comparing against the client's literal wording."""
        _mention_filters = [
            PricingRule.tenant_id == request.tenant_id,
            PricingRule.client_region == request.client_region,
            PricingRule.is_active == True,  # noqa: E712
        ]
        if request.bot_id:
            _mention_filters.append(PricingRule.bot_id == request.bot_id)
        candidates = await PricingRule.find(*_mention_filters).to_list()

        effective_university = university_override if university_override is not None else request.university
        haystack = normalized_task.lower()
        matches = []
        for rule in candidates:
            task = (rule.task_name or "").strip().lower()
            if not task or task not in haystack:
                continue
            if effective_university and rule.university and rule.university != effective_university:
                continue
            if request.degree and rule.degree and rule.degree != request.degree:
                continue
            matches.append(rule)

        matches.sort(key=lambda r: (len(r.task_name or ""), r.created_at), reverse=True)
        return matches

    async def diagnose_missing_pricing(self, request: PricingRequest) -> str:
        """Explain why a lookup found nothing, in one line.

        Distinguishes the three cases an admin would act on differently:
        the task exists but not for this region (data gap — add the row), it
        exists but not for this degree (wrong programme, or a gap), or nothing
        resembling it exists at all (typo, or genuinely unpriced).

        Best-effort and never raises — a failure to explain must not turn a
        clean 404 into a 500.
        """
        try:
            task_tokens = self._task_tokens(request.task_name or "")
            if not task_tokens:
                return "no task name supplied"

            _filters = [
                PricingRule.tenant_id == request.tenant_id,
                PricingRule.is_active == True,  # noqa: E712
            ]
            if request.bot_id:
                _filters.append(PricingRule.bot_id == request.bot_id)
            candidates = await PricingRule.find(*_filters).to_list()

            # Rows whose task name plausibly matches, ignoring region/degree.
            similar = [
                r for r in candidates
                if task_tokens.issubset(self._task_tokens(r.task_name or ""))
            ]
            if not similar:
                return "no active row resembles that task name for this bot"

            regions = sorted({(r.client_region or "?") for r in similar})
            if request.client_region and request.client_region not in regions:
                return (
                    f"task exists but only for region(s) {regions} — "
                    f"no active row for '{request.client_region}'"
                )

            in_region = [r for r in similar if r.client_region == request.client_region]
            if request.degree and in_region:
                degrees = sorted({(r.degree or "any") for r in in_region})
                if not any(
                    (r.degree or "").strip().casefold() == request.degree.strip().casefold()
                    or not r.degree
                    for r in in_region
                ):
                    return (
                        f"task exists for this region but only for degree(s) {degrees} — "
                        f"not '{request.degree}'"
                    )

            universities = sorted({(r.university or "any") for r in in_region})
            return (
                f"task exists for this region but not for university "
                f"'{request.university}' — available for {universities}"
            )
        except Exception as e:  # pragma: no cover - diagnostics must never break the request
            logger.debug(f"Could not diagnose missing pricing: {e}")
            return "diagnosis unavailable"

    # Words clients add that carry no identifying information. Stripped before
    # comparing so "business management assignment" and "business management"
    # reduce to the same thing.
    _TASK_FILLER_WORDS = frozenset(
        {"assignment", "task", "module", "paper", "essay", "project", "report",
         "coursework", "the", "a", "an", "my", "for", "of", "in", "on"}
    )

    @classmethod
    def _task_tokens(cls, text: str) -> set:
        """Reduce a task name to its meaningful words.

        Lowercases, drops punctuation, and removes filler words, so
        "Business Management Assignment", "business management" and
        "business management\\" all collapse to {"business", "management"}.
        """
        cleaned = re.sub(r"[^a-z0-9\s]", " ", (text or "").lower())
        return {w for w in cleaned.split() if w and w not in cls._TASK_FILLER_WORDS}

    async def _find_pricing_rules_by_partial_task(
        self, request: PricingRequest, normalized_task: str, university_override: Optional[str] = None
    ) -> List[PricingRule]:
        """Match a partially-named task against this client's own programme.

        Deliberately narrow. Candidates are restricted to the same tenant,
        region, bot, university and degree, which for a real client is a
        handful of rows — matching loosely across the whole 238-row table would
        risk quoting the wrong price, which is worse than asking a question.

        A row matches when every meaningful word the client said also appears in
        the row's task name. "business management" matches "Business Management
        Assignment"; "data analytics" does not, because that row's words differ.
        Returns the closest (fewest extra words) first, and returns *all*
        matches so the caller can detect ambiguity rather than guessing.
        """
        client_tokens = self._task_tokens(normalized_task)
        if not client_tokens:
            return []

        _filters = [
            PricingRule.tenant_id == request.tenant_id,
            PricingRule.client_region == request.client_region,
            PricingRule.is_active == True,  # noqa: E712
        ]
        if request.bot_id:
            _filters.append(PricingRule.bot_id == request.bot_id)
        candidates = await PricingRule.find(*_filters).to_list()

        effective_university = university_override if university_override is not None else request.university

        def _same(a: Optional[str], b: Optional[str]) -> bool:
            return (a or "").strip().casefold() == (b or "").strip().casefold()

        matches = []
        for rule in candidates:
            # Never cross programmes. A row with no university/degree is a
            # catch-all and stays eligible.
            if effective_university and rule.university and not _same(rule.university, effective_university):
                continue
            if request.degree and rule.degree and not _same(rule.degree, request.degree):
                continue

            rule_tokens = self._task_tokens(rule.task_name or "")
            if not rule_tokens or not client_tokens.issubset(rule_tokens):
                continue
            matches.append((len(rule_tokens - client_tokens), rule))

        # Closest match first: fewest words the client didn't say.
        matches.sort(key=lambda pair: (pair[0], -(pair[1].created_at.timestamp() if pair[1].created_at else 0)))
        return [rule for _, rule in matches]

    async def get_module_price(self, request: ModulePricingRequest) -> Optional[ModulePricingResponse]:
        """
        Get pricing for a module/bundle of tasks.
        
        Sum the fixed cost (third offer) of all tasks in the bundle.
        
        Args:
            request: Module pricing request with list of tasks
            
        Returns:
            ModulePricingResponse with individual tasks and bundle total
        """
        task_prices = []
        bundle_base_price = 0.0
        
        for task_name in request.task_names:
            # Get pricing for each task
            task_request = PricingRequest(
                tenant_id=request.tenant_id,
                bot_id=request.bot_id,
                client_region=request.client_region,
                task_name=task_name,
                university=request.university,
                degree=request.degree
            )
            
            task_price = await self.get_price(task_request)
            
            if not task_price:
                logger.warning(f"Pricing not found for task in bundle: {task_name}")
                return None
            
            task_prices.append(task_price)
            bundle_base_price += task_price.third_offer  # Use fixed cost for bundles
        
        # Calculate bundle total with fees
        # Create a temporary pricing rule for calculation
        temp_rule = PricingRule(
            tenant_id=request.tenant_id,
            client_region=request.client_region,
            task_name="Bundle",
            opening_price=bundle_base_price,
            second_offer=bundle_base_price,
            third_offer=bundle_base_price,
            first_discount=0,
            second_discount=0,
            break_even_cost=bundle_base_price
        )
        
        bundle_total = temp_rule.calculate_total_with_fees(bundle_base_price)
        
        return ModulePricingResponse(
            tasks=task_prices,
            bundle_base_price=bundle_base_price,
            bundle_total=bundle_total,
            task_count=len(task_prices)
        )
    
    async def upload_pricing_excel(
        self,
        tenant_id: str,
        bot_id: Optional[str],
        file_path: str,
        file_name: str,
        replace_existing: bool = True
    ) -> PricingUploadResponse:
        """
        Parse and upload pricing from Excel file.

        Expected Excel structure:
        - Two sheets, one per region: accepts "UAE" or "UAE Clients" (case-insensitive),
          and "International" or "International Clients" (case-insensitive)
        - Columns: University, Degree, Task Name, Extra Amount 1 (Opening),
                   Extra Amount 2 (Second Offer), Fixed Cost (Third Offer),
                   First Discount %, Second Discount %, Break-even Cost

        Args:
            tenant_id: Tenant/Product ID
            file_path: Path to Excel file
            file_name: Name of the Excel file
            replace_existing: Whether to deactivate existing rules

        Returns:
            PricingUploadResponse with statistics
        """
        errors = []
        rules_created = 0
        rules_updated = 0
        rules_deactivated = 0

        try:
            # Read Excel file
            excel_file = pd.ExcelFile(file_path)

            # Resolve each region's sheet, tolerating the "<Region> Clients" naming
            # convention (used in the requirements docs) as well as the bare region name.
            uae_sheet = self._find_region_sheet(excel_file.sheet_names, 'uae')
            international_sheet = self._find_region_sheet(excel_file.sheet_names, 'international')

            if not uae_sheet or not international_sheet:
                errors.append(
                    "Excel file must contain a UAE sheet (e.g. 'UAE' or 'UAE Clients') and an "
                    "International sheet (e.g. 'International' or 'International Clients')"
                )
                return PricingUploadResponse(
                    success=False,
                    rules_created=0,
                    rules_updated=0,
                    rules_deactivated=0,
                    errors=errors,
                    file_name=file_name,
                    uploaded_at=datetime.utcnow()
                )

            # Deactivate existing rules if replace_existing is True
            if replace_existing:
                _deactivate_filters = [
                    PricingRule.tenant_id == tenant_id,
                    PricingRule.is_active == True  # noqa: E712
                ]
                if bot_id:
                    _deactivate_filters.append(PricingRule.bot_id == bot_id)
                existing_active = await PricingRule.find(*_deactivate_filters).to_list()
                for existing_rule in existing_active:
                    existing_rule.is_active = False
                    await existing_rule.save()
                rules_deactivated = len(existing_active)

            # Process each sheet (UAE and International) — client_region stays the
            # canonical name regardless of which actual sheet name matched above.
            for client_region, sheet_name in [('UAE', uae_sheet), ('International', international_sheet)]:
                df = pd.read_excel(file_path, sheet_name=sheet_name)
                
                # Expected columns (flexible naming)
                column_mapping = self._map_columns(df.columns.tolist())
                
                if not column_mapping:
                    errors.append(f"Sheet '{sheet_name}': Could not map required columns")
                    continue
                
                # Process each row
                for index, row in df.iterrows():
                    try:
                        # Skip empty rows
                        if pd.isna(row.get(column_mapping.get('task_name', 'Task Name'))):
                            continue
                        
                        # Extract values
                        pricing_data = self._extract_pricing_data(row, column_mapping, client_region)

                        # Auto-flag UOE semester rows -- no separate Excel column needed,
                        # this is just display metadata derived from the university name
                        # the admin already typed in this row.
                        if self.is_uoe_university(pricing_data.get('university')):
                            pricing_data['is_semester_based'] = True
                            pricing_data.setdefault('service_category', 'uoe_semester')

                        # Validate data
                        validation_errors = self._validate_pricing_data(pricing_data)
                        if validation_errors:
                            errors.append(
                                f"Row {index + 2} in '{sheet_name}': {', '.join(validation_errors)}"
                            )
                            continue
                        
                        # Create pricing rule
                        pricing_rule = PricingRule(
                            tenant_id=tenant_id,
                            bot_id=bot_id,
                            client_region=client_region,
                            university=pricing_data.get('university'),
                            degree=pricing_data.get('degree'),
                            task_name=pricing_data['task_name'],
                            opening_price=pricing_data['opening_price'],
                            second_offer=pricing_data['second_offer'],
                            third_offer=pricing_data['third_offer'],
                            first_discount=pricing_data['first_discount'],
                            second_discount=pricing_data['second_discount'],
                            break_even_cost=pricing_data['break_even_cost'],
                            is_assignment=pricing_data.get('is_assignment', True),
                            is_semester_based=pricing_data.get('is_semester_based', False),
                            is_module=pricing_data.get('is_module', False),
                            service_category=pricing_data.get('service_category'),
                            is_active=True
                        )
                        
                        await pricing_rule.insert()
                        rules_created += 1

                    except Exception as e:
                        errors.append(f"Row {index + 2} in '{sheet_name}': {str(e)}")
                        logger.error(f"Error processing row {index + 2}: {e}", exc_info=True)

            return PricingUploadResponse(
                success=len(errors) == 0,
                rules_created=rules_created,
                rules_updated=rules_updated,
                rules_deactivated=rules_deactivated,
                errors=errors,
                file_name=file_name,
                uploaded_at=datetime.utcnow()
            )

        except Exception as e:
            logger.error(f"Error uploading pricing Excel: {e}", exc_info=True)
            errors.append(f"Failed to process Excel file: {str(e)}")
            
            return PricingUploadResponse(
                success=False,
                rules_created=0,
                rules_updated=0,
                rules_deactivated=0,
                errors=errors,
                file_name=file_name,
                uploaded_at=datetime.utcnow()
            )
    
    def _find_region_sheet(self, sheet_names: List[str], region_alias: str) -> Optional[str]:
        """Find the sheet for a region, tolerating the bare region name ("UAE")
        or the "<Region> Clients" convention (e.g. "UAE Clients"), case-insensitively."""
        for name in sheet_names:
            normalized = name.strip().lower()
            if normalized == region_alias or normalized.startswith(f"{region_alias} "):
                return name
        return None

    def _map_columns(self, columns: List[str]) -> Optional[dict]:
        """Map Excel columns to expected field names."""
        column_map = {}
        used_columns = set()

        # Define possible column names for each field
        mappings = {
            'university': ['university', 'uni', 'institution'],
            'degree': ['degree', 'program', 'level'],
            'task_name': ['task name', 'task', 'service', 'service name'],
            'opening_price': ['extra amount 1', 'opening price', 'opening', 'price 1'],
            'second_offer': ['extra amount 2', 'second offer', 'price 2'],
            'third_offer': ['fixed cost', 'third offer', 'final price', 'price 3'],
            'first_discount': ['first discount', '1st discount', 'discount 1', 'discount %'],
            'second_discount': ['second discount', '2nd discount', 'discount 2', 'final discount'],
            'break_even_cost': ['break-even', 'break even', 'minimum price', 'floor price']
        }
        normalized_columns = [(col, col.lower().strip()) for col in columns]

        # Pass 1: exact match, so a field never steals a column that belongs
        # exactly to another field (e.g. a generic "Task" alias grabbing a
        # column that's an exact match for something else).
        for field, possible_names in mappings.items():
            for col, col_lower in normalized_columns:
                if col in used_columns:
                    continue
                if col_lower in possible_names:
                    column_map[field] = col
                    used_columns.add(col)
                    break

        # Pass 2: substring match for whatever's still unmapped, skipping
        # columns another field already claimed.
        for field, possible_names in mappings.items():
            if field in column_map:
                continue
            for col, col_lower in normalized_columns:
                if col in used_columns:
                    continue
                if any(name in col_lower for name in possible_names):
                    column_map[field] = col
                    used_columns.add(col)
                    break

        # Check if all required columns are mapped
        required = ['task_name', 'opening_price', 'second_offer', 'third_offer',
                   'first_discount', 'second_discount', 'break_even_cost']

        if not all(field in column_map for field in required):
            return None

        return column_map
    
    def _extract_pricing_data(self, row: pd.Series, column_map: dict, region: str) -> dict:
        """Extract pricing data from Excel row."""
        return {
            'university': str(row.get(column_map.get('university', ''), '')).strip() or None,
            'degree': str(row.get(column_map.get('degree', ''), '')).strip() or None,
            'task_name': str(row[column_map['task_name']]).strip(),
            'opening_price': float(row[column_map['opening_price']]),
            'second_offer': float(row[column_map['second_offer']]),
            'third_offer': float(row[column_map['third_offer']]),
            'first_discount': float(row[column_map['first_discount']]),
            'second_discount': float(row[column_map['second_discount']]),
            'break_even_cost': float(row[column_map['break_even_cost']])
        }
    
    @staticmethod
    def _is_invalid_number(value) -> bool:
        """True for None or NaN — a blank Excel cell reads as float('nan'),
        and `nan <= 0`/`nan > 100`/etc. are all silently False, so callers
        must check this before doing numeric comparisons or a blank cell
        passes validation and gets written into the DB as NaN."""
        return value is None or (isinstance(value, float) and math.isnan(value))

    def _validate_pricing_data(self, data: dict) -> List[str]:
        """Validate pricing data from Excel."""
        errors = []

        # Check required fields
        if not data.get('task_name'):
            errors.append("Task name is required")

        # Check numeric values are present and positive.
        numeric_fields = ['opening_price', 'second_offer', 'third_offer', 'break_even_cost']
        has_invalid_numeric = False
        for field in numeric_fields:
            value = data.get(field)
            if self._is_invalid_number(value):
                errors.append(f"{field.replace('_', ' ').title()} is missing or not a valid number")
                has_invalid_numeric = True
            elif value <= 0:
                errors.append(f"{field.replace('_', ' ').title()} must be greater than 0")

        # first_discount/second_discount are percentages off Fixed Cost
        # (third_offer), not absolute AED amounts -- negotiation_service.py's
        # `fixed_minus_discount_1` stage computes third_offer * (1 - pct/100),
        # so a value here must stay within 0-100 or that math goes negative.
        for field in ['first_discount', 'second_discount']:
            value = data.get(field)
            if self._is_invalid_number(value):
                errors.append(f"{field.replace('_', ' ').title()} is missing or not a valid number")
            elif value < 0 or value > 100:
                errors.append(f"{field.replace('_', ' ').title()} must be between 0 and 100 (it's a percentage off Fixed Cost)")

        # The remaining checks compare the numeric fields against each other —
        # skip them if any of those fields was already invalid/missing, since
        # any comparison result would be meaningless (and NaN comparisons are
        # always False, which would otherwise mask the real error above).
        if not has_invalid_numeric:
            opening = data['opening_price']
            second = data['second_offer']
            third = data['third_offer']
            break_even = data['break_even_cost']

            if break_even >= third:
                errors.append("Break-even cost must be less than third offer (fixed cost)")

            if not (opening >= second >= third):
                errors.append("Prices should descend: Opening >= Second >= Third")

        return errors
    
    async def create_pricing_rule(self, rule_data: PricingRuleCreate) -> PricingRule:
        """Create a new pricing rule manually."""
        pricing_rule = PricingRule(
            tenant_id=rule_data.tenant_id,
            bot_id=rule_data.bot_id,
            client_region=rule_data.client_region,
            university=rule_data.university,
            degree=rule_data.degree,
            task_name=rule_data.task_name,
            opening_price=rule_data.opening_price,
            second_offer=rule_data.second_offer,
            third_offer=rule_data.third_offer,
            first_discount=rule_data.first_discount,
            second_discount=rule_data.second_discount,
            break_even_cost=rule_data.break_even_cost,
            is_assignment=rule_data.is_assignment,
            is_semester_based=rule_data.is_semester_based,
            is_module=rule_data.is_module,
            service_category=rule_data.service_category,
            is_active=True
        )
        
        await pricing_rule.insert()

        return pricing_rule

    async def get_pricing_rule_by_id(self, rule_id: str) -> Optional[PricingRule]:
        """Get a pricing rule by ID."""
        return await PricingRule.get(rule_id)

    async def list_pricing_rules(
        self,
        tenant_id: str,
        bot_id: Optional[str] = None,
        client_region: Optional[str] = None,
        active_only: bool = True
    ) -> List[PricingRule]:
        """List pricing rules for a tenant, optionally scoped to one bot."""

        filters = [PricingRule.tenant_id == tenant_id]
        if bot_id:
            filters.append(PricingRule.bot_id == bot_id)

        if client_region:
            filters.append(PricingRule.client_region == client_region)

        if active_only:
            filters.append(PricingRule.is_active == True)  # noqa: E712

        return await PricingRule.find(*filters).sort(-PricingRule.created_at).to_list()

    async def delete_pricing_rule(self, rule_id: str, tenant_id: str, bot_id: Optional[str] = None) -> bool:
        """Remove one task from the pricing table.

        Soft-deletes (is_active=False) rather than hard-deleting the Mongo
        document, matching how Excel re-upload already retires old rules --
        this keeps the row out of list_pricing_rules()'s default
        active_only view (so it disappears from the Pricing page) without
        destroying pricing history. Scoped to `tenant_id` (and `bot_id` when
        the caller has one) so one tenant/bot can't delete another tenant's
        or bot's rule by guessing an id.
        """
        rule = await PricingRule.get(rule_id)
        if not rule or rule.tenant_id != tenant_id:
            return False
        if bot_id and rule.bot_id != bot_id:
            return False
        rule.is_active = False
        await rule.save()
        return True

    
    async def _escalate_missing_pricing(self, request: PricingRequest) -> None:
        """
        Escalate missing pricing to human agent.
        
        Creates a team notification in CRM when pricing is not found,
        allowing human agents to provide custom quotes or add missing pricing.
        
        Args:
            request: Pricing request that failed to find pricing
        """
        try:
            from src.services.crm_bridge_service import CRMBridgeService
            from src.schemas.crm_bridge import TeamNotificationRequest
            
            crm_service = CRMBridgeService()
            
            # Build notification message
            message = (
                f"⚠️ MISSING PRICING - Manual Quote Required\n\n"
                f"Task: {request.task_name}\n"
                f"Region: {request.client_region}\n"
                f"University: {request.university or 'Not specified'}\n"
                f"Degree: {request.degree or 'Not specified'}\n\n"
                f"Client is waiting for a price quote. "
                f"Please provide pricing manually or add to pricing table."
            )
            
            notification_request = TeamNotificationRequest(
                tenant_id=request.tenant_id,
                notification_type="missing_pricing",
                priority="high",
                title="Missing Pricing - Manual Quote Needed",
                message=message,
                client_id=getattr(request, 'client_id', None),
                metadata={
                    "task_name": request.task_name,
                    "client_region": request.client_region,
                    "university": request.university,
                    "degree": request.degree,
                    "escalation_reason": "pricing_not_found",
                    "escalated_at": datetime.utcnow().isoformat()
                }
            )
            
            await crm_service.send_team_notification(notification_request)
            
            logger.info(
                f"Escalated missing pricing to human: task={request.task_name}, "
                f"region={request.client_region}"
            )
            
        except Exception as e:
            logger.error(f"Failed to escalate missing pricing: {e}", exc_info=True)
            # Don't raise - escalation failure should not break pricing lookup
    
    async def escalate_pricing_issue(
        self,
        tenant_id: str,
        issue_type: str,
        details: dict,
        priority: str = "medium"
    ) -> bool:
        """
        Escalate any pricing-related issue to human agent.
        
        General-purpose escalation method for pricing problems beyond missing pricing.
        
        Args:
            tenant_id: Tenant identifier
            issue_type: Type of issue (missing_pricing, invalid_pricing, pricing_conflict, etc.)
            details: Issue details dictionary
            priority: Priority level (low, medium, high, urgent)
            
        Returns:
            bool: True if escalation succeeded, False otherwise
        """
        try:
            from src.services.crm_bridge_service import CRMBridgeService
            from src.schemas.crm_bridge import TeamNotificationRequest
            
            crm_service = CRMBridgeService()
            
            # Build message based on issue type
            if issue_type == "missing_pricing":
                title = "Missing Pricing"
                message = f"Pricing not found for: {details.get('task_name')}"
            elif issue_type == "invalid_pricing":
                title = "Invalid Pricing Data"
                message = f"Pricing validation failed: {details.get('reason')}"
            elif issue_type == "pricing_conflict":
                title = "Pricing Conflict"
                message = f"Multiple conflicting prices found: {details.get('task_name')}"
            else:
                title = f"Pricing Issue: {issue_type}"
                message = f"Issue details: {details}"
            
            notification_request = TeamNotificationRequest(
                tenant_id=tenant_id,
                notification_type="pricing_issue",
                priority=priority,
                title=title,
                message=message,
                metadata={
                    "issue_type": issue_type,
                    "details": details,
                    "escalated_at": datetime.utcnow().isoformat()
                }
            )
            
            await crm_service.send_team_notification(notification_request)
            
            logger.info(f"Escalated pricing issue: type={issue_type}, priority={priority}")
            return True
            
        except Exception as e:
            logger.error(f"Failed to escalate pricing issue: {e}", exc_info=True)
            return False
