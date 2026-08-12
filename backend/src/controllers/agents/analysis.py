"""
Analysis Job endpoints.

GET /agents/{agent_slug}/analysis-jobs               — list jobs for a conversation
GET /agents/{agent_slug}/analysis-jobs/{job_id}      — job detail + result
"""

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status

from src.middleware.auth_middleware import get_current_account, get_current_tenant_id
from src.models_mongo.agent import Agent
from src.models_mongo.analysis_job import AnalysisJob
from src.schemas.analysis_job import AnalysisJobDetail, AnalysisJobListItem

router = APIRouter()
logger = logging.getLogger(__name__)

_MAX_JOBS = 50


async def _get_agent(agent_slug: str, tenant_id: UUID) -> Agent:
    agent = await Agent.find_one(Agent.slug == agent_slug, Agent.tenant_id == str(tenant_id))
    if not agent:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agent not found")
    return agent


async def _list_jobs(tenant_id: UUID, agent_id: str, conversation_id: UUID | None) -> list[AnalysisJob]:
    conditions = [AnalysisJob.tenant_id == str(tenant_id), AnalysisJob.agent_id == agent_id]
    if conversation_id:
        conditions.append(AnalysisJob.conversation_id == str(conversation_id))

    return await AnalysisJob.find(*conditions).sort(-AnalysisJob.created_at).limit(_MAX_JOBS).to_list()


@router.get("/{agent_slug}/analysis-jobs", response_model=list[AnalysisJobListItem])
async def list_analysis_jobs(
    agent_slug: str,
    conversation_id: UUID | None = Query(default=None),
    tenant_id: UUID = Depends(get_current_tenant_id),
    _account=Depends(get_current_account),
):
    agent = await _get_agent(agent_slug, tenant_id)
    jobs = await _list_jobs(tenant_id, agent.id, conversation_id)
    return [AnalysisJobListItem.model_validate(j, from_attributes=True) for j in jobs]


@router.get("/{agent_slug}/analysis-jobs/{job_id}", response_model=AnalysisJobDetail)
async def get_analysis_job(
    agent_slug: str,
    job_id: UUID,
    tenant_id: UUID = Depends(get_current_tenant_id),
    _account=Depends(get_current_account),
):
    agent = await _get_agent(agent_slug, tenant_id)
    job = await AnalysisJob.find_one(
        AnalysisJob.id == str(job_id),
        AnalysisJob.tenant_id == str(tenant_id),
        AnalysisJob.agent_id == agent.id,
    )
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Analysis job not found")
    return AnalysisJobDetail.model_validate(job, from_attributes=True)
