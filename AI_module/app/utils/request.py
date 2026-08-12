"""HTTP request helpers."""

from __future__ import annotations

from fastapi import Request


def extract_client_ip(request: Request) -> str | None:
    """Prefer X-Forwarded-For (first hop) since requests usually arrive via a proxy."""
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        first = forwarded.split(",")[0].strip()
        if first:
            return first

    real_ip = request.headers.get("x-real-ip")
    if real_ip and real_ip.strip():
        return real_ip.strip()

    client = request.client
    return client.host if client else None
