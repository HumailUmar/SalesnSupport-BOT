"""
Agent Pricing Service

Handles agent monetization, pricing configuration, and revenue calculations.
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID

from beanie.operators import In

from src.models_mongo.agent import Agent
from src.models_mongo.agent_pricing import AgentPricing, PricingModel
from src.models_mongo.agent_revenue import AgentRevenue, RevenueStatus


class AgentPricingService:
    """Service for managing agent pricing and monetization"""

    # Conversion rate for credits to USD (for reporting)
    CREDIT_VALUE_USD = Decimal("0.02")

    @staticmethod
    async def get_agent_pricing(agent_id: UUID) -> AgentPricing | None:
        """Get pricing configuration for an agent"""
        return await AgentPricing.find_one(AgentPricing.agent_id == str(agent_id))

    @staticmethod
    async def create_agent_pricing(
        agent_id: UUID,
        tenant_id: UUID,
        pricing_model: PricingModel,
        credits_per_use: int = 0,
        revenue_share_percentage: Decimal = Decimal("70.00"),
        monthly_subscription_credits: int | None = None,
    ) -> AgentPricing:
        """Create pricing configuration for an agent"""
        # Check if pricing already exists
        existing = await AgentPricingService.get_agent_pricing(agent_id)
        if existing:
            raise ValueError("Pricing configuration already exists for this agent")

        # Validate pricing model
        if pricing_model == PricingModel.PER_USE and credits_per_use <= 0:
            raise ValueError("Per-use agents must have a positive credit cost")

        if pricing_model == PricingModel.SUBSCRIPTION and not monthly_subscription_credits:
            raise ValueError("Subscription agents must have a monthly credit cost")

        # Create pricing
        pricing = AgentPricing(
            agent_id=str(agent_id),
            tenant_id=str(tenant_id),
            pricing_model=pricing_model,
            credits_per_use=credits_per_use,
            revenue_share_percentage=float(revenue_share_percentage),
            monthly_subscription_credits=monthly_subscription_credits,
            is_active=True,
        )

        await pricing.insert()

        return pricing

    @staticmethod
    async def update_agent_pricing(
        agent_id: UUID,
        pricing_model: PricingModel | None = None,
        credits_per_use: int | None = None,
        revenue_share_percentage: Decimal | None = None,
        monthly_subscription_credits: int | None = None,
        is_active: bool | None = None,
    ) -> AgentPricing:
        """Update pricing configuration for an agent"""
        pricing = await AgentPricingService.get_agent_pricing(agent_id)
        if not pricing:
            raise ValueError("Pricing configuration not found for this agent")

        # Update fields
        if pricing_model is not None:
            pricing.pricing_model = pricing_model

        if credits_per_use is not None:
            pricing.credits_per_use = credits_per_use

        if revenue_share_percentage is not None:
            pricing.revenue_share_percentage = float(revenue_share_percentage)

        if monthly_subscription_credits is not None:
            pricing.monthly_subscription_credits = monthly_subscription_credits

        if is_active is not None:
            pricing.is_active = is_active

        await pricing.save()

        return pricing

    @staticmethod
    async def calculate_agent_cost(agent_id: UUID, base_action_cost: int) -> int:
        """Calculate total credit cost for using an agent"""
        pricing = await AgentPricingService.get_agent_pricing(agent_id)

        if not pricing or pricing.is_free or not pricing.is_active:
            return base_action_cost

        if pricing.pricing_model == PricingModel.PER_USE:
            return base_action_cost + (pricing.credits_per_use or 0)

        # For subscription agents, only charge base action cost
        # (subscription fee is handled separately)
        return base_action_cost

    @staticmethod
    async def record_agent_usage(
        agent_id: UUID, transaction_id: UUID, credits_used: int
    ) -> AgentRevenue | None:
        """
        Record agent usage and calculate revenue distribution.

        Args:
            agent_id: ID of the agent used
            transaction_id: ID of the credit transaction
            credits_used: Total credits used in this interaction
        """
        # Get agent pricing
        pricing = await AgentPricingService.get_agent_pricing(agent_id)
        if not pricing or not pricing.is_paid:
            return None

        # Calculate split
        # Creator gets revenue_share_percentage of the total credits used
        # Platform gets the rest

        # Note: Revenue logic might depend on whether we share ALL credits or only the markup.
        # Assuming we share ALL credits used for the agent invocation if it's a paid agent.
        # Or typically, platform takes base cost + fee?
        # Let's stick to the simple revenue share on the total credits for now as per model.

        creator_share_pct = pricing.revenue_share_percentage
        creator_credits = round(credits_used * float(creator_share_pct) / 100)
        platform_credits = credits_used - creator_credits

        # Create revenue record
        revenue = AgentRevenue(
            agent_pricing_id=pricing.id,
            tenant_id=pricing.tenant_id,  # Creator's tenant
            transaction_id=str(transaction_id),
            total_credits=credits_used,
            creator_credits=creator_credits,
            platform_credits=platform_credits,
            revenue_share_percentage=creator_share_pct,
            status=RevenueStatus.PENDING,
        )

        # Update totals on pricing record
        pricing.total_uses += 1
        pricing.total_revenue_credits += creator_credits
        await pricing.save()

        await revenue.insert()

        return revenue

    @staticmethod
    async def get_agent_earnings(
        agent_id: UUID, start_date: datetime | None = None, end_date: datetime | None = None
    ) -> dict:
        """Get earnings summary for an agent (in credits and estimated USD)"""
        # Default to last 30 days if no dates provided
        if not end_date:
            end_date = datetime.now(UTC)
        if not start_date:
            start_date = end_date - timedelta(days=30)

        # AgentRevenue links to AgentPricing, not directly to Agent — resolve
        # the pricing row for this agent first (Mongo has no join).
        pricing = await AgentPricingService.get_agent_pricing(agent_id)

        total_credits = creator_credits = platform_credits = total_transactions = 0
        if pricing:
            rows = await AgentRevenue.get_motor_collection().aggregate(
                [
                    {
                        "$match": {
                            "agent_pricing_id": pricing.id,
                            "created_at": {"$gte": start_date, "$lte": end_date},
                        }
                    },
                    {
                        "$group": {
                            "_id": None,
                            "total_credits": {"$sum": "$total_credits"},
                            "total_platform_credits": {"$sum": "$platform_credits"},
                            "total_creator_credits": {"$sum": "$creator_credits"},
                            "total_transactions": {"$sum": 1},
                        }
                    },
                ]
            ).to_list(length=1)
            row = rows[0] if rows else {}
            total_credits = int(row.get("total_credits") or 0)
            creator_credits = int(row.get("total_creator_credits") or 0)
            platform_credits = int(row.get("total_platform_credits") or 0)
            total_transactions = int(row.get("total_transactions") or 0)

        return {
            "agent_id": str(agent_id),
            "period": {"start": start_date.isoformat(), "end": end_date.isoformat()},
            "total_credits": total_credits,
            "creator_credits": creator_credits,
            "platform_credits": platform_credits,
            "total_revenue_usd": float(Decimal(total_credits) * AgentPricingService.CREDIT_VALUE_USD),
            "creator_earnings_usd": float(Decimal(creator_credits) * AgentPricingService.CREDIT_VALUE_USD),
            "total_transactions": total_transactions,
        }

    @staticmethod
    async def get_creator_earnings(
        creator_tenant_id: UUID,
        start_date: datetime | None = None,
        end_date: datetime | None = None,
    ) -> dict:
        """Get total earnings for a creator tenant across all their agents"""
        if not end_date:
            end_date = datetime.now(UTC)
        if not start_date:
            start_date = end_date - timedelta(days=30)

        rows = await AgentRevenue.get_motor_collection().aggregate(
            [
                {
                    "$match": {
                        "tenant_id": str(creator_tenant_id),
                        "created_at": {"$gte": start_date, "$lte": end_date},
                    }
                },
                {
                    "$group": {
                        "_id": None,
                        "total_credits": {"$sum": "$total_credits"},
                        "total_platform_credits": {"$sum": "$platform_credits"},
                        "total_creator_credits": {"$sum": "$creator_credits"},
                        "monetized_agents": {"$addToSet": "$agent_pricing_id"},
                        "total_transactions": {"$sum": 1},
                    }
                },
            ]
        ).to_list(length=1)
        row = rows[0] if rows else {}

        pending_rows = await AgentRevenue.get_motor_collection().aggregate(
            [
                {
                    "$match": {
                        "tenant_id": str(creator_tenant_id),
                        "status": RevenueStatus.PENDING.value,
                    }
                },
                {"$group": {"_id": None, "pending_credits": {"$sum": "$creator_credits"}}},
            ]
        ).to_list(length=1)
        pending_credits = int((pending_rows[0].get("pending_credits") if pending_rows else 0) or 0)

        creator_credits = int(row.get("total_creator_credits") or 0)

        return {
            "creator_tenant_id": str(creator_tenant_id),
            "period": {"start": start_date.isoformat(), "end": end_date.isoformat()},
            "creator_credits": creator_credits,
            "creator_earnings_usd": float(Decimal(creator_credits) * AgentPricingService.CREDIT_VALUE_USD),
            "pending_payout_credits": pending_credits,
            "pending_payout_usd": float(Decimal(pending_credits) * AgentPricingService.CREDIT_VALUE_USD),
            "monetized_agents": len(row.get("monetized_agents") or []),
            "total_transactions": int(row.get("total_transactions") or 0),
        }

    @staticmethod
    async def get_top_earning_agents(
        limit: int = 10, start_date: datetime | None = None, end_date: datetime | None = None
    ) -> list[dict]:
        """Get top earning agents"""
        if not end_date:
            end_date = datetime.now(UTC)
        if not start_date:
            start_date = end_date - timedelta(days=30)

        # AgentRevenue -> AgentPricing -> Agent (Mongo has no join, aggregate then batch-load names)
        rows = await AgentRevenue.get_motor_collection().aggregate(
            [
                {"$match": {"created_at": {"$gte": start_date, "$lte": end_date}}},
                {
                    "$group": {
                        "_id": "$agent_pricing_id",
                        "total_revenue_credits": {"$sum": "$total_credits"},
                        "creator_earnings_credits": {"$sum": "$creator_credits"},
                        "usage_count": {"$sum": 1},
                    }
                },
                {"$sort": {"creator_earnings_credits": -1}},
                {"$limit": limit},
            ]
        ).to_list(length=None)

        if not rows:
            return []

        pricing_ids = [row["_id"] for row in rows]
        pricing_docs = await AgentPricing.find(In(AgentPricing.id, pricing_ids)).to_list()
        pricing_by_id = {p.id: p for p in pricing_docs}

        agent_ids = [p.agent_id for p in pricing_docs]
        agent_docs = await Agent.find(In(Agent.id, agent_ids)).to_list() if agent_ids else []
        agents_by_id = {a.id: a for a in agent_docs}

        result = []
        for row in rows:
            pricing = pricing_by_id.get(row["_id"])
            if not pricing:
                continue
            agent = agents_by_id.get(pricing.agent_id)
            result.append(
                {
                    "agent_id": pricing.agent_id,
                    "agent_name": agent.agent_name if agent else None,
                    "total_revenue_credits": int(row.get("total_revenue_credits") or 0),
                    "creator_earnings_credits": int(row.get("creator_earnings_credits") or 0),
                    "creator_earnings_usd": float(
                        Decimal(int(row.get("creator_earnings_credits") or 0)) * AgentPricingService.CREDIT_VALUE_USD
                    ),
                    "usage_count": int(row.get("usage_count") or 0),
                }
            )
        return result

    @staticmethod
    async def calculate_agent_cost_by_tier(
        pricing: "AgentPricing",
        tier: str,
        discount_code: str | None = None,
    ) -> int:
        """Calculate credit cost for a specific access tier, applying optional discount."""
        from src.services.billing.discount_code_service import DiscountCodeService

        tier_map = {
            "SESSION": pricing.session_credits,
            "DAILY": pricing.daily_credits,
            "WEEKLY": pricing.weekly_credits,
            "MONTHLY": pricing.monthly_subscription_credits,
        }
        base = tier_map.get(tier)
        if base is None:
            raise ValueError(f"No credit cost configured for tier '{tier}'")

        if discount_code:
            discount = await DiscountCodeService.validate_code(discount_code, pricing.id)
            if discount:
                return await DiscountCodeService.apply_and_consume(discount.id, base)

        return base

    @staticmethod
    async def get_upsell_prompt(agent_id: UUID) -> dict | None:
        """Return pricing data for the paywall upsell prompt.

        Returns a dict with pricing info for the agent if paid, None if free.
        """
        from src.models_mongo.agent_public_profile import AgentPublicProfile

        pricing = await AgentPricingService.get_agent_pricing(agent_id)
        if pricing is None or pricing.is_free:
            return None

        # Get slug for deep-link
        profile = await AgentPublicProfile.find_one(AgentPublicProfile.agent_id == str(agent_id))

        return {
            "pricing_id": str(pricing.id),
            "pricing_model": pricing.pricing_model,
            "session_credits": pricing.session_credits,
            "daily_credits": pricing.daily_credits,
            "weekly_credits": pricing.weekly_credits,
            "monthly_credits": pricing.monthly_subscription_credits,
            "trial_messages": pricing.trial_messages or 0,
            "slug": profile.slug if profile else None,
        }
