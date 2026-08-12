"""
Usage Tracking Service

Tracks and analyzes credit usage across the platform for analytics and reporting.
"""

import logging
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID


from src.models_mongo.agent import Agent
from src.models_mongo.credit_transaction import CreditTransaction, TransactionType
from src.models_mongo.usage_analytics import UsageAnalytics

logger = logging.getLogger(__name__)

# Redis key prefix for buffered usage counters.
# Key format: usage:{tenant_id}:{agent_id_or_none}:{metric_type}:{YYYY-MM-DD}
# Hash fields: "count" (int), "credits" (int)
USAGE_REDIS_PREFIX = "usage:"


def _to_date(value: datetime | date) -> date:
    """Convert datetime or date to date object."""
    if isinstance(value, datetime):
        return value.date()
    return value


async def record_usage_buffered(
    tenant_id: UUID,
    metric_type: str,
    count: int = 1,
    credits: int = 0,
    agent_id: UUID | None = None,
    analytics_date: date | None = None,
) -> None:
    """
    Increment usage counters in Redis without touching the database.

    This is the hot-path writer. The actual DB upsert is handled by the
    flush_usage_analytics Celery task which runs every 60 seconds.

    A 2-day TTL is set on every key so counters self-clean if the flush
    task is down for an extended period.

    Args:
        tenant_id: Tenant UUID
        metric_type: Metric name (e.g. 'chat_messages', 'api_calls')
        count: Number of events to add
        credits: Credits consumed to add
        agent_id: Agent UUID (None for tenant-wide metrics)
        analytics_date: Date bucket (defaults to today UTC)
    """
    from src.config.redis import get_redis_async

    if analytics_date is None:
        analytics_date = datetime.now(UTC).date()

    agent_part = str(agent_id) if agent_id else "none"
    key = f"{USAGE_REDIS_PREFIX}{tenant_id}:{agent_part}:{metric_type}:{analytics_date.isoformat()}"

    try:
        redis = get_redis_async()
        pipe = redis.pipeline()
        pipe.hincrby(key, "count", count)
        pipe.hincrby(key, "credits", credits)
        pipe.expire(key, 172800)  # 2-day TTL safety net
        await pipe.execute()
    except Exception as e:
        # Analytics loss is acceptable — do not propagate errors to the hot path.
        logger.warning(f"Failed to buffer usage in Redis (analytics may be delayed): {e}")


