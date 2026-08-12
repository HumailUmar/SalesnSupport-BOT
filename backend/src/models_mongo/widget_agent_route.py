"""WidgetAgentRoute model — maps org IDs to agents for per-org routing."""

from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument

class WidgetAgentRoute(MongoBaseDocument):
    """Maps an external org ID to a specific agent for a given widget, for per-org routing."""

    widget_id: str
    external_org_id: str
    agent_id: str

    class Settings:
        name = "widget_agent_routes"
        # A single index here, not two — MongoDB rejects a second index with an identical
        # key pattern regardless of name/uniqueness, and the live database already has this
        # one (non-unique; uniqueness for widget_id+external_org_id is enforced at the
        # application level in widgets.py, not via a DB constraint).
        indexes = [
            IndexModel(["widget_id", "external_org_id"], name="ix_widget_agent_routes_lookup"),
        ]
