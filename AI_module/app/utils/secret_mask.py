"""Mask secret settings for display without losing round-trip detection."""

from __future__ import annotations

import re

_MASK_PREFIX = "••••"  # bullet chars: unambiguous, never in real secrets
_MASK_RE = re.compile(rf"^{re.escape(_MASK_PREFIX)}.{{0,8}}$")


def mask_secret(value: str | None) -> str:
    text = (value or "").strip()
    if not text:
        return ""
    tail = text[-4:]
    return f"{_MASK_PREFIX}{tail}"


def is_secret_mask(value: object) -> bool:
    """True when `value` is the placeholder mask_secret() produces (not a real secret)."""
    if not isinstance(value, str) or not value:
        return False
    return bool(_MASK_RE.match(value))
