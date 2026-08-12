"""Local fallback records for CRM Bridge operations (`crm_bridge_service.py`).

The real CRM is an external CodeIgniter 3.1 system (`CRM_API_URL`) that isn't
configured in every environment this backend runs in. When it's unreachable,
`CRMBridgeService` degrades to creating/reading these local records instead
of either raising (which would break the bot's payment->order flow) or
returning a stateless pseudo-response that can never be looked up again
(which broke "what's the status of my order?" on a later message/
conversation -- there was nothing durable to find). Once real CRM
credentials are configured, new clients/orders go through the real CRM
again; these only ever hold data created while it was unreachable.
"""

from datetime import date

from beanie import Indexed
from pydantic import Field

from src.models_mongo.base import MongoBaseDocument


class LocalCrmClient(MongoBaseDocument):
    """Fallback for `CRMBridgeService.create_client`/`find_client`."""

    tenant_id: Indexed(str)  # type: ignore[valid-type]
    # Which bot this CRM client belongs to. Nullable for rows created before
    # the multi-bot migration backfilled it -- treat null as "Bot #1".
    bot_id: Indexed(str) | None = None  # type: ignore[valid-type]
    phone_number: Indexed(str)  # type: ignore[valid-type]
    full_name: str
    email: str | None = None
    nationality: str | None = None
    # Tenant-defined client details. Replaces `university`/`degree` as
    # first-class fields — those are kept below, written in lockstep, so
    # anything still reading them keeps working and rollback stays possible.
    attributes: dict[str, str] = Field(default_factory=dict)
    university: str | None = None
    degree: str | None = None
    category: str | None = None

    class Settings:
        name = "local_crm_clients"


class LocalCrmOrder(MongoBaseDocument):
    """Fallback for `CRMBridgeService.create_order`/`get_order`/`list_orders`/`update_order`."""

    tenant_id: Indexed(str)  # type: ignore[valid-type]
    # Which bot this CRM order belongs to. Nullable for rows created before
    # the multi-bot migration backfilled it -- treat null as "Bot #1".
    bot_id: Indexed(str) | None = None  # type: ignore[valid-type]
    client_id: Indexed(str)  # type: ignore[valid-type]
    conversation_id: str | None = None
    task_name: str
    task_type: str = "assignment"
    agreed_price: float
    status: str = "Pending_CRM_Sync"
    payment_status: str = "pending"
    deadline: date
    revised_deadline: date | None = None
    # See LocalCrmClient.attributes — same pattern, same reason.
    attributes: dict[str, str] = Field(default_factory=dict)
    university: str | None = None
    degree: str | None = None
    is_instalment: bool = False
    urgency_level: str = "normal"
    comments: list[str] = []

    class Settings:
        name = "local_crm_orders"

    def is_active_status(self) -> bool:
        return self.status not in ("Completed", "Cancelled")
