"""Configuration helper functions."""

import os

from src.models_mongo.platform_settings import PlatformSettings

async def get_app_base_url() -> str:
    """
    Get the application base URL from environment or database settings.

    Priority:
    1. APP_BASE_URL environment variable
    2. Platform settings in database
    3. Default to http://localhost:8000

    Returns:
        Base URL string (without trailing slash)
    """
    # Check environment variable first
    env_url = os.getenv("APP_BASE_URL")
    if env_url:
        return env_url.rstrip("/")

    # Try to get from database
    try:
        setting = await PlatformSettings.find().first_or_none()
        if setting and setting.app_base_url:
            return setting.app_base_url.rstrip("/")
    except Exception:
        # Silently fall through to default if database query fails
        pass

    # Default fallback
    return "http://localhost:8000"


def get_payment_open_url(payment_id: str) -> str:
    """
    Build the click-tracking redirect URL for a payment link.

    Neither Stripe nor Meezan tells us when a customer *views* a payment page,
    only when they complete or abandon it — so every payment_link exposed to a
    client (create-link response, status lookup, list endpoint) must be this
    tracking URL, never the raw provider URL stored on Payment.payment_link.
    Hitting it marks the payment LINK_OPENED and redirects on to the real
    provider page — see open_payment_link() in payment_controller.py.

    Uses api_base_url (this backend's own public URL), not APP_BASE_URL
    (the frontend's URL) — get_app_base_url() answers a different question.
    """
    from src.config import settings

    base_url = getattr(settings, "api_base_url", None) or "http://localhost:8000"
    return f"{base_url.rstrip('/')}/api/v1/engine-room/payments/{payment_id}/open"


def get_payment_redirect_url(payment_id: str) -> str:
    """
    Build the URL Stripe/Meezan sends the client's browser back to once
    checkout finishes (Stripe's `after_completion.redirect.url`, Meezan's
    `return_url`) — a public frontend page (`/payment-redirect`) that looks up
    this payment_id's real status and lands the client on `/payment-success`
    or `/payment-failed` with a transcript of what was paid.

    Uses api_base_url, same as get_payment_open_url() — this backend serves
    the frontend build from the same origin, so this is the one publicly
    reachable URL Stripe/Meezan (external to this network) can actually hit.
    """
    from src.config import settings

    base_url = getattr(settings, "api_base_url", None) or "http://localhost:8000"
    return f"{base_url.rstrip('/')}/payment-redirect?payment_id={payment_id}"
