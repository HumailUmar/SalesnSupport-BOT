"""Workspace context for schedule/workflow automation runs (no channel)."""

from __future__ import annotations

from app.workspace.resolver import WorkspaceContext, build_workspace_context
from app.workspace.skill_policy import best_plan_for_user


async def build_automation_workspace_context(user_id: str) -> WorkspaceContext:
    plan = await best_plan_for_user(user_id)
    return build_workspace_context(user_id, plan_override=plan)
