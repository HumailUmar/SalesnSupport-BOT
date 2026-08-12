"""Minimal mock of Engine Room's CRM bridge (ARCHITECTURE.md §3.1).

Grown one phase at a time rather than built all at once, per ARCHITECTURE.md
§7 ("point both of you at the same mock server until both individually pass
their tests against it"):

- Phase 4 added ``POST /crm/client/find`` for ``mode_detector.py``.
- Phase 6 adds every remaining endpoint in the contract table for
  ``services/crm_client.py`` and ``services/order_identifier.py``.
- Phase 9 adds ``GET /crm/client/{id}/app-credentials`` for
  ``app_credentials_service.py``.

Runnable standalone for manual cross-repo testing against a real HTTP port:
    uvicorn tests.mocks.engine_room:app --port 9100
Tests use it in-process via ``httpx.ASGITransport`` instead -- no real
network/port required.
"""

from __future__ import annotations

import uuid
from typing import Any

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

app = FastAPI(title="Mock Engine Room")

# phone_number -> client record, populated by tests via `register_client`.
_CLIENTS: dict[str, dict[str, Any]] = {}
# client_id -> list of order dicts (mirrors `register_client(active_orders=...)`
# and grows via `POST /crm/orders/create`).
_ORDERS_BY_CLIENT: dict[str, list[dict[str, Any]]] = {}
# order_id -> order dict, for direct comment/status lookups regardless of client.
_ORDERS_BY_ID: dict[str, dict[str, Any]] = {}
# order_id -> list of logged comment texts.
_ORDER_COMMENTS: dict[str, list[str]] = {}
# escalation_id -> {conversation_id, reason, released: bool}
_ESCALATIONS: dict[str, dict[str, Any]] = {}
# order_id -> list of instalment plan dicts.
_INSTALMENTS: dict[str, list[dict[str, Any]]] = {}
# client_id -> {username, password, app_link}, populated by
# `register_app_credentials` (Phase 9).
_APP_CREDENTIALS: dict[str, dict[str, Any]] = {}
# client_ids forced to a single missing-credentials response, for
# retry-then-succeed / retry-then-escalate tests.
_FAILING_CREDENTIALS_LOOKUPS: dict[str, int] = {}
# conversation_id -> {"current_stage": int, "script_text": str}, updated by
# POST /negotiation/advance and read back by GET /negotiation/state/{id}
# (TRD §7.1 "resume negotiation").
_NEGOTIATION_STATE: dict[str, dict[str, Any]] = {}
# order_id -> payment link dict, populated by POST /payment/link.
_PAYMENT_LINKS: dict[str, dict[str, Any]] = {}
# order_id -> status string ("pending" until `mark_payment_paid`).
_PAYMENT_STATUS: dict[str, str] = {}


def register_client(
    phone_number: str,
    *,
    client_id: str,
    is_recurring: bool = True,
    active_orders: list[dict[str, Any]] | None = None,
) -> None:
    orders = active_orders or []
    _CLIENTS[phone_number] = {
        "client_id": client_id,
        "is_recurring": is_recurring,
        "active_orders": orders,
    }
    _ORDERS_BY_CLIENT[client_id] = list(orders)
    for order in orders:
        _ORDERS_BY_ID[order["id"]] = order


def register_orders(client_id: str, orders: list[dict[str, Any]]) -> None:
    """Set/replace a client's active orders independently of `register_client`."""
    _ORDERS_BY_CLIENT[client_id] = list(orders)
    for order in orders:
        _ORDERS_BY_ID[order["id"]] = order


def fail_next_orders_lookup(client_id: str) -> None:
    """Force the next `GET /crm/orders` for `client_id` to 500, for fail-open tests."""
    _FAILING_ORDER_LOOKUPS.add(client_id)


_FAILING_ORDER_LOOKUPS: set[str] = set()


def register_app_credentials(
    client_id: str, *, username: str, password: str, app_link: str = "https://app.example.com/download"
) -> None:
    """Make `GET /crm/client/{id}/app-credentials` return a ready credential set."""
    _APP_CREDENTIALS[client_id] = {
        "username": username,
        "password": password,
        "app_link": app_link,
    }


