"""Aggregated app-review analytics (ratings, sentiment, topics, issues) over a time period."""

from datetime import datetime
from enum import Enum
from typing import Any

from src.models_mongo.base import MongoBaseDocument

class PeriodType(str, Enum):
    """Analytics period types."""

    DAILY = "daily"
    WEEKLY = "weekly"
    MONTHLY = "monthly"

class SentimentTrend(str, Enum):
    """Sentiment trend directions."""

    IMPROVING = "improving"
    DECLINING = "declining"
    STABLE = "stable"

class ReviewAnalytics(MongoBaseDocument):
    """Aggregated app-review analytics (ratings, sentiment, topics, issues) over a time period."""

    app_store_source_id: str
    period_type: str
    period_start: datetime
    period_end: datetime
    total_reviews: int = 0
    average_rating: float | None = None
    rating_distribution: dict[str, Any] | None = None
    sentiment_distribution: dict[str, Any] | None = None
    sentiment_trend: str | None = None
    top_topics: list[Any] | None = None
    top_issues: list[Any] | None = None
    top_features: list[Any] | None = None
    rating_change: float | None = None
    review_volume_change: float | None = None

    class Settings:
        name = "review_analytics"

    def to_dict(self, exclude: set[str] | None = None) -> dict:
        """Convert to dictionary, adding computed trend fields."""
        data = super().to_dict(exclude=exclude)

        data["has_positive_trend"] = self.sentiment_trend == SentimentTrend.IMPROVING.value
        data["has_negative_trend"] = self.sentiment_trend == SentimentTrend.DECLINING.value
        data["rating_improved"] = self.rating_change is not None and self.rating_change > 0
        data["volume_increased"] = self.review_volume_change is not None and self.review_volume_change > 0

        return data

    @property
    def positive_percentage(self) -> float | None:
        """Calculate percentage of positive reviews."""
        if not self.sentiment_distribution:
            return None

        positive = self.sentiment_distribution.get("positive", 0)
        if self.total_reviews == 0:
            return 0.0

        return (positive / self.total_reviews) * 100

    @property
    def negative_percentage(self) -> float | None:
        """Calculate percentage of negative reviews."""
        if not self.sentiment_distribution:
            return None

        negative = self.sentiment_distribution.get("negative", 0)
        if self.total_reviews == 0:
            return 0.0

        return (negative / self.total_reviews) * 100
