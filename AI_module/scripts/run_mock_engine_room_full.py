"""Combined launcher: the full CRM/orders/escalation/payment mock
(`tests/mocks/engine_room.py`, pre-loaded with the same demo clients as
`scripts/run_mock_engine_room.py` -- Ayesha/Bilal/unregistered-number) PLUS
the realistic dynamic pricing table (`mock_pricing_engine.py`) and the full
13-stage negotiation script (`mock_negotiation_engine.py`) -- all three
served from ONE process on ONE port, so a single `docker compose up -d
mock-engine-room` is enough to test support mode, realistic per-university/
task pricing, and the full negotiation ladder together in the same
conversation, without stopping/switching containers.

`tests/mocks/engine_room.py` itself is deliberately left untouched -- the
test suite asserts its flat `/pricing/quote` (`extra1=100`) and
`/negotiation/advance` (`"Negotiation stage {n} script."`) placeholder
values verbatim in several places (e.g. tests/test_phase9_pipeline_assembly.py,
tests/test_sales_payment_flow.py), and pytest imports that module directly
via `httpx.ASGITransport`, never through this file -- so nothing here can
affect the suite. This script only swaps two route pairs out on top of the
SAME shared `app` object once it's already running standalone, the same
"import handlers, mount elsewhere" pattern `run_pricing_negotiation_demo.py`
already uses -- the difference is this one *keeps* the real CRM/client/
order/escalation/payment routes and demo data instead of dropping them, by
importing `scripts.run_mock_engine_room` for its demo-data side effects
first (same module-level `_CLIENTS`/`_ORDERS_BY_CLIENT` dicts in
`tests.mocks.engine_room`, so nothing is re-declared/duplicated here).

Known limitation, not fixed here: Bot Engine's own `POST /negotiation/advance`
call (`services/negotiation_service.py::advance_negotiation_for_conversation`)
only ever sends `conversation_id, current_stage` -- it has no per-task price
fields to forward, so the 13-stage script negotiates over its own generic
default profile (`mock_negotiation_engine.DEFAULT_PROFILE`), not whatever
`/pricing/quote` actually returned for that client's specific task.
`mock_negotiation_engine.py`'s own docstring already documents this as a gap
on the Bot Engine side, not something a mock should silently paper over.

Run in place of the plain `mock-engine-room` compose service (same
hostname/port -- `ENGINE_ROOM_BASE_URL` needs no change):
    docker compose stop mock-engine-room
    docker compose run --rm --service-ports mock-engine-room \\
      python scripts/run_mock_engine_room_full.py

Or, to make this the permanent default so `docker compose up -d
mock-engine-room` always serves everything, point docker-compose.yml's
`mock-engine-room` service `command` at this file instead of
`run_mock_engine_room.py`.

Or standalone on the host:
    python scripts/run_mock_engine_room_full.py

When the real Engine Room (Module 2) is ready, point `.env`'s
`ENGINE_ROOM_BASE_URL` at it instead -- nothing on this module's side
(`services/crm_client.py`, `services/negotiation_service.py`,
`services/support_pipeline.py`) needs to change, since every route here
matches ARCHITECTURE.md §3.1's contract exactly, same as every mock this
repo already ships.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import uvicorn
from starlette.routing import Route

# Importing this module (rather than re-registering the same demo clients
# here) runs its module-level `register_client`/`register_app_credentials`
# calls as a side effect, against the very same `tests.mocks.engine_room`
# module-level state `app` below reads from -- one source of truth for the
# demo data, no risk of the two scripts' rosters drifting apart.
import scripts.run_mock_engine_room  # noqa: F401  (imported for its side effects)
from scripts.mock_negotiation_engine import negotiation_advance, negotiation_reset, negotiation_state
from scripts.mock_pricing_engine import pricing_quote
from tests.mocks.engine_room import app


def _drop_routes(*paths_and_methods: tuple[str, str]) -> None:
    """Remove the flat-placeholder routes `tests/mocks/engine_room.py`
    already registered on `app` -- Starlette matches routes in registration
    order, so leaving the old ones in place would shadow the realistic ones
    added right after this call."""
    wanted = set(paths_and_methods)
    app.router.routes = [
        route
        for route in app.router.routes
        if not (
            isinstance(route, Route)
            and any((route.path, method) in wanted for method in route.methods or set())
        )
    ]


_drop_routes(
    ("/pricing/quote", "GET"),
    ("/negotiation/advance", "POST"),
    ("/negotiation/state/{conversation_id}", "GET"),
)

app.get("/pricing/quote")(pricing_quote)
app.post("/negotiation/advance")(negotiation_advance)
app.get("/negotiation/state/{conversation_id}")(negotiation_state)
app.post("/negotiation/reset")(negotiation_reset)


if __name__ == "__main__":
    print("Combined mock Engine Room -- full CRM/orders/escalation/payment")
    print("+ realistic dynamic pricing + full 13-stage negotiation, one process/port.")
    print()
    print("Demo clients (support mode):")
    print("  15550001111 (Ayesha)  -> 1 active order  ORD-1001  -> support, auto-proceeds")
    print("  15550002222 (Bilal)   -> 3 active orders           -> support, asks which order")
    print("  15550003333 (anyone else, unregistered) -> no orders -> sales mode")
    print()
    print("Sales mode now quotes real per-university/task prices (mock_pricing_engine.py's")
    print("table) and negotiates the real 13-stage script (mock_negotiation_engine.py)")
    print("instead of the flat $100 / 'Negotiation stage N script.' placeholders.")
    print()
    print("Swagger UI: http://localhost:9100/docs")
    uvicorn.run(app, host="0.0.0.0", port=9100, log_level="info")
