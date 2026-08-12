"""Diagram model for storing generated diagram specs and assets."""

from typing import Any

from src.models_mongo.base import MongoBaseDocument

class Diagram(MongoBaseDocument):
    """Generated technical diagram (architecture/flowchart/sequence) spec and rendered asset keys."""

    tenant_id: str
    agent_id: str | None = None
    conversation_id: str | None = None
    message_id: str | None = None
    title: str
    description: str | None = None
    diagram_type: str
    style: int | None = None
    spec: dict[str, Any]
    svg_key: str | None = None
    png_key: str | None = None

    class Settings:
        name = "diagrams"
