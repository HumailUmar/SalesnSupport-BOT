"""AgentRating Document model — user likes/dislikes for agents."""

from beanie import Indexed
from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class AgentRating(MongoBaseDocument):
    """User likes/dislikes for agents."""

    agent_id: Indexed(str)
    user_id: Indexed(str)
    rating: str

    class Settings:
        name = "agent_ratings"
        indexes = [IndexModel([("agent_id", 1), ("user_id", 1)], unique=True, name="uq_agent_user_rating")]
