"""Combined launcher: dynamic pricing (`mock_pricing_engine.py`) + the full
13-stage negotiation manager (`mock_negotiation_engine.py`) on ONE server,
so the whole sales flow (quote -> negotiate -> agree -> payment link) can
be exercised through the real chat UI (`streamlit_app.py`) against a
single `ENGINE_ROOM_BASE_URL`, per ARCHITECTURE.md's one-base-URL contract
(`services/crm_client.py::CrmClient` only ever talks to one host).

Each of the two mocks above is deliberately its own focused, standalone
file/server for isolated direct testing (curl/Swagger, see their own
docstrings) -- this launcher doesn't reimplement anything, it just imports
both modules' route handlers and mounts them together, plus the couple of
other endpoints a sales-mode chat turn touches even when nothing
support-specific is going on:
  - `POST /crm/client/find` always returns `{}` (unknown client) -- fails
    open exactly like a real CRM miss (`crm_client.py`'s own documented
    policy), so `mode_detector` correctly defaults every conversation to
    sales mode without needing real client/order data for
    pricing/negotiation-focused testing.
  - `POST /payment/link` returns a fake but well-formed link, so the
    "agree -> choose gateway -> link" tail of the flow can be demonstrated
    end-to-end too, same as `tests/mocks/engine_room.py`'s own version.

Run in place of the `mock-engine-room` compose service (same hostname/port,
so `app`'s existing `ENGINE_ROOM_BASE_URL=http://mock-engine-room:9100` in
docker-compose.yml needs no changes at all):
    docker compose stop mock-engine-room
    docker compose run --rm --service-ports mock-engine-room \\
      python scripts/run_pricing_negotiation_demo.py
    # Ctrl+C to stop, then `docker compose up -d mock-engine-room` to
    # restore the original mock (client/order/escalation/payment) for
    # regular support-mode demo scenarios again.

Or standalone on the host (point `.env`'s `ENGINE_ROOM_BASE_URL` at
`http://localhost:9100` for a host-run `app`, matching README.md's
existing "Demo Chat (Streamlit)" instructions):
    python scripts/run_pricing_negotiation_demo.py

This file does not touch MongoDB or any Backend-owned collection -- it's a
pure in-memory Python mock, run entirely standalone.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import uvicorn
from fastapi import FastAPI, Request

from scripts.mock_negotiation_engine import (
    negotiation_advance,
    negotiation_reset,
    negotiation_state,
)
from scripts.mock_pricing_engine import pricing_quote

app = FastAPI(title="Mock Engine Room -- Dynamic Pricing + 13-Stage Negotiation (combined)")

app.get("/pricing/quote")(pricing_quote)
app.post("/negotiation/advance")(negotiation_advance)
app.get("/negotiation/state/{conversation_id}")(negotiation_state)
app.post("/negotiation/reset")(negotiation_reset)


@app.post("/crm/client/find")
async def crm_client_find(request: Request) -> dict[str, Any]:
    return {}


_PAYMENT_LINKS: dict[str, str] = {}


@app.post("/payment/link")
async def payment_link_create(request: Request) -> dict[str, Any]:
    body = await request.json()
    order_id = str(body.get("order_id") or "demo-order")
    method = str(body.get("payment_method") or "stripe").lower()
    link = f"https://pay.example.com/{method}/{order_id}"
    _PAYMENT_LINKS[order_id] = link
    return {"payment_link": link}


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "service": "mock-pricing-negotiation-demo"}


if __name__ == "__main__":
    print("Combined Dynamic Pricing + 13-Stage Negotiation mock")
    print("(for exercising the full sales flow end-to-end through streamlit_app.py)")
    print("Serves: /pricing/quote, /negotiation/advance, /negotiation/state/{id}, "
          "/negotiation/reset, /crm/client/find, /payment/link")
    print("Swagger UI: http://localhost:9100/docs")
    uvicorn.run(app, host="0.0.0.0", port=9100, log_level="info")
