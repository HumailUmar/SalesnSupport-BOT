"""Workflow entitlement gating, keyed off the same per-user plan used by
app.workspace.skill_policy (highest CustomerConfig.plan across the user's channels)."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import HTTPException, status

from app.mongo.documents.customer import CustomerConfig
from app.mongo.documents.user import User
from app.mongo.documents.workflow import SkillWorkflow, SkillWorkflowRun
from app.schemas.workflow_entitlements import WorkflowEntitlementsResponse
from app.workspace.skill_policy import best_plan_for_user

_MAX_WORKFLOWS = {"free": 3, "free_trial": 10, "pro": 50, "enterprise": None}
_MAX_RUNS_PER_MONTH = {"free": 50, "free_trial": 200, "pro": 2000, "enterprise": None}


async def _workflow_count(user_id: str) -> int:
    return await SkillWorkflow.find(SkillWorkflow.user_id == user_id).count()


async def _runs_this_month(user_id: str) -> int:
    now = datetime.now(timezone.utc)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return await SkillWorkflowRun.find(
        SkillWorkflowRun.user_id == user_id,
        SkillWorkflowRun.started_at >= month_start,
    ).count()


async def _trial_and_subscription_dates(
    user_id: str,
) -> tuple[datetime | None, datetime | None]:
    configs = await CustomerConfig.find(CustomerConfig.user_id == user_id).to_list()
    trial_ends = max((c.trial_ends_at for c in configs if c.trial_ends_at), default=None)
    subscription_ends = max(
        (c.subscription_ends_at for c in configs if c.subscription_ends_at), default=None
    )
    return trial_ends, subscription_ends


async def get_workflow_entitlements(user: User) -> WorkflowEntitlementsResponse:
    plan = await best_plan_for_user(user.id)
    workflow_count = await _workflow_count(user.id)
    runs_this_month = await _runs_this_month(user.id)
    max_workflows = _MAX_WORKFLOWS.get(plan, _MAX_WORKFLOWS["free"])
    max_runs_per_month = _MAX_RUNS_PER_MONTH.get(plan, _MAX_RUNS_PER_MONTH["free"])
    trial_ends_at, subscription_ends_at = await _trial_and_subscription_dates(user.id)

    can_create = max_workflows is None or workflow_count < max_workflows
    can_run = max_runs_per_month is None or runs_this_month < max_runs_per_month

    return WorkflowEntitlementsResponse(
        plan=plan,
        can_create_workflow=can_create,
        can_save_dag=True,
        can_run_workflow=can_run,
        max_workflows=max_workflows,
        workflow_count=workflow_count,
        max_runs_per_month=max_runs_per_month,
        runs_this_month=runs_this_month,
        trial_ends_at=trial_ends_at,
        subscription_ends_at=subscription_ends_at,
        reason=None if (can_create and can_run) else "plan_limit_reached",
    )


async def ensure_can_create_workflow(user: User) -> None:
    entitlements = await get_workflow_entitlements(user)
    if not entitlements.can_create_workflow:
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail={
                "code": "workflow_limit_reached",
                "message": f"Workflow limit reached for plan '{entitlements.plan}'.",
                "max_workflows": entitlements.max_workflows,
            },
        )


async def ensure_can_save_dag(user: User) -> None:
    """Saving a DAG doesn't consume a plan-limited resource; only gate on run capacity."""
    return None


async def ensure_can_run_workflow(user: User) -> None:
    entitlements = await get_workflow_entitlements(user)
    if not entitlements.can_run_workflow:
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail={
                "code": "workflow_run_limit_reached",
                "message": f"Monthly workflow run limit reached for plan '{entitlements.plan}'.",
                "max_runs_per_month": entitlements.max_runs_per_month,
            },
        )
