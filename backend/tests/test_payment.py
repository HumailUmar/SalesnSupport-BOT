"""TRD §4.3 — Payment Processing tests (PAY1-PAY10)."""

import subprocess


def test_meezan_is_default_provider():
    """PAY3 — TRD §S5: default = Meezan, fallback = Stripe."""
    result = subprocess.run(
        [
            "docker", "exec", "sales-bot-api", "python", "-c",
            "from src.services.payment.payment_service import PaymentService;"
            "print(PaymentService.DEFAULT_PROVIDER_ORDER)",
        ],
        capture_output=True, text=True, timeout=30,
    )
    stdout = (result.stdout or "").strip().splitlines()[-1]
    assert stdout == "['meezan', 'stripe']"


def test_payment_status_enum_has_all_trd_states():
    """PAY6 — TRD §4.3.4 statuses: link_generated, link_opened, payment_started,
    payment_pending, payment_succeeded, payment_failed."""
    result = subprocess.run(
        [
            "docker", "exec", "sales-bot-api", "python", "-c",
            "from src.models.payment import PaymentStatus;"
            "print(sorted([s.value for s in PaymentStatus]))",
        ],
        capture_output=True, text=True, timeout=30,
    )
    stdout = (result.stdout or "").strip().splitlines()[-1]
    values = eval(stdout)
    for required in (
        "link_generated", "link_opened", "payment_started",
        "payment_pending", "payment_succeeded", "payment_failed",
    ):
        assert required in values, f"PaymentStatus missing '{required}'"


def test_payment_status_transition_helpers_exist():
    """PAY6 — mark_link_opened / mark_payment_started / mark_payment_pending exist."""
    result = subprocess.run(
        [
            "docker", "exec", "sales-bot-api", "python", "-c",
            "from src.models.payment import Payment;"
            "print(hasattr(Payment,'mark_link_opened'),"
            "hasattr(Payment,'mark_payment_started'),"
            "hasattr(Payment,'mark_payment_pending'),"
            "hasattr(Payment,'mark_succeeded'),"
            "hasattr(Payment,'mark_failed'))",
        ],
        capture_output=True, text=True, timeout=30,
    )
    stdout = (result.stdout or "").strip().splitlines()[-1]
    assert stdout == "True True True True True"


def test_stripe_webhook_signature_verification_present(public_client):
    """PAY4 — Bare /webhooks/stripe rejects unsigned payloads."""
    r = public_client.post(
        "/webhooks/stripe",
        headers={"Content-Type": "application/json"},
        content=b'{"type": "test"}',
    )
    # Should NOT succeed — either 400 (bad signature/missing secret) or 500.
    assert r.status_code in (400, 401, 403, 500)


def test_meezan_webhook_signature_verification_present(public_client):
    """PAY5 — Bare /webhooks/meezan rejects payloads without signature."""
    r = public_client.post(
        "/webhooks/meezan",
        headers={"Content-Type": "application/json"},
        json={
            "transaction_id": "tx",
            "merchant_id": "wrong",
            "status": "success",
            "signature": "invalidhex",
        },
    )
    assert r.status_code in (400, 401, 403, 500)


def test_receipt_dispatch_helper_present():
    """PAY9 + PAY10 — _send_receipt_and_confirmation exists in webhook module."""
    result = subprocess.run(
        [
            "docker", "exec", "sales-bot-api", "python", "-c",
            "from src.controllers import payment_webhooks;"
            "print(hasattr(payment_webhooks, '_send_receipt_and_confirmation'))",
        ],
        capture_output=True, text=True, timeout=30,
    )
    stdout = (result.stdout or "").strip().splitlines()[-1]
    assert stdout == "True"


def test_stripe_and_meezan_service_classes_exist():
    """PAY1 + PAY2 — StripePaymentService and MeezanPaymentService are importable."""
    result = subprocess.run(
        [
            "docker", "exec", "sales-bot-api", "python", "-c",
            "from src.services.payment.stripe_service import StripePaymentService;"
            "from src.services.payment.meezan_service import MeezanPaymentService;"
            "print('OK')",
        ],
        capture_output=True, text=True, timeout=30,
    )
    stdout = (result.stdout or "").strip().splitlines()[-1]
    assert stdout == "OK"
