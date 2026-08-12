"""Workflow entitlements schemas.

NOTE: app/services/workflow_entitlements.py (get_workflow_entitlements,
ensure_can_create_workflow, ensure_can_save_dag, ensure_can_run_workflow) is
authored separately and was not available to read. This schema is inferred
from the plan-gating concept in app/services/subscription_gate.py (plan:
free / free_trial / pro / enterprise, trial_ends_at, subscription_ends_at)
and the three gate-check call sites in app/services/workflow_service.py.
All fields are optional/defaulted since no concrete construction call site
could be verified.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict


class WorkflowEntitlementsResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    plan: str = "free"
    can_create_workflow: bool = True
    can_save_dag: bool = True
    can_run_workflow: bool = True
    max_workflows: int | None = None
    workflow_count: int | None = None
    max_runs_per_month: int | None = None
    runs_this_month: int | None = None
    trial_ends_at: datetime | None = None
    subscription_ends_at: datetime | None = None
    reason: str | None = None
