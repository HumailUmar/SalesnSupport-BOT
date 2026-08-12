"""Origin/domain allowlist check for the embeddable web widget."""

from __future__ import annotations

from urllib.parse import urlparse


def _split_domains(raw: str | None) -> list[str]:
    if not raw:
        return []
    return [d.strip().lower() for d in raw.split(",") if d.strip()]


def _hostname(url: str | None) -> str | None:
    if not url:
        return None
    value = url.strip()
    if not value:
        return None
    if "//" not in value:
        value = f"//{value}"
    host = urlparse(value).hostname
    return host.lower() if host else None


def is_domain_allowed(
    allowed_domains: str | None,
    origin: str | None,
    referer: str | None = None,
) -> bool:
    """No configured allowlist == unrestricted; otherwise Origin/Referer host must match."""
    allowed = _split_domains(allowed_domains)
    if not allowed or "*" in allowed:
        return True

    candidate = _hostname(origin) or _hostname(referer)
    if not candidate:
        return False

    for entry in allowed:
        domain = entry.lstrip("*.")
        if not domain:
            continue
        if candidate == domain or candidate.endswith(f".{domain}"):
            return True
    return False
