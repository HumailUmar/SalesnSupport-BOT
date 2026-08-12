"""TRD §4.4 — Instalment Plan Manager tests (I1-I8)."""

import json
import subprocess
from datetime import date, timedelta


# In-container harness: import service and calculate schedules for each combo.
_HARNESS = """
import asyncio, json
from datetime import date, timedelta
from src.services.instalment_service import InstalmentService
from src.schemas.instalment import InstalmentPlanCreateRequest

svc = InstalmentService(None)

def _mk(order_type, plan_type, total, extra=None):
    kwargs = dict(
        tenant_id="00000000-0000-0000-0000-000000000001",
        conversation_id="c1",
        client_id="cl1",
        order_type=order_type,
        plan_type=plan_type,
        total_amount=total,
        order_deadline=date(2026, 12, 31),
        sale_date=date(2026, 7, 8),
    )
    if extra:
        kwargs.update(extra)
    return InstalmentPlanCreateRequest(**kwargs)

# I1 — DBA monthly, max 5
dba = svc._calculate_schedule(_mk("dba_thesis", "monthly", 5000))
# I2 — DBA chapter-wise (fixed 4)
ch_dates = [date(2026, 8, 1), date(2026, 9, 1), date(2026, 10, 1), date(2026, 11, 1)]
dba_ch = svc._calculate_schedule(_mk("dba_thesis", "chapter_wise", 4000, {"chapter_delivery_dates": ch_dates}))
# I3 — MBA monthly, max 3
mba = svc._calculate_schedule(_mk("mba_dissertation", "monthly", 3000))
# I4 — Single 50/50
single = svc._calculate_schedule(_mk("single_assignment", "split", 2000))
# I5 — Module bundle per-assignment
mod_dates = [date(2026, 8, 1), date(2026, 9, 1), date(2026, 10, 1)]
mb = svc._calculate_schedule(_mk("module_bundle", "per_assignment", 3600, {"assignment_delivery_dates": mod_dates}))

def _serialize(sched):
    return [
        {"n": i["instalment_number"], "amount": i["amount"], "due": i["due_date"].isoformat()}
        for i in sched
    ]

print(json.dumps({
    "dba_monthly": _serialize(dba),
    "dba_chapter": _serialize(dba_ch),
    "mba_monthly": _serialize(mba),
    "single_split": _serialize(single),
    "module_bundle": _serialize(mb),
}))
"""


def _get_all_schedules() -> dict:
    result = subprocess.run(
        ["docker", "exec", "sales-bot-api", "python", "-c", _HARNESS],
        capture_output=True, text=True, timeout=30,
    )
    stdout = (result.stdout or "").strip().splitlines()
    for line in reversed(stdout):
        if line.startswith("{") and line.endswith("}"):
            return json.loads(line)
    raise RuntimeError(f"harness failed:\n{result.stdout}\n{result.stderr}")


def test_dba_monthly_respects_max_5(schedules=None):
    """I1 — DBA monthly max 5 instalments, first on sale date."""
    schedules = schedules or _get_all_schedules()
    dba = schedules["dba_monthly"]
    assert 2 <= len(dba) <= 5, f"DBA monthly must be 2-5, got {len(dba)}"
    assert dba[0]["due"] == "2026-07-08"  # sale date


def test_dba_chapter_wise_fixed_4(schedules=None):
    """I2 — DBA chapter-wise is exactly 4 instalments."""
    schedules = schedules or _get_all_schedules()
    dba_ch = schedules["dba_chapter"]
    assert len(dba_ch) == 4, f"DBA chapter-wise must be exactly 4, got {len(dba_ch)}"


def test_mba_monthly_max_3(schedules=None):
    """I3 — MBA monthly max 3 instalments."""
    schedules = schedules or _get_all_schedules()
    mba = schedules["mba_monthly"]
    assert len(mba) <= 3, f"MBA monthly must be <=3, got {len(mba)}"


def test_single_assignment_50_50(schedules=None):
    """I4 — Single assignment 50/50 split, exactly 2 instalments."""
    schedules = schedules or _get_all_schedules()
    single = schedules["single_split"]
    assert len(single) == 2, "Single assignment must be exactly 2 instalments"
    assert single[0]["amount"] == 1000.0
    assert single[1]["amount"] == 1000.0
    assert single[0]["due"] == "2026-07-08"  # sale date


def test_module_bundle_per_assignment(schedules=None):
    """I5 — TRD §S12: module bundle splits equally per assignment; first on sale date."""
    schedules = schedules or _get_all_schedules()
    mb = schedules["module_bundle"]
    assert len(mb) == 3, "Module bundle must produce one instalment per assignment"
    # 3600 / 3 = 1200 each
    for it in mb:
        assert it["amount"] == 1200.0
    # First instalment due on sale date
    assert mb[0]["due"] == "2026-07-08"
    # Remaining instalments due on delivery dates
    assert mb[1]["due"] == "2026-09-01"
    assert mb[2]["due"] == "2026-10-01"


def test_instalment_hold_task_returns_new_counters():
    """I7 + I8 — Task returns pre_due_sent / reminders_sent / holds_created counters."""
    result = subprocess.run(
        [
            "docker", "exec", "sales-bot-celery-worker",
            "celery", "-A", "celery_app", "call", "engine_room.check_overdue_instalments",
        ],
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, f"Task call failed: {result.stderr}"
    # The call ID is returned by celery; wait for the task to execute and verify via logs.
    import time
    time.sleep(6)
    logs = subprocess.run(
        ["docker", "logs", "sales-bot-celery-worker", "--tail", "50"],
        capture_output=True, text=True, timeout=15,
    )
    assert "check_overdue_instalments" in (logs.stdout + logs.stderr)
    combined = logs.stdout + logs.stderr
    # The task result now includes new counters
    assert "pre_due_sent" in combined
    assert "holds_created" in combined


def test_module_bundle_endpoint_available(public_client):
    """I5 — Module bundle pricing endpoint exposed."""
    r = public_client.get("/api/v1/openapi.json")
    assert r.status_code == 200
    paths = r.json()["paths"]
    assert "/api/v1/engine-room/pricing/bundle" in paths
