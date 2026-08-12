"""Persist and aggregate RAG retrieval logs."""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from typing import Any

from app.knowledge.rerank import RankedChunk
from app.mongo.documents.retrieval_log import RetrievalLog


def _hits_summary(chunks: list[RankedChunk], *, limit: int = 10) -> list[dict]:
    out: list[dict] = []
    for c in chunks[:limit]:
        out.append(
            {
                "document_id": c.document_id,
                "chunk_index": c.chunk_index,
                "title": c.title,
                "vector_score": round(c.vector_score, 4),
                "keyword_score": round(c.keyword_score, 4),
                "fused_score": round(c.fused_score, 4),
                "rerank_score": round(c.rerank_score, 4),
                "final_score": round(c.final_score, 4),
            }
        )
    return out


class RetrievalLogService:
    def __init__(self, db: Any = None) -> None:
        pass

    async def record(
        self,
        *,
        query: str,
        knowledge_base_id: str | None,
        user_id: str | None,
        retrieval_mode: str,
        hit_count: int,
        duration_ms: int,
        hits: list[RankedChunk],
        query_variant_count: int = 1,
        conversation_id: str | None = None,
        source: str = "chat",
    ) -> None:
        row = RetrievalLog(
            query=(query or "")[:4000],
            knowledge_base_id=knowledge_base_id,
            user_id=user_id,
            conversation_id=conversation_id,
            source=source,
            query_variant_count=max(1, query_variant_count),
            retrieval_mode=retrieval_mode or "hybrid",
            hit_count=hit_count,
            zero_result=hit_count <= 0,
            duration_ms=max(0, duration_ms),
            hits_summary=_hits_summary(hits) if hits else [],
        )
        await row.insert()

    async def get_stats(
        self, *, user_id: str | None = None, days: int = 7
    ) -> dict:
        since = datetime.now(timezone.utc) - timedelta(days=max(1, min(days, 90)))
        criteria: list[Any] = [RetrievalLog.created_at >= since]
        if user_id:
            criteria.append(RetrievalLog.user_id == user_id)

        total = await RetrievalLog.find(*criteria).count()
        zero_count = await RetrievalLog.find(*criteria, RetrievalLog.zero_result == True).count()  # noqa: E712

        match: dict[str, Any] = {"created_at": {"$gte": since}}
        if user_id:
            match["user_id"] = user_id
        collection = RetrievalLog.get_motor_collection()

        avg_pipeline = [{"$match": match}, {"$group": {"_id": None, "avg_ms": {"$avg": "$duration_ms"}}}]
        avg_ms = 0.0
        async for row in collection.aggregate(avg_pipeline):
            avg_ms = row.get("avg_ms") or 0.0

        zero_match = dict(match)
        zero_match["zero_result"] = True
        top_zero_pipeline = [
            {"$match": zero_match},
            {"$group": {"_id": "$query", "count": {"$sum": 1}}},
            {"$sort": {"count": -1}},
            {"$limit": 10},
        ]
        zero_queries = [
            {"query": (row["_id"] or "")[:200], "count": int(row["count"])}
            async for row in collection.aggregate(top_zero_pipeline)
        ]

        return {
            "period_days": days,
            "total_searches": int(total),
            "zero_result_count": int(zero_count),
            "zero_result_rate": round(zero_count / total, 4) if total else 0.0,
            "avg_duration_ms": round(float(avg_ms), 1),
            "top_zero_result_queries": zero_queries,
        }


class RetrievalTimer:
    """Simple wall-clock timer for retrieval logging."""

    def __init__(self) -> None:
        self._start = time.perf_counter()

    @property
    def elapsed_ms(self) -> int:
        return int((time.perf_counter() - self._start) * 1000)
