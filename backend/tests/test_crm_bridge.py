"""TRD §4.6 — CRM Bridge tests (C1-C16)."""


CRM_ENDPOINTS = [
    ("/api/v1/engine-room/crm/client", ["get", "post"]),                       # C1, C2
    ("/api/v1/engine-room/crm/client/{client_id}", ["put"]),                    # C3
    ("/api/v1/engine-room/crm/client/{client_id}/tag", ["post"]),               # C4
    ("/api/v1/engine-room/crm/order", ["post"]),                                # C5
    ("/api/v1/engine-room/crm/order/{order_id}", ["get", "put"]),               # C6, C7
    ("/api/v1/engine-room/crm/order/{order_id}/comment", ["post"]),             # C8
    ("/api/v1/engine-room/crm/lead/status", ["put"]),                           # C9
    ("/api/v1/engine-room/crm/lead/comment", ["post"]),                         # C10
    ("/api/v1/engine-room/crm/instalment/create", ["post"]),                    # C11
    ("/api/v1/engine-room/crm/instalment/schedule/{order_id}", ["get"]),        # C12
    ("/api/v1/engine-room/crm/instalment/status", ["post"]),                    # C13
    ("/api/v1/engine-room/crm/schedule/{client_id}", ["get"]),                  # C14
    ("/api/v1/engine-room/crm/schedule/{client_id}/next", ["get"]),             # C15
    ("/api/v1/engine-room/crm/credentials/{client_id}", ["get"]),               # C16
]


def test_all_crm_endpoints_registered(public_client):
    """C1-C16 — every TRD §4.6.2 CRM endpoint is registered."""
    r = public_client.get("/api/v1/openapi.json")
    assert r.status_code == 200
    paths = r.json()["paths"]

    missing = []
    for path, methods in CRM_ENDPOINTS:
        if path not in paths:
            missing.append(f"path missing: {path}")
            continue
        for method in methods:
            if method not in paths[path]:
                missing.append(f"{method.upper()} on {path}")
    assert not missing, f"Missing CRM endpoints: {missing}"


def test_crm_instalment_endpoints_require_auth(public_client):
    """C11-C13 — Instalment endpoints must reject unauthenticated calls."""
    r = public_client.post(
        "/api/v1/engine-room/crm/instalment/create",
        json={"order_id": "ORD-1", "schedule": []},
    )
    assert r.status_code in (401, 403, 422)  # 422 if validation runs first
    r = public_client.get("/api/v1/engine-room/crm/instalment/schedule/ORD-1")
    assert r.status_code in (401, 403)
    r = public_client.post(
        "/api/v1/engine-room/crm/instalment/status",
        json={"order_id": "ORD-1", "instalment_number": 1, "status": "paid"},
    )
    assert r.status_code in (401, 403, 422)


def test_crm_schedule_next_endpoint_registered(public_client):
    """C15 — /crm/schedule/{client_id}/next endpoint exists."""
    r = public_client.get("/api/v1/openapi.json")
    paths = r.json()["paths"]
    assert "/api/v1/engine-room/crm/schedule/{client_id}/next" in paths


def test_crm_bridge_service_methods_present():
    """C11-C15 — CRMBridgeService exposes helpers used by these endpoints."""
    import subprocess
    result = subprocess.run(
        [
            "docker", "exec", "sales-bot-api", "python", "-c",
            "from src.services.crm_bridge_service import CRMBridgeService;"
            "svc = CRMBridgeService();"
            "print("
            "hasattr(svc,'write_instalment_schedule'),"
            "hasattr(svc,'read_instalment_schedule'),"
            "hasattr(svc,'update_instalment_status'),"
            "hasattr(svc,'get_next_due_assignment'),"
            "hasattr(svc,'get_recurring_schedule'))",
        ],
        capture_output=True, text=True, timeout=30,
    )
    stdout = (result.stdout or "").strip().splitlines()[-1]
    assert stdout == "True True True True True", stdout
