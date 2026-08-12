"""Standalone mock of Engine Room's Negotiation Stage Manager
(ARCHITECTURE.md §3.1's `POST /negotiation/advance` and
`GET /negotiation/state/{conversation_id}` rows), for live-testing Bot
Engine's sales flow against the real 13-stage negotiation script while the
real Engine Room (Module 2, a separate teammate's repo) isn't ready yet.

Script wording and stage logic transcribed from `Technical Requirement
Document - Sales n Support BaackEnd Only.docx` §4.2.1/§4.2.2: 13 stages,
one advance per client objection, never skipped; an urgent-order branch at
stage 4 ("50/50 payment plan not available for urgent orders"); a
client-budget branch at stages 11-13 (bot asks for budget, then accepts at
or above break-even, or as a last resort below it); 24-hour discount
validity; an absolute break-even floor that's never crossed.

Bot Engine's actual call (`services/negotiation_service.py::
advance_negotiation_for_conversation`) only ever sends `conversation_id,
current_stage` -- matching `services/crm_client.py::advance_negotiation`'s
exact documented signature, so nothing on the Bot Engine side needs to
change when the real backend replaces this mock (point `.env`'s
`ENGINE_ROOM_BASE_URL` at it, per ARCHITECTURE.md's contract). The extra
fields below (`task_name`, the six price points, `client_budget`, `urgent`)
are OPTIONAL, for driving this mock directly via curl/Swagger to explore
stages a plain bot-driven call can't reach on its own -- stages 11-13 need
an explicit client budget, which isn't part of the wired-up bot-side
contract today (Bot Engine doesn't currently extract a budget number from
a client's message and pass it through `advance_negotiation`). That's a
documented gap to close on the Bot Engine side later, not something this
mock should silently paper over by inventing a field the real contract
doesn't have. This file does not touch MongoDB or any Backend-owned
collection -- it's a pure in-memory Python mock, run entirely standalone.

Run standalone (own port, Swagger UI at /docs for interactive testing):
    python scripts/mock_negotiation_engine.py
    # or: uvicorn scripts.mock_negotiation_engine:app --port 9102 --reload

To drive Bot Engine's actual sales flow against this mock instead of
`tests/mocks/engine_room.py`'s flat "Negotiation stage N script."
placeholder, point `.env`'s `ENGINE_ROOM_BASE_URL` at
`http://localhost:9102` (or `http://host.docker.internal:9102` from inside
the `app` container) -- note this mock only implements negotiation, so
client/order/escalation/payment calls from a full chat won't resolve; it's
meant for exercising the 13-stage script directly (curl/Swagger), not a
full drop-in replacement.

Example -- walk all 13 stages by hand:
    curl -X POST http://localhost:9102/negotiation/advance -H "Content-Type: application/json" \\
      -d '{"conversation_id": "demo-1", "current_stage": 1, "task_name": "MBA Assignment", \\
           "extra1": 1200, "extra2": 1000, "fixed_cost": 900, "discount1": 800, \\
           "discount2": 750, "break_even": 700}'
    # repeat with current_stage set to whatever the response's next_stage was;
    # add "client_budget": 650 once you reach stage 10->11 to see stages 12/13
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import uvicorn
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from pydantic import BaseModel

app = FastAPI(title="Mock Engine Room -- Negotiation Stage Manager (13 stages)")

DISCOUNT_VALIDITY_HOURS = 24

# Used the first time a conversation_id is seen with no explicit price
# fields -- the Backend TRD's own worked example in §4.1.1/§4.6.3 (a
# University of Leicester BSc Business Management Assignment).
DEFAULT_PROFILE: dict[str, Any] = {
    "task_name": "Assignment",
    "extra1": 1200.0,
    "extra2": 1000.0,
    "fixed_cost": 900.0,
    "discount1": 800.0,
    "discount2": 750.0,
    "break_even": 700.0,
}

# conversation_id -> full state (Backend TRD §4.2.3's own field list:
# conversation_id, stage, price_history, offered_discount, break_even,
# discount_valid_until, client_budget, urgent_order -- plus `profile`,
# this mock's own bookkeeping for which task/prices this conversation is
# actually negotiating over, not part of the TRD's schema itself).
_STATE: dict[str, dict[str, Any]] = {}


def _fmt(amount: float) -> str:
    return f"{amount:.2f}"


def _stage_price(
    stage: int, profile: dict[str, Any], *, client_budget: float | None, break_even: float
) -> float | None:
    """The raw numeric price this stage's script quotes, or ``None`` for a
    stage that doesn't introduce a new price (2, 3, 4, 7, 9, 11 -- process/
    value-prop text, the urgent-order note, or the budget ask itself).
    Shared by ``_stage_script_text`` (formats it into the sentence) and
    ``advance`` (tracks it as ``current_price`` across stages so Bot Engine
    -- support_pipeline.py's payment-link generation -- can charge the
    price this conversation actually settled on, not the stage-1 opening
    price, once a client has negotiated it down)."""
    if stage == 1:
        return profile["extra1"]
    if stage == 5:
        return max(profile["extra1"] * 0.9, break_even)
    if stage == 6:
        return max(profile["extra2"], break_even)
    if stage == 8:
        return max(profile["fixed_cost"], break_even)
    if stage == 10:
        return max(profile["discount1"], break_even)
    if stage >= 12:
        return client_budget or break_even
    return None


def _stage_script_text(
    stage: int, profile: dict[str, Any], *, client_budget: float | None, break_even: float
) -> str:
    """Verbatim (Bot Engine relays this exactly, never re-wording it --
    Support/Sales Bot Script's own "never let the LLM freelance" rule
    applies just as much to negotiation script text) transcription of
    Backend TRD §4.2.1's 13-stage table, with its own [Task Name]/[Extra
    Amount N]/[Fixed Cost]/[Discount N]/[client budget] placeholders
    substituted from this conversation's profile."""
    task = profile["task_name"]
    price = _stage_price(stage, profile, client_budget=client_budget, break_even=break_even)
    if stage == 1:
        return (
            f"Based on the details provided, the price for {task} is ${_fmt(price)}. "
            "This includes a free plagiarism report, unlimited revisions, and expert handling. "
            "Shall I proceed?"
        )
    if stage == 2:
        return (
            "I understand. Our team follows a rigorous process -- dedicated specialist, quality "
            "review, timely delivery. This ensures the standard your university expects."
        )
    if stage == 3:
        return "I can arrange a flexible 50/50 payment plan -- half now, half on delivery. Would that work for you?"
    if stage == 4:
        return "For urgent orders we require full payment upfront to allocate resources immediately."
    if stage == 5:
        return f"Let me apply a 10% loyalty discount. This brings the price down to ${_fmt(price)}. Shall I proceed?"
    if stage == 6:
        return (
            f"I can offer a revised rate at ${_fmt(price)}. "
            "This reflects our best value while maintaining quality."
        )
    if stage == 7:
        return (
            "Our team also handles full portal management -- deadline tracking, submission, "
            "follow-ups. That adds significant value beyond just the assignment."
        )
    if stage == 8:
        return (
            f"For a final structured offer, the price comes down to ${_fmt(price)}. "
            "This is our base rate and includes everything."
        )
    if stage == 9:
        return (
            "Freelance alternatives may seem cheaper but often result in poor grades, missed "
            "deadlines, and no accountability. Our track record speaks for itself."
        )
    if stage == 10:
        return (
            f"I can offer one final reduction to ${_fmt(price)}. "
            "This is the lowest I am authorized to go."
        )
    if stage == 11:
        return "Could you share what budget you are working with? I will do my best to accommodate if possible."
    if stage == 12:
        return f"I can work with that. Let me confirm ${_fmt(price)} and proceed with the payment link."
    if stage == 13:
        return f"Given your situation, I will do my best to accommodate. Let me confirm ${_fmt(price)} and proceed."
    # Nothing documented past stage 13 -- break-even is already the
    # absolute floor by then (§4.2.2 "never turn client away").
    return f"I've applied every discount I'm authorized to offer -- ${_fmt(price)} is the best I can do."