class UsageTrackingService:
    """Service for tracking and analyzing credit usage"""

    async def record_usage(
        self,
        tenant_id: UUID,
        metric_type: str,
        count: int = 1,
        credits: int = 0,
        agent_id: UUID | None = None,
        date: datetime | date | None = None,
    ) -> None:
        """
        Buffer a usage increment in Redis.

        The DB write is deferred to the flush_usage_analytics Celery task
        (runs every 60 seconds), so this method is non-blocking and does
        not hold a DB connection.

        Args:
            tenant_id: Tenant UUID
            metric_type: Metric name (e.g. 'chat_messages', 'api_calls')
            count: Number of events to add
            credits: Credits consumed to add
            agent_id: Agent UUID (None for tenant-wide metrics)
            date: Date bucket (defaults to today UTC)
        """
        analytics_date = _to_date(date) if date is not None else None
        await record_usage_buffered(
            tenant_id=tenant_id,
            metric_type=metric_type,
            count=count,
            credits=credits,
            agent_id=agent_id,
            analytics_date=analytics_date,
        )

    async def get_usage_summary(
        self,
        tenant_id: UUID,
        start_date: datetime | None = None,
        end_date: datetime | None = None,
        agent_id: UUID | None = None,
    ) -> dict[str, Any]:
        """
        Get usage summary for a period

        Args:
            tenant_id: Tenant UUID
            start_date: Start date (defaults to 30 days ago)
            end_date: End date (defaults to today)
            agent_id: Filter by agent (optional)

        Returns:
            dict: Usage summary
        """
        if end_date is None:
            end_date = datetime.now(UTC)
        if start_date is None:
            start_date = end_date - timedelta(days=30)

        match: dict = {
            "tenant_id": str(tenant_id),
            "date": {"$gte": _to_date(start_date), "$lte": _to_date(end_date)},
        }
        if agent_id:
            match["agent_id"] = str(agent_id)

        collection = UsageAnalytics.get_motor_collection()

        # Total interactions and credits
        totals_rows = await collection.aggregate(
            [
                {"$match": match},
                {
                    "$group": {
                        "_id": None,
                        "total_interactions": {"$sum": "$total_count"},
                        "total_credits": {"$sum": "$credits_consumed"},
                    }
                },
            ]
        ).to_list(length=1)
        stats = totals_rows[0] if totals_rows else {}

        # Breakdown by metric type
        breakdown_rows = await collection.aggregate(
            [
                {"$match": match},
                {"$group": {"_id": "$metric_type", "count": {"$sum": "$total_count"}}},
            ]
        ).to_list(length=None)

        breakdown = {row["_id"]: int(row.get("count") or 0) for row in breakdown_rows}

        return {
            "period": {
                "start_date": start_date.isoformat(),
                "end_date": end_date.isoformat(),
                "days": (end_date - start_date).days,
            },
            "total_interactions": int(stats.get("total_interactions") or 0),
            "total_credits_used": int(stats.get("total_credits") or 0),
            "breakdown": {
                "chat_messages": breakdown.get("chat_messages", 0),
                "file_uploads": breakdown.get("file_uploads", 0),
                "api_calls": breakdown.get("api_calls", 0),
            },
        }

    async def get_daily_usage_trend(
        self, tenant_id: UUID, days: int = 30, agent_id: UUID | None = None
    ) -> list[dict[str, Any]]:
        """
        Get daily usage trend

        Args:
            tenant_id: Tenant UUID
            days: Number of days to retrieve
            agent_id: Filter by agent (optional)

        Returns:
            list: Daily usage data
        """
        end_date = datetime.now(UTC).date()
        start_date = end_date - timedelta(days=days)

        match: dict = {
            "tenant_id": str(tenant_id),
            "date": {"$gte": start_date, "$lte": end_date},
        }
        if agent_id:
            match["agent_id"] = str(agent_id)

        rows = (
            await UsageAnalytics.get_motor_collection()
            .aggregate(
                [
                    {"$match": match},
                    {
                        "$group": {
                            "_id": "$date",
                            "total_count": {"$sum": "$total_count"},
                            "credits_consumed": {"$sum": "$credits_consumed"},
                        }
                    },
                    {"$sort": {"_id": 1}},
                ]
            )
            .to_list(length=None)
        )

        return [
            {
                "date": row["_id"].isoformat() if hasattr(row["_id"], "isoformat") else str(row["_id"]),
                "total_interactions": int(row.get("total_count") or 0),
                "total_credits_used": int(row.get("credits_consumed") or 0),
            }
            for row in rows
        ]

    async def get_agent_usage_breakdown(
        self, tenant_id: UUID, start_date: datetime | None = None, end_date: datetime | None = None
    ) -> list[dict[str, Any]]:
        """
        Get usage breakdown by agent

        Args:
            tenant_id: Tenant UUID
            start_date: Start date
            end_date: End date

        Returns:
            list: Agent usage breakdown
        """
        if end_date is None:
            end_date = datetime.now(UTC)
        if start_date is None:
            start_date = end_date - timedelta(days=30)

        rows = (
            await UsageAnalytics.get_motor_collection()
            .aggregate(
                [
                    {
                        "$match": {
                            "tenant_id": str(tenant_id),
                            "agent_id": {"$ne": None},
                            "date": {"$gte": _to_date(start_date), "$lte": _to_date(end_date)},
                        }
                    },
                    {
                        "$group": {
                            "_id": "$agent_id",
                            "total_interactions": {"$sum": "$total_count"},
                            "total_credits": {"$sum": "$credits_consumed"},
                        }
                    },
                    {"$sort": {"total_credits": -1}},
                ]
            )
            .to_list(length=None)
        )

        # Batch-load agent names (Mongo has no join)
        from beanie.operators import In

        agent_ids = [row["_id"] for row in rows]
        agents_by_id = {}
        if agent_ids:
            agent_docs = await Agent.find(In(Agent.id, agent_ids)).to_list()
            agents_by_id = {a.id: a for a in agent_docs}

        return [
            {
                "agent_id": str(row["_id"]),
                "agent_name": agents_by_id[row["_id"]].agent_name if row["_id"] in agents_by_id else None,
                "total_interactions": int(row.get("total_interactions") or 0),
                "total_credits_used": int(row.get("total_credits") or 0),
            }
            for row in rows
        ]

    async def get_action_type_breakdown(
        self, tenant_id: UUID, start_date: datetime | None = None, end_date: datetime | None = None
    ) -> dict[str, int]:
        """
        Get usage breakdown by action type

        Args:
            tenant_id: Tenant UUID
            start_date: Start date
            end_date: End date

        Returns:
            dict: Action type breakdown
        """
        if end_date is None:
            end_date = datetime.now(UTC)
        if start_date is None:
            start_date = end_date - timedelta(days=30)

        rows = (
            await CreditTransaction.get_motor_collection()
            .aggregate(
                [
                    {
                        "$match": {
                            "tenant_id": str(tenant_id),
                            "transaction_type": TransactionType.USAGE.value,
                            "created_at": {"$gte": start_date, "$lte": end_date},
                        }
                    },
                    {
                        "$group": {
                            "_id": "$reference_type",
                            "count": {"$sum": 1},
                            "total_credits": {"$sum": {"$abs": "$amount"}},
                        }
                    },
                ]
            )
            .to_list(length=None)
        )

        return {
            (row["_id"] if row["_id"] else "unknown"): {
                "count": int(row.get("count") or 0),
                "total_credits": int(row.get("total_credits") or 0),
            }
            for row in rows
        }

    async def get_peak_usage_times(self, tenant_id: UUID, days: int = 7) -> dict[str, Any]:
        """
        Get peak usage times analysis

        Args:
            tenant_id: Tenant UUID
            days: Number of days to analyze

        Returns:
            dict: Peak usage analysis
        """
        end_date = datetime.now(UTC)
        start_date = end_date - timedelta(days=days)

        rows = (
            await CreditTransaction.get_motor_collection()
            .aggregate(
                [
                    {
                        "$match": {
                            "tenant_id": str(tenant_id),
                            "created_at": {"$gte": start_date, "$lte": end_date},
                        }
                    },
                    {
                        "$group": {
                            "_id": {"$hour": "$created_at"},
                            "count": {"$sum": 1},
                        }
                    },
                    {"$sort": {"count": -1}},
                ]
            )
            .to_list(length=None)
        )

        hourly_distribution = {int(row["_id"]): int(row["count"]) for row in rows}
        peak_hour = max(hourly_distribution.items(), key=lambda x: x[1])[0] if hourly_distribution else 0

        return {"peak_hour": peak_hour, "hourly_distribution": hourly_distribution, "analysis_period_days": days}

    async def export_usage_report(
        self,
        tenant_id: UUID,
        start_date: datetime | date | None = None,
        end_date: datetime | date | None = None,
        format: str = "json",
    ) -> dict[str, Any]:
        """
        Export comprehensive usage report

        Args:
            tenant_id: Tenant UUID
            start_date: Start date (defaults to 30 days ago)
            end_date: End date (defaults to today)
            format: Export format (json, csv)

        Returns:
            dict: Complete usage report
        """
        # Set defaults for None values
        if end_date is None:
            end_date = datetime.now(UTC)
        if start_date is None:
            start_date = (
                end_date - timedelta(days=30)
                if isinstance(end_date, datetime)
                else datetime.combine(end_date, datetime.min.time()) - timedelta(days=30)
            )

        # Calculate days for daily trend
        start_dt = start_date if isinstance(start_date, datetime) else datetime.combine(start_date, datetime.min.time())
        end_dt = end_date if isinstance(end_date, datetime) else datetime.combine(end_date, datetime.min.time())
        days = (end_dt - start_dt).days or 30

        summary = await self.get_usage_summary(tenant_id, start_date, end_date)
        daily_trend = await self.get_daily_usage_trend(tenant_id, days=days)
        agent_breakdown = await self.get_agent_usage_breakdown(tenant_id, start_date, end_date)
        action_breakdown = await self.get_action_type_breakdown(tenant_id, start_date, end_date)

        # Format dates for output
        start_iso = start_date.isoformat() if hasattr(start_date, "isoformat") else str(start_date)
        end_iso = end_date.isoformat() if hasattr(end_date, "isoformat") else str(end_date)

        return {
            "report_metadata": {
                "tenant_id": str(tenant_id),
                "generated_at": datetime.now(UTC).isoformat(),
                "period": {"start_date": start_iso, "end_date": end_iso},
                "format": format,
            },
            "summary": summary,
            "daily_trend": daily_trend,
            "agent_breakdown": agent_breakdown,
            "action_type_breakdown": action_breakdown,
        }
