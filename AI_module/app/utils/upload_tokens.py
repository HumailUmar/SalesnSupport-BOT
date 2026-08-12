"""HMAC-signed, expiring URLs for the same-origin /uploads proxy."""

from __future__ import annotations

import hashlib
import hmac
import time

from app.core.config import settings

_MIN_TTL_SECONDS = 60


def _signing_key() -> bytes:
    return (settings.jwt_secret or "").encode("utf-8")


def _sign(key: str, exp: int) -> str:
    message = f"{key}:{exp}".encode("utf-8")
    return hmac.new(_signing_key(), message, hashlib.sha256).hexdigest()


def signed_upload_url(key: str) -> str:
    ttl = max(_MIN_TTL_SECONDS, int(settings.uploads_signed_url_ttl_seconds or 0))
    exp = int(time.time()) + ttl
    sig = _sign(key, exp)
    return f"/uploads/{key}?exp={exp}&sig={sig}"


def verify_upload_token(key: str, exp: int, sig: str) -> bool:
    if not key or not sig or not exp:
        return False
    if int(time.time()) > int(exp):
        return False
    expected = _sign(key, int(exp))
    return hmac.compare_digest(expected, sig)
