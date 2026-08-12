"""
Health Reporter — Generates knowledge base health statistics.

Aggregates article counts, staleness distribution, category coverage,
and compilation history into a health report.
"""

import logging
from datetime import UTC, datetime, timedelta


from src.models_mongo.wiki_article import WikiArticle, WikiCompilationJob

logger = logging.getLogger(__name__)


class HealthReporter:
    """Generates health reports for a knowledge base's wiki."""

    async def generate_report(self, knowledge_base_id: str, tenant_id: str) -> dict:
        """Generate a comprehensive health report for a knowledge base wiki."""

        # Article stats — fetch published articles once, aggregate in Python
        # (Mongo has no cheap server-side avg/min/max without an aggregation
        # pipeline, and KB article counts are small enough for this to be fine).
        articles = await WikiArticle.find(
            WikiArticle.knowledge_base_id == knowledge_base_id,
            WikiArticle.tenant_id == tenant_id,
            WikiArticle.status == "published",
        ).to_list()

        total = len(articles)
        staleness_scores = [a.staleness_score for a in articles]
        avg_staleness = sum(staleness_scores) / total if total else 0.0
        min_staleness = min(staleness_scores) if staleness_scores else 0.0
        max_staleness = max(staleness_scores) if staleness_scores else 0.0

        # Category distribution
        categories: dict[str, int] = {}
        for article in articles:
            categories[article.category] = categories.get(article.category, 0) + 1

        # Staleness distribution
        now = datetime.now(UTC)
        fresh_count = sum(1 for s in staleness_scores if s < 0.3)
        stale_count = sum(1 for s in staleness_scores if s > 0.7)

        # Recent compilations (last 7 days)
        week_ago = now - timedelta(days=7)
        recent_compilations = await WikiCompilationJob.find(
            WikiCompilationJob.knowledge_base_id == knowledge_base_id,
            WikiCompilationJob.tenant_id == tenant_id,
            WikiCompilationJob.created_at >= week_ago,
        ).count()

        health_score = max(0.0, min(1.0, 1.0 - avg_staleness))

        return {
            "knowledge_base_id": knowledge_base_id,
            "generated_at": now.isoformat(),
            "health_score": round(health_score, 2),
            "total_articles": total,
            "avg_staleness": round(avg_staleness, 2),
            "min_staleness": round(min_staleness, 2),
            "max_staleness": round(max_staleness, 2),
            "categories": categories,
            "freshness_distribution": {
                "fresh": fresh_count,
                "moderate": total - fresh_count - stale_count,
                "stale": stale_count,
            },
            "recent_compilations_7d": recent_compilations,
        }
