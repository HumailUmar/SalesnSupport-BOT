"""
Credit Service - Manages credit balances and transactions

Features:
- Credit balance management
- Transaction history
- API call tracking
- Overage handling with grace periods
- Credit rollover support
"""

import json
import logging
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import UUID

from beanie.operators import RegEx
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from src.models_mongo.credit_balance import CreditBalance
from src.models_mongo.credit_transaction import CreditTransaction, TransactionType
from src.models_mongo.usage_analytics import UsageAnalytics

logger = logging.getLogger(__name__)


class InsufficientCreditsError(Exception):
    """Raised when a tenant doesn't have enough credits"""

    def __init__(
        self,
        message: str,
        available_credits: int,
        required_credits: int,
        overage_allowed: bool = False,
        grace_period_days: int = 0,
    ):
        self.available_credits = available_credits
        self.required_credits = required_credits
        self.overage_allowed = overage_allowed
        self.grace_period_days = grace_period_days
        super().__init__(message)


class CreditService:
    """Service for managing credit balances and transactions.

    Balance mutations use MongoDB's atomic single-document `$inc`/pipeline updates
    (via find_one_and_update) instead of SQL's SELECT ... FOR UPDATE — Mongo
    guarantees atomicity for a single document update without needing an explicit
    row lock, which covers the same race conditions the original locking comments
    call out.
    """

    def __init__(self):
        pass

    async def get_balance(self, tenant_id: UUID) -> CreditBalance | None:
        """Get credit balance for a tenant"""
        return await CreditBalance.find_one(CreditBalance.tenant_id == str(tenant_id))

    async def get_or_create_balance(self, tenant_id: UUID) -> CreditBalance:
        """Get or create credit balance for a tenant"""
        balance = await self.get_balance(tenant_id)
        if not balance:
            balance = CreditBalance(tenant_id=str(tenant_id), total_credits=0, used_credits=0, available_credits=0)
            try:
                await balance.insert()
            except DuplicateKeyError:
                # Concurrent request created it first — use that one.
                balance = await self.get_balance(tenant_id)
        return balance

    async def get_available_credits(self, tenant_id: UUID, with_lock: bool = False) -> int:
        """
        Get available credits for a tenant.

        Args:
            tenant_id: Tenant UUID
            with_lock: Unused — kept for call-site compatibility. Mongo balance
                       mutations (add/deduct/refund) are atomic single-document
                       updates regardless of how the balance was last read.
        """
        balance = await self.get_balance(tenant_id)
        if not balance:
            return 0
        return balance.total_credits - balance.used_credits

    async def add_credits(
        self,
        tenant_id: UUID,
        amount: int,
        transaction_type: TransactionType,
        description: str,
        reference_id: UUID | None = None,
        reference_type: str | None = None,
    ) -> CreditTransaction:
        """Add credits to a tenant's balance (atomic increment)."""
        await self.get_or_create_balance(tenant_id)

        updated = await CreditBalance.get_motor_collection().find_one_and_update(
            {"tenant_id": str(tenant_id)},
            {"$inc": {"total_credits": amount, "available_credits": amount}},
            return_document=ReturnDocument.AFTER,
        )

        transaction = CreditTransaction(
            credit_balance_id=updated["_id"],
            tenant_id=str(tenant_id),
            amount=amount,
            transaction_type=transaction_type,
            description=description,
            reference_id=str(reference_id) if reference_id else None,
            reference_type=reference_type,
            balance_after=updated["available_credits"],
        )
        await transaction.insert()
        return transaction

    async def deduct_credits(
        self,
        tenant_id: UUID,
        amount: int,
        transaction_type: TransactionType,
        description: str,
        reference_id: UUID | None = None,
        reference_type: str | None = None,
    ) -> CreditTransaction:
        """Deduct credits from a tenant's balance (atomic conditional decrement)."""
        await self.get_or_create_balance(tenant_id)

        # Atomic: only matches (and decrements) if available_credits >= amount,
        # so a concurrent deduction can never push the balance negative.
        updated = await CreditBalance.get_motor_collection().find_one_and_update(
            {"tenant_id": str(tenant_id), "available_credits": {"$gte": amount}},
            {"$inc": {"used_credits": amount, "available_credits": -amount}},
            return_document=ReturnDocument.AFTER,
        )

        if updated is None:
            current = await self.get_balance(tenant_id)
            available = current.available_credits if current else 0
            raise ValueError(f"Insufficient credits. Available: {available}, Required: {amount}")

        transaction = CreditTransaction(
            credit_balance_id=updated["_id"],
            tenant_id=str(tenant_id),
            amount=-amount,  # Negative for deduction
            transaction_type=transaction_type,
            description=description,
            reference_id=str(reference_id) if reference_id else None,
            reference_type=reference_type,
            balance_after=updated["available_credits"],
        )
        await transaction.insert()
        return transaction

    async def refund_credits(
        self,
        tenant_id: UUID,
        amount: int,
        description: str,
        reference_id: UUID | None = None,
        reference_type: str | None = None,
    ) -> CreditTransaction:
        """Refund credits to a tenant (atomic, clamped at zero used_credits)."""
        await self.get_or_create_balance(tenant_id)

        # Aggregation-pipeline update: used_credits = max(0, used_credits - amount),
        # then available_credits = total_credits - used_credits, computed atomically.
        updated = await CreditBalance.get_motor_collection().find_one_and_update(
            {"tenant_id": str(tenant_id)},
            [
                {"$set": {"used_credits": {"$max": [0, {"$subtract": ["$used_credits", amount]}]}}},
                {"$set": {"available_credits": {"$subtract": ["$total_credits", "$used_credits"]}}},
            ],
            return_document=ReturnDocument.AFTER,
        )

        transaction = CreditTransaction(
            credit_balance_id=updated["_id"],
            tenant_id=str(tenant_id),
            amount=amount,
            transaction_type=TransactionType.REFUND,
            description=description,
            reference_id=str(reference_id) if reference_id else None,
            reference_type=reference_type,
            balance_after=updated["available_credits"],
        )
        await transaction.insert()
        return transaction

    async def get_transaction_history(
        self, tenant_id: UUID, filters: dict | None = None, limit: int = 100, offset: int = 0
    ) -> list[CreditTransaction]:
        """Get transaction history for a tenant"""
        conditions = [CreditTransaction.tenant_id == str(tenant_id)]
        if filters and "transaction_type" in filters:
            conditions.append(CreditTransaction.transaction_type == filters["transaction_type"])

        return (
            await CreditTransaction.find(*conditions)
            .sort(-CreditTransaction.created_at)
            .skip(offset)
            .limit(limit)
            .to_list()
        )

    async def get_usage_stats(self, tenant_id: UUID) -> dict:
        """Get usage statistics for a tenant"""
        balance = await self.get_balance(tenant_id)
        if not balance:
            return {"total_credits": 0, "used_credits": 0, "available_credits": 0, "usage_percentage": 0}

        usage_pct = (balance.used_credits / balance.total_credits * 100) if balance.total_credits > 0 else 0

        return {
            "total_credits": balance.total_credits,
            "used_credits": balance.used_credits,
            "available_credits": balance.available_credits,
            "usage_percentage": round(usage_pct, 2),
        }

    async def reset_monthly_usage(self, tenant_id: UUID) -> None:
        """Reset monthly usage (called during subscription renewal)."""
        await CreditBalance.get_motor_collection().find_one_and_update(
            {"tenant_id": str(tenant_id)},
            [{"$set": {"used_credits": 0, "available_credits": "$total_credits"}}],
        )

    async def deduct_credits_idempotent(
        self,
        tenant_id: UUID,
        user_id: UUID | None,
        agent_id: UUID,
        action_type: "ActionType",
        metadata: dict,
        extra_credits: int = 0,
    ) -> CreditTransaction | None:
        """
        Deduct credits with idempotency check.

        Uses message_id or conversation_id + unique suffix as idempotency key
        to prevent duplicate deductions.

        Args:
            tenant_id: Tenant UUID
            user_id: User UUID (optional, unused — kept for call-site compatibility)
            agent_id: Agent UUID
            action_type: Action type enum
            metadata: Metadata dict containing message_id, conversation_id, etc.

        Returns:
            CreditTransaction if deduction was performed, None if already processed
            or if credits were insufficient.
        """
        import uuid as uuid_module

        # Generate idempotency key from metadata
        message_id = metadata.get("message_id")
        conversation_id = metadata.get("conversation_id")

        if message_id:
            idempotency_key = f"msg_{message_id}"
        elif conversation_id:
            idempotency_key = f"conv_{conversation_id}_{uuid_module.uuid4().hex[:8]}"
        else:
            idempotency_key = None

        if idempotency_key:
            existing = await CreditTransaction.find_one(CreditTransaction.idempotency_key == idempotency_key)
            if existing:
                # Already processed
                return None

        # Get credit cost for this action (base + any per-use pricing markup)
        from src.models_mongo.credit_transaction import ActionType as ActionTypeModel

        credit_cost = ActionTypeModel.get_credit_cost(action_type) + max(0, extra_credits)

        await self.get_or_create_balance(tenant_id)

        # Atomic conditional deduct — no separate lock needed.
        updated = await CreditBalance.get_motor_collection().find_one_and_update(
            {"tenant_id": str(tenant_id), "available_credits": {"$gte": credit_cost}},
            {"$inc": {"used_credits": credit_cost, "available_credits": -credit_cost}},
            return_document=ReturnDocument.AFTER,
        )

        if updated is None:
            current = await self.get_balance(tenant_id)
            logger.warning(
                f"Insufficient credits for tenant {tenant_id}: "
                f"available={current.available_credits if current else 0}, required={credit_cost}"
            )
            return None

        transaction = CreditTransaction(
            credit_balance_id=updated["_id"],
            tenant_id=str(tenant_id),
            amount=-credit_cost,  # Negative for deduction
            transaction_type=TransactionType.USAGE,
            description=f"Credit deduction for {action_type.value}",
            reference_id=str(agent_id),
            reference_type="agent",
            transaction_metadata=json.dumps(metadata),
            idempotency_key=idempotency_key,
            balance_after=updated["available_credits"],
        )

        try:
            await transaction.insert()
        except DuplicateKeyError:
            # A concurrent request with the same idempotency key won the race after our
            # pre-check but before our insert — undo our deduction to avoid double-charging.
            await CreditBalance.get_motor_collection().find_one_and_update(
                {"tenant_id": str(tenant_id)},
                {"$inc": {"used_credits": -credit_cost, "available_credits": credit_cost}},
            )
            return None

        return transaction

    # =========================================================================
    # API Call Tracking
    # =========================================================================

    async def track_api_call(
        self, tenant_id: UUID, agent_id: UUID | None = None, credits_used: int = 0
    ) -> UsageAnalytics:
        """
        Track an API call for a tenant.

        Args:
            tenant_id: Tenant UUID
            agent_id: Optional agent UUID if call is agent-specific
            credits_used: Credits consumed by this API call

        Returns:
            Updated UsageAnalytics record
        """
        today = date.today()
        record = await UsageAnalytics.find_one(
            UsageAnalytics.tenant_id == str(tenant_id),
            UsageAnalytics.metric_type == "api_calls",
            UsageAnalytics.date == today,
            UsageAnalytics.agent_id == (str(agent_id) if agent_id else None),
        )
        if record is None:
            record = UsageAnalytics(
                tenant_id=str(tenant_id),
                agent_id=str(agent_id) if agent_id else None,
                date=today,
                metric_type="api_calls",
            )
            await record.insert()
        record.increment(count=1, credits=credits_used)
        await record.save()
        return record

    async def get_api_call_count(
        self, tenant_id: UUID, start_date: date | None = None, end_date: date | None = None
    ) -> int:
        """
        Get total API calls for a tenant within a date range.

        Args:
            tenant_id: Tenant UUID
            start_date: Start date (defaults to start of current month)
            end_date: End date (defaults to today)

        Returns:
            Total API call count
        """
        if start_date is None:
            today = date.today()
            start_date = date(today.year, today.month, 1)
        if end_date is None:
            end_date = date.today()

        docs = await UsageAnalytics.find(
            UsageAnalytics.tenant_id == str(tenant_id),
            UsageAnalytics.metric_type == "api_calls",
            UsageAnalytics.date >= start_date,
            UsageAnalytics.date <= end_date,
        ).to_list()
        return sum(d.total_count for d in docs)

    async def check_api_call_limit(self, tenant_id: UUID, max_api_calls: int | None) -> tuple[bool, int, int]:
        """
        Check if tenant has exceeded their API call limit.

        Args:
            tenant_id: Tenant UUID
            max_api_calls: Maximum API calls per month (None = unlimited)

        Returns:
            Tuple of (within_limit, current_count, limit)
        """
        if max_api_calls is None:
            return (True, 0, -1)  # Unlimited

        current_count = await self.get_api_call_count(tenant_id)
        return (current_count < max_api_calls, current_count, max_api_calls)

    # =========================================================================
    # Overage and Grace Period Handling
    # =========================================================================

    async def deduct_with_overage(
        self,
        tenant_id: UUID,
        amount: int,
        transaction_type: TransactionType,
        description: str,
        overage_allowed: bool = False,
        overage_rate: Decimal = Decimal("0"),
        grace_period_days: int = 0,
        reference_id: UUID | None = None,
        reference_type: str | None = None,
    ) -> tuple[CreditTransaction, Decimal | None]:
        """
        Deduct credits with overage handling.

        If credits are insufficient:
        - If overage_allowed: Allow the deduction and return the overage charge
        - If grace_period_days > 0: Allow deduction during grace period
        - Otherwise: Raise InsufficientCreditsError

        Returns:
            Tuple of (CreditTransaction, overage_charge or None)

        Raises:
            InsufficientCreditsError if credits insufficient and no overage/grace
        """
        balance = await self.get_or_create_balance(tenant_id)

        overage_charge = None
        overage_credits = 0

        if balance.available_credits < amount:
            if overage_allowed:
                overage_credits = amount - balance.available_credits
                overage_charge = Decimal(overage_credits) * overage_rate
                logger.info(f"Overage for tenant {tenant_id}: {overage_credits} credits, charge: ${overage_charge}")
            elif grace_period_days > 0:
                if await self._is_within_grace_period(tenant_id, grace_period_days):
                    logger.info(f"Tenant {tenant_id} is within grace period, allowing deduction")
                else:
                    raise InsufficientCreditsError(
                        f"Insufficient credits and grace period expired. "
                        f"Available: {balance.available_credits}, Required: {amount}",
                        available_credits=balance.available_credits,
                        required_credits=amount,
                        overage_allowed=overage_allowed,
                        grace_period_days=grace_period_days,
                    )
            else:
                raise InsufficientCreditsError(
                    f"Insufficient credits. Available: {balance.available_credits}, Required: {amount}",
                    available_credits=balance.available_credits,
                    required_credits=amount,
                    overage_allowed=False,
                    grace_period_days=0,
                )

        # Overage/grace was validated above (or credits were sufficient) — apply the deduction.
        # May push available_credits negative, which is the expected overage/grace behavior.
        updated = await CreditBalance.get_motor_collection().find_one_and_update(
            {"tenant_id": str(tenant_id)},
            {"$inc": {"used_credits": amount, "available_credits": -amount}},
            return_document=ReturnDocument.AFTER,
        )

        transaction = CreditTransaction(
            credit_balance_id=updated["_id"],
            tenant_id=str(tenant_id),
            amount=-amount,
            transaction_type=transaction_type,
            description=description,
            reference_id=str(reference_id) if reference_id else None,
            reference_type=reference_type,
            balance_after=updated["available_credits"],
        )
        await transaction.insert()

        # If there was overage, create an overage transaction record
        if overage_credits > 0 and overage_charge is not None:
            overage_transaction = CreditTransaction(
                credit_balance_id=updated["_id"],
                tenant_id=str(tenant_id),
                amount=0,  # No credit change, just tracking overage
                transaction_type=TransactionType.ADJUSTMENT,
                description=f"Overage charge: {overage_credits} credits @ ${overage_rate}/credit = ${overage_charge}",
                transaction_metadata=str(
                    {
                        "overage_credits": overage_credits,
                        "overage_rate": str(overage_rate),
                        "overage_charge": str(overage_charge),
                    }
                ),
                balance_after=updated["available_credits"],
            )
            await overage_transaction.insert()

        return transaction, overage_charge

    async def _is_within_grace_period(self, tenant_id: UUID, grace_period_days: int) -> bool:
        """
        Check if tenant is still within their grace period.

        Grace period starts when credits first went negative (balance_after < 0).
        """
        first_negative = (
            await CreditTransaction.find(
                CreditTransaction.tenant_id == str(tenant_id),
                CreditTransaction.balance_after < 0,
            )
            .sort(+CreditTransaction.created_at)
            .first_or_none()
        )

        if first_negative is None:
            # Never went negative, grace period hasn't started
            return True

        grace_end = first_negative.created_at + timedelta(days=grace_period_days)
        return datetime.now(UTC) < grace_end

    # =========================================================================
    # Credit Rollover
    # =========================================================================

    async def apply_monthly_rollover(
        self, tenant_id: UUID, new_credits: int, max_rollover: int, credits_rollover: bool
    ) -> tuple[int, int]:
        """
        Apply monthly credit rollover during subscription renewal.

        Args:
            tenant_id: Tenant UUID
            new_credits: New monthly credits to add
            max_rollover: Maximum credits that can roll over
            credits_rollover: Whether rollover is enabled for this plan

        Returns:
            Tuple of (total_credits_after, rolled_over_credits)
        """
        balance = await self.get_or_create_balance(tenant_id)

        rolled_over = 0
        if credits_rollover and balance.available_credits > 0:
            rolled_over = min(balance.available_credits, max_rollover)
            logger.info(f"Rolling over {rolled_over} credits for tenant {tenant_id} (max: {max_rollover})")

        new_total = new_credits + rolled_over

        updated = await CreditBalance.get_motor_collection().find_one_and_update(
            {"tenant_id": str(tenant_id)},
            {"$set": {"used_credits": 0, "total_credits": new_total, "available_credits": new_total}},
            return_document=ReturnDocument.AFTER,
        )

        if rolled_over > 0:
            rollover_transaction = CreditTransaction(
                credit_balance_id=updated["_id"],
                tenant_id=str(tenant_id),
                amount=rolled_over,
                transaction_type=TransactionType.ADJUSTMENT,
                description=f"Credit rollover from previous period: {rolled_over} credits",
                balance_after=updated["available_credits"],
            )
            await rollover_transaction.insert()

        return updated["total_credits"], rolled_over

    async def get_overage_summary(
        self, tenant_id: UUID, start_date: date | None = None, end_date: date | None = None
    ) -> dict:
        """
        Get overage summary for a tenant within a date range.

        Returns:
            Dict with total_overage_credits, total_overage_charge, transactions
        """
        if start_date is None:
            today = date.today()
            start_date = date(today.year, today.month, 1)
        if end_date is None:
            end_date = date.today()

        range_start = datetime.combine(start_date, datetime.min.time(), tzinfo=UTC)
        range_end = datetime.combine(end_date, datetime.max.time(), tzinfo=UTC)

        overage_transactions = await CreditTransaction.find(
            CreditTransaction.tenant_id == str(tenant_id),
            CreditTransaction.transaction_type == TransactionType.ADJUSTMENT,
            RegEx(CreditTransaction.description, "^Overage charge"),
            CreditTransaction.created_at >= range_start,
            CreditTransaction.created_at <= range_end,
        ).to_list()

        total_credits = 0
        total_charge = Decimal("0")

        for txn in overage_transactions:
            if txn.transaction_metadata:
                try:
                    import ast

                    meta = ast.literal_eval(txn.transaction_metadata)
                    total_credits += meta.get("overage_credits", 0)
                    total_charge += Decimal(meta.get("overage_charge", "0"))
                except (ValueError, SyntaxError):
                    pass

        return {
            "total_overage_credits": total_credits,
            "total_overage_charge": float(total_charge),
            "transaction_count": len(overage_transactions),
        }
