"""Independent scheduler worker process (default disabled)."""

from __future__ import annotations

import argparse
import asyncio

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from loguru import logger

from app.core.config import settings
from app.mongo.client import init_mongo
from app.mongo.documents.skill_schedule import SkillSchedule
from app.services.skill_schedule_service import SkillScheduleService
from app.services.settings_service import SettingsService
from app.worker.jobs import (
    cleanup_old_logs,
    recycle_idle_sidecars,
    notify_overdue_followups,
    release_inactive_escalations,
    reset_monthly_usage_quotas,
)
from app.worker.skill_scheduler import SkillScheduleRuntime


def _build_scheduler() -> AsyncIOScheduler:
    scheduler = AsyncIOScheduler(timezone=settings.worker_timezone)

    if settings.worker_usage_reset_enabled:
        scheduler.add_job(
            reset_monthly_usage_quotas,
            CronTrigger(day=1, hour=0, minute=5),
            id="reset_monthly_usage_quotas",
            max_instances=1,
            replace_existing=True,
            coalesce=True,
        )

    if settings.worker_log_cleanup_enabled:
        scheduler.add_job(
            cleanup_old_logs,
            CronTrigger(hour=3, minute=10),
            id="cleanup_old_logs",
            args=[settings.worker_log_retention_days],
            max_instances=1,
            replace_existing=True,
            coalesce=True,
        )

    if settings.worker_escalation_release_enabled:
        # Every 5 minutes: the timer's own resolution is the product's
        # `handover_inactivity_minutes` (default 15), so checking more often
        # than a third of that buys nothing.
        scheduler.add_job(
            release_inactive_escalations,
            IntervalTrigger(minutes=5),
            id="release_inactive_escalations",
            max_instances=1,
            replace_existing=True,
            coalesce=True,
        )
        # Support Bot Script §11.7. Hourly, not every 5 minutes: the window is
        # measured in DAYS, and `followup_notified_at` already caps each event
        # to one nudge per window, so a tighter interval only adds queries.
        scheduler.add_job(
            notify_overdue_followups,
            IntervalTrigger(hours=1),
            id="notify_overdue_followups",
            max_instances=1,
            replace_existing=True,
            coalesce=True,
        )

    if settings.workspace_sidecar_recycle_enabled:
        scheduler.add_job(
            recycle_idle_sidecars,
            IntervalTrigger(minutes=15),
            id="recycle_idle_sidecars",
            max_instances=1,
            replace_existing=True,
            coalesce=True,
        )

    return scheduler


async def _run_enabled_skill_schedules_once() -> int:
    count = 0
    schedules = await SkillSchedule.find(SkillSchedule.enabled == True).to_list()  # noqa: E712
    service = SkillScheduleService()
    for schedule in schedules:
        try:
            await service.execute_schedule(
                schedule=schedule,
                trigger_type="worker_once",
            )
            count += 1
        except Exception as e:
            logger.warning("Worker run-once schedule {} failed: {}", schedule.id, e)
    return count


async def run_worker(*, run_once: bool = False) -> None:
    """Run worker with scheduled jobs, or execute enabled jobs once."""
    await init_mongo()

    # Sync worker settings from DB (if available), with .env as fallback.
    try:
        await SettingsService().get_settings()
    except Exception as e:
        logger.warning("Worker could not load settings from DB, fallback to .env: {}", e)

    if not settings.worker_enabled:
        logger.info("Worker disabled (WORKER_ENABLED=false), exiting")
        return

    enabled_jobs: list[str] = []
    if settings.worker_usage_reset_enabled:
        enabled_jobs.append("reset_monthly_usage_quotas")
    if settings.worker_log_cleanup_enabled:
        enabled_jobs.append("cleanup_old_logs")

    if not enabled_jobs:
        logger.info("Worker running with dynamic skill schedules only")

    if run_once:
        logger.info("Worker run-once start: {}", ", ".join(enabled_jobs))
        if settings.worker_usage_reset_enabled:
            await reset_monthly_usage_quotas()
        if settings.worker_log_cleanup_enabled:
            await cleanup_old_logs(settings.worker_log_retention_days)
        if settings.worker_escalation_release_enabled:
            await release_inactive_escalations()
            await notify_overdue_followups()
        schedule_count = await _run_enabled_skill_schedules_once()
        logger.info("Worker run-once executed {} skill schedules", schedule_count)
        logger.info("Worker run-once complete")
        return

    scheduler = _build_scheduler()
    schedule_runtime = SkillScheduleRuntime(scheduler)
    scheduler.add_job(
        schedule_runtime.sync_from_db,
        trigger=IntervalTrigger(seconds=30),
        id="sync_skill_schedules",
        max_instances=1,
        replace_existing=True,
        coalesce=True,
    )
    scheduler.start()
    await schedule_runtime.sync_from_db()
    logger.info(
        "Worker started (timezone={}, jobs={})",
        settings.worker_timezone,
        ", ".join(enabled_jobs + ["sync_skill_schedules", "skill_schedule:*"]),
    )
    try:
        await asyncio.Event().wait()
    finally:
        scheduler.shutdown(wait=False)
        logger.info("Worker stopped")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run mchat background worker")
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run enabled jobs once then exit",
    )
    args = parser.parse_args()
    asyncio.run(run_worker(run_once=args.once))


if __name__ == "__main__":
    main()
