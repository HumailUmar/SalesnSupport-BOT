"""
Negotiation Manager Service

Implements 13-stage negotiation flow with one-stage-per-objection enforcement.
Handles break-even price enforcement, discount validity, and instalment offers.
"""

import logging
from datetime import datetime, timedelta
from typing import List, Optional, Tuple

from src.models_mongo.negotiation_state import NegotiationState
from src.models_mongo.pricing_rule import PricingRule
from src.schemas.negotiation import (
    NegotiationAdvanceResponse,
    NegotiationRecommendation,
    NegotiationStartRequest,
    NegotiationStateResponse,
)
from src.services.negotiation_stage_service import NegotiationStageConfigService

logger = logging.getLogger(__name__)


class _SafeFormatDict(dict):
    """dict for str.format_map that leaves unknown ``{placeholder}``s intact
    instead of raising KeyError -- message templates only fill in the
    placeholders relevant to their own stage."""

    def __missing__(self, key):
        return "{" + key + "}"


class NegotiationService:
    """Service for managing multi-stage price negotiations.

    The live per-tenant/bot negotiation ladder is fully admin-managed and
    reorderable -- see NegotiationStageConfigService. Each stage advances
    one step per client objection — never skips stages, never combines USP +
    price drop in the same reply.

    Module-bundle negotiations still compute prices from their own small
    fixed Σ-based ladder (`_calculate_module_stage_price`), though their
    wording now comes from the admin ladder like everything else. Folding the
    bundle price path in as well is Phase C of the generic-SaaS refactor.
    """

    # TRD §4.2.1 — the ORIGINAL 13-stage negotiation flow, written for this
    # platform's first tenant (an academic writing service). LEGACY SEED DATA
    # ONLY: it is what NegotiationStageConfigService migrates into a tenant's
    # own admin-editable ProductConfig.negotiation_stages when that tenant has
    # real pre-migration config to carry forward. A bot with nothing configured
    # no longer inherits this ladder -- see get_effective_stages for why.
    # Module-bundle price computation still reads the `price_source`/`kind`
    # entries here until Phase C moves that onto the admin ladder too.
    NEGOTIATION_STAGES = {
        1: {
            "name": "Opening",
            "kind": "price",
            "price_source": "opening_price",         # Extra Amount 1
            "action": "present_opening_price",
            "can_offer_discount": False,
            "can_offer_instalment": False,
        },
        2: {
            "name": "USP — Rigorous Process",
            "kind": "usp",
            "price_source": "hold",                  # keep current price
            "action": "emphasise_process",
            "can_offer_discount": False,
            "can_offer_instalment": False,
        },
        3: {
            "name": "50/50 Payment Plan",
            "kind": "usp",                            # payment flexibility, not a price drop
            "price_source": "hold",
            "action": "offer_50_50_plan",
            "can_offer_discount": False,
            "can_offer_instalment": True,             # 50/50 offer
        },
        4: {
            "name": "Urgent — Full Upfront",
            "kind": "usp",
            "price_source": "hold",
            "action": "require_full_upfront",
            "can_offer_discount": False,
            "can_offer_instalment": False,
        },
        5: {
            "name": "10% Loyalty Discount",
            "kind": "price",
            "price_source": "opening_minus_10pct",   # Extra Amount 1 − 10%
            "action": "apply_loyalty_discount",
            "can_offer_discount": True,
            "discount_percentage_literal": 10.0,
            "can_offer_instalment": False,
        },
        6: {
            "name": "Revised Rate — Extra Amount 2",
            "kind": "price",
            "price_source": "second_offer",          # Extra Amount 2
            "action": "offer_second_amount",
            "can_offer_discount": False,
            "can_offer_instalment": False,
        },
        7: {
            "name": "USP — Portal Management",
            "kind": "usp",
            "price_source": "hold",
            "action": "emphasise_portal_mgmt",
            "can_offer_discount": False,
            "can_offer_instalment": False,
        },
        8: {
            "name": "Fixed Cost Offer",
            "kind": "price",
            "price_source": "third_offer",           # Fixed Cost
            "action": "offer_fixed_cost",
            "can_offer_discount": False,
            "can_offer_instalment": False,
        },
        9: {
            "name": "USP — Freelance Alternatives",
            "kind": "usp",
            "price_source": "hold",
            "action": "emphasise_track_record",
            "can_offer_discount": False,
            "can_offer_instalment": False,
        },
        10: {
            "name": "Final Reduction — Fixed Cost − Discount 1",
            "kind": "price",
            "price_source": "fixed_minus_discount_1",  # third_offer − first_discount%
            "action": "offer_final_reduction",
            "can_offer_discount": True,
            "discount_percentage_field": "first_discount",
            "can_offer_instalment": False,
        },
        11: {
            "name": "Ask For Client Budget",
            "kind": "usp",
            "price_source": "hold",
            "action": "ask_client_budget",
            "can_offer_discount": False,
            "can_offer_instalment": False,
        },
        12: {
            "name": "Accept Client Budget (≥ Break-Even)",
            "kind": "price",
            "price_source": "client_budget",
            "action": "accept_client_budget",
            "can_offer_discount": False,
            "can_offer_instalment": False,
        },
        13: {
            "name": "Accept Client Budget (< Break-Even, Last Resort)",
            "kind": "price",
            "price_source": "client_budget_below_be",
            "action": "accept_below_break_even",
            "can_offer_discount": False,
            "can_offer_instalment": False,
        },
    }
    
    def __init__(self):
        pass
    
    async def start_negotiation(
        self,
        request: NegotiationStartRequest
    ) -> Tuple[NegotiationState, NegotiationRecommendation]:
        """
        Start a new negotiation.
        
        Args:
            request: Negotiation start request with client and task details
            
        Returns:
            Tuple of (NegotiationState, NegotiationRecommendation)
        """
        # Check if negotiation already exists for this conversation
        existing = await self.get_negotiation_by_conversation(request.conversation_id)
        if existing and existing.status == "active":
            logger.warning(f"Active negotiation already exists for conversation: {request.conversation_id}")
            # Return existing negotiation with current recommendation
            recommendation = await self._get_stage_recommendation(existing)
            return existing, recommendation
        
        # Get pricing rule if not provided
        pricing_rule = None
        if request.pricing_rule_id:
            pricing_rule = await self._get_pricing_rule(request.pricing_rule_id)
        else:
            # Look up pricing based on task details
            pricing_rule = await self._find_pricing_rule(
                request.tenant_id,
                request.client_region,
                request.task_name,
                bot_id=request.bot_id,
            )
        
        if not pricing_rule:
            raise ValueError(f"Pricing rule not found for task: {request.task_name}")
        
        # Check if this is a Leicester module exception (MN3509/MN3510)
        from src.services.pricing_service import PricingService
        is_leicester_exception_module = PricingService.is_leicester_module(request.task_name)
        is_leicester_university = bool(pricing_rule.university) and (
            "leicester" in pricing_rule.university.strip().lower()
        )

        # Determine initial price based on client type and Leicester exceptions
        if is_leicester_exception_module:
            # MN3509/MN3510 ALWAYS use opening price from pricing table,
            # regardless of client type or university.
            initial_price = pricing_rule.opening_price
            logger.info(
                f"Leicester exception module detected ({request.task_name}), "
                f"using opening price: {initial_price}"
            )
        elif is_leicester_university and request.is_recurring_client:
            # University of Leicester recurring clients (any module other than
            # MN3509/MN3510) are quoted their last order price; fall back to
            # fixed cost (third offer) if no matching prior order is on file.
            pricing_service = PricingService()
            last_order_price = await pricing_service.get_leicester_recurring_price(
                client_id=request.client_id,
                task_name=request.task_name,
            )
            initial_price = (
                last_order_price if last_order_price is not None else pricing_rule.third_offer
            )
            logger.info(
                f"Leicester recurring client ({request.client_id}), "
                f"using {'last order price' if last_order_price is not None else 'fixed cost fallback'}: "
                f"{initial_price}"
            )
        elif request.is_recurring_client:
            # Recurring clients start from fixed cost (third offer)
            initial_price = pricing_rule.third_offer
        module_aggregate = None
        if request.is_module_pricing and request.module_tasks:
            # M3/M4/M5 -- module pricing: opening quote = Σ Fixed Cost; the
            # rest of the ladder runs from Σ Discount 1 -> Σ Discount 2 ->
            # Σ Break-Even, summed across every task in the bundle, not off
            # whichever single PricingRule happened to match `task_name`.
            module_aggregate = await self._calculate_module_pricing_aggregate(
                request.tenant_id,
                request.client_region,
                request.module_tasks,
                bot_id=request.bot_id,
            )
            initial_price = module_aggregate["third_offer_sum"]
        else:
            # New clients start from opening price
            initial_price = pricing_rule.opening_price

        # Fully admin-managed negotiation ladder (see
        # NegotiationStageConfigService) -- module bundles use their own
        # small fixed ladder and don't read this. ProductConfig.
        # negotiation_max_stages, if set, caps the total.
        from src.services.product_config_service import ProductConfigService
        product_config = await ProductConfigService().get_config(
            request.tenant_id, request.bot_id or ProductConfigService.DEFAULT_PRODUCT_ID
        )
        discount_validity_hours = (
            product_config.negotiation_discount_validity_hours if product_config else None
        ) or 24

        max_stage = 4 if request.is_module_pricing else 13
        if not request.is_module_pricing:
            stages = await NegotiationStageConfigService().get_effective_stages(
                request.tenant_id, request.bot_id or ProductConfigService.DEFAULT_PRODUCT_ID
            )
            natural_max_stage = len(stages)
            configured_cap = product_config.negotiation_max_stages if product_config else None
            max_stage = min(natural_max_stage, configured_cap) if configured_cap else natural_max_stage
            max_stage = max(max_stage, 1)

        # Create negotiation state
        negotiation = NegotiationState(
            tenant_id=request.tenant_id,
            bot_id=request.bot_id,
            conversation_id=request.conversation_id,
            client_id=request.client_id,
            pricing_rule_id=str(pricing_rule.id) if pricing_rule else None,
            task_name=request.task_name,
            client_region=request.client_region,
            current_stage=1,
            max_stage=max_stage,
            initial_price=initial_price,
            current_price=initial_price,
            break_even_price=(
                module_aggregate["break_even_sum"] if module_aggregate else pricing_rule.break_even_cost
            ),
            discount_validity_hours=discount_validity_hours,
            client_stated_budget=request.client_stated_budget,
            is_urgent=request.is_urgent,
            is_recurring_client=request.is_recurring_client,
            is_module_pricing=request.is_module_pricing,
            module_tasks=request.module_tasks,
            module_discount1_price=module_aggregate["discount1_sum"] if module_aggregate else None,
            module_discount2_price=module_aggregate["discount2_sum"] if module_aggregate else None,
            status="active"
        )
        
        # Add initial price to history
        negotiation.add_price_to_history(initial_price, 1)

        await negotiation.insert()
        
        # Get recommendation for stage 1
        recommendation = await self._get_stage_recommendation(negotiation)
        
        logger.info(
            f"Started negotiation: conversation={request.conversation_id}, "
            f"initial_price={initial_price}, break_even={negotiation.break_even_price}"
        )
        
        return negotiation, recommendation
    
    async def advance_negotiation(
        self,
        conversation_id: str,
        client_objection: Optional[str] = None,
        new_price: Optional[float] = None,
        client_stated_budget: Optional[float] = None,
    ) -> Tuple[NegotiationState, NegotiationAdvanceResponse]:
        """
        Advance negotiation to next stage (one stage per objection).

        Args:
            conversation_id: Conversation ID
            client_objection: Client's objection/reason
            new_price: Override price for this stage (optional)
            client_stated_budget: Budget the client just stated (TRD §4.2.1 "ask for
                budget" stage). Persisted onto the negotiation state before this
                stage's price is computed, so a "client_budget"/
                "client_budget_below_break_even" stage can use it. A budget below
                break-even does not settle at the "accept >= break-even" stage --
                see the continuation loop below.

        Returns:
            Tuple of (NegotiationState, NegotiationAdvanceResponse)
        """
        negotiation = await self.get_negotiation_by_conversation(conversation_id)

        if not negotiation:
            raise ValueError(f"Negotiation not found for conversation: {conversation_id}")
        
        # A bot whose business doesn't haggle holds its quoted price. Checked
        # before `can_advance_stage` so the response says why the price isn't
        # moving rather than implying the ladder was exhausted.
        if not await self._negotiation_enabled(negotiation):
            return negotiation, NegotiationAdvanceResponse(
                success=False,
                message="This bot does not negotiate — the quoted price stands.",
                new_stage=negotiation.current_stage,
                new_price=negotiation.current_price,
                discount_applied=None,
                discount_valid_until=None,
                recommendation="Restate the quoted price and its value, or escalate.",
                can_offer_instalment=False,
                is_at_break_even=negotiation.is_at_break_even(),
            )

        if not negotiation.can_advance_stage():
            return negotiation, NegotiationAdvanceResponse(
                success=False,
                message="Negotiation cannot be advanced further",
                new_stage=negotiation.current_stage,
                new_price=negotiation.current_price,
                discount_applied=None,
                discount_valid_until=None,
                recommendation="At maximum stages. Accept at current price or escalate.",
                can_offer_instalment=False,
                is_at_break_even=negotiation.is_at_break_even()
            )

        # Advance to next stage (TRD §4.2.2: one stage per objection, never skip).
        old_stage = negotiation.current_stage
        negotiation.advance_stage()

        stages: list = []
        if not negotiation.is_module_pricing:
            from src.services.product_config_service import ProductConfigService
            stages = await NegotiationStageConfigService().get_effective_stages(
                negotiation.tenant_id, negotiation.bot_id or ProductConfigService.DEFAULT_PRODUCT_ID
            )
            # A stage flagged `skip_if_urgent` (e.g. a 50/50 payment-plan
            # round) is bypassed for urgent orders -- generalizes what used
            # to be a hardcoded stage-3/4 swap so it keeps working no matter
            # where such a stage sits in the now fully admin-reorderable
            # ladder. Terminates because current_stage only ever increases
            # and is bounded by max_stage (advance_stage() is a no-op once there).
            if negotiation.is_urgent:
                previous_stage = None
                while (
                    negotiation.current_stage != previous_stage
                    and 1 <= negotiation.current_stage <= len(stages)
                    and stages[negotiation.current_stage - 1].get("skip_if_urgent")
                ):
                    previous_stage = negotiation.current_stage
                    negotiation.advance_stage()
        new_stage = negotiation.current_stage

        # TRD §4.2.1: persist the client's stated budget before computing this
        # stage's price, since a "client_budget"/"client_budget_below_break_even"
        # stage reads it off the negotiation state.
        if client_stated_budget is not None:
            negotiation.client_stated_budget = client_stated_budget

        # A budget below break-even must never be turned into an immediate
        # break-even quote at the "accept >= break-even" stage -- that stage
        # simply doesn't apply yet. Keep advancing (same bounded pattern as
        # the urgent-skip loop above) until either a stage's price actually
        # qualifies, the designated last-resort stage is reached (accepts
        # even below break-even), or the ladder runs out -- in which case the
        # client's own stated budget is accepted as a final last resort
        # rather than leaving them with no offer at all ("never turn the
        # client away").
        budget_exhausted_fallback = False
        if not negotiation.is_module_pricing and negotiation.client_stated_budget is not None:
            previous_stage = None
            while new_stage != previous_stage:
                cfg = stages[new_stage - 1] if 1 <= new_stage <= len(stages) else {}
                # A budget-acceptance stage that is NOT the designated
                # last-resort one. `use_client_budget` is the generic flag;
                # `migrate_stage_shape` projects the legacy "client_budget"
                # source onto it on read, so both vintages land here.
                if not (cfg.get("use_client_budget") and not cfg.get("allow_below_floor")):
                    break  # not a budget-acceptance stage -- proceed normally
                if float(negotiation.client_stated_budget) >= negotiation.break_even_price:
                    break  # budget qualifies -- accept here
                if not negotiation.can_advance_stage():
                    budget_exhausted_fallback = True
                    break
                previous_stage = new_stage
                negotiation.advance_stage()
                new_stage = negotiation.current_stage

        # Calculate new price based on stage configuration. Module bundles
        # keep reading the legacy fixed dict (their own short ladder never
        # exceeds stage 4); everything else reads this tenant/bot's own
        # admin-managed stage list fetched above.
        if negotiation.is_module_pricing:
            stage_config = self.NEGOTIATION_STAGES.get(new_stage, {})
        else:
            stage_config = stages[new_stage - 1] if 1 <= new_stage <= len(stages) else {}
        calculated_price = await self._calculate_stage_price(negotiation, new_stage, stage_config)

        # Use custom price if provided, otherwise use calculated price
        price_to_offer = new_price if new_price else calculated_price

        # Enforce the price floor — UNLESS this stage is explicitly allowed
        # below it, or the ladder ran out while still holding a disqualified
        # budget (handled above). "Never turn the client away" (TRD §4.2.2) is
        # now a per-stage `allow_below_floor` toggle an admin can set on any
        # stage, rather than a guard keyed off the literal string
        # "client_budget_below_break_even". M5: module bundles have no
        # last-resort exception — never below the summed floor, at any stage.
        is_last_resort_stage = (
            not negotiation.is_module_pricing
            and bool(stage_config.get("allow_below_floor"))
        )
        if budget_exhausted_fallback:
            price_to_offer = float(negotiation.client_stated_budget)
        elif not is_last_resort_stage and price_to_offer < negotiation.break_even_price:
            logger.warning(
                f"Price {price_to_offer} below break-even {negotiation.break_even_price}. "
                f"Using break-even as floor."
            )
            price_to_offer = negotiation.break_even_price
        
        # Update negotiation state
        negotiation.current_price = price_to_offer
        negotiation.add_price_to_history(price_to_offer, new_stage)
        
        # Handle discount if applicable
        discount_applied = None
        discount_valid_until = None
        
        if stage_config.get("can_offer_discount"):
            # Generic: the stage's own admin-entered `discount_percentage`, the
            # same number `_calculate_stage_price` applied to the resolved price
            # point. Reported here so the client-facing message and the audit
            # trail agree on what discount was actually given.
            #
            # Everything below it is legacy resolution for stages saved before
            # Phase C, which derived the percentage from a `PricingRule` column
            # instead of carrying it themselves.
            source = stage_config.get("price_source")
            discount_pct = None
            literal_pct = stage_config.get("discount_percentage_literal")
            field_name = stage_config.get("discount_percentage_field")
            if stage_config.get("discount_percentage") is not None:
                discount_pct = float(stage_config["discount_percentage"])
            elif source in ("opening_minus_pct", "third_offer_minus_pct"):
                discount_pct = float(stage_config.get("discount_percentage") or 10.0)
            elif source in ("pricing_table_first_discount", "pricing_table_second_discount"):
                pricing_rule = await self._get_pricing_rule(negotiation.pricing_rule_id)
                if pricing_rule:
                    field = "first_discount" if source == "pricing_table_first_discount" else "second_discount"
                    discount_pct = float(getattr(pricing_rule, field, 0) or 0)
            elif literal_pct is not None:
                discount_pct = float(literal_pct)
            elif field_name:
                pricing_rule = await self._get_pricing_rule(negotiation.pricing_rule_id)
                if pricing_rule:
                    raw = getattr(pricing_rule, field_name, 0) or 0
                    # If the pricing table stores absolute AED discount amounts,
                    # derive the effective % vs opening for reporting only.
                    if raw and pricing_rule.opening_price:
                        discount_pct = round(
                            (1 - (raw / pricing_rule.opening_price)) * 100.0, 2
                        ) if raw < pricing_rule.opening_price else float(raw)
                    else:
                        discount_pct = float(raw)
            if discount_pct is not None:
                discount_applied = discount_pct
                negotiation.last_discount_offered = discount_pct
                # TRD §4.2.2: 24-hour validity by default, overridable via
                # ProductConfig.negotiation_discount_validity_hours (stored on
                # this negotiation at start_negotiation time). No args ->
                # set_discount_validity() falls back to
                # negotiation.discount_validity_hours itself.
                negotiation.set_discount_validity()
                discount_valid_until = negotiation.discount_valid_until
        
        # Check if instalment can be offered (but don't offer if urgent).
        # TRD §4.2.2: 50/50 payment plan not available for urgent orders.
        can_offer_instalment = (
            stage_config.get("can_offer_instalment", False) and
            not negotiation.is_urgent and
            not negotiation.instalment_offered
        )
        
        if can_offer_instalment:
            negotiation.instalment_offered = True
            negotiation.instalment_stage = new_stage
        
        await negotiation.save()
        
        # Get recommendation for new stage
        recommendation_obj = await self._get_stage_recommendation(negotiation)
        
        response = NegotiationAdvanceResponse(
            success=True,
            message=f"Advanced from stage {old_stage} to {new_stage}",
            new_stage=new_stage,
            new_price=price_to_offer,
            discount_applied=discount_applied,
            discount_valid_until=discount_valid_until,
            recommendation=recommendation_obj.message_template,
            can_offer_instalment=can_offer_instalment,
            is_at_break_even=negotiation.is_at_break_even()
        )
        
        logger.info(
            f"Advanced negotiation: conversation={conversation_id}, "
            f"stage={old_stage}->{new_stage}, price={price_to_offer}"
        )
        
        return negotiation, response
    
    async def complete_negotiation(
        self,
        conversation_id: str,
        result: str,
        agreed_price: Optional[float] = None
    ) -> NegotiationState:
        """
        Complete negotiation with a result.
        
        Args:
            conversation_id: Conversation ID
            result: Result (agreed, rejected, escalated, expired)
            agreed_price: Final agreed price
            
        Returns:
            Updated NegotiationState
        """
        negotiation = await self.get_negotiation_by_conversation(conversation_id)
        
        if not negotiation:
            raise ValueError(f"Negotiation not found for conversation: {conversation_id}")
        
        negotiation.complete_negotiation(result, agreed_price)
        
        await negotiation.save()
        
        logger.info(
            f"Completed negotiation: conversation={conversation_id}, "
            f"result={result}, agreed_price={agreed_price}"
        )
        
        return negotiation
    
    async def reset_negotiation(self, conversation_id: str) -> NegotiationState:
        """Reset negotiation to initial state."""
        negotiation = await self.get_negotiation_by_conversation(conversation_id)
        
        if not negotiation:
            raise ValueError(f"Negotiation not found for conversation: {conversation_id}")
        
        negotiation.reset_negotiation()
        
        await negotiation.save()
        
        logger.info(f"Reset negotiation: conversation={conversation_id}")
        
        return negotiation
    
    async def get_negotiation_by_conversation(
        self,
        conversation_id: str
    ) -> Optional[NegotiationState]:
        """Get negotiation state by conversation ID."""
        return await (
            NegotiationState.find(NegotiationState.conversation_id == conversation_id)
            .sort(-NegotiationState.created_at)
            .first_or_none()
        )

    async def _get_pricing_rule(self, pricing_rule_id: str) -> Optional[PricingRule]:
        """Get pricing rule by ID."""
        return await PricingRule.get(pricing_rule_id)

    async def _find_pricing_rule(
        self,
        tenant_id: str,
        client_region: str,
        task_name: str,
        bot_id: Optional[str] = None,
    ) -> Optional[PricingRule]:
        """Find pricing rule by task details. bot_id is optional -- omitted,
        it matches every bot under the tenant (pre-multi-bot behavior)."""
        filters = [
            PricingRule.tenant_id == tenant_id,
            PricingRule.client_region == client_region,
            PricingRule.task_name == task_name,
            PricingRule.is_active == True,  # noqa: E712
        ]
        if bot_id:
            filters.append(PricingRule.bot_id == bot_id)
        return await PricingRule.find_one(*filters)
    
    def _resolve_discount_price(self, pricing_rule: PricingRule, field_name: str) -> float:
        """Resolve a "1st Discount"/"2nd Discount" pricing-table field (a
        percentage, 0-100, per schemas/pricing.py) to an effective AED price
        for one task: that percentage off Fixed Cost (third_offer), matching
        the individual-order Stage 10 ladder step's interpretation."""
        pct = getattr(pricing_rule, field_name, None) or 10.0
        return round(pricing_rule.third_offer * (1 - pct / 100.0), 2)

    async def _calculate_module_pricing_aggregate(
        self,
        tenant_id: str,
        client_region: str,
        task_names: List[str],
        bot_id: Optional[str] = None,
    ) -> dict:
        """M3/M4/M5 -- sum every one of the six price points across every
        task in a module bundle, so the negotiation ladder can run
        Σ Fixed Cost -> Σ Discount 1 -> Σ Discount 2 -> Σ Break-Even instead
        of pricing every stage off whichever single task's rule happened to
        be matched by `task_name`.
        """
        third_offer_sum = 0.0
        discount1_sum = 0.0
        discount2_sum = 0.0
        break_even_sum = 0.0

        for task_name in task_names:
            pricing_rule = await self._find_pricing_rule(tenant_id, client_region, task_name, bot_id=bot_id)
            if pricing_rule:
                third_offer_sum += pricing_rule.third_offer
                discount1_sum += self._resolve_discount_price(pricing_rule, "first_discount")
                discount2_sum += self._resolve_discount_price(pricing_rule, "second_discount")
                break_even_sum += pricing_rule.break_even_cost

        return {
            "third_offer_sum": third_offer_sum,
            "discount1_sum": discount1_sum,
            "discount2_sum": discount2_sum,
            "break_even_sum": break_even_sum,
        }
    
    async def _calculate_stage_price(
        self,
        negotiation: NegotiationState,
        stage: int,
        stage_config: dict,
    ) -> float:
        """Calculate the price this stage should quote.

        Generic path (Phase C): a stage either accepts the client's own stated
        budget (`use_client_budget`) or points at one of this bot's own named
        price points (`price_point`) — a key into `PricingItem.price_points`
        that the tenant invented. `discount_percentage`, when set, is applied to
        whatever that price point resolves to.

        This replaced a ten-branch if/elif over a fixed `price_source` enum
        whose every value named a column of `PricingRule` (`opening_price`,
        `second_offer`, `pricing_table_first_discount`, ...). That enum *was*
        the academic pricing ladder, so no other business could express its own
        ladder at all.

        Legacy path: a stage saved before Phase C still carries `price_source`
        and no `price_point`. Those fall through to `_legacy_stage_price` so the
        existing tenant's ladder keeps computing exactly what it did before.

        Module bundles run their own fixed Σ-based ladder
        (`_calculate_module_stage_price`). Floor enforcement is the caller's job.
        """
        if negotiation.is_module_pricing:
            return self._calculate_module_stage_price(negotiation, stage)

        # A stage that accepts what the client offered. Whether it may go below
        # the floor is `allow_below_floor`, checked by the caller — this method
        # only reports the number.
        if stage_config.get("use_client_budget"):
            if negotiation.client_stated_budget is not None:
                return float(negotiation.client_stated_budget)
            return negotiation.current_price

        price_point = stage_config.get("price_point")
        if price_point:
            item = await self._get_pricing_item(negotiation)
            resolved = item.price(price_point) if item else None
            if resolved is None:
                # Either no pricing is configured yet, or this segment's rows
                # don't carry that tier. Holding is the safe answer: quoting a
                # made-up number is worse than not moving.
                logger.info(
                    "Stage price point '%s' did not resolve for negotiation %s — holding",
                    price_point, negotiation.id,
                )
                return negotiation.current_price

            pct = stage_config.get("discount_percentage")
            if pct:
                return round(resolved * (1 - float(pct) / 100.0), 2)
            return resolved

        # Nothing generic configured — try the pre-Phase-C fields.
        if stage_config.get("price_source"):
            return await self._legacy_stage_price(negotiation, stage_config)

        # Pure guidance stage (the old "usp"/"hold" kind) — no price change.
        return negotiation.current_price

    async def _negotiation_enabled(self, negotiation: NegotiationState) -> bool:
        """Whether this bot's business negotiates at all.

        Defaults to True, so nothing changes for bots that do. A bot with
        `negotiation_enabled = False` quotes its configured price and holds it —
        which is the correct behaviour for fixed-list-price businesses that
        previously had no way to opt out of the whole ladder.
        """
        from src.services.product_config_service import ProductConfigService

        try:
            config = await ProductConfigService().get_config(
                negotiation.tenant_id,
                negotiation.bot_id or ProductConfigService.DEFAULT_PRODUCT_ID,
            )
        except Exception:
            logger.warning("Could not load config for negotiation toggle", exc_info=True)
            return True
        if not config or config.negotiation_enabled is None:
            return True
        return bool(config.negotiation_enabled)

    async def _get_pricing_item(self, negotiation: NegotiationState):
        """Resolve this negotiation's generic pricing row.

        Prefers the `PricingItem` recorded on the negotiation. Falls back to
        looking one up by the legacy `PricingRule` id it was migrated from, so
        a negotiation started before Phase B still resolves after the pricing
        backfill runs.
        """
        from src.models_mongo.pricing_item import PricingItem

        item_id = getattr(negotiation, "pricing_item_id", None)
        if item_id:
            try:
                item = await PricingItem.get(item_id)
                if item:
                    return item
            except Exception:
                logger.warning("Could not load pricing item %s", item_id, exc_info=True)

        if negotiation.pricing_rule_id:
            return await PricingItem.find_one(
                PricingItem.migrated_from_pricing_rule_id == str(negotiation.pricing_rule_id)
            )
        return None

    async def _legacy_stage_price(self, negotiation: NegotiationState, stage_config: dict) -> float:
        """Pre-Phase-C price computation, kept verbatim.

        Only reachable for stages still carrying `price_source` and no
        `price_point`. Reads `PricingRule`'s six fixed columns directly. Nothing
        new is ever authored into this path; it exists so the tenant that was
        live at the time of the refactor keeps quoting identical numbers.
        """
        source = stage_config.get("price_source", "hold")
        if source == "hold":
            return negotiation.current_price

        if source in ("client_budget", "client_budget_below_break_even"):
            if negotiation.client_stated_budget is not None:
                return float(negotiation.client_stated_budget)
            return negotiation.current_price

        pricing_rule = (
            await self._get_pricing_rule(negotiation.pricing_rule_id)
            if negotiation.pricing_rule_id
            else None
        )
        if not pricing_rule:
            return negotiation.current_price

        if source == "opening_price":
            return pricing_rule.opening_price
        if source == "second_offer":
            return pricing_rule.second_offer
        if source == "third_offer":
            return pricing_rule.third_offer
        if source == "opening_minus_pct":
            pct = stage_config.get("discount_percentage") or 10.0
            return round(pricing_rule.opening_price * (1 - pct / 100.0), 2)
        if source == "third_offer_minus_pct":
            pct = stage_config.get("discount_percentage") or 10.0
            return round(pricing_rule.third_offer * (1 - pct / 100.0), 2)
        if source in ("pricing_table_first_discount", "pricing_table_second_discount"):
            # `first_discount`/`second_discount` are PERCENTAGES (0-100), per
            # schemas/pricing.py's `ge=0, le=100` and the Excel upload
            # validator -- not absolute amounts.
            field = "first_discount" if source == "pricing_table_first_discount" else "second_discount"
            pct = getattr(pricing_rule, field, None) or 10.0
            return round(pricing_rule.third_offer * (1 - pct / 100.0), 2)

        return negotiation.current_price

    def _calculate_module_stage_price(self, negotiation: NegotiationState, stage: int) -> float:
        """M4/M5 -- module-bundle ladder: Σ Fixed Cost (stage 1, already the
        negotiation's initial price) -> Σ Discount 1 (1st objection) ->
        Σ Discount 2 (2nd objection) -> Σ Break-Even (every objection after
        that, held -- never below, no last-resort exception for bundles).
        A client-stated budget still overrides once given (floor-enforced by
        the caller regardless of stage, since `is_module_pricing` disables
        the individual ladder's stage-13 below-floor exception).
        """
        if negotiation.client_stated_budget is not None and stage >= 4:
            return float(negotiation.client_stated_budget)
        if stage <= 1:
            return negotiation.initial_price
        if stage == 2:
            return negotiation.module_discount1_price or negotiation.current_price
        if stage == 3:
            return negotiation.module_discount2_price or negotiation.current_price
        # Stage 4 onward: hold at the summed break-even.
        return negotiation.break_even_price

    @staticmethod
    def _resolve_action(stage_config: dict) -> str:
        """Legacy module-bundle stage dicts carry an explicit `action` key;
        fully dynamic admin-managed stages don't (there's no fixed action
        per stage-number anymore) -- derive an equivalent hint from the
        stage's own flags/kind instead."""
        if "action" in stage_config:
            return stage_config["action"]
        if stage_config.get("can_offer_discount"):
            return "offer_discount"
        if stage_config.get("can_offer_instalment"):
            return "offer_instalment"
        if stage_config.get("kind") == "price":
            return "present_price"
        return "emphasize_value"

    async def _get_stage_recommendation(
        self,
        negotiation: NegotiationState
    ) -> NegotiationRecommendation:
        """Get recommendation for current negotiation stage."""
        stage = negotiation.current_stage

        from src.services.product_config_service import ProductConfigService
        stages = await NegotiationStageConfigService().get_effective_stages(
            negotiation.tenant_id, negotiation.bot_id or ProductConfigService.DEFAULT_PRODUCT_ID
        )
        admin_config = stages[stage - 1] if 1 <= stage <= len(stages) else {}

        if negotiation.is_module_pricing:
            # A bundle's price still comes from the fixed Σ-based ladder, but
            # its *wording* now comes from whatever the admin authored at this
            # position -- previously bundles ignored the admin ladder entirely.
            # `template` is the only field NEGOTIATION_STAGES doesn't carry, so
            # layering it on top leaves the bundle price behaviour untouched.
            stage_config = {**self.NEGOTIATION_STAGES.get(stage, {})}
            if admin_config.get("template"):
                stage_config["template"] = admin_config["template"]
        else:
            stage_config = admin_config

        # Build message template based on stage focus
        message_template = await self._build_message_template(negotiation, stage_config)

        # Determine action
        action = self._resolve_action(stage_config)
        if negotiation.is_at_break_even():
            action = "accept_at_break_even"

        return NegotiationRecommendation(
            stage=stage,
            action=action,
            message_template=message_template,
            price_to_offer=negotiation.current_price,
            discount_percentage=negotiation.last_discount_offered,
            validity_hours=24 if negotiation.discount_valid_until else None,
            instalment_available=stage_config.get("can_offer_instalment", False) and not negotiation.is_urgent,
            notes=stage_config.get("name", f"Stage {stage}"),
        )
    
    # Exact wording from TRD §4.2.1 — the original script text per stage, in
    # the voice of this platform's first (academic-writing) tenant. LEGACY SEED
    # DATA ONLY, same as NEGOTIATION_STAGES above: read solely by
    # NegotiationStageConfigService._build_migrated_stages when migrating a
    # tenant that has pre-existing config. No live negotiation reads it, and no
    # new bot is ever seeded from it -- this copy names universities and
    # plagiarism reports and belongs to one business, not to the product.
    DEFAULT_STAGE_TEMPLATES = {
        1: (
            "Based on the details provided, the price for {task_name} is AED "
            "{current_price}. This includes a free plagiarism report, unlimited "
            "revisions, and expert handling. Shall I proceed?"
        ),
        2: (
            "I understand. Our team follows a rigorous process—dedicated "
            "specialist, quality review, timely delivery. This ensures the "
            "standard your university expects."
        ),
        3: (
            "I can arrange a flexible 50/50 payment plan—half now, half on "
            "delivery. Would that work for you?"
        ),
        4: (
            "For urgent orders we require full payment upfront to allocate "
            "resources immediately."
        ),
        5: (
            "Let me apply a 10% loyalty discount. This brings the price down to "
            "AED {current_price}. Shall I proceed? (Offer valid for 24 hours.)"
        ),
        6: (
            "I can offer a revised rate at AED {current_price}. This reflects "
            "our best value while maintaining quality."
        ),
        7: (
            "Our team also handles full portal management—deadline tracking, "
            "submission, follow-ups. That adds significant value beyond just "
            "the assignment."
        ),
        8: (
            "For a final structured offer, the price comes down to AED "
            "{current_price}. This is our base rate and includes everything."
        ),
        9: (
            "Freelance alternatives may seem cheaper but often result in poor "
            "grades, missed deadlines, and no accountability. Our track record "
            "speaks for itself."
        ),
        10: (
            "I can offer one final reduction to AED {current_price}. This is "
            "the lowest I am authorized to go. (Offer valid for 24 hours.)"
        ),
        11: (
            "Could you share what budget you are working with? I will do my "
            "best to accommodate if possible."
        ),
        12: (
            "I can work with that. Let me confirm AED {client_budget} and "
            "proceed with the payment link."
        ),
        13: (
            "Given your situation, I will do my best to accommodate. Let me "
            "confirm AED {client_budget} and proceed."
        ),
    }

    # Verbatim copy of the original academic stages 1-4, formerly the
    # permanently hardcoded wording for every module-bundle negotiation --
    # admin edits could not reach it. It is now only a fallback for when the
    # tenant's own ladder has no stage at that position; a configured stage
    # always wins. Phase C removes it along with the separate bundle price path.
    MODULE_STAGE_TEMPLATES = {
        1: (
            "Based on the details provided, the price for {task_name} is AED "
            "{current_price}. This includes a free plagiarism report, unlimited "
            "revisions, and expert handling. Shall I proceed?"
        ),
        2: (
            "I understand. Our team follows a rigorous process—dedicated "
            "specialist, quality review, timely delivery. This ensures the "
            "standard your university expects."
        ),
        3: (
            "I can arrange a flexible 50/50 payment plan—half now, half on "
            "delivery. Would that work for you?"
        ),
        4: (
            "For urgent orders we require full payment upfront to allocate "
            "resources immediately."
        ),
    }

    async def _build_message_template(
        self,
        negotiation: NegotiationState,
        stage_config: dict
    ) -> str:
        """Return the message template for the current stage.

        Every negotiation reads the `template` straight off that tenant/bot's
        own admin-managed stage list (`NegotiationStageConfigService`) -- there
        is no default/override split or fixed-vs-custom branch, since every
        stage is equally admin-authored.

        Module bundles previously bypassed that list entirely and always used
        `MODULE_STAGE_TEMPLATES`, so no amount of admin editing could change
        what a bundle negotiation said. The admin ladder now wins for bundles
        too; the legacy constant is consulted only when this tenant has no
        stage of its own at that position.

        Placeholders substituted at send-time: {task_name}, {current_price},
        {client_budget}. Any placeholder present in a template but missing
        from this dict is left untouched (via _SafeFormatDict) rather than
        raising, since stages differ in which of these are meaningful.
        """
        stage = negotiation.current_stage
        fallback = await self._generic_offer_line(negotiation)

        template = stage_config.get("template")
        if not template and negotiation.is_module_pricing:
            template = self.MODULE_STAGE_TEMPLATES.get(stage)

        values = {
            "task_name": negotiation.task_name or "your task",
            "current_price": f"{negotiation.current_price:,.2f}",
            "client_budget": (
                f"{negotiation.client_stated_budget:,.2f}"
                if negotiation.client_stated_budget is not None
                else ""
            ),
        }
        return (template or fallback).format_map(_SafeFormatDict(values))

    async def _generic_offer_line(self, negotiation: NegotiationState) -> str:
        """Last-resort message when no stage template applies.

        Quotes in the bot's own configured currency. This used to be a literal
        `f"Current offer: AED {...}"`, so a bot configured for USD still quoted
        dirhams -- and it is the line a brand-new bot with an empty ladder hits
        first, which made it the most visible currency leak in the system."""
        currency = await self._currency_code(negotiation)
        amount = f"{negotiation.current_price:,.2f}"
        return f"Current offer: {currency} {amount}".strip()

    async def _currency_code(self, negotiation: NegotiationState) -> str:
        """This bot's configured currency, or empty string when unset -- an
        unlabelled number beats confidently labelling it as the wrong currency."""
        from src.services.product_config_service import ProductConfigService

        try:
            config = await ProductConfigService().get_config(
                negotiation.tenant_id,
                negotiation.bot_id or ProductConfigService.DEFAULT_PRODUCT_ID,
            )
        except Exception:
            logger.warning("Could not load config for currency label", exc_info=True)
            return ""
        return (config.currency_code or "") if config else ""