def fail_next_credentials_lookup(client_id: str, *, times: int = 1) -> None:
    """Force the next `times` credential lookups for `client_id` to return empty
    (CRM hasn't generated credentials yet), for retry-then-succeed /
    retry-then-escalate tests."""
    _FAILING_CREDENTIALS_LOOKUPS[client_id] = times


def mark_payment_paid(order_id: str) -> None:
    """Test helper: flip `GET /payment/status/{order_id}` to "paid"."""
    _PAYMENT_STATUS[order_id] = "paid"


def reset() -> None:
    _CLIENTS.clear()
    _ORDERS_BY_CLIENT.clear()
    _ORDERS_BY_ID.clear()
    _ORDER_COMMENTS.clear()
    _ESCALATIONS.clear()
    _INSTALMENTS.clear()
    _FAILING_ORDER_LOOKUPS.clear()
    _APP_CREDENTIALS.clear()
    _FAILING_CREDENTIALS_LOOKUPS.clear()
    _NEGOTIATION_STATE.clear()
    _PAYMENT_LINKS.clear()
    _PAYMENT_STATUS.clear()


# ─── Client ──────────────────────────────────────────────────────────


@app.post("/crm/client/find")
async def crm_client_find(request: Request) -> dict[str, Any]:
    body = await request.json()
    phone_number = body.get("phone_number")
    record = _CLIENTS.get(phone_number)
    if record is None:
        # Unknown number == new client, per Support Bot Script §2.
        return {"client_id": None, "is_recurring": False, "active_orders": []}
    return record


@app.get("/crm/client/{client_id}/app-credentials")
async def crm_client_app_credentials(client_id: str) -> Any:
    remaining = _FAILING_CREDENTIALS_LOOKUPS.get(client_id, 0)
    if remaining > 0:
        _FAILING_CREDENTIALS_LOOKUPS[client_id] = remaining - 1
        return {}
    creds = _APP_CREDENTIALS.get(client_id)
    if creds is None:
        return {}
    return creds


@app.post("/crm/client/create")
async def crm_client_create(request: Request) -> dict[str, Any]:
    body = await request.json()
    client_id = f"client-{uuid.uuid4().hex[:8]}"
    _CLIENTS[body["phone"]] = {"client_id": client_id, "is_recurring": False, "active_orders": []}
    _ORDERS_BY_CLIENT[client_id] = []
    return {"client_id": client_id}


# ─── Orders ──────────────────────────────────────────────────────────


@app.get("/crm/orders")
async def crm_orders_get(client_id: str) -> Any:
    if client_id in _FAILING_ORDER_LOOKUPS:
        _FAILING_ORDER_LOOKUPS.discard(client_id)
        return JSONResponse(
            status_code=500, content={"error_code": "crm_unavailable", "message": "CRM lookup failed"}
        )
    return {"orders": _ORDERS_BY_CLIENT.get(client_id, [])}


@app.post("/crm/orders/create")
async def crm_orders_create(request: Request) -> dict[str, Any]:
    body = await request.json()
    order_id = f"ORD-{uuid.uuid4().hex[:6].upper()}"
    order = {
        "id": order_id,
        "status": "in_progress",
        "task": body.get("task"),
        "price": body.get("price"),
        "product_id": body.get("product_id"),
    }
    client_id = body["client_id"]
    _ORDERS_BY_CLIENT.setdefault(client_id, []).append(order)
    _ORDERS_BY_ID[order_id] = order
    return {"order_id": order_id}


@app.post("/crm/orders/{order_id}/comment")
async def crm_orders_comment(order_id: str, request: Request) -> Any:
    if order_id not in _ORDERS_BY_ID:
        return JSONResponse(
            status_code=404, content={"error_code": "order_not_found", "message": f"No order {order_id}"}
        )
    body = await request.json()
    _ORDER_COMMENTS.setdefault(order_id, []).append(body.get("text", ""))
    return {"ok": True}


@app.post("/crm/orders/{order_id}/status")
async def crm_orders_status(order_id: str, request: Request) -> Any:
    if order_id not in _ORDERS_BY_ID:
        return JSONResponse(
            status_code=404, content={"error_code": "order_not_found", "message": f"No order {order_id}"}
        )
    body = await request.json()
    _ORDERS_BY_ID[order_id]["status"] = body.get("status")
    return {"ok": True}


# ─── Pricing / negotiation / instalments ────────────────────────────


