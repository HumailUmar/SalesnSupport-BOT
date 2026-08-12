"""server_ops / notification skill scope classification and exposure gating.

Security-sensitive: server_ops skills can run shell commands / inspect
infrastructure; notification skills send SMS (cost + abuse surface). Every
gate here defaults to DENY when the relevant flag, user, or allowlist data
is missing or ambiguous.
"""

from __future__ import annotations

from app.core.config import settings
from app.mongo.documents.skill import Skill

SCOPE_SERVER_OPS = "server_ops"
SCOPE_NOTIFICATION = "notification"

# Known powerful skill names are always treated as restricted, even if a
# skill's on-disk config is missing/tampered with `scope:` — belt and braces.
_KNOWN_SERVER_OPS_SKILLS = {"mchat-ops"}
_KNOWN_NOTIFICATION_SKILLS = {"mchat-notify"}


def is_server_ops_skill(skill: Skill) -> bool:
    cfg = skill.config or {}
    scope = str(cfg.get("scope") or "").strip().lower()
    if scope == SCOPE_SERVER_OPS:
        return True
    return (skill.name or "").strip().lower() in _KNOWN_SERVER_OPS_SKILLS


def is_notification_skill(skill: Skill) -> bool:
    cfg = skill.config or {}
    scope = str(cfg.get("scope") or "").strip().lower()
    if scope == SCOPE_NOTIFICATION:
        return True
    return (skill.name or "").strip().lower() in _KNOWN_NOTIFICATION_SKILLS


def filter_skills_by_ops_policy(
    skills: list[Skill],
    *,
    allow_server_ops: bool,
    allowlist: list[str] | None,
    allow_notification: bool,
    notification_allowlist: list[str] | None,
) -> list[Skill]:
    """Drop restricted skills unless explicitly allowed; a non-empty allowlist
    further narrows to only the named skills (empty/None allowlist = flag-only)."""
    result: list[Skill] = []
    for skill in skills:
        if is_server_ops_skill(skill):
            if not allow_server_ops:
                continue
            if allowlist and skill.name not in allowlist:
                continue
            result.append(skill)
            continue
        if is_notification_skill(skill):
            if not allow_notification:
                continue
            if notification_allowlist and skill.name not in notification_allowlist:
                continue
            result.append(skill)
            continue
        result.append(skill)
    return result


async def server_ops_enabled_for_user(user_id: str) -> bool:
    """Deny unless the global flag is on AND the user holds settings:write
    (admin-tier) permission. Missing user/flag => deny."""
    if not bool(getattr(settings, "server_ops_skills_enabled", False)):
        return False
    from app.middleware.auth import Permission, user_has_permission
    from app.mongo.documents.user import User

    user = await User.get(user_id)
    if user is None:
        return False
    return await user_has_permission(user, Permission.SETTINGS_WRITE)


async def notification_enabled_for_user(user_id: str) -> bool:
    """Deny unless the global flag is on AND the user is admin/agent tier."""
    if not bool(getattr(settings, "notification_skills_enabled", False)):
        return False
    from app.mongo.documents.user import User

    user = await User.get(user_id)
    if user is None:
        return False
    return user.role in ("admin", "agent")


def sync_server_ops_settings_from_db(
    *,
    enabled: bool,
    allowlist: list[str] | None,
    shell_allowlist: list[dict] | None,
) -> None:
    """Mirror persisted settings onto the runtime settings singleton."""
    settings.server_ops_skills_enabled = bool(enabled)
    settings.server_ops_skill_allowlist = allowlist
    settings.server_ops_shell_allowlist = shell_allowlist


def sync_notification_settings_from_db(
    *,
    enabled: bool,
    allowlist: list[str] | None,
    sms_default_provider: str,
    sms_phone_allowlist: list[str] | None,
    sms_alert_phones: list[str] | None,
    sms_workflow_alert_enabled: bool,
    sms_send_cooldown_seconds: int,
) -> None:
    """Mirror persisted notification settings onto the runtime settings
    singleton (read directly by NotificationService)."""
    settings.notification_skills_enabled = bool(enabled)
    settings.notification_skill_allowlist = allowlist
    settings.sms_default_provider = sms_default_provider
    settings.sms_phone_allowlist = sms_phone_allowlist
    settings.sms_alert_phones = sms_alert_phones
    settings.sms_workflow_alert_enabled = bool(sms_workflow_alert_enabled)
    settings.sms_send_cooldown_seconds = int(sms_send_cooldown_seconds)
