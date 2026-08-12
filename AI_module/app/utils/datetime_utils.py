"""Datetime glue helpers."""

from __future__ import annotations

from datetime import datetime, timezone


def duration_ms(start: datetime, end: datetime | None = None) -> int:
    """Elapsed milliseconds between two datetimes (naive values assumed UTC)."""
    end_dt = end if end is not None else datetime.now(timezone.utc)
    start_dt = start

    if start_dt.tzinfo is None:
        start_dt = start_dt.replace(tzinfo=timezone.utc)
    if end_dt.tzinfo is None:
        end_dt = end_dt.replace(tzinfo=timezone.utc)

    delta_ms = (end_dt - start_dt).total_seconds() * 1000
    return max(0, int(delta_ms))
