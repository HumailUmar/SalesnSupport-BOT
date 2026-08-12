"""Activity logging service."""

import asyncio
import logging
import os
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from beanie.operators import In

from ...models_mongo.activity_log import ActivityLog

logger = logging.getLogger(__name__)

# Strong refs prevent GC before background tasks complete.
_siem_bg_tasks: set[asyncio.Task] = set()
_audit_bg_tasks: set[asyncio.Task] = set()


def _finalize_background_task(task: asyncio.Task, task_set: set[asyncio.Task], label: str) -> None:
    """Drop task refs and log unexpected background failures."""
    task_set.discard(task)
    try:
        exc = task.exception()
    except asyncio.CancelledError:
        return

    if exc is not None:
        logger.exception("Background %s task failed", label, exc_info=exc)


class ActivityLogService:
    """Service for logging and retrieving user activities."""

    def __init__(self):
        pass

    async def _prepare_log_entry(
        self,
        tenant_id: UUID | None,
        account_id: UUID,
        action: str,
        resource_type: str,
        resource_id: UUID | None = None,
        details: dict | None = None,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> ActivityLog:
        """Create an audit entry."""
        # Import ActivityType here to avoid circular imports if any
        from src.models_mongo.activity_log import ActivityType

        # Map basic actions to ActivityType if possible, or default to SYSTEM/RESOURCE
        # This logic might need to be more sophisticated based on resource_type
        activity_type = ActivityType.SYSTEM

        if resource_type == "agent":
            activity_type = ActivityType.AGENT
        elif resource_type == "conversation":
            activity_type = ActivityType.CONVERSATION
        elif resource_type == "team_member":
            activity_type = ActivityType.TEAM
        elif action in ["login", "logout"]:
            activity_type = ActivityType.AUTH

        log_entry = ActivityLog(
            tenant_id=str(tenant_id) if tenant_id else None,
            account_id=str(account_id) if account_id else None,
            action=action,
            activity_type=activity_type,
            resource_type=resource_type,
            resource_id=str(resource_id) if resource_id else None,
            activity_metadata=details or {},
            ip_address=ip_address,
            user_agent=user_agent,
            created_at=datetime.now(UTC),
        )

        await log_entry.insert()

        # Compute HMAC chain hash — fetch the previous entry's hash for this tenant
        try:
            prev_entries = await (
                ActivityLog.find(ActivityLog.tenant_id == log_entry.tenant_id, ActivityLog.id != log_entry.id)
                .sort(-ActivityLog.created_at)
                .limit(1)
                .to_list()
            )
            prev_hash = prev_entries[0].entry_hash if prev_entries else None
            prev_hash = prev_hash or ("0" * 64)  # Genesis hash for first entry

            # Prefer AUDIT_CHAIN_SECRET; fall back to SECRET_KEY so existing
            # deployments that have not yet set AUDIT_CHAIN_SECRET still get chain hashes.
            secret_key = os.getenv("AUDIT_CHAIN_SECRET") or os.getenv("SECRET_KEY", "")
            log_entry.entry_hash = ActivityLog.compute_hash(
                entry_id=str(log_entry.id),
                action=log_entry.action,
                account_id=str(log_entry.account_id) if log_entry.account_id else None,
                tenant_id=str(log_entry.tenant_id) if log_entry.tenant_id else None,
                activity_type=str(log_entry.activity_type),
                created_at=log_entry.created_at.isoformat() if log_entry.created_at else "",
                prev_hash=prev_hash,
                secret_key=secret_key,
            )
            await log_entry.save()
        except Exception:
            pass  # Hash computation failure must not block the audit write

        return log_entry

    async def log_activity(
        self,
        tenant_id: UUID | None,
        account_id: UUID,
        action: str,
        resource_type: str,
        resource_id: UUID | None = None,
        details: dict | None = None,
        ip_address: str | None = None,
        user_agent: str | None = None,
        *,
        commit: bool = True,
        refresh: bool = False,
        forward_to_siem: bool | None = None,
    ) -> ActivityLog:
        """Log a user activity."""
        log_entry = await self._prepare_log_entry(
            tenant_id=tenant_id,
            account_id=account_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            details=details,
            ip_address=ip_address,
            user_agent=user_agent,
        )

        if forward_to_siem is None:
            forward_to_siem = commit
        if forward_to_siem:
            self._schedule_siem_forwarding(log_entry)

        return log_entry

    @staticmethod
    def _schedule_siem_forwarding(log_entry: ActivityLog) -> None:
        """Fire-and-forget SIEM forwarding — never blocks the audit write."""
        try:
            from .siem_service import get_siem_service

            siem_event = {
                "timestamp": log_entry.created_at.isoformat() if log_entry.created_at else None,
                "event_type": str(log_entry.activity_type) if log_entry.activity_type else "audit",
                "tenant_id": str(log_entry.tenant_id) if log_entry.tenant_id else None,
                "account_id": str(log_entry.account_id) if log_entry.account_id else None,
                "action": log_entry.action,
                "resource_type": log_entry.resource_type,
                "resource_id": str(log_entry.resource_id) if log_entry.resource_id else None,
                "ip": log_entry.ip_address,
                "metadata": log_entry.activity_metadata or {},
            }
            task = asyncio.create_task(get_siem_service().stream_event(siem_event))
            _siem_bg_tasks.add(task)
            task.add_done_callback(lambda completed: _finalize_background_task(completed, _siem_bg_tasks, "SIEM"))
        except Exception:
            pass  # SIEM forwarding failure must never affect the audit write

    @classmethod
    def queue_activity(
        cls,
        *,
        tenant_id: UUID | None,
        account_id: UUID,
        action: str,
        resource_type: str,
        resource_id: UUID | None = None,
        details: dict | None = None,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> None:
        """Persist an audit event using a background task."""

        async def _runner() -> None:
            service = cls()
            await service.log_activity(
                tenant_id=tenant_id,
                account_id=account_id,
                action=action,
                resource_type=resource_type,
                resource_id=resource_id,
                details=details,
                ip_address=ip_address,
                user_agent=user_agent,
                commit=True,
                refresh=False,
            )

        task = asyncio.create_task(_runner())
        _audit_bg_tasks.add(task)
        task.add_done_callback(lambda completed: _finalize_background_task(completed, _audit_bg_tasks, "audit"))

    async def get_log(self, log_id: str) -> ActivityLog | None:
        """Get a single activity log entry by ID."""
        return await ActivityLog.get(str(log_id))

    async def list_logs(
        self,
        tenant_id: UUID,
        account_id: str | None = None,
        action: str | None = None,
        resource_type: str | None = None,
        resource_id: str | None = None,
        start_date: datetime | None = None,
        end_date: datetime | None = None,
        skip: int = 0,
        limit: int = 100,
    ) -> list[ActivityLog]:
        """List activity logs for a tenant."""
        conditions = [ActivityLog.tenant_id == str(tenant_id)]

        if start_date:
            conditions.append(ActivityLog.created_at >= start_date)
        if end_date:
            conditions.append(ActivityLog.created_at <= end_date)
        if account_id:
            conditions.append(ActivityLog.account_id == str(account_id))
        if resource_type:
            conditions.append(ActivityLog.resource_type == resource_type)
        if resource_id:
            conditions.append(ActivityLog.resource_id == str(resource_id))
        if action:
            conditions.append(ActivityLog.action == action)

        return await (
            ActivityLog.find(*conditions).sort(-ActivityLog.created_at).skip(skip).limit(limit).to_list()
        )

    async def get_stats(self, tenant_id: UUID, days: int = 30) -> dict[str, Any]:
        """Get activity statistics for a tenant over the last `days` days."""
        cutoff_date = datetime.now(UTC) - timedelta(days=days)
        logs = await (
            ActivityLog.find(
                ActivityLog.tenant_id == str(tenant_id), ActivityLog.created_at >= cutoff_date
            ).to_list()
        )

        unique_users = {log.account_id for log in logs if log.account_id}

        action_counts: dict[str, int] = {}
        for log in logs:
            action_counts[log.action] = action_counts.get(log.action, 0) + 1
        top_actions = [
            {"action": action, "count": count}
            for action, count in sorted(action_counts.items(), key=lambda item: item[1], reverse=True)[:10]
        ]

        recent_activities = sorted(logs, key=lambda log: log.created_at, reverse=True)[:10]

        return {
            "total_activities": len(logs),
            "unique_users": len(unique_users),
            "top_actions": top_actions,
            "recent_activities": recent_activities,
        }

    async def get_user_activities(
        self, account_id: UUID, limit: int = 100, offset: int = 0, tenant_id: UUID | None = None
    ) -> list[ActivityLog]:
        """Get activity logs for a specific user."""
        conditions = [ActivityLog.account_id == str(account_id)]

        if tenant_id:
            conditions.append(ActivityLog.tenant_id == str(tenant_id))

        return await (
            ActivityLog.find(*conditions).sort(-ActivityLog.created_at).skip(offset).limit(limit).to_list()
        )

    async def get_resource_activities(
        self, resource_type: str, resource_id: UUID, limit: int = 100, offset: int = 0
    ) -> list[ActivityLog]:
        """Get activity logs for a specific resource."""
        return await (
            ActivityLog.find(
                ActivityLog.resource_type == resource_type, ActivityLog.resource_id == str(resource_id)
            )
            .sort(-ActivityLog.created_at)
            .skip(offset)
            .limit(limit)
            .to_list()
        )

    async def get_security_events(
        self, tenant_id: UUID | None = None, limit: int = 100, offset: int = 0
    ) -> list[ActivityLog]:
        """Get security-related activity logs."""
        security_actions = [
            "login",
            "logout",
            "login_failed",
            "password_change",
            "password_reset",
            "2fa_enable",
            "2fa_disable",
            "permission_change",
            "role_change",
            "api_key_create",
            "api_key_delete",
        ]

        conditions = [In(ActivityLog.action, security_actions)]

        if tenant_id:
            conditions.append(ActivityLog.tenant_id == str(tenant_id))

        return await (
            ActivityLog.find(*conditions).sort(-ActivityLog.created_at).skip(offset).limit(limit).to_list()
        )

    async def count_activities(
        self,
        tenant_id: UUID | None = None,
        account_id: UUID | None = None,
        resource_type: str | None = None,
        action: str | None = None,
    ) -> int:
        """Count activity logs matching the given filters."""
        conditions = []

        if tenant_id:
            conditions.append(ActivityLog.tenant_id == str(tenant_id))
        if account_id:
            conditions.append(ActivityLog.account_id == str(account_id))
        if resource_type:
            conditions.append(ActivityLog.resource_type == resource_type)
        if action:
            conditions.append(ActivityLog.action == action)

        return await ActivityLog.find(*conditions).count()

    async def delete_old_logs(self, days: int = 90, tenant_id: UUID | None = None) -> int:
        """Delete activity logs older than the specified number of days."""
        cutoff_date = datetime.now(UTC) - timedelta(days=days)

        conditions = [ActivityLog.created_at < cutoff_date]

        if tenant_id:
            conditions.append(ActivityLog.tenant_id == str(tenant_id))

        result = await ActivityLog.find(*conditions).delete()
        return result.deleted_count if result else 0

    async def cleanup_old_logs(self, tenant_id: UUID, days: int = 90) -> int:
        """Delete old activity logs for a specific tenant."""
        return await self.delete_old_logs(days=days, tenant_id=tenant_id)
