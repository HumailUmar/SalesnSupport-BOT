"""The roster of clients who actually have an order — support mode's "who".

Support mode (`Support_Bot_Script.pdf` §2–§3) only exists for a client Engine
Room already knows: §2 defaults to support when the client *has an existing
active order*, and §3 will not answer any support query before identifying
which order it is about. So a client with no `LocalCrmOrder` cannot exercise
any of it.

The demo UI used to offer two hardcoded fixtures ("Ayesha", "Bilal") that
existed in no CRM at all, which meant picking either one produced a client
`find_client` returned `{}` for — `detect_mode` fell through to its new-client
default and the entire support path was unreachable from the demo. This module
replaces them with the real thing.

**Why the roster is derived locally.** Engine Room has no "list the clients
for this bot" route (requested — `SUPPORT_BOT_IMPLEMENTATION.md` §12.2), so the
set of clients comes from this module's own `conversations`: a conversation
with an `order_id` is one that reached `POST /api/bot/payment/confirmed` and
created a `LocalCrmOrder` over there. That is exactly the "order created"
condition, recorded at the moment it happened.

**Why the orders are then fetched live.** `confirmed_order_snapshot` is a
point-in-time copy taken at payment; the order's *status* moves afterwards (in
progress → delivered → feedback), and showing a stale status in a picker that
exists to demonstrate order-status lookups would be self-defeating. Each client
is enriched from `GET /crm/client/{id}/orders?active_only=true`, i.e. from
`local_crm_orders` itself. Enrichment is **fail-open**: a CRM outage degrades
the row to its local snapshot (`source="local"`) rather than emptying the
picker, matching `crm_client.py`'s policy for every read path.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

from loguru import logger

from app.mongo.documents.conversation import Conversation
from app.services.crm_client import CrmClient, normalize_phone

# One client with an unbounded order history would otherwise put every order
# it ever had into a dropdown label.
MAX_ORDERS_PER_CLIENT = 5

# Enrichment is one Engine Room round trip per distinct client. Bounded so a
# product with a long client list can't turn one picker refresh into hundreds
# of sequential calls; beyond this the tail degrades to local snapshots.
MAX_ENRICHED_CLIENTS = 25

# Concurrency for those round trips -- the calls are independent and each one
# is a full HTTP request, so serialising 25 of them is the difference between
# a snappy picker and a visibly slow one.
_ENRICH_CONCURRENCY = 5


def _utc_iso(value: datetime | None) -> str | None:
    """Mongo hands back NAIVE UTC (the Motor client isn't tz_aware), so a bare
    ``.isoformat()`` yields an offset-less string every UI then renders as
    local time. Same fix as ``api/widget.py``'s own ``_utc_iso``."""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


def _order_from_snapshot(conversation: Conversation) -> dict[str, Any] | None:
    """The local point-in-time copy, used only when Engine Room is unreachable."""
    if not conversation.order_id:
        return None
    snapshot = conversation.confirmed_order_snapshot or {}
    return {
        "id": conversation.order_id,
        "task": snapshot.get("task") or conversation.pending_order_task or "Order",
        "status": snapshot.get("status") or "unknown",
        "deadline_date": conversation.confirmed_deadline,
    }


async def _collect_local_clients(
    product_id: str, *, limit: int
) -> list[dict[str, Any]]:
    """Distinct clients with at least one created order, newest activity first.

    Deduplicated on the NORMALISED phone (`crm_client.normalize_phone`), not
    the raw `client_id`: the same person saved as `971501234567` and
    `+971 50 123 4567` is one client, and showing them twice in a picker is
    how a demo ends up with two conversations for one human. Non-phone
    visitor tokens (`visitor_9f2a3b`) normalise to `None` and are kept
    verbatim, which is what `normalize_phone` already guarantees.
    """
    conversations = (
        await Conversation.find(
            Conversation.product_id == product_id,
            Conversation.order_id != None,  # noqa: E711 - Beanie query operator
        )
        .sort(-Conversation.updated_at)
        .to_list()
    )

    clients: dict[str, dict[str, Any]] = {}
    for conversation in conversations:
        raw = conversation.client_id
        if not raw:
            continue
        key = normalize_phone(raw) or raw
        entry = clients.get(key)
        if entry is None:
            if len(clients) >= limit:
                continue
            entry = {
                "phone": key,
                "client_name": None,
                "crm_client_id": None,
                "orders": [],
                "order_count": 0,
                "last_order_id": conversation.order_id,
                "last_active_at": _utc_iso(
                    conversation.last_activity_at
                    or conversation.updated_at
                    or conversation.created_at
                ),
                "source": "local",
            }
            clients[key] = entry
        # Conversations arrive newest-first, so the first non-empty value for
        # each field is the most recent one the bot learned -- a client who
        # gave their name once and not again keeps that name.
        if not entry["client_name"] and conversation.client_name:
            entry["client_name"] = conversation.client_name
        if not entry["crm_client_id"] and conversation.crm_client_id:
            entry["crm_client_id"] = conversation.crm_client_id
        order = _order_from_snapshot(conversation)
        if order and not any(o["id"] == order["id"] for o in entry["orders"]):
            entry["orders"].append(order)
        entry["order_count"] = len(entry["orders"])
    return list(clients.values())


async def _enrich_from_crm(entry: dict[str, Any], crm: CrmClient) -> None:
    """Replace the local snapshot with Engine Room's live active orders.

    Fail-open, and deliberately silent about it beyond a debug line: this
    drives a picker label. `get_orders` is itself a fail-open read that
    returns `[]` on any transport error, so an empty result is genuinely
    ambiguous -- it means either "no active orders" or "the CRM did not
    answer". The local snapshot is kept in that case (an order we KNOW was
    created is better evidence than an empty list of unknown provenance) and
    the row stays `source="local"`, so a caller can tell the difference.
    """
    client_id = entry.get("crm_client_id")
    if not client_id:
        return
    try:
        orders = await crm.get_orders(str(client_id))
    except Exception as exc:  # noqa: BLE001 -- picker label, never fatal
        logger.debug("support_client_directory enrich failed for {}: {}", client_id, exc)
        return
    if not orders:
        return
    entry["orders"] = [
        {
            "id": o.get("id"),
            "task": o.get("task") or o.get("service_name") or "Order",
            "status": o.get("status") or "unknown",
            "deadline_date": o.get("revised_deadline_date") or o.get("deadline_date"),
        }
        for o in orders[:MAX_ORDERS_PER_CLIENT]
    ]
    entry["order_count"] = len(orders)
    entry["source"] = "engine_room"


def _merge_engine_room_roster(
    clients: list[dict[str, Any]], rows: list[dict[str, Any]], *, limit: int
) -> list[dict[str, Any]]:
    """Fold Engine Room's own client list into the locally-derived roster.

    Engine Room shipped ``GET /crm/clients`` on 29 Jul 2026, which is
    authoritative for *who this bot's clients are* -- it sees clients created
    by any channel, or before this database existed, which the local
    derivation cannot. It is a union rather than a replacement: their rows are
    served from the local fallback store, so a client whose order this module
    created but whose row has not synced there would otherwise vanish from a
    picker that used to show them.

    Matched on the normalised phone, falling back to `client_id`, so a client
    present in both sources appears once with the CRM's counts.
    """
    by_phone = {c["phone"]: c for c in clients}
    by_crm_id = {c["crm_client_id"]: c for c in clients if c.get("crm_client_id")}
    for row in rows:
        phone = normalize_phone(row.get("phone")) or row.get("phone")
        client_id = row.get("client_id")
        entry = by_phone.get(phone) or (by_crm_id.get(client_id) if client_id else None)
        if entry is None:
            if len(clients) >= limit or not (phone or client_id):
                continue
            entry = {
                "phone": phone or str(client_id),
                "client_name": None,
                "crm_client_id": client_id,
                "orders": [],
                "order_count": 0,
                "last_order_id": None,
                "last_active_at": None,
                "source": "engine_room",
            }
            clients.append(entry)
            if phone:
                by_phone[phone] = entry
        if not entry.get("client_name") and row.get("name"):
            entry["client_name"] = row["name"]
        if not entry.get("crm_client_id") and client_id:
            entry["crm_client_id"] = client_id
        count = row.get("active_order_count")
        if isinstance(count, int):
            entry["order_count"] = count
        if row.get("last_order_at") and not entry.get("last_active_at"):
            entry["last_active_at"] = row["last_order_at"]
        entry["source"] = "engine_room"
    return clients


async def list_support_clients(
    *,
    product_id: str,
    crm_client: CrmClient | None = None,
    limit: int = 50,
    refresh: bool = True,
) -> list[dict[str, Any]]:
    """Clients of ``product_id`` who have at least one created order.

    ``refresh=False`` answers from the local snapshot alone (no Engine Room
    round trips) -- for a caller that just wants the roster and not live
    status.
    """
    capped = max(1, min(limit, 200))
    clients = await _collect_local_clients(product_id, limit=capped)
    if not refresh or crm_client is None:
        return clients

    # Engine Room's own roster first -- it knows about clients this module
    # never created a conversation for. Fail-open (`list_clients` returns []),
    # so an outage leaves the local derivation exactly as it was.
    try:
        rows = await crm_client.list_clients(has_orders=True, limit=capped)
    except Exception as exc:  # noqa: BLE001 -- picker data, never fatal
        logger.debug("support_client_directory list_clients failed: {}", exc)
        rows = []
    if rows:
        clients = _merge_engine_room_roster(clients, rows, limit=capped)

    semaphore = asyncio.Semaphore(_ENRICH_CONCURRENCY)

    async def _guarded(entry: dict[str, Any]) -> None:
        async with semaphore:
            await _enrich_from_crm(entry, crm_client)

    await asyncio.gather(*(_guarded(e) for e in clients[:MAX_ENRICHED_CLIENTS]))
    return clients
