"""Association table linking agents to projects (many-to-many)."""

from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class ProjectAgent(MongoBaseDocument):
    """Association linking an agent to a project (many-to-many); tenant is enforced via Project/Agent."""

    project_id: str
    agent_id: str

    class Settings:
        name = "project_agents"
        indexes = [
            IndexModel(["project_id", "agent_id"], name="uq_project_agent", unique=True),
        ]
