"""Background worker jobs."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from loguru import logger

from app.mongo.documents.customer import CustomerConfig


async def reset_monthly_usage_quotas() -> int:
    """Reset monthly usage counters for channels once per month."""
    now = datetime.now(timezone.utc)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    rows = await CustomerConfig.find(
        CustomerConfig.last_usage_reset_at < month_start
    ).to_list()
    count = 0
    for row in rows:
        row.usage_messages_month = 0
        row.usage_tokens_month = 0
        row.last_usage_reset_at = now
        await row.save()
        count += 1
    logger.info("Worker job reset_monthly_usage_quotas updated {} rows", count)
    return count


async def cleanup_old_logs(retention_days: int) -> int:
    """Delete old rotated logs under logs/ by mtime."""
    logs_dir = Path("logs")
    if not logs_dir.exists():
        logger.info("Worker job cleanup_old_logs skipped: logs/ does not exist")
        return 0

    cutoff = datetime.now(timezone.utc) - timedelta(days=max(1, retention_days))
    removed = 0
    for p in logs_dir.iterdir():
        if not p.is_file():
            continue
        if p.name in {"app.log", "error.log"}:
            continue
        # Keep only rotated-like files (app.log.1, error.log.2026-01-01, *.gz ...)
        if ".log." not in p.name and not p.name.endswith(".gz"):
            continue
        modified_at = datetime.fromtimestamp(p.stat().st_mtime, tz=timezone.utc)
        if modified_at < cutoff:
            try:
                p.unlink()
                removed += 1
            except Exception as e:  # pragma: no cover - filesystem edge case
                logger.warning("Worker cleanup_old_logs failed for {}: {}", p, e)

    logger.info(
        "Worker job cleanup_old_logs removed {} files (retention_days={})",
        removed,
        retention_days,
    )
    return removed


async def recycle_idle_sidecars() -> int:
    """Worker job: remove execution sidecars idle longer than configured threshold."""
    from app.core.config import settings

    if not settings.workspace_sidecar_recycle_enabled:
        logger.info("Worker job recycle_idle_sidecars skipped: disabled")
        return 0
    from app.workspace.sidecar_lifecycle import recycle_idle_sidecars as _recycle

    removed = _recycle()
    logger.info("Worker job recycle_idle_sidecars removed {}", removed)
    return removed


async def release_inactive_escalations() -> int:
    """`I10` / decision **D-5**: hand a silent escalation back to the bot.

    After an escalation the bot stays silent by design (S8). If the human
    never releases it, that silence is permanent and completely invisible --
    an abandoned hand-over looks exactly like a working one. This runs the
    mutual-silence clock (no client message AND no human reply for the
    product's ``handover_inactivity_minutes``, default 15) and releases what
    has gone quiet on both sides.

    Engine Room runs its own timer, but theirs measures agent inactivity
    only; it cannot see the client half, which is why the clock lives here.
    """
    from app.services.escalation_service import release_inactive_escalations as _release

    released = await _release()
    if released:
        logger.info("Auto-released {} escalation event(s) after mutual silence", len(released))
    return len(released)


async def notify_overdue_followups() -> int:
    """Support Bot Script §11.7: chase an escalation the team hasn't answered.

    The slow twin of ``release_inactive_escalations``. That one gives a
    mutually-silent hand-over back to the bot after minutes; this one catches
    an escalation still open days later because nobody picked it up, and
    re-notifies the team without releasing it. Opt-in per product via
    ``CustomerConfig.followup_escalation_days`` — unset means this is a no-op,
    which is the default for every existing product.
    """
    from app.services.escalation_service import notify_overdue_followups as _notify

    notified = await _notify()
    if notified:
        logger.info("Raised {} overdue-follow-up notification(s)", len(notified))
    return len(notified)
