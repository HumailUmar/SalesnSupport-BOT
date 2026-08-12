"""TRD §6 — Database schema tests (D1-D8)."""

import subprocess


def _table_columns(table: str) -> set[str]:
    result = subprocess.run(
        [
            "docker", "exec", "sales-bot-postgres", "psql", "-U", "postgres",
            "-d", "synkora", "-t", "-c",
            f"SELECT column_name FROM information_schema.columns WHERE table_name = '{table}' ORDER BY ordinal_position;",
        ],
        capture_output=True, text=True, timeout=15,
    )
    return {line.strip() for line in (result.stdout or "").splitlines() if line.strip()}


def test_negotiation_states_table_fields():
    """D1 — TRD §6.1 fields present."""
    cols = _table_columns("negotiation_states")
    for required in [
        "id", "conversation_id", "current_stage", "price_history",
        "break_even_price", "last_discount_offered", "discount_valid_until",
        "client_stated_budget", "is_urgent", "updated_at",
    ]:
        assert required in cols, f"negotiation_states missing '{required}'"


def test_payments_table_fields():
    """D2 — TRD §6.2 fields present (DB column names)."""
    cols = _table_columns("payments")
    # DB uses payment_provider (mapped to model.provider), payment_completed_at (model.completed_at),
    # webhook_data (model.webhook_payload). See src/models/payment.py for the name= remappings.
    for required in [
        "id", "order_id", "payment_provider", "amount", "currency", "status",
        "payment_link", "webhook_received", "created_at", "payment_completed_at",
    ]:
        assert required in cols, f"payments missing '{required}'"


def test_instalment_tables_present():
    """D3 — instalment_plans + instalment_schedules exist."""
    plans = _table_columns("instalment_plans")
    scheds = _table_columns("instalment_schedules")
    assert plans, "instalment_plans table missing"
    assert scheds, "instalment_schedules table missing"
    for required in ["instalment_number", "amount", "due_date", "status"]:
        assert required in scheds, f"instalment_schedules missing '{required}'"


def test_pre_due_reminder_column_added():
    """Migration 008 — pre_due_reminder_sent column present."""
    cols = _table_columns("instalment_schedules")
    assert "pre_due_reminder_sent" in cols


def test_automation_sequence_tables_present():
    """D4 — automation_sequences and automation_steps tables."""
    seqs = _table_columns("automation_sequences")
    steps = _table_columns("automation_steps")
    assert seqs
    assert "trigger_event" in seqs
    assert "is_active" in seqs
    assert steps
    for required in ["step_number", "delay_hours", "message_template", "crm_action"]:
        assert required in steps, f"automation_steps missing '{required}'"


def test_automation_execution_table_matches_trd():
    """D5 — TRD §6.5 fields."""
    cols = _table_columns("automation_executions")
    for required in [
        "id", "sequence_id", "conversation_id", "current_step_number",
        "next_run_at", "status", "client_responded_at",
    ]:
        assert required in cols, f"automation_executions missing '{required}'"


def test_pricing_rules_table_present():
    """D6 — pricing_rules table exists with core columns (DB uses TRD Excel names)."""
    cols = _table_columns("pricing_rules")
    # DB uses extra_amount_1 / extra_amount_2 / fixed_cost (TRD Excel column names).
    # Model exposes them as opening_price / second_offer / third_offer via name= mapping.
    for required in [
        "extra_amount_1", "extra_amount_2", "fixed_cost",
        "first_discount", "second_discount", "break_even_cost",
        "client_region", "task_name",
    ]:
        assert required in cols, f"pricing_rules missing '{required}'"


def test_client_module_schedules_table_present():
    """D7 — client_module_schedules table exists."""
    cols = _table_columns("client_module_schedules")
    assert cols, "client_module_schedules table missing"


def test_question_bank_templates_table_present():
    """D8 — question_bank_templates table exists and has action_type."""
    cols = _table_columns("question_bank_templates")
    assert cols
    for required in ["scenario_code", "scenario_name", "response_template", "action_type"]:
        assert required in cols, f"question_bank_templates missing '{required}'"


def test_all_migrations_applied():
    """All 11 migrations applied cleanly."""
    result = subprocess.run(
        [
            "docker", "exec", "sales-bot-postgres", "psql", "-U", "postgres",
            "-d", "synkora", "-t", "-c",
            "SELECT version_num FROM alembic_version;",
        ],
        capture_output=True, text=True, timeout=15,
    )
    head = (result.stdout or "").strip()
    # Head should be the highest migration ID we've written: 010_roles_permissions_alignment
    assert head == "010_roles_permissions_alignment", f"Unexpected alembic head: {head}"
