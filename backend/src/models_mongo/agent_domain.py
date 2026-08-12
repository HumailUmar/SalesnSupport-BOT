"""AgentDomain Document model — custom domain/subdomain configuration for publicly hosted agents."""

from datetime import datetime
from typing import Any

from beanie import Indexed
from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class AgentDomain(MongoBaseDocument):
    """Custom domain / subdomain configuration for publicly hosted agents, including SSL and DNS verification."""

    tenant_id: Indexed(str)
    agent_id: Indexed(str)
    domain: str | None = None
    subdomain: Indexed(str, unique=True)
    is_custom_domain: bool = False
    is_verified: bool = False
    verification_token: str | None = None
    verification_method: str | None = None
    ssl_enabled: bool = True
    ssl_certificate: str | None = None
    dns_records: str | None = None
    status: str = "pending"
    last_verified_at: datetime | None = None
    error_message: str | None = None
    chat_page_config: dict[str, Any] | None = None

    class Settings:
        name = "agent_domains"
        indexes = [
            IndexModel(["domain"], name="ix_agent_domains_domain", unique=True, sparse=True),
        ]
