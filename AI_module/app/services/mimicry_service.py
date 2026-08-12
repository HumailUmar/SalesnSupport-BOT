"""Adaptive typing-delay simulation (Phase 3 — Mimicry).

Sales & Support Agent Script §"System Behaviour Rules" — adaptive response
speed: the bot monitors the client's messaging pace (last 3-4 messages) and
matches it so the exchange feels natural. Short client bursts get a shorter
delay; long, considered client messages get a longer, more human-feeling delay.

Pure functions — no I/O, no DB access. Callers pass the last N client messages
(oldest → newest) and get back the number of seconds to sleep before sending
the reply. Wiring into channel adapters is done at each channel's send site
(WhatsApp channel service today; other adapters when they gain support-mode).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterable, Sequence

from app.mongo.documents.message import Message

# Sample the last N client messages — Support Script wording is "last 3-4".
PACE_SAMPLE_SIZE = 4

# Absolute clamps so a broken clock or a message from three days ago can't
# translate into a multi-minute typing delay (or a zero-delay stampede).
MIN_TYPING_DELAY_SECONDS = 0.5
MAX_TYPING_DELAY_SECONDS = 6.0

# Anchors used to interpolate gap → delay. A gap ≤ FAST is treated as
# fast-paced; ≥ SLOW is treated as slow. In between we linearly interpolate
# between the fast and slow delay values.
FAST_GAP_SECONDS = 5.0
SLOW_GAP_SECONDS = 60.0
FAST_DELAY_SECONDS = 1.0
SLOW_DELAY_SECONDS = 4.0


@dataclass(frozen=True)
class PaceEstimate:
    """Result of :func:`estimate_pace` — kept structured for observability/tests."""

    sample_size: int
    avg_gap_seconds: float | None
    typing_delay_seconds: float


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def _message_gaps_seconds(messages: Sequence[Message]) -> list[float]:
    """Return positive-only inter-arrival gaps between consecutive messages."""
    if len(messages) < 2:
        return []
    gaps: list[float] = []
    for prev, curr in zip(messages, messages[1:]):
        prev_at = _ensure_utc(prev.created_at)
        curr_at = _ensure_utc(curr.created_at)
        delta = (curr_at - prev_at).total_seconds()
        if delta >= 0:
            gaps.append(delta)
    return gaps


def _interpolate_delay(avg_gap: float) -> float:
    """Map an average client-message gap in seconds to a typing delay."""
    if avg_gap <= FAST_GAP_SECONDS:
        return FAST_DELAY_SECONDS
    if avg_gap >= SLOW_GAP_SECONDS:
        return SLOW_DELAY_SECONDS
    span = SLOW_GAP_SECONDS - FAST_GAP_SECONDS
    frac = (avg_gap - FAST_GAP_SECONDS) / span if span > 0 else 0.0
    return FAST_DELAY_SECONDS + frac * (SLOW_DELAY_SECONDS - FAST_DELAY_SECONDS)


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def estimate_pace(client_messages: Iterable[Message]) -> PaceEstimate:
    """Compute a typing-delay estimate from the client's recent messages.

    ``client_messages`` must already be ordered oldest→newest and should
    contain only the user's turns (assistant/system messages skew the pace).
    Fewer than two samples → returns the median delay so the first turn still
    feels human but not identical every time.
    """
    sample = list(client_messages)[-PACE_SAMPLE_SIZE:]
    gaps = _message_gaps_seconds(sample)
    if not gaps:
        # Neutral default sitting between the fast and slow anchors.
        neutral = (FAST_DELAY_SECONDS + SLOW_DELAY_SECONDS) / 2.0
        return PaceEstimate(
            sample_size=len(sample),
            avg_gap_seconds=None,
            typing_delay_seconds=_clamp(
                neutral, MIN_TYPING_DELAY_SECONDS, MAX_TYPING_DELAY_SECONDS
            ),
        )
    avg = sum(gaps) / len(gaps)
    delay = _interpolate_delay(avg)
    return PaceEstimate(
        sample_size=len(sample),
        avg_gap_seconds=avg,
        typing_delay_seconds=_clamp(
            delay, MIN_TYPING_DELAY_SECONDS, MAX_TYPING_DELAY_SECONDS
        ),
    )


def _rescale(value: float, old_lo: float, old_hi: float, new_lo: float, new_hi: float) -> float:
    """Map ``value`` from ``[old_lo, old_hi]`` proportionally into ``[new_lo, new_hi]``."""
    if old_hi <= old_lo:
        return new_lo
    frac = _clamp((value - old_lo) / (old_hi - old_lo), 0.0, 1.0)
    return new_lo + frac * (new_hi - new_lo)


def compute_typing_delay(
    client_messages: Iterable[Message],
    reply_text: str = "",
    *,
    typing_delay_enabled: bool = True,
    typing_speed_min_ms: float | None = None,
    typing_speed_max_ms: float | None = None,
    response_delay_min_ms: float | None = None,
    response_delay_max_ms: float | None = None,
) -> float:
    """Convenience wrapper returning just the delay in seconds.

    ``typing_delay_enabled``/``typing_speed_min_ms``/``typing_speed_max_ms``/
    ``response_delay_min_ms``/``response_delay_max_ms`` are
    ``CustomerConfig``'s TRD §4.3.2 Admin-Panel-configurable overrides.
    Called with no keyword args (every pre-existing caller/test) this
    behaves exactly as before -- module-level FAST/SLOW/MIN/MAX constants,
    unaffected by ``reply_text``. Passing them in shifts the pace-matching
    delay into the product's own ``[response_delay_min_ms, response_delay_max_ms]``
    window and adds a length-proportional "typing duration" component
    (``reply_text`` length x the configured ms-per-character), clamped to
    the same response-delay ceiling so an unusually long reply can't produce
    a multi-minute wait (a single sent message is already bounded by
    ``CustomerConfig.chunk_size`` anyway, see ``response_chunking.py``).
    """
    if not typing_delay_enabled:
        return 0.0

    pace_seconds = estimate_pace(client_messages).typing_delay_seconds

    if response_delay_min_ms is None and response_delay_max_ms is None and not reply_text:
        return pace_seconds

    lo = (response_delay_min_ms if response_delay_min_ms is not None else MIN_TYPING_DELAY_SECONDS * 1000) / 1000.0
    hi = (response_delay_max_ms if response_delay_max_ms is not None else MAX_TYPING_DELAY_SECONDS * 1000) / 1000.0
    if hi < lo:
        hi = lo

    pace_component = _rescale(
        pace_seconds, MIN_TYPING_DELAY_SECONDS, MAX_TYPING_DELAY_SECONDS, lo, hi
    )

    typing_component = 0.0
    if reply_text:
        speed_lo = typing_speed_min_ms if typing_speed_min_ms is not None else 20.0
        speed_hi = typing_speed_max_ms if typing_speed_max_ms is not None else 80.0
        char_ms = (speed_lo + speed_hi) / 2.0
        typing_component = _clamp((len(reply_text) * char_ms) / 1000.0, 0.0, hi)

    return pace_component + typing_component
