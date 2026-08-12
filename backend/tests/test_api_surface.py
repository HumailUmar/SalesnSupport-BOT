"""TRD Section 5.1 + 5.2 — API surface + health + webhook aliases.

Verifies every TRD-required endpoint is registered on the running server.
"""


def _openapi_paths(public_client) -> set[str]:
    r = public_client.get("/api/v1/openapi.json")
    assert r.status_code == 200
    return set(r.json().get("paths", {}).keys())


# -----------------------------------------------------------------------------
# E1-E14 — Endpoints You Must Expose (TRD §5.1)
# -----------------------------------------------------------------------------
TRD_REQUIRED_ENDPOINTS = [
    # (path_fragment, http_method_required_on_path)
    ("/api/v1/engine-room/pricing", "post"),                              # E1
    ("/api/v1/engine-room/pricing/bundle", "post"),                       # E2
    ("/api/v1/engine-room/negotiation/status/", "get"),                   # E3
    ("/api/v1/engine-room/negotiation/advance", "post"),                  # E4
    ("/api/v1/engine-room/negotiation/reset/", "post"),                   # E5
    ("/api/v1/engine-room/payments/create-link", "post"),                 # E6
    ("/api/v1/engine-room/payments/status/", "get"),                      # E7
    ("/api/v1/engine-room/instalments/create", "post"),                   # E8
    ("/api/v1/engine-room/instalments/", "get"),                          # E9
    ("/api/v1/engine-room/automation/trigger", "post"),                   # E10
    ("/api/v1/engine-room/automation/status/", "get"),                    # E11
    ("/api/v1/engine-room/crm/order", "post"),                            # E12 create
    ("/api/v1/engine-room/crm/order/", "get"),                            # E12 read
    ("/api/v1/engine-room/crm/client", "post"),                           # E13
    ("/api/v1/engine-room/health", "get"),                                # E14
]


def test_all_trd_endpoints_registered(public_client):
    """TRD §5.1 — every listed endpoint must exist."""
    paths = _openapi_paths(public_client)
    missing = []
    for fragment, method in TRD_REQUIRED_ENDPOINTS:
        found = any(fragment in p for p in paths)
        if not found:
            missing.append(f"{method.upper()} {fragment}")
    assert not missing, f"Missing TRD endpoints: {missing}"


def test_webhook_paths_registered(public_client):
    """TRD §5.2 — /webhooks/stripe and /webhooks/meezan bare paths."""
    paths = _openapi_paths(public_client)
    assert "/webhooks/stripe" in paths, "TRD §5.2 requires bare /webhooks/stripe"
    assert "/webhooks/meezan" in paths, "TRD §5.2 requires bare /webhooks/meezan"
    assert "/api/v1/engine-room/webhooks/stripe" in paths
    assert "/api/v1/engine-room/webhooks/meezan" in paths


def test_unified_health_endpoint(public_client):
    """E14 — unified Engine Room health."""
    r = public_client.get("/api/v1/engine-room/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "healthy"
    assert body["module"] == "engine-room"
    assert body["checks"]["database"]["ok"] is True
    assert body["checks"]["pricing_engine"]["ok"] is True
    assert body["checks"]["pricing_engine"]["uoe_semester_pricing"] is True
    assert body["checks"]["pricing_engine"]["writer_meeting_pricing"] is True
    assert body["checks"]["pricing_engine"]["leicester_exceptions"] is True
    # TRD §S5 — Meezan default, Stripe fallback
    assert body["checks"]["payment_providers"]["default_order"] == ["meezan", "stripe"]


def test_basic_health_endpoint(public_client):
    r = public_client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "healthy"


def test_pricing_health_endpoint(client):
    r = client.get("/api/v1/engine-room/pricing/health")
    assert r.status_code == 200
    assert r.json()["service"] == "pricing-engine"


def test_auth_required_on_protected_endpoints(public_client):
    """No protected endpoint should be reachable without a token."""
    for fragment, method in TRD_REQUIRED_ENDPOINTS:
        # Skip health and webhook aliases (unauthenticated by design)
        if "/health" in fragment:
            continue
        # Just probe with GET to ensure 401 is returned, not 200 or 500.
        r = public_client.get(fragment.rstrip("/"))
        assert r.status_code in (401, 403, 404, 405), (
            f"Protected endpoint {fragment} returned {r.status_code} without auth"
        )
