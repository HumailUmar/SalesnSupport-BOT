"""
Celery application configuration for scheduled tasks
"""

import json
import logging
from datetime import UTC, datetime

import sentry_sdk
from celery import Celery
from celery.schedules import crontab
from celery.signals import task_failure, task_retry
from prometheus_client import Counter
from sentry_sdk.integrations.celery import CeleryIntegration
from sentry_sdk.integrations.logging import LoggingIntegration

from src.config.settings import settings

# Initialize Sentry for Celery workers if configured
if settings.sentry_dsn:
    sentry_sdk.init(
        dsn=settings.sentry_dsn,
        environment=settings.sentry_environment or settings.app_env,
        integrations=[
            CeleryIntegration(),
            LoggingIntegration(
                level=logging.INFO,
                event_level=logging.ERROR,
            ),
        ],
        traces_sample_rate=1.0 if settings.app_debug else 0.1,
        send_default_pii=False,  # Don't send PII by default
    )
    logging.info("Sentry initialized for Celery workers")

# Create Celery app
celery_app = Celery(
    "synkora",
    broker=settings.celery_broker_url_str,
    backend=settings.celery_result_backend_str,
    include=[
        "src.tasks.engine_room_tasks",  # Engine Room automation and instalment tasks
        "src.tasks.knowledge_compiler_task",  # Knowledge base wiki compilation
        "src.tasks.kb_tasks",  # Knowledge base document processing
        "src.tasks.email_tasks",  # Email sending tasks
        "src.tasks.billing_tasks",  # Billing and credits
        "src.tasks.notification_tasks",  # Notifications
        # Note: scheduled_tasks has circular import with scheduler_service, skip for now
    ],
)

# Celery configuration
celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    task_time_limit=3600,  # 1 hour
    task_soft_time_limit=3300,  # 55 minutes
    worker_prefetch_multiplier=1,
    worker_max_tasks_per_child=1000,
    # K8s reliability: Acknowledge tasks only after completion
    # Ensures tasks are requeued if worker crashes/pod terminates
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    # Queue routing - default queue for all tasks
    task_default_queue="default",
    task_routes={
        # Engine Room tasks
        "engine_room.execute_automation_steps": {"queue": "default"},
        "engine_room.check_overdue_instalments": {"queue": "default"},
        "engine_room.cleanup_expired_discounts": {"queue": "default"},
    },
    beat_schedule={
        # Execute automation follow-up sequences every 5 minutes
        "engine-room-execute-automation-steps": {
            "task": "engine_room.execute_automation_steps",
            "schedule": 300.0,  # Every 5 minutes
        },
        # Check for overdue instalments daily at 9 AM UTC
        "engine-room-check-overdue-instalments": {
            "task": "engine_room.check_overdue_instalments",
            "schedule": crontab(hour=9, minute=0),
        },
        # Clean up expired discount validity periods hourly
        "engine-room-cleanup-expired-discounts": {
            "task": "engine_room.cleanup_expired_discounts",
            "schedule": crontab(minute=0),  # Every hour
        },
        # Proactive sales outreach (4 weeks before deadline) - daily at 10 AM UTC
        "engine-room-proactive-sales-outreach": {
            "task": "engine_room.trigger_proactive_sales_outreach",
            "schedule": crontab(hour=10, minute=0),
        },
        # Proactive support milestone outreach - daily at 11 AM UTC
        "engine-room-proactive-support-outreach": {
            "task": "engine_room.trigger_proactive_support_outreach",
            "schedule": crontab(hour=11, minute=0),
        },
        # Auto-release expired escalations every 5 minutes
        "engine-room-release-expired-escalations": {
            "task": "engine_room.release_expired_escalations",
            "schedule": 300.0,  # Every 5 minutes
        },
        # Clean up expired message batches hourly
        "engine-room-cleanup-message-batches": {
            "task": "engine_room.cleanup_expired_message_batches",
            "schedule": crontab(minute=30),  # Every hour at :30
        },
    },
)

