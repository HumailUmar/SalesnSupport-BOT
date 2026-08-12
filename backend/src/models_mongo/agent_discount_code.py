"""AgentDiscountCode Document model — promotional discount codes for agent pricing."""

from datetime import datetime
from enum import Enum

from beanie import Indexed
from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class DiscountType(str, Enum):
    """Type of discount applied by a code."""

    PERCENTAGE = "PERCENTAGE"
    FLAT_CREDITS = "FLAT_CREDITS"

class AgentDiscountCode(MongoBaseDocument):
    """Promotional discount code associated with an agent's pricing record."""

    agent_pricing_id: str
    tenant_id: str
    code: Indexed(str)
    discount_type: DiscountType
    discount_value: float
    max_uses: int | None = None
    used_count: int = 0
    valid_from: datetime | None = None
    valid_until: datetime | None = None
    is_active: bool = True

    class Settings:
        name = "agent_discount_codes"
        indexes = [
            IndexModel([("agent_pricing_id", 1), ("code", 1)], unique=True, name="uq_discount_code_pricing_code"),
        ]
