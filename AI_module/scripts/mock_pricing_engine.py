"""Standalone mock of Engine Room's Dynamic Pricing Engine (ARCHITECTURE.md
§3.1's `GET /pricing/quote` row), for live-testing Bot Engine's sales flow
against realistic per-university/degree/task/nationality pricing while the
real Engine Room (Module 2, a separate teammate's repo) isn't ready yet.

Grounded in `Technical Requirement Document - Sales n Support BaackEnd
Only.docx` §4.1 (Dynamic Pricing Engine): a two-sheet Excel table (UAE vs
International clients), six price points per task (Extra Amount 1/2, Fixed
Cost, 1st/2nd Discount, Break-Even), a University of Europe semester-pricing
exception, and module/bundle pricing (sum of Fixed Costs across tasks).
This mock hand-transcribes a representative slice of that table in Python
instead of parsing a real uploaded Excel file (Freelancer 2's own
Milestone 1 deliverable, §11.1) -- the *shape* of the response is what
Bot Engine integration testing needs, not the Excel-parsing mechanism
itself, which is entirely Engine Room's concern.

Response fields match `services/crm_client.py::CrmClient.get_pricing_quote`
and `services/negotiation_service.py::compute_total_price` exactly
(`extra1, extra2, fixed_cost, discount1, discount2, break_even`) -- point
`ENGINE_ROOM_BASE_URL` at the real backend later and nothing on this
module's side needs to change, per ARCHITECTURE.md's own documented
contract. This file does not touch MongoDB or any Backend-owned collection
-- it's a pure in-memory Python mock, run entirely standalone.

Run standalone (own port, Swagger UI at /docs for interactive testing):
    python scripts/mock_pricing_engine.py
    # or: uvicorn scripts.mock_pricing_engine:app --port 9101 --reload

To drive Bot Engine's actual sales flow against this mock instead of
`tests/mocks/engine_room.py`'s flat placeholder, point `.env`'s
`ENGINE_ROOM_BASE_URL` at `http://localhost:9101` (or
`http://host.docker.internal:9101` from inside the `app` container) --
note this mock only implements pricing, so client/order/escalation/payment
calls from a full chat won't resolve; it's meant for exercising the pricing
formula directly (curl/Swagger), not a full drop-in replacement.

Example:
    curl "http://localhost:9101/pricing/quote?product_id=demo&university=University+of+Leicester&degree=BSc&task=Business+Management+Assignment&nationality=International"
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import uvicorn
from fastapi import FastAPI

app = FastAPI(title="Mock Engine Room -- Dynamic Pricing Engine")


def _row(
    extra1: float, extra2: float, fixed_cost: float, discount1: float, discount2: float, break_even: float
) -> dict[str, float]:
    return {
        "extra1": extra1,
        "extra2": extra2,
        "fixed_cost": fixed_cost,
        "discount1": discount1,
        "discount2": discount2,
        "break_even": break_even,
    }


# ─── Pricing table (Backend TRD §4.1.1's two-sheet Excel structure, hand-
# transcribed for this mock). Keyed by (university, degree, task), looked
# up with lenient substring matching via `_find_row` below. Six price
# points per row, always extra1 > extra2 > fixed_cost > discount1 >
# discount2 >= break_even, matching the Excel columns' own described
# order. International clients are priced at a modest premium over UAE
# clients for the same task -- the TRD doesn't state a direction; this is
# a reasonable, clearly-documented demo assumption, not a business rule
# from the doc itself. ───────────────────────────────────────────────────
PRICING_TABLE: dict[str, dict[tuple[str, str, str], dict[str, float]]] = {
    "uae": {
        ("aru", "ba", "essay"): _row(600, 520, 450, 400, 370, 320),
        ("aru", "masters", "dissertation chapter"): _row(1400, 1250, 1100, 950, 880, 780),
        ("aru", "mba", "assignment"): _row(1200, 1050, 900, 800, 750, 700),
        ("aru", "dba", "thesis chapter"): _row(2600, 2350, 2100, 1900, 1780, 1600),
        ("sussex", "masters", "dissertation"): _row(1500, 1320, 1150, 1000, 920, 820),
        ("bolton", "bsc", "business management assignment"): _row(700, 610, 520, 460, 420, 370),
        ("essex", "ba", "essay"): _row(650, 560, 480, 420, 390, 340),
        ("essex", "ma", "report"): _row(1100, 970, 850, 740, 690, 610),
        ("uclan", "ba", "assignment"): _row(680, 590, 510, 450, 410, 360),
        ("uclan", "mba", "assignment"): _row(1250, 1100, 950, 830, 770, 700),
        ("uclan", "mres", "research proposal"): _row(1350, 1180, 1020, 890, 830, 740),
        ("uclan", "dba", "thesis chapter"): _row(2700, 2420, 2150, 1950, 1820, 1650),
        ("university of leicester", "bsc", "business management assignment"): _row(1200, 1000, 900, 800, 750, 700),
        ("university of leicester", "ma", "essay"): _row(1000, 880, 770, 670, 620, 550),
        ("derby", "masters", "assignment"): _row(1150, 1010, 880, 770, 720, 640),
        ("sunderland", "mba", "assignment"): _row(1300, 1140, 990, 860, 800, 720),
        ("university of law", "llb", "case study"): _row(950, 840, 730, 640, 590, 520),
        ("exceed college", "dba", "thesis chapter"): _row(2500, 2250, 2000, 1800, 1680, 1500),
        ("exceed college", "masters", "dissertation"): _row(1450, 1280, 1120, 970, 900, 800),
    },
    "international": {
        ("aru", "ba", "essay"): _row(680, 590, 510, 450, 420, 360),
        ("aru", "masters", "dissertation chapter"): _row(1580, 1400, 1240, 1080, 1000, 880),
        ("aru", "mba", "assignment"): _row(1350, 1180, 1020, 900, 840, 780),
        ("aru", "dba", "thesis chapter"): _row(2950, 2650, 2380, 2150, 2000, 1800),
        ("sussex", "masters", "dissertation"): _row(1700, 1500, 1300, 1130, 1040, 920),
        ("bolton", "bsc", "business management assignment"): _row(790, 690, 590, 520, 470, 410),
        ("essex", "ba", "essay"): _row(730, 630, 540, 470, 440, 380),
        ("essex", "ma", "report"): _row(1240, 1090, 960, 830, 780, 690),
        ("uclan", "ba", "assignment"): _row(770, 670, 580, 510, 460, 400),
        ("uclan", "mba", "assignment"): _row(1410, 1240, 1070, 940, 870, 790),
        ("uclan", "mres", "research proposal"): _row(1520, 1330, 1150, 1000, 940, 830),
        ("uclan", "dba", "thesis chapter"): _row(3050, 2730, 2430, 2200, 2050, 1860),
        ("university of leicester", "bsc", "business management assignment"): _row(1350, 1130, 1020, 900, 840, 790),
        ("university of leicester", "ma", "essay"): _row(1130, 990, 870, 760, 700, 620),
        ("derby", "masters", "assignment"): _row(1300, 1140, 990, 870, 810, 720),
        ("sunderland", "mba", "assignment"): _row(1470, 1290, 1120, 970, 900, 810),
        ("university of law", "llb", "case study"): _row(1070, 950, 820, 720, 660, 590),
        ("exceed college", "dba", "thesis chapter"): _row(2850, 2560, 2280, 2050, 1900, 1710),
        ("exceed college", "masters", "dissertation"): _row(1650, 1450, 1270, 1100, 1020, 900),
    },
}

# University of Europe (UOE) -- semester-based pricing exception (§4.1.2),
# not per-task. Keyed by nationality then degree level. The Bachelors/
# Masters Semester 1 opening/break-even figures are the TRD's own literal
# example numbers (in AED there; kept as plain numbers here since Bot
# Engine's own reply text always prefixes "$", a pre-existing formatting
# choice this mock doesn't change -- see negotiation_service.py's own
# "demo-only formula" caveat for the same currency-symbol simplification).
UOE_SEMESTER_PRICING: dict[str, dict[str, dict[str, float]]] = {
    "uae": {
        "bachelors": _row(2200, 1900, 1600, 1300, 1150, 1000),
        "masters": _row(3200, 2750, 2300, 1900, 1700, 1500),
    },
    "international": {
        "bachelors": _row(2500, 2150, 1800, 1480, 1300, 1130),
        "masters": _row(3600, 3080, 2580, 2130, 1900, 1680),
    },
}

# Fallback for a task/university combination not in the table above. The
# real Engine Room escalates to a human for manual pricing when this
# happens (§4.1.2 "if task not in table -> escalate") -- a mock has no
# human to hand off to, so it returns a reasonable generic band instead of
# a hard error, keeping a demo conversation flowing. Flagged via
# `"fallback": true` in the response so it's obvious when exploring this
# by hand that a real quote wasn't found.
DEFAULT_ROW = _row(650, 560, 480, 420, 390, 340)


def _normalize(value: str | None) -> str:
    return (value or "").strip().lower()


def _resolve_nationality_sheet(nationality: str | None) -> str:
    """UAE clients -> Sheet 1, everyone else (including unknown/
    unconfirmed, per §4.1.2's own "if not confirmed, check phone country
    code" -- this mock has no phone number to check, so it defaults to the
    International sheet rather than guessing UAE) -> Sheet 2."""
    return "uae" if _normalize(nationality) == "uae" else "international"


def _split_bundle_tasks(task: str) -> list[str]:
    """A client describing multiple assignments in one message ("essay and
    report", "essay, report, presentation") is a module/bundle (§4.1.4) --
    summed, not quoted per-task. Splits on the common separators a real
    client message would use; a task with none of these separators is
    just one task, unchanged."""
    parts = re.split(r",|\band\b|\+|/", task, flags=re.IGNORECASE)
    return [p.strip() for p in parts if p.strip()]


def _find_row(sheet: str, university: str, task: str) -> dict[str, float] | None:
    uni_norm = _normalize(university)
    task_norm = _normalize(task)
    for (row_uni, _row_degree, row_task) in PRICING_TABLE[sheet]:
        if (row_uni in uni_norm or uni_norm in row_uni) and (row_task in task_norm or task_norm in row_task):
            return PRICING_TABLE[sheet][(row_uni, _row_degree, row_task)]
    return None


def lookup_quote(
    *, product_id: str, university: str | None, degree: str | None, task: str, nationality: str | None
) -> dict[str, Any]:
    """Core pricing logic -- returns the exact `/pricing/quote` response
    shape (`extra1, extra2, fixed_cost, discount1, discount2, break_even`)
    `services/crm_client.py::get_pricing_quote` already expects, plus two
    informational-only extra fields (`fallback`, `pricing_note`) that
    Bot Engine's own consumers simply ignore (they only read the six
    documented keys) -- useful when exploring this mock directly."""
    sheet = _resolve_nationality_sheet(nationality)
    uni_norm = _normalize(university)
    deg_norm = _normalize(degree)

    if "university of europe" in uni_norm or uni_norm == "uoe":
        semester_key = "masters" if "master" in deg_norm else "bachelors"
        row = UOE_SEMESTER_PRICING[sheet][semester_key]
        return {**row, "fallback": False, "pricing_note": f"University of Europe semester pricing ({semester_key})"}

    task_parts = _split_bundle_tasks(task)
    matched_rows = [_find_row(sheet, university or "", part) for part in task_parts]
    any_fallback = any(row is None for row in matched_rows)
    resolved_rows = [row or DEFAULT_ROW for row in matched_rows]

    if len(resolved_rows) > 1:
        summed = {
            key: round(sum(row[key] for row in resolved_rows), 2)
            for key in ("extra1", "extra2", "fixed_cost", "discount1", "discount2", "break_even")
        }
        return {
            **summed,
            "fallback": any_fallback,
            "pricing_note": f"Module bundle ({len(resolved_rows)} tasks summed, §4.1.4)",
        }

    row = resolved_rows[0]
    return {**row, "fallback": any_fallback, "pricing_note": None}


@app.get("/pricing/quote")
async def pricing_quote(
    product_id: str,
    task: str,
    university: str | None = None,
    degree: str | None = None,
    nationality: str | None = None,
) -> dict[str, Any]:
    return lookup_quote(product_id=product_id, university=university, degree=degree, task=task, nationality=nationality)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "service": "mock-pricing-engine"}


if __name__ == "__main__":
    print("Mock Dynamic Pricing Engine (Backend TRD §4.1)")
    print("Try, e.g.:")
    print(
        '  curl "http://localhost:9101/pricing/quote?product_id=demo&university=University+of+'
        'Leicester&degree=BSc&task=Business+Management+Assignment&nationality=International"'
    )
    print(
        '  curl "http://localhost:9101/pricing/quote?product_id=demo&university=University+of+'
        'Europe&degree=Masters&task=Semester+1&nationality=UAE"'
    )
    print("Swagger UI: http://localhost:9101/docs")
    uvicorn.run(app, host="0.0.0.0", port=9101, log_level="info")