def _compute_next_stage(prev_stage: int, *, urgent: bool, client_budget: float | None, break_even: float) -> int:
    """Backend TRD §4.2.2's own transition rules -- "one stage per
    objection, never skip stages", except the two real branches the doc
    itself describes: stage 4 only exists for urgent orders (right after
    stage 3's 50/50 offer; non-urgent orders go straight from 3 to 5), and
    stage 11 onward only starts once the discount ladder (1-10) is
    exhausted, then depends on whether the client's stated budget clears
    break-even."""
    if prev_stage < 3:
        return prev_stage + 1  # 1 -> 2 -> 3
    if prev_stage == 3:
        return 4 if urgent else 5
    if prev_stage == 4:
        return 5  # continue the ladder after the urgent-order note
    if 5 <= prev_stage < 10:
        return prev_stage + 1  # 5 -> 6 -> 7 -> 8 -> 9 -> 10
    if prev_stage == 10:
        if client_budget is None:
            return 11
        return 12 if client_budget >= break_even else 13
    if prev_stage == 11:
        if client_budget is None:
            return 11  # keep asking until a budget is actually given
        return 12 if client_budget >= break_even else 13
    return 13  # 12/13 are terminal -- nothing documented past them


def _apply_profile_overrides(profile: dict[str, Any], **overrides: float | str | None) -> None:
    for key, value in overrides.items():
        if value is not None:
            profile[key] = value


