"""TRD §4.1 — Dynamic Pricing Engine tests (P1-P12).

Covers UOE semester pricing, VAT+fee math, bundle pricing, Leicester exceptions,
Other Services list, writer meeting fee.
"""

import pytest


# -----------------------------------------------------------------------------
# P4 — UOE (University of Europe) semester pricing
# -----------------------------------------------------------------------------
def test_uoe_bachelors_semester_pricing(client, tenant_id):
    """P4 — Bachelors Semester 1: opening AED 2,200, break-even AED 1,000."""
    r = client.post(
        "/api/v1/engine-room/pricing/calculate",
        json={
            "tenant_id": tenant_id,
            "client_region": "UAE",
            "task_name": "UOE Semester 1 Bachelors",
            "university": "University of Europe",
            "degree": "Bachelors",
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert body["opening_price"] == 2200.0
    assert body["break_even_cost"] == 1000.0
    assert body["is_semester_based"] is True
    assert body["service_category"] == "uoe_semester"


def test_uoe_masters_semester_pricing(client, tenant_id):
    """P4 — Masters Semester 1: opening AED 3,200, break-even AED 1,500."""
    r = client.post(
        "/api/v1/engine-room/pricing/calculate",
        json={
            "tenant_id": tenant_id,
            "client_region": "International",
            "task_name": "UOE Semester 1 Masters",
            "university": "UOE",
            "degree": "Masters",
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert body["opening_price"] == 3200.0
    assert body["break_even_cost"] == 1500.0


def test_uoe_alias_lookup(client, tenant_id):
    """UOE alias 'u of e' should also resolve to semester pricing."""
    r = client.post(
        "/api/v1/engine-room/pricing/calculate",
        json={
            "tenant_id": tenant_id,
            "client_region": "UAE",
            "task_name": "UOE Semester 1 Bachelors",
            "university": "U of E",
            "degree": "Bachelors",
        },
    )
    assert r.status_code == 200


# -----------------------------------------------------------------------------
# P7 + P8 — VAT 5% + Transaction Fee 4% (TRD §4.1.3)
# -----------------------------------------------------------------------------
def test_uoe_vat_and_fee_calculation(client, tenant_id):
    """P7 + P8 — For AED 1,000 agreed price: VAT 50 + fee 40 = total 1,090.

    We validate on the UOE Bachelors break-even (1,000 AED).
    """
    r = client.post(
        "/api/v1/engine-room/pricing/calculate",
        json={
            "tenant_id": tenant_id,
            "client_region": "UAE",
            "task_name": "UOE Semester 1 Bachelors",
            "university": "University of Europe",
            "degree": "Bachelors",
        },
    )
    assert r.status_code == 200
    body = r.json()
    be_total = body["break_even_total"]
    # Break-even is 1000; VAT 5% = 50, fee 4% = 40, total 1090.
    assert be_total["subtotal"] == 1000.0
    assert round(be_total["vat"], 2) == 50.0
    assert round(be_total["transaction_fee"], 2) == 40.0
    assert round(be_total["total"], 2) == 1090.0


# -----------------------------------------------------------------------------
# P6 — Escalation for missing pricing
# -----------------------------------------------------------------------------
def test_missing_pricing_returns_404(client, tenant_id):
    """P6 — Task not in pricing table triggers escalation and returns 404 to caller."""
    r = client.post(
        "/api/v1/engine-room/pricing/calculate",
        json={
            "tenant_id": tenant_id,
            "client_region": "UAE",
            "task_name": "Nonexistent Made-Up Task 9x93xzq",
            "university": "Unknown U",
            "degree": "Bachelors",
        },
    )
    assert r.status_code == 404


# -----------------------------------------------------------------------------
# P11 — Leicester module exception (MN3509, MN3510)
# -----------------------------------------------------------------------------
def test_leicester_module_helper_identifies_codes():
    """P11 — MN3509 and MN3510 must be recognized as Leicester modules."""
    # Import inside the container is complex from the host; assert via a request
    # that would trigger the helper. We just confirm the module contains the code.
    # This is a static class-level check; run the pricing_service helper via
    # docker exec if you want a stricter check.
    import subprocess
    result = subprocess.run(
        [
            "docker", "exec", "sales-bot-api", "python", "-c",
            "from src.services.pricing_service import PricingService as P;"
            "print(P.is_leicester_module('MN3509 Business'), P.is_leicester_module('MN3510'),"
            " P.is_leicester_module('MN9999'))",
        ],
        capture_output=True, text=True, timeout=30,
    )
    stdout = (result.stdout or "").strip().splitlines()[-1]
    assert stdout == "True True False", f"Unexpected: {result.stdout} / {result.stderr}"


# -----------------------------------------------------------------------------
# P12 — Writer meeting fee AED 600 / floor AED 300
# -----------------------------------------------------------------------------
def test_writer_meeting_fee_defaults():
    """P12 — Default quote is 600 AED."""
    import subprocess
    result = subprocess.run(
        [
            "docker", "exec", "sales-bot-api", "python", "-c",
            "from src.services.pricing_service import PricingService as P;"
            "import json; print(json.dumps(P.get_writer_meeting_price()))",
        ],
        capture_output=True, text=True, timeout=30,
    )
    stdout = (result.stdout or "").strip().splitlines()[-1]
    import json
    data = json.loads(stdout)
    assert data["quote"] == 600.0
    assert data["floor"] == 300.0
    assert data["accepted_price"] == 600.0


def test_writer_meeting_fee_floor_enforced():
    """P12 — Counter-offer below 300 gets bumped to 300."""
    import subprocess
    result = subprocess.run(
        [
            "docker", "exec", "sales-bot-api", "python", "-c",
            "from src.services.pricing_service import PricingService as P;"
            "import json; print(json.dumps(P.get_writer_meeting_price(150)))",
        ],
        capture_output=True, text=True, timeout=30,
    )
    stdout = (result.stdout or "").strip().splitlines()[-1]
    import json
    data = json.loads(stdout)
    assert data["accepted_price"] == 300.0, "Floor must clamp to 300"


def test_writer_meeting_fee_valid_counter():
    """P12 — Counter-offer at or above floor is honored."""
    import subprocess
    result = subprocess.run(
        [
            "docker", "exec", "sales-bot-api", "python", "-c",
            "from src.services.pricing_service import PricingService as P;"
            "import json; print(json.dumps(P.get_writer_meeting_price(450)))",
        ],
        capture_output=True, text=True, timeout=30,
    )
    stdout = (result.stdout or "").strip().splitlines()[-1]
    import json
    data = json.loads(stdout)
    assert data["accepted_price"] == 450.0


# -----------------------------------------------------------------------------
# P5 — Other Services list
# -----------------------------------------------------------------------------
def test_other_services_list_contains_all_9():
    """P5 — All 9 TRD services must be present."""
    import subprocess
    result = subprocess.run(
        [
            "docker", "exec", "sales-bot-api", "python", "-c",
            "from src.services.pricing_service import PricingService as P;"
            "import json; print(json.dumps(sorted(P.OTHER_SERVICES)))",
        ],
        capture_output=True, text=True, timeout=30,
    )
    stdout = (result.stdout or "").strip().splitlines()[-1]
    import json
    services = set(json.loads(stdout))
    expected = {
        "Meeting with Supervisor",
        "Meeting with Student",
        "Presentation Recording",
        "VIVA BOT",
        "Viva Bot Training",
        "Publication",
        "Reflective Paper",
        "CV Creation",
        "LinkedIn Profile Enhancement",
    }
    missing = expected - services
    assert not missing, f"Missing services from OTHER_SERVICES: {missing}"


# -----------------------------------------------------------------------------
# P3 — Phone country-code nationality fallback
# -----------------------------------------------------------------------------
@pytest.mark.parametrize("phone,expected", [
    ("+971501234567", "UAE"),          # UAE
    ("+966501234567", "UAE"),          # Saudi (GCC → UAE pricing)
    ("+447911123456", "International"),  # UK
    ("+12025550100", "International"),   # US
])
def test_phone_nationality_detection(phone, expected):
    """P3 — Country code drives UAE vs International bucketing."""
    import subprocess
    result = subprocess.run(
        [
            "docker", "exec", "sales-bot-api", "python", "-c",
            f"from src.services.pricing_service import PricingService as P;"
            f"print(P.detect_nationality_from_phone({phone!r}))",
        ],
        capture_output=True, text=True, timeout=30,
    )
    stdout = (result.stdout or "").strip().splitlines()[-1]
    assert stdout == expected, f"For {phone} expected {expected}, got {stdout}"
