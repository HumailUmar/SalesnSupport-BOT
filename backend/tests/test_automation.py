"""TRD §4.5 + §4.7 — Automation & Follow-Up Engine tests (F1-F10, A1-A7)."""

import subprocess


def test_all_six_trd_triggers_seeded():
    """F1-F6 — Six default sequences seeded per tenant."""
    result = subprocess.run(
        [
            "docker", "exec", "sales-bot-postgres", "psql", "-U", "postgres",
            "-d", "synkora", "-t", "-c",
            "SELECT DISTINCT trigger_event FROM automation_sequences ORDER BY trigger_event;",
        ],
        capture_output=True, text=True, timeout=15,
    )
    output = (result.stdout or "").lower()
    for trig in [
        "mid_negotiation_silence",
        "post_quote_silence",
        "post_agreement_silence",
        "payment_link_sent_standard",
        "payment_link_sent_urgent",
        "missed_instalment",
    ]:
        assert trig in output, f"Missing default sequence for trigger: {trig}"


def test_automation_execution_task_succeeds():
    """A5 — Celery Beat task executes with no errors."""
    result = subprocess.run(
        [
            "docker", "exec", "sales-bot-celery-worker",
            "celery", "-A", "celery_app", "call", "engine_room.execute_automation_steps",
        ],
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0
    import time
    time.sleep(4)
    logs = subprocess.run(
        ["docker", "logs", "sales-bot-celery-worker", "--tail", "30"],
        capture_output=True, text=True,
    )
    combined = logs.stdout + logs.stderr
    assert "execute_automation_steps" in combined
    assert "steps_executed" in combined


def test_stop_execution_by_conversation_method_exists():
    """A6 — Method renamed from stop_sequence to stop_execution_by_conversation."""
    result = subprocess.run(
        [
            "docker", "exec", "sales-bot-api", "python", "-c",
            "from src.services.automation_service import AutomationService;"
            "print(hasattr(AutomationService, 'stop_execution_by_conversation'))",
        ],
        capture_output=True, text=True, timeout=30,
    )
    assert (result.stdout or "").strip().splitlines()[-1] == "True"


def test_automation_step_supports_all_trd_fields():
    """A4 — Steps must support step_number, delay_hours, message_template, crm_action, crm_action_data."""
    result = subprocess.run(
        [
            "docker", "exec", "sales-bot-api", "python", "-c",
            "from src.models.automation_sequence import AutomationStep;"
            "cols = {c.name for c in AutomationStep.__table__.columns};"
            "req = {'step_number','delay_hours','message_template','crm_action','crm_action_data'};"
            "print(req.issubset(cols))",
        ],
        capture_output=True, text=True, timeout=30,
    )
    assert (result.stdout or "").strip().splitlines()[-1] == "True"


def test_crm_action_dispatch_is_real_not_todo():
    """F8 — _execute_crm_action must call CRMBridgeService, not just log."""
    result = subprocess.run(
        [
            "docker", "exec", "sales-bot-api", "python", "-c",
            "import inspect;"
            "from src.services.automation_service import AutomationService;"
            "src = inspect.getsource(AutomationService._execute_crm_action);"
            "print('CRMBridgeService' in src and 'update_lead_status' in src)",
        ],
        capture_output=True, text=True, timeout=30,
    )
    assert (result.stdout or "").strip().splitlines()[-1] == "True"


def test_escalate_to_senior_is_real_not_todo():
    """F9 — _escalate_to_senior must call CRMBridgeService and record escalation."""
    result = subprocess.run(
        [
            "docker", "exec", "sales-bot-api", "python", "-c",
            "import inspect;"
            "from src.services.automation_service import AutomationService;"
            "src = inspect.getsource(AutomationService._escalate_to_senior);"
            "print('CRMBridgeService' in src and 'escalate' in src)",
        ],
        capture_output=True, text=True, timeout=30,
    )
    assert (result.stdout or "").strip().splitlines()[-1] == "True"


def test_automation_execution_next_run_at_field():
    """D5 — AutomationExecution has TRD-compliant next_run_at field."""
    result = subprocess.run(
        [
            "docker", "exec", "sales-bot-api", "python", "-c",
            "from src.models.automation_sequence import AutomationExecution;"
            "cols = {c.name for c in AutomationExecution.__table__.columns};"
            "req = {'next_run_at','current_step_number','trigger_event','completed_steps','failed_steps','client_responded_at'};"
            "print(req.issubset(cols), sorted(req - cols) if not req.issubset(cols) else 'ok')",
        ],
        capture_output=True, text=True, timeout=30,
    )
    stdout = (result.stdout or "").strip().splitlines()[-1]
    assert stdout.startswith("True"), stdout


def test_automation_list_endpoint(client):
    """A3 — GET /automation/sequences lists sequences."""
    r = client.get("/api/v1/engine-room/automation/sequences")
    # Endpoint should exist and return 200 or 404 (empty) — NOT 500 or 401
    assert r.status_code in (200, 404), f"Unexpected status: {r.status_code}, {r.text}"
