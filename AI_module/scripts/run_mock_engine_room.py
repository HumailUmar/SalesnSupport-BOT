"""Standalone launcher for the mock Engine Room server, pre-loaded with demo
client/order data so the Streamlit demo (streamlit_app.py) can exercise both
the Sales and Support flows end-to-end without a real Engine Room deployment.

This is the same `tests/mocks/engine_room.py` app every phase's test suite
already runs against (see `ARCHITECTURE.md` §7) -- this script only adds
demo data and serves it over a real HTTP port instead of the in-process
`httpx.ASGITransport` tests use.

Run (matches `ENGINE_ROOM_BASE_URL=http://mock-engine-room:9100` in
docker-compose.yml when run as the `mock-engine-room` service; or directly
with `python scripts/run_mock_engine_room.py` if `ENGINE_ROOM_BASE_URL` in
your `.env` points at `http://localhost:9100`):

    python scripts/run_mock_engine_room.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import uvicorn

from tests.mocks.engine_room import app, register_app_credentials, register_client

# ─── Demo client A: one active order -> Support Bot Script §3 "single order,
# proceed automatically" flow. Also has app credentials registered so the
# order-confirmation / app-credentials-delivery demo works. ────────────────
register_client(
    "15550001111",
    client_id="demo-client-ayesha",
    is_recurring=True,
    active_orders=[
        {
            "id": "ORD-1001",
            "status": "in_progress",
            "task": "Business Plan - MBA Assignment",
            "price": 250,
            "deadline_date": "2026-07-20",
            "revised_deadline_date": None,
            "grade": None,
        }
    ],
)
register_app_credentials(
    "demo-client-ayesha",
    username="ayesha_k",
    password="Demo@123",
    app_link="https://app.example.com/download",
)

# ─── Demo client B: multiple active orders -> "ask for Order ID" flow, then
# stays scoped to whichever order is confirmed. ────────────────────────────
register_client(
    "15550002222",
    client_id="demo-client-bilal",
    is_recurring=True,
    active_orders=[
        {
            "id": "ORD-2001",
            "status": "in_progress",
            "task": "Marketing Essay",
            "price": 180,
            "deadline_date": "2026-07-15",
            "revised_deadline_date": None,
            "grade": None,
        },
        {
            "id": "ORD-2002",
            "status": "in_progress",
            "task": "Statistics Report",
            "price": 220,
            "deadline_date": "2026-07-18",
            "revised_deadline_date": None,
            "grade": None,
        },
        {
            "id": "ORD-2003",
            "status": "submitted",
            "task": "Literature Review",
            "price": 300,
            "deadline_date": "2026-07-10",
            "revised_deadline_date": None,
            "grade": 38,
        },
    ],
)

# ─── Demo client C: intentionally NOT registered -> an unknown phone number,
# which is exactly what a brand-new client looks like to mode_detector (no
# active orders, Support Bot Script §2 default -> Sales mode). Use
# "15550003333" (or any other unregistered number) in the Streamlit sidebar
# for the Sales-flow demo.

if __name__ == "__main__":
    print("Mock Engine Room demo data loaded:")
    print("  15550001111 (Ayesha)  -> 1 active order  ORD-1001  -> support, auto-proceeds")
    print("  15550002222 (Bilal)   -> 3 active orders           -> support, asks which order")
    print("  15550003333 (anyone else, unregistered) -> no orders -> sales mode")
    print()
    uvicorn.run(app, host="0.0.0.0", port=9100, log_level="info")
