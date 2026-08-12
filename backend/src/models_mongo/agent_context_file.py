"""AgentContextFile Document model — files providing permanent context to an agent's system prompt."""

from beanie import Indexed

from src.models_mongo.base import MongoBaseDocument

class AgentContextFile(MongoBaseDocument):
    """Files providing permanent context automatically included in an agent's system prompt."""

    tenant_id: Indexed(str)
    agent_id: Indexed(str)
    filename: str
    file_type: str
    file_size: int
    s3_key: str
    s3_bucket: str
    extracted_text: str | None = None
    extraction_status: Indexed(str) = "PENDING"
    extraction_error: str | None = None
    display_order: int = 0

    class Settings:
        name = "agent_context_files"
