"""App Review model — individual app store review with sentiment/topic analysis results."""

from datetime import datetime
from enum import Enum
from typing import Any

from src.models_mongo.base import MongoBaseDocument

class ReviewSentiment(str, Enum):
    """Review sentiment categories."""

    POSITIVE = "positive"
    NEGATIVE = "negative"
    NEUTRAL = "neutral"
    MIXED = "mixed"

class AppReview(MongoBaseDocument):
    """Individual app store review with sentiment/topic analysis results."""

    app_store_source_id: str
    review_id: str
    author_name: str | None = None
    rating: int
    title: str | None = None
    content: str
    language: str | None = None
    country: str | None = None
    app_version: str | None = None
    device_type: str | None = None
    review_date: datetime
    thumbs_up_count: int | None = 0
    sentiment: str | None = None
    sentiment_score: float | None = None
    topics: dict[str, Any] | None = None
    issues: dict[str, Any] | None = None
    features_mentioned: dict[str, Any] | None = None
    has_response: bool = False
    response_text: str | None = None
    response_date: datetime | None = None

    class Settings:
        name = "app_reviews"
