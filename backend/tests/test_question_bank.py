"""Support Bot Question Bank tests (Q1-Q6) + Multi-order disambiguation (S1)."""

import subprocess


# -----------------------------------------------------------------------------
# Q3 — All 40 scenarios seeded
# -----------------------------------------------------------------------------
def test_all_40_scenarios_seeded():
    """Q3 — QB_01 through QB_40 present in question_bank_templates."""
    result = subprocess.run(
        [
            "docker", "exec", "sales-bot-postgres", "psql", "-U", "postgres",
            "-d", "synkora", "-t", "-c",
            "SELECT scenario_code FROM question_bank_templates ORDER BY scenario_code;",
        ],
        capture_output=True, text=True, timeout=15,
    )
    codes = {line.strip() for line in (result.stdout or "").splitlines() if line.strip()}
    expected = {f"QB_{n:02d}" for n in range(1, 41)}
    missing = expected - codes
    assert not missing, f"Missing question bank templates: {sorted(missing)}"


# -----------------------------------------------------------------------------
# Q4 — Intent matching
# -----------------------------------------------------------------------------
def test_intent_match_endpoint_maps_query(client):
    """Q4 — /question-bank/match-intent classifies common queries."""
    r = client.post(
        "/api/v1/engine-room/question-bank/match-intent",
        json={"raw_query": "when will i get my final file?"},
    )
    assert r.status_code == 200
    body = r.json()
    # Should match a scenario (QB_02 = final file)
    assert body["matched"] is True
    assert body["scenario_code"].startswith("QB_")


def test_intent_match_multiple_variants(client):
    """Q4 — Various support scenarios should match."""
    cases = [
        ("please share my invoice", True),               # QB_23
        ("i want to cancel my order", True),             # QB_39
        ("the app is not working", True),                # QB_30
        ("what is the weather today", False),            # no match → escalate
    ]
    for query, expected_match in cases:
        r = client.post(
            "/api/v1/engine-room/question-bank/match-intent",
            json={"raw_query": query},
        )
        assert r.status_code == 200, f"query={query!r} status={r.status_code}"
        body = r.json()
        assert body["matched"] == expected_match, (
            f"query={query!r} matched={body['matched']} expected={expected_match}"
        )


def test_intent_match_unmatched_returns_holding_response(client):
    """Q6 — Unmatched query returns the TRD holding response + escalate action."""
    r = client.post(
        "/api/v1/engine-room/question-bank/match-intent",
        json={"raw_query": "something completely random xyzqwerty"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["matched"] is False
    assert body["fallback_action"] == "escalate_unanswered"
    # TRD §5 holding message
    assert "check this for you" in (body["fallback_response"] or "").lower()


# -----------------------------------------------------------------------------
# Q1 + Q2 — Question bank endpoints
# -----------------------------------------------------------------------------
def test_question_bank_templates_endpoint(client):
    """Q2 — GET /question-bank/templates returns seeded scenarios."""
    r = client.get("/api/v1/engine-room/question-bank/templates")
    assert r.status_code == 200
    body = r.json()
    assert body["count"] >= 40
    codes = [t["scenario_code"] for t in body["templates"]]
    for expected in ["QB_01", "QB_20", "QB_40"]:
        assert expected in codes


# -----------------------------------------------------------------------------
# S1 — Multi-order disambiguation
# -----------------------------------------------------------------------------
def test_disambiguation_endpoint_registered(public_client):
    """S1 — /question-bank/disambiguate-order is registered."""
    r = public_client.get("/api/v1/openapi.json")
    paths = r.json()["paths"]
    assert "/api/v1/engine-room/question-bank/disambiguate-order" in paths


def test_disambiguation_intent_matcher_class_method():
    """Q4 — match_intent class method covers all 40 scenarios."""
    result = subprocess.run(
        [
            "docker", "exec", "sales-bot-api", "python", "-c",
            "from src.services.question_bank_service import QuestionBankService as Q;"
            "print(len(Q.INTENT_KEYWORDS))",
        ],
        capture_output=True, text=True, timeout=30,
    )
    stdout = (result.stdout or "").strip().splitlines()[-1]
    assert int(stdout) == 40, f"Expected 40 QB codes in INTENT_KEYWORDS, got {stdout}"
