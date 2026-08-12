"""DiscountCode service — create, validate, and apply discount codes."""

import logging
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

from pymongo import ReturnDocument

from src.models_mongo.agent_discount_code import AgentDiscountCode, DiscountType

logger = logging.getLogger(__name__)


class DiscountCodeService:
    """Service for managing agent discount codes."""

    @staticmethod
    async def create_code(
        agent_pricing_id: UUID,
        tenant_id: UUID,
        code: str,
        discount_type: DiscountType,
        discount_value: Decimal,
        max_uses: int | None = None,
        valid_from: datetime | None = None,
        valid_until: datetime | None = None,
    ) -> AgentDiscountCode:
        """Create a new discount code."""
        code = code.upper().strip()

        # Check uniqueness within pricing
        existing = await AgentDiscountCode.find_one(
            AgentDiscountCode.agent_pricing_id == str(agent_pricing_id),
            AgentDiscountCode.code == code,
        )
        if existing:
            raise ValueError(f"Code '{code}' already exists for this agent pricing")

        discount = AgentDiscountCode(
            agent_pricing_id=str(agent_pricing_id),
            tenant_id=str(tenant_id),
            code=code,
            discount_type=discount_type,
            discount_value=float(discount_value),
            max_uses=max_uses,
            valid_from=valid_from,
            valid_until=valid_until,
            is_active=True,
        )
        await discount.insert()
        return discount

    @staticmethod
    async def validate_code(
        code: str,
        agent_pricing_id: UUID,
    ) -> AgentDiscountCode | None:
        """Validate a discount code. Returns the code if valid, None otherwise."""
        code = code.upper().strip()
        now = datetime.now(UTC)

        discount = await AgentDiscountCode.find_one(
            AgentDiscountCode.agent_pricing_id == str(agent_pricing_id),
            AgentDiscountCode.code == code,
            AgentDiscountCode.is_active == True,  # noqa: E712
        )
        if discount is None:
            return None

        # Check validity window
        if discount.valid_from and now < discount.valid_from:
            return None
        if discount.valid_until and now > discount.valid_until:
            return None

        # Check usage limit
        if discount.max_uses is not None and discount.used_count >= discount.max_uses:
            return None

        return discount

    @staticmethod
    async def apply_and_consume(
        discount_id: UUID,
        base_credits: int,
    ) -> int:
        """Apply discount and increment used_count atomically. Returns discounted credit amount."""
        discount = await AgentDiscountCode.get(str(discount_id))
        if discount is None:
            raise ValueError("Discount code not found")

        # Re-validate usage limit before the atomic consume below
        if discount.max_uses is not None and discount.used_count >= discount.max_uses:
            raise ValueError("Discount code usage limit reached")

        # Calculate discounted amount
        if discount.discount_type == DiscountType.PERCENTAGE:
            reduction = int(base_credits * float(discount.discount_value) / 100)
        else:  # FLAT_CREDITS
            reduction = int(discount.discount_value)

        discounted = max(0, base_credits - reduction)

        # Consume usage atomically (guards against a concurrent request exceeding max_uses)
        query_filter: dict = {"_id": str(discount_id)}
        if discount.max_uses is not None:
            query_filter["used_count"] = {"$lt": discount.max_uses}

        updated = await AgentDiscountCode.get_motor_collection().find_one_and_update(
            query_filter,
            {"$inc": {"used_count": 1}},
            return_document=ReturnDocument.AFTER,
        )
        if updated is None:
            raise ValueError("Discount code usage limit reached")

        return discounted