def advance(
    *,
    conversation_id: str,
    current_stage: int,
    task_name: str | None = None,
    extra1: float | None = None,
    extra2: float | None = None,
    fixed_cost: float | None = None,
    discount1: float | None = None,
    discount2: float | None = None,
    break_even: float | None = None,
    client_budget: float | None = None,
    urgent: bool = False,
) -> dict[str, Any]:
    """Core negotiation logic -- returns the exact `/negotiation/advance`
    response shape (`next_stage, script_text`) `services/crm_client.py::
    advance_negotiation` already expects."""
    state = _STATE.get(conversation_id)
    if state is None:
        profile = dict(DEFAULT_PROFILE)
        _apply_profile_overrides(
            profile,
            task_name=task_name,
            extra1=extra1,
            extra2=extra2,
            fixed_cost=fixed_cost,
            discount1=discount1,
            discount2=discount2,
            break_even=break_even,
        )
        state = {
            "current_stage": max(1, current_stage),
            "price_history": [],
            "offered_discount": None,
            "break_even": profile["break_even"],
            "discount_valid_until": None,
            "client_budget": client_budget,
            "urgent_order": urgent,
            "profile": profile,
            # The price this conversation is actually negotiating over right
            # now -- starts at the stage-1 opening price, only updated when a
            # later stage explicitly re-prices (see _stage_price); stages
            # that don't (2, 3, 4, 7, 9, 11) leave it exactly where it was.
            "current_price": profile["extra1"],
        }
        _STATE[conversation_id] = state
    else:
        if client_budget is not None:
            state["client_budget"] = client_budget
        if urgent:
            state["urgent_order"] = True

    profile = state["profile"]
    next_stage = _compute_next_stage(
        state["current_stage"],
        urgent=state["urgent_order"],
        client_budget=state["client_budget"],
        break_even=state["break_even"],
    )
    script_text = _stage_script_text(
        next_stage, profile, client_budget=state["client_budget"], break_even=state["break_even"]
    )
    new_price = _stage_price(
        next_stage, profile, client_budget=state["client_budget"], break_even=state["break_even"]
    )
    if new_price is not None:
        state["current_price"] = new_price

    state["current_stage"] = next_stage
    state["price_history"].append({"stage": next_stage, "script_text": script_text})
    if next_stage in (5, 6, 8, 10, 12, 13):
        state["offered_discount"] = script_text
        state["discount_valid_until"] = (
            datetime.now(timezone.utc) + timedelta(hours=DISCOUNT_VALIDITY_HOURS)
        ).isoformat()

    return {"next_stage": next_stage, "script_text": script_text, "current_price": state["current_price"]}


class NegotiationAdvanceRequest(BaseModel):
    conversation_id: str
    current_stage: int
    task_name: str | None = None
    extra1: float | None = None
    extra2: float | None = None
    fixed_cost: float | None = None
    discount1: float | None = None
    discount2: float | None = None
    break_even: float | None = None
    client_budget: float | None = None
    urgent: bool = False


@app.post("/negotiation/advance")
async def negotiation_advance(body: NegotiationAdvanceRequest) -> dict[str, Any]:
    return advance(**body.model_dump())


@app.get("/negotiation/state/{conversation_id}")
async def negotiation_state(conversation_id: str) -> Any:
    state = _STATE.get(conversation_id)
    if state is None:
        return JSONResponse(
            status_code=404,
            content={
                "error_code": "negotiation_state_not_found",
                "message": f"No negotiation state for {conversation_id}",
            },
        )
    return {
        "conversation_id": conversation_id,
        "current_stage": state["current_stage"],
        "script_text": state["price_history"][-1]["script_text"] if state["price_history"] else None,
        "price_history": state["price_history"],
        "offered_discount": state["offered_discount"],
        "break_even": state["break_even"],
        "discount_valid_until": state["discount_valid_until"],
        "client_budget": state["client_budget"],
        "urgent_order": state["urgent_order"],
        "task_name": state["profile"]["task_name"],
        "current_price": state["current_price"],
    }


@app.post("/negotiation/reset")
async def negotiation_reset(conversation_id: str) -> dict[str, Any]:
    """Not part of ARCHITECTURE.md's own contract table (Bot Engine never
    calls this) -- included because the Backend TRD's own §5.1 suggests it
    and it's genuinely useful for manually re-running the 13 stages from
    the top without restarting this process."""
    _STATE.pop(conversation_id, None)
    return {"ok": True}


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "service": "mock-negotiation-engine"}


if __name__ == "__main__":
    print("Mock Negotiation Stage Manager -- 13 stages (Backend TRD §4.2)")
    print("Try, e.g. (walk stage 1 -> 2 -> 3 -> ...):")
    print(
        "  curl -X POST http://localhost:9102/negotiation/advance -H \"Content-Type: application/json\" "
        "-d '{\"conversation_id\": \"demo-1\", \"current_stage\": 1}'"
    )
    print(
        "  curl -X POST http://localhost:9102/negotiation/advance -H \"Content-Type: application/json\" "
        "-d '{\"conversation_id\": \"demo-1\", \"current_stage\": 10, \"client_budget\": 650}'  # -> stage 13"
    )
    print("  curl http://localhost:9102/negotiation/state/demo-1")
    print("Swagger UI: http://localhost:9102/docs")
    uvicorn.run(app, host="0.0.0.0", port=9102, log_level="info")
