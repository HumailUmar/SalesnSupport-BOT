"""Support-mode client roster — `services/support_client_directory.py`.

Support Bot Script §2 defaults to support mode only when the client *has an
existing active order*, and §3 will not answer a support query before
identifying which order it is about. So the demo's client picker has to offer
clients who genuinely have a `LocalCrmOrder`; it used to offer two fixtures
("Ayesha", "Bilal") that existed in no CRM, which made the entire support path
unreachable from the demo.

Integration tests — the roster is derived from the `conversations` collection,
so these need the Mongo test database. The Engine Room half is a stub client,
so no HTTP happens.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.mongo.documents.conversation import Conversation
from app.services import support_client_directory


PRODUCT = "prod-support-directory"


class _StubCrm:
    """Stands in for `CrmClient.get_orders` — the only method used."""

    def __init__(self, orders_by_client: dict[str, list[dict]] | None = None, *, raises: bool = False):
        self._orders = orders_by_client or {}
        self._raises = raises
        self.calls: list[str] = []

    async def get_orders(self, client_id: str) -> list[dict]:
        self.calls.append(client_id)
        if self._raises:
            raise RuntimeError("engine room down")
        return self._orders.get(client_id, [])


async def _conversation(
    *,
    client_id: str,
    order_id: str | None,
    crm_client_id: str | None = None,
    client_name: str | None = None,
    task: str = "Marketing Assignment",
    updated_at: datetime | None = None,
    product_id: str = PRODUCT,
) -> Conversation:
    conversation = Conversation(
        id=str(uuid.uuid4()),
        product_id=product_id,
        client_id=client_id,
        client_name=client_name,
        order_id=order_id,
        crm_client_id=crm_client_id,
        pending_order_task=task,
        confirmed_order_snapshot=(
            {"id": order_id, "task": task, "price": 1200.0, "status": "in_progress"}
            if order_id
            else None
        ),
        updated_at=updated_at or datetime.now(timezone.utc),
    )
    await conversation.insert()
    return conversation


# ─── Who appears at all ────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_only_clients_with_a_created_order_are_listed():
    """An `order_id` is the record that `POST /api/bot/payment/confirmed`
    created a `LocalCrmOrder`. No order, no support mode, no picker entry."""
    await _conversation(client_id="+971500000001", order_id="ord-1")
    await _conversation(client_id="+971500000002", order_id=None)

    clients = await support_client_directory.list_support_clients(
        product_id=PRODUCT, refresh=False
    )

    assert [c["phone"] for c in clients] == ["+971500000001"]


@pytest.mark.asyncio
async def test_other_products_are_not_listed():
    await _conversation(client_id="+971500000001", order_id="ord-1")
    await _conversation(
        client_id="+971500000009", order_id="ord-9", product_id="some-other-product"
    )

    clients = await support_client_directory.list_support_clients(
        product_id=PRODUCT, refresh=False
    )

    assert [c["phone"] for c in clients] == ["+971500000001"]


@pytest.mark.asyncio
async def test_one_client_saved_two_ways_is_one_row():
    """`971501234567` and `+971 50 123 4567` are one human. Listing them twice
    is how a demo ends up with two conversations for one person."""
    await _conversation(client_id="971501234567", order_id="ord-1")
    await _conversation(client_id="+971 50 123 4567", order_id="ord-2")

    clients = await support_client_directory.list_support_clients(
        product_id=PRODUCT, refresh=False
    )

    assert len(clients) == 1
    assert clients[0]["phone"] == "+971501234567"
    assert {o["id"] for o in clients[0]["orders"]} == {"ord-1", "ord-2"}


@pytest.mark.asyncio
async def test_non_phone_visitor_token_is_kept_verbatim():
    await _conversation(client_id="visitor_9f2a3b", order_id="ord-1")

    clients = await support_client_directory.list_support_clients(
        product_id=PRODUCT, refresh=False
    )

    assert clients[0]["phone"] == "visitor_9f2a3b"


@pytest.mark.asyncio
async def test_most_recent_non_empty_name_wins():
    """Conversations are walked newest-first, so a client who gave their name
    once and not again keeps it."""
    old = datetime.now(timezone.utc) - timedelta(days=5)
    await _conversation(
        client_id="+971500000001", order_id="ord-1", client_name="Ahmed",
        crm_client_id="crm-1", updated_at=old,
    )
    await _conversation(
        client_id="+971500000001", order_id="ord-2", client_name=None, crm_client_id=None
    )

    clients = await support_client_directory.list_support_clients(
        product_id=PRODUCT, refresh=False
    )

    assert clients[0]["client_name"] == "Ahmed"
    assert clients[0]["crm_client_id"] == "crm-1"


# ─── Live enrichment from Engine Room ──────────────────────────────────


@pytest.mark.asyncio
async def test_live_orders_replace_the_local_snapshot():
    """`confirmed_order_snapshot` is a point-in-time copy taken at payment; the
    status moves afterwards. A picker that exists to demo status lookups must
    not show a stale one."""
    await _conversation(
        client_id="+971500000001", order_id="ord-1", crm_client_id="crm-1"
    )
    crm = _StubCrm({"crm-1": [{"id": "ord-1", "task": "Marketing Assignment", "status": "delivered"}]})

    clients = await support_client_directory.list_support_clients(
        product_id=PRODUCT, crm_client=crm, refresh=True
    )

    assert crm.calls == ["crm-1"]
    assert clients[0]["orders"][0]["status"] == "delivered"
    assert clients[0]["source"] == "engine_room"


@pytest.mark.asyncio
async def test_crm_failure_degrades_to_the_local_snapshot():
    """Fail-open: an outage must not empty the picker."""
    await _conversation(
        client_id="+971500000001", order_id="ord-1", crm_client_id="crm-1"
    )
    crm = _StubCrm(raises=True)

    clients = await support_client_directory.list_support_clients(
        product_id=PRODUCT, crm_client=crm, refresh=True
    )

    assert clients[0]["orders"][0]["id"] == "ord-1"
    assert clients[0]["source"] == "local"


@pytest.mark.asyncio
async def test_empty_crm_response_keeps_the_local_snapshot():
    """`get_orders` is itself fail-open and returns `[]` on a transport error,
    so an empty list is ambiguous — an order we KNOW was created is better
    evidence than an empty list of unknown provenance."""
    await _conversation(
        client_id="+971500000001", order_id="ord-1", crm_client_id="crm-1"
    )
    crm = _StubCrm({"crm-1": []})

    clients = await support_client_directory.list_support_clients(
        product_id=PRODUCT, crm_client=crm, refresh=True
    )

    assert clients[0]["orders"][0]["id"] == "ord-1"
    assert clients[0]["source"] == "local"


@pytest.mark.asyncio
async def test_refresh_false_makes_no_crm_calls():
    await _conversation(
        client_id="+971500000001", order_id="ord-1", crm_client_id="crm-1"
    )
    crm = _StubCrm({"crm-1": [{"id": "ord-1", "status": "delivered"}]})

    clients = await support_client_directory.list_support_clients(
        product_id=PRODUCT, crm_client=crm, refresh=False
    )

    assert crm.calls == []
    assert clients[0]["source"] == "local"


@pytest.mark.asyncio
async def test_client_with_no_crm_id_is_listed_but_not_enriched():
    await _conversation(client_id="+971500000001", order_id="ord-1", crm_client_id=None)
    crm = _StubCrm()

    clients = await support_client_directory.list_support_clients(
        product_id=PRODUCT, crm_client=crm, refresh=True
    )

    assert crm.calls == []
    assert clients[0]["phone"] == "+971500000001"