@app.get("/pricing/quote")
async def pricing_quote(
    product_id: str, task: str, university: str | None = None, degree: str | None = None, nationality: str | None = None
) -> dict[str, Any]:
    # Backend TRD §4.2.1: extra1 is the opening price shown alone (stage 1),
    # not summed with the other four fields -- see
    # negotiation_service.py::compute_total_price's own docstring for why
    # this flat placeholder now returns a full five-point descending
    # ladder instead of the old extra1=extra2=0 shape.
    extra1 = 100.0
    return {
        "extra1": extra1,
        "extra2": 90.0,
        "fixed_cost": 80.0,
        "discount1": 70.0,
        "discount2": 65.0,
        "break_even": extra1 * 0.6,
    }


@app.post("/negotiation/advance")
async def negotiation_advance(request: Request) -> dict[str, Any]:
    body = await request.json()
    next_stage = int(body.get("current_stage", 0)) + 1
    script_text = f"Negotiation stage {next_stage} script."
    conversation_id = body.get("conversation_id")
    if conversation_id:
        _NEGOTIATION_STATE[conversation_id] = {
            "current_stage": next_stage,
            "script_text": script_text,
        }
    return {"next_stage": next_stage, "script_text": script_text}


@app.get("/negotiation/state/{conversation_id}")
async def negotiation_state(conversation_id: str) -> Any:
    state = _NEGOTIATION_STATE.get(conversation_id)
    if state is None:
        return JSONResponse(
            status_code=404,
            content={
                "error_code": "negotiation_state_not_found",
                "message": f"No negotiation state for {conversation_id}",
            },
        )
    return {"conversation_id": conversation_id, **state}


_SUPPORTED_PAYMENT_METHODS = {"stripe", "meezan"}


@app.post("/payment/link")
async def payment_link_create(request: Request) -> Any:
    body = await request.json()
    order_id = body.get("order_id")
    method = str(body.get("payment_method") or "").strip().lower()
    if method not in _SUPPORTED_PAYMENT_METHODS:
        return JSONResponse(
            status_code=400,
            content={
                "error_code": "unsupported_payment_method",
                "message": f"payment_method must be one of {sorted(_SUPPORTED_PAYMENT_METHODS)}",
            },
        )
    link = {
        "payment_link": f"https://pay.example.com/{method}/{uuid.uuid4().hex[:10]}",
        "order_id": order_id,
        "amount": body.get("amount"),
        "payment_method": method,
    }
    if order_id:
        _PAYMENT_LINKS[order_id] = link
        _PAYMENT_STATUS.setdefault(order_id, "pending")
    return link


@app.get("/payment/status/{order_id}")
async def payment_status(order_id: str) -> Any:
    if order_id not in _PAYMENT_STATUS:
        return JSONResponse(
            status_code=404,
            content={"error_code": "payment_not_found", "message": f"No payment for {order_id}"},
        )
    return {"order_id": order_id, "status": _PAYMENT_STATUS[order_id]}


@app.post("/instalments/create")
async def instalments_create(request: Request) -> dict[str, Any]:
    body = await request.json()
    _INSTALMENTS.setdefault(body["order_id"], []).append(body)
    return {"ok": True}


# ─── Escalation ──────────────────────────────────────────────────────


@app.post("/escalation/trigger")
async def escalation_trigger(request: Request) -> dict[str, Any]:
    body = await request.json()
    escalation_id = f"esc-{uuid.uuid4().hex[:8]}"
    _ESCALATIONS[escalation_id] = {
        "conversation_id": body.get("conversation_id"),
        "reason": body.get("reason"),
        "released": False,
    }
    return {"escalation_id": escalation_id}


@app.post("/escalation/release")
async def escalation_release(request: Request) -> Any:
    body = await request.json()
    escalation_id = body.get("escalation_id")
    if escalation_id not in _ESCALATIONS:
        return JSONResponse(
            status_code=404,
            content={"error_code": "escalation_not_found", "message": f"No escalation {escalation_id}"},
        )
    _ESCALATIONS[escalation_id]["released"] = True
    return {"ok": True}


def build_async_client() -> httpx.AsyncClient:
    """An httpx client wired directly to this ASGI app -- no real socket."""
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://mock-engine-room"
    )