# Optional: Configure result backend settings
if settings.celery_result_backend:
    import os as _os

    celery_app.conf.update(
        result_expires=3600,  # Results expire after 1 hour
        result_backend_transport_options={
            # Use same env var as get_redis() for consistency
            "master_name": _os.getenv("REDIS_MASTER_NAME", "mymaster"),
            "visibility_timeout": 7200,  # 2× task_time_limit — prevents re-delivery while task still runs
        },
    )

# Sentinel requires master_name in broker_transport_options.
# sentinel_kwargs passes the sentinel auth password separately from the Redis
# master password embedded in the sentinel:// URL — both are required when
# the sentinel process itself has requirepass set.
if settings.celery_broker_url_str.startswith("sentinel://"):
    import os as _os

    _sentinel_pwd = _os.getenv("REDIS_SENTINEL_PASSWORD", "")
    celery_app.conf.update(
        broker_transport_options={
            "master_name": _os.getenv("REDIS_MASTER_NAME", "mymaster"),
            "sentinel_kwargs": {"password": _sentinel_pwd},
        },
        result_backend_transport_options={
            "master_name": _os.getenv("REDIS_MASTER_NAME", "mymaster"),
            "sentinel_kwargs": {"password": _sentinel_pwd},
            "visibility_timeout": 7200,  # 2× task_time_limit
        },
    )


# Prometheus counter for Celery task failures (labelled by task name)
CELERY_TASK_FAILURES = Counter(
    "celery_task_failures_total",
    "Total number of Celery task failures after all retries exhausted",
    ["task_name"],
)

# Global Dead-Letter Queue handlers for failed tasks
DLQ_KEY = "celery:dlq"
DLQ_MAX_ENTRIES = 10000  # Limit DLQ size to prevent unbounded growth


@task_failure.connect
def handle_task_failure(sender, task_id, exception, args, kwargs, traceback, einfo, **kw):
    """
    Global handler for all failed tasks after max retries exhausted.
    Stores failed task info in Redis sorted set for monitoring and replay.
    """
    try:
        from src.config.redis import get_redis

        redis = get_redis()
        if not redis:
            logging.error(f"DLQ: Redis unavailable, cannot store failed task {task_id}")
            return

        task_name = sender.name if sender else "unknown"

        # Increment Prometheus failure counter (safe — labels are deduplicated)
        try:
            CELERY_TASK_FAILURES.labels(task_name=task_name).inc()
        except Exception as _prom_err:
            logging.debug("Prometheus counter update failed: %s", _prom_err)
        failed_at = datetime.now(UTC)

        # Build failure record
        failed_data = {
            "task_id": task_id,
            "task_name": task_name,
            "args": _safe_serialize(args),
            "kwargs": _safe_serialize(kwargs),
            "exception_type": type(exception).__name__,
            "exception_message": str(exception)[:500],
            "traceback": str(einfo)[:2000] if einfo else None,
            "failed_at": failed_at.isoformat(),
        }

        # Store in sorted set (score = timestamp for ordering) and trim atomically
        pipe = redis.pipeline()
        pipe.zadd(DLQ_KEY, {json.dumps(failed_data): failed_at.timestamp()})
        pipe.zremrangebyrank(DLQ_KEY, 0, -(DLQ_MAX_ENTRIES + 1))  # Keep only newest DLQ_MAX_ENTRIES
        pipe.execute()

        logging.warning(f"DLQ: Stored failed task {task_name} (id={task_id}): {type(exception).__name__}")

    except Exception as e:
        # Don't let DLQ failures break task processing
        logging.error(f"DLQ: Error storing failed task {task_id}: {e}")


@task_retry.connect
def handle_task_retry(sender, request, reason, einfo, **kw):
    """Log task retries for monitoring and alerting."""
    task_name = sender.name if sender else "unknown"
    retry_count = request.retries if request else 0

    logging.warning(
        f"Celery task retry: {task_name} (id={request.id if request else 'unknown'}, "
        f"attempt={retry_count + 1}): {reason}"
    )


def _safe_serialize(obj):
    """Safely serialize args/kwargs for storage, handling non-JSON-serializable types."""
    try:
        # Test if it's JSON serializable
        json.dumps(obj)
        return obj
    except (TypeError, ValueError):
        # Fall back to string representation
        return str(obj)[:1000]
