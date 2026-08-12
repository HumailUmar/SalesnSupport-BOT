"""Tenant skill authoring / editing entitlement policy.

Security-sensitive: skill files can contain arbitrary executable code
(handler.py). Authoring/editing rights default to DENY whenever plan,
ownership, or origin data is missing or ambiguous.
"""

from __future__ import annotations

from pathlib import Path

from app.mongo.documents.customer import CustomerConfig
from app.mongo.documents.skill import Skill
from app.workspace.paths import tenant_skills_dir

SKILL_ORIGIN_PLATFORM = "platform"
SKILL_ORIGIN_TENANT = "tenant"

# Message code raised when a user without container entitlement tries to
# author/edit tenant skill files.
TENANT_SKILL_AUTHORING_REQUIRES_CONTAINER = "tenant_skill_authoring_requires_container_workspace"

_PLAN_RANK = {"free": 0, "free_trial": 1, "pro": 2, "enterprise": 3}
_CONTAINER_ENTITLED_PLANS = {"pro", "enterprise"}


async def best_plan_for_user(user_id: str) -> str:
    """Highest-ranked plan across this user's channels; 'free' if none/unknown."""
    configs = await CustomerConfig.find(CustomerConfig.user_id == user_id).to_list()
    plans = [str(c.plan or "free").strip().lower() for c in configs]
    if not plans:
        return "free"
    return max(plans, key=lambda p: _PLAN_RANK.get(p, -1))


async def user_container_entitled(user_id: str) -> bool:
    from app.core.config import settings

    if not settings.workspace_container_enabled:
        return False
    plan = await best_plan_for_user(user_id)
    return plan in _CONTAINER_ENTITLED_PLANS


async def user_may_author_tenant_skills(user_id: str) -> bool:
    """Creating/uploading skills executes arbitrary code — require the
    sandboxed container entitlement. Deny by default."""
    return await user_container_entitled(user_id)


def skill_origin_for_disk_path(path: str, *, user_id: str, skill_name: str) -> str:
    """Classify a skill's on-disk path as tenant-authored or platform-provided.
    Any resolution failure defaults to 'platform' (read-only, most restrictive)."""
    if not path:
        return SKILL_ORIGIN_PLATFORM
    try:
        resolved = Path(path).resolve()
    except OSError:
        return SKILL_ORIGIN_PLATFORM
    try:
        tenant_dir = tenant_skills_dir(user_id).resolve()
    except OSError:
        return SKILL_ORIGIN_PLATFORM
    try:
        resolved.relative_to(tenant_dir)
        return SKILL_ORIGIN_TENANT
    except ValueError:
        return SKILL_ORIGIN_PLATFORM


async def user_may_edit_skill_files(user_id: str, skill: Skill) -> bool:
    """Only the owning user may edit their own tenant-origin skills, and only
    when entitled to author skills at all. Platform skills, missing/unknown
    origin, or a different owner all deny by default."""
    origin = str((skill.config or {}).get("origin") or "").strip().lower()
    if origin != SKILL_ORIGIN_TENANT:
        return False
    if skill.user_id != user_id:
        return False
    return await user_may_author_tenant_skills(user_id)
