"""Per-client opt-out from automated follow-up messaging (TRD S7/H9 — BRD §09
Meta spam-ban risk: every automation sequence must offer a clear opt-out, and
Engine Room must honor it for every future trigger, not just the sequence
active when the client opted out)."""

from datetime import datetime
from typing import Optional

from pydantic import Field
from pymongo import IndexModel

from src.models_mongo.base import MongoBaseDocument


class AutomationOptOut(MongoBaseDocument):
    """A client who has opted out of all automated follow-up messaging."""

    tenant_id: str
    # Which bot this opt-out applies to. Nullable for rows created before the
    # multi-bot migration backfilled it -- treat null as "Bot #1". Scoped per
    # bot (not tenant-wide) since each bot has its own independent CRM
    # clients and automation sequences.
    bot_id: Optional[str] = None
    client_id: str
    reason: Optional[str] = None
    opted_out_at: datetime = Field(default_factory=datetime.utcnow)

    class Settings:
        name = "automation_opt_outs"
        indexes = [
            IndexModel(["tenant_id", "bot_id", "client_id"], name="unique_tenant_bot_client", unique=True),
        ]
