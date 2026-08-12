"""Single entry point that runs every phase's test file (Phase 1-9, plus the
TRD compliance pass) in one go.

Since the Mongo cutover, every test wires Beanie directly against one shared
MongoDB test database (tests/conftest.py) instead of an in-memory SQLite
engine -- collections/indexes are created once per run, not once per test.
Defaults to a local disposable Mongo container so the full suite runs in
~1-2 minutes (measured: 88s):

    docker run -d --name mchat-test-mongo -p 27018:27017 mongo:7   # once, leave it running

The fixture auto-detects running inside Docker and connects via
host.docker.internal:27018 in that case. Set TEST_MONGODB_URI to the real
Atlas connection string (from .env) if you actually want to verify against
the real cluster instead -- real network round trips make the same run take
~13-14 minutes (measured), so that's an explicit opt-in, not the default.
motor/beanie are core dependencies now (no extra needed).

Run with (PowerShell, from the project root — the ${PWD} bind mounts only
resolve correctly from PowerShell on this machine, not through a plain Bash
shell):

    docker compose run --rm -v "${PWD}/tests:/srv/app/tests" -v "${PWD}/app:/srv/app/app" `
      -v "${PWD}/pyproject.toml:/srv/app/pyproject.toml" `
      app sh -c "pip install -q -e '.[test]' && python tests/all_phases_test.py"

This is a plain script (guarded by __main__), not a pytest test module
itself, so `pytest tests/` still only collects real tests from the other
files -- this file just calls `pytest.main()` on all of them at once so you
don't have to list every file by hand.
"""

from __future__ import annotations

import sys

import pytest

TEST_FILES = [
    "tests/test_phase1_product_config.py",
    "tests/test_phase2_message_pipeline.py",
    "tests/test_phase3_memory_language_mimicry.py",
    "tests/test_phase4_mode_detection.py",
    "tests/test_phase5_question_bank.py",
    "tests/test_phase6_order_identification_crm.py",
    "tests/test_phase7_escalation_voice_file.py",
    "tests/test_phase8_integration.py",
    "tests/test_phase9_pipeline_assembly.py",
    "tests/test_trd_compliance.py",
    "tests/test_sales_payment_flow.py",
]

if __name__ == "__main__":
    sys.exit(pytest.main(["-v", *TEST_FILES]))
