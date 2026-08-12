"""Dashboard statistics service — computed KPIs and trends."""

from datetime import datetime, timedelta, timezone
from typing import Any

from app.mongo.documents.conversation import Conversation
from app.mongo.documents.customer import CustomerConfig
from app.mongo.documents.knowledge import Document, KnowledgeBase
from app.mongo.documents.message import Message
from app.mongo.documents.skill import Skill
from app.schemas.dashboard import (
    AgentStats,
    AgentStatsResponse,
    DashboardActivity,
    DashboardStatsResponse,
    DashboardTrends,
    StatsOverviewResponse,
    TrendDatapoint,
    TrendsResponse,
)


class DashboardService:
    """Mongo cutover note: Document has no `user_id` of its own (only
    `knowledge_base_id`), and Message has no `user_id` scoping either (only
    `conversation_id`) -- both cross-collection filters that used to be a
    single SQL JOIN are now a two-step lookup (fetch owning ids first, then
    filter on them) since Mongo has no cross-collection join in a plain find."""

    def __init__(self, db: Any = None) -> None:
        pass

    async def _kb_ids_for_user(self, user_id: str) -> list[str]:
        kbs = await KnowledgeBase.find(KnowledgeBase.owner_user_id == user_id).to_list()
        return [k.id for k in kbs]

    async def _conv_ids_for_user(self, user_id: str) -> list[str]:
        cursor = Conversation.get_motor_collection().find(
            {"user_id": user_id}, {"_id": 1}
        )
        return [doc["_id"] async for doc in cursor]

    async def get_stats(self, user_id: str | None = None) -> DashboardStatsResponse:
        now = datetime.now(timezone.utc)
        today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)

        if user_id is not None:
            conv_ids = await self._conv_ids_for_user(user_id)
            kb_ids = await self._kb_ids_for_user(user_id)
            total_conv = await Conversation.find(Conversation.user_id == user_id).count()
            active_conv = await Conversation.find(
                Conversation.user_id == user_id, Conversation.status == "ACTIVE"
            ).count()
            total_agents = await CustomerConfig.find(CustomerConfig.user_id == user_id).count()
            total_docs = await Document.find({"knowledge_base_id": {"$in": kb_ids}}).count() if kb_ids else 0
            total_skills = await Skill.find(Skill.user_id == user_id).count()
            messages_today = (
                await Message.find(
                    {"conversation_id": {"$in": conv_ids}},
                    Message.created_at >= today_start,
                ).count()
                if conv_ids
                else 0
            )
        else:
            total_conv = await Conversation.find_all().count()
            active_conv = await Conversation.find(Conversation.status == "ACTIVE").count()
            total_agents = await CustomerConfig.find_all().count()
            total_docs = await Document.find_all().count()
            total_skills = await Skill.find_all().count()
            messages_today = await Message.find(Message.created_at >= today_start).count()

        return DashboardStatsResponse(
            total_conversations=total_conv,
            active_conversations=active_conv,
            total_agents=total_agents,
            total_documents=total_docs,
            total_skills=total_skills,
            messages_today=messages_today,
            avg_response_time=0,
            satisfaction_rate=0,
            trends=DashboardTrends(),
        )

    async def get_overview(self, user_id: str | None = None, period_days: int = 30) -> StatsOverviewResponse:
        """Compute overview KPIs: totals, FRT, ART, resolution rate."""
        now = datetime.now(timezone.utc)
        today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        period_start = now - timedelta(days=period_days)

        user_criteria = [Conversation.user_id == user_id] if user_id is not None else []
        total_conv = await Conversation.find(*user_criteria).count()
        active_conv = await Conversation.find(*user_criteria, Conversation.status == "ACTIVE").count()
        closed_conv = await Conversation.find(
            *user_criteria, Conversation.created_at >= period_start, Conversation.status == "CLOSED"
        ).count()
        period_total = await Conversation.find(*user_criteria, Conversation.created_at >= period_start).count()

        resolution_rate = (closed_conv / period_total) if period_total > 0 else 0.0

        conv_ids = await self._conv_ids_for_user(user_id) if user_id is not None else None
        kb_ids = await self._kb_ids_for_user(user_id) if user_id is not None else None

        if conv_ids is not None:
            total_messages = await Message.find({"conversation_id": {"$in": conv_ids}}).count() if conv_ids else 0
            messages_today = (
                await Message.find(
                    {"conversation_id": {"$in": conv_ids}}, Message.created_at >= today_start
                ).count()
                if conv_ids
                else 0
            )
        else:
            total_messages = await Message.find_all().count()
            messages_today = await Message.find(Message.created_at >= today_start).count()

        total_agents = (
            await CustomerConfig.find(CustomerConfig.user_id == user_id).count()
            if user_id
            else await CustomerConfig.find_all().count()
        )
        total_docs = (
            (await Document.find({"knowledge_base_id": {"$in": kb_ids}}).count() if kb_ids else 0)
            if user_id
            else await Document.find_all().count()
        )
        total_skills = (
            await Skill.find(Skill.user_id == user_id).count()
            if user_id
            else await Skill.find_all().count()
        )

        frt = await self._compute_frt(user_id, period_start)
        art = await self._compute_art(user_id, period_start)

        return StatsOverviewResponse(
            total_conversations=total_conv,
            active_conversations=active_conv,
            closed_conversations=closed_conv,
            total_messages=total_messages,
            messages_today=messages_today,
            total_agents=total_agents,
            total_documents=total_docs,
            total_skills=total_skills,
            first_response_time_avg_seconds=frt,
            avg_response_time_seconds=art,
            resolution_rate=round(resolution_rate, 4),
        )

    async def get_trends(
        self, user_id: str | None = None, metric: str = "messages", days: int = 30
    ) -> TrendsResponse:
        """Get daily time-series for messages, conversations, or documents."""
        now = datetime.now(timezone.utc)
        start = now - timedelta(days=days)

        if metric == "messages":
            match: dict[str, Any] = {"created_at": {"$gte": start}}
            if user_id is not None:
                conv_ids = await self._conv_ids_for_user(user_id)
                match["conversation_id"] = {"$in": conv_ids}
            collection = Message.get_motor_collection()
        elif metric == "conversations":
            match = {"created_at": {"$gte": start}}
            if user_id is not None:
                match["user_id"] = user_id
            collection = Conversation.get_motor_collection()
        else:
            match = {"created_at": {"$gte": start}}
            if user_id is not None:
                kb_ids = await self._kb_ids_for_user(user_id)
                match["knowledge_base_id"] = {"$in": kb_ids}
            collection = Document.get_motor_collection()

        pipeline = [
            {"$match": match},
            {
                "$group": {
                    "_id": {"$dateToString": {"format": "%Y-%m-%d", "date": "$created_at"}},
                    "cnt": {"$sum": 1},
                }
            },
        ]
        data_map: dict[str, int] = {}
        async for row in collection.aggregate(pipeline):
            data_map[row["_id"]] = int(row["cnt"])

        data = []
        for i in range(days):
            d = (start + timedelta(days=i)).strftime("%Y-%m-%d")
            data.append(TrendDatapoint(date=d, count=data_map.get(d, 0)))

        return TrendsResponse(metric=metric, days=days, data=data)

    async def get_agent_stats(self, user_id: str | None = None) -> AgentStatsResponse:
        """Get per-agent (customer config) performance stats."""
        now = datetime.now(timezone.utc)
        today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)

        criteria = [CustomerConfig.user_id == user_id] if user_id is not None else []
        customers = await CustomerConfig.find(*criteria).to_list()

        agent_stats: list[AgentStats] = []
        for c in customers:
            total_conv = await Conversation.find(Conversation.product_id == c.id).count()
            active_conv = await Conversation.find(
                Conversation.product_id == c.id, Conversation.status == "ACTIVE"
            ).count()
            conv_ids = [
                doc["_id"]
                async for doc in Conversation.get_motor_collection().find(
                    {"product_id": c.id}, {"_id": 1}
                )
            ]
            msgs_today = (
                await Message.find(
                    {"conversation_id": {"$in": conv_ids}}, Message.created_at >= today_start
                ).count()
                if conv_ids
                else 0
            )
            art = await self._compute_art_for_customer(c.id)

            agent_stats.append(AgentStats(
                customer_id=c.id,
                customer_name=c.name,
                total_conversations=total_conv,
                active_conversations=active_conv,
                messages_today=msgs_today,
                avg_response_time_seconds=art,
            ))

        return AgentStatsResponse(agents=agent_stats)

    async def get_activities(
        self, user_id: str | None = None, limit: int = 10
    ) -> list[DashboardActivity]:
        activities: list[DashboardActivity] = []

        conv_criteria = [Conversation.user_id == user_id] if user_id is not None else []
        convs = (
            await Conversation.find(*conv_criteria)
            .sort(-Conversation.updated_at)
            .limit(limit)
            .to_list()
        )
        for conv in convs:
            title = conv.title or "New conversation"
            activities.append(
                DashboardActivity(
                    id=conv.id,
                    type="conversation",
                    description=f"Conversation: {title}",
                    timestamp=conv.updated_at,
                )
            )

        if user_id is not None:
            kb_ids = await self._kb_ids_for_user(user_id)
            doc_criteria = {"knowledge_base_id": {"$in": kb_ids}} if kb_ids else None
            docs = (
                await Document.find(doc_criteria).sort(-Document.created_at).limit(limit).to_list()
                if doc_criteria
                else []
            )
        else:
            docs = await Document.find_all().sort(-Document.created_at).limit(limit).to_list()
        for doc in docs:
            activities.append(
                DashboardActivity(
                    id=doc.id,
                    type="document",
                    description=f"Document: {doc.title}",
                    timestamp=doc.created_at,
                )
            )

        activities.sort(key=lambda a: a.timestamp, reverse=True)
        return activities[:limit]

    async def _compute_frt(self, user_id: str | None, period_start: datetime) -> float | None:
        """Average First Response Time: conversation.created_at to first assistant message."""
        conv_match: dict[str, Any] = {"created_at": {"$gte": period_start}}
        if user_id is not None:
            conv_match["user_id"] = user_id
        conv_ids = [
            doc["_id"]
            async for doc in Conversation.get_motor_collection().find(conv_match, {"_id": 1, "created_at": 1})
        ]
        if not conv_ids:
            return None
        conv_created_map = {
            doc["_id"]: doc["created_at"]
            async for doc in Conversation.get_motor_collection().find(
                {"_id": {"$in": conv_ids}}, {"_id": 1, "created_at": 1}
            )
        }

        pipeline = [
            {"$match": {"conversation_id": {"$in": conv_ids}, "role": "ASSISTANT"}},
            {"$group": {"_id": "$conversation_id", "first_assistant": {"$min": "$created_at"}}},
        ]
        gaps: list[float] = []
        async for row in Message.get_motor_collection().aggregate(pipeline):
            conv_created = conv_created_map.get(row["_id"])
            if conv_created is None:
                continue
            gaps.append((row["first_assistant"] - conv_created).total_seconds())
        return (sum(gaps) / len(gaps)) if gaps else None

    async def _compute_art(self, user_id: str | None, period_start: datetime) -> float | None:
        """Average Response Time: user message → next assistant message gap."""
        match: dict[str, Any] = {"role": "USER", "created_at": {"$gte": period_start}}
        if user_id is not None:
            conv_ids = await self._conv_ids_for_user(user_id)
            match["conversation_id"] = {"$in": conv_ids}

        user_msgs = (
            await Message.get_motor_collection()
            .find(match)
            .sort([("conversation_id", 1), ("created_at", 1)])
            .to_list(length=None)
        )
        if not user_msgs:
            return None

        total_gap = 0.0
        count = 0
        for um in user_msgs:
            next_doc = await Message.get_motor_collection().find_one(
                {
                    "conversation_id": um["conversation_id"],
                    "role": "ASSISTANT",
                    "created_at": {"$gt": um["created_at"]},
                },
                sort=[("created_at", 1)],
            )
            if next_doc is not None:
                total_gap += (next_doc["created_at"] - um["created_at"]).total_seconds()
                count += 1

        return total_gap / count if count > 0 else None

    async def _compute_art_for_customer(self, customer_id: str) -> float | None:
        """Average response time for a specific customer config."""
        conv_ids = [
            doc["_id"]
            async for doc in Conversation.get_motor_collection().find(
                {"product_id": customer_id}, {"_id": 1}
            )
        ]
        if not conv_ids:
            return None

        total_gap = 0.0
        count = 0
        for cid in conv_ids:
            user_msgs = (
                await Message.get_motor_collection()
                .find({"conversation_id": cid, "role": "USER"})
                .sort("created_at", 1)
                .to_list(length=None)
            )
            for um in user_msgs:
                next_doc = await Message.get_motor_collection().find_one(
                    {
                        "conversation_id": cid,
                        "role": "ASSISTANT",
                        "created_at": {"$gt": um["created_at"]},
                    },
                    sort=[("created_at", 1)],
                )
                if next_doc is not None:
                    total_gap += (next_doc["created_at"] - um["created_at"]).total_seconds()
                    count += 1

        return total_gap / count if count > 0 else None
