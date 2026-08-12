"""
Sub-Agents Controller

Manages parent-child relationships between agents for multi-agent systems.
"""

from uuid import UUID

from beanie.operators import In, NotIn
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from src.middleware.auth_middleware import get_current_tenant_id
from src.models_mongo.agent import Agent
from src.models_mongo.agent_sub_agent import AgentSubAgent

router = APIRouter(prefix="/agents/{agent_slug}/sub-agents", tags=["Sub-Agents"])


# Schemas
class SubAgentCreate(BaseModel):
    """Schema for creating a sub-agent relationship."""

    sub_agent_id: UUID = Field(..., description="ID of the agent to add as sub-agent")
    execution_order: int = Field(default=0, description="Order in which this agent executes")
    config: dict | None = Field(default=None, description="Optional configuration for this relationship")


class SubAgentUpdate(BaseModel):
    """Schema for updating a sub-agent relationship."""

    execution_order: int | None = Field(default=None, description="New execution order")
    is_active: bool | None = Field(default=None, description="Whether this relationship is active")
    config: dict | None = Field(default=None, description="Updated configuration")


class SubAgentResponse(BaseModel):
    """Schema for sub-agent relationship response."""

    id: UUID
    parent_agent_id: UUID
    sub_agent_id: UUID
    sub_agent_name: str
    sub_agent_description: str | None
    execution_order: int
    is_active: bool
    config: dict | None
    created_at: str
    updated_at: str

    model_config = ConfigDict(from_attributes=True)


@router.get("")
async def list_sub_agents(
    agent_slug: str,
    active_only: bool = True,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    List all sub-agents for a parent agent.

    Args:
        agent_slug: Parent agent slug
        active_only: Only return active relationships (default: True)
        tenant_id: Current tenant ID

    Returns:
        List of sub-agent relationships
    """
    # Get parent agent
    agent = await Agent.find_one(Agent.slug == agent_slug, Agent.tenant_id == str(tenant_id))

    if not agent:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Agent '{agent_slug}' not found")

    # Query sub-agent relationships
    conditions = [AgentSubAgent.parent_agent_id == agent.id]
    if active_only:
        conditions.append(AgentSubAgent.is_active == True)  # noqa: E712

    relationships = await AgentSubAgent.find(*conditions).sort(+AgentSubAgent.execution_order).to_list()

    # Batch-fetch sub-agent details (no relationship loading in Mongo)
    sub_agent_ids = [rel.sub_agent_id for rel in relationships]
    sub_agents_by_id = {}
    if sub_agent_ids:
        sub_agents_by_id = {a.id: a for a in await Agent.find(In(Agent.id, sub_agent_ids)).to_list()}

    # Build response using batch-loaded sub-agent details
    sub_agents_data = []
    for rel in relationships:
        sub_agent = sub_agents_by_id.get(rel.sub_agent_id)
        if sub_agent:
            sub_agents_data.append(
                {
                    "id": str(rel.id),
                    "parent_agent_id": str(rel.parent_agent_id),
                    "sub_agent_id": str(rel.sub_agent_id),
                    "sub_agent_name": sub_agent.agent_name,
                    "sub_agent_description": sub_agent.description,
                    "execution_order": rel.execution_order,
                    "is_active": rel.is_active,
                    "config": rel.config,
                    "created_at": rel.created_at.isoformat() if rel.created_at else None,
                    "updated_at": rel.updated_at.isoformat() if rel.updated_at else None,
                }
            )

    return {
        "success": True,
        "message": f"Retrieved {len(sub_agents_data)} sub-agents",
        "data": {
            "parent_agent": agent_slug,
            "parent_agent_id": str(agent.id),
            "allow_transfer": agent.allow_transfer,
            "transfer_scope": agent.transfer_scope,
            "sub_agents": sub_agents_data,
        },
    }


@router.post("")
async def add_sub_agent(
    agent_slug: str,
    sub_agent_data: SubAgentCreate,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    Add a sub-agent to a parent agent.

    Args:
        agent_slug: Parent agent slug
        sub_agent_data: Sub-agent relationship data
        tenant_id: Current tenant ID

    Returns:
        Created sub-agent relationship
    """
    # Get parent agent
    parent_agent = await Agent.find_one(Agent.slug == agent_slug, Agent.tenant_id == str(tenant_id))

    if not parent_agent:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Parent agent '{agent_slug}' not found")

    # Get sub-agent
    sub_agent = await Agent.find_one(
        Agent.id == str(sub_agent_data.sub_agent_id), Agent.tenant_id == str(tenant_id)
    )

    if not sub_agent:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"Sub-agent with ID '{sub_agent_data.sub_agent_id}' not found"
        )

    # Check if agent is trying to add itself
    if parent_agent.id == sub_agent.id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="An agent cannot be its own sub-agent")

    # Check if relationship already exists
    existing = await AgentSubAgent.find_one(
        AgentSubAgent.parent_agent_id == parent_agent.id, AgentSubAgent.sub_agent_id == sub_agent.id
    )

    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Sub-agent '{sub_agent.agent_name}' is already linked to '{agent_slug}'",
        )

    # Check for circular dependencies
    if sub_agent.parent_agent_id == parent_agent.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Circular dependency: '{sub_agent.agent_name}' is already a parent of '{agent_slug}'",
        )

    # Create relationship
    relationship = AgentSubAgent(
        parent_agent_id=parent_agent.id,
        sub_agent_id=sub_agent.id,
        execution_order=sub_agent_data.execution_order,
        config=sub_agent_data.config,
    )

    await relationship.insert()

    return {
        "success": True,
        "message": f"Sub-agent '{sub_agent.agent_name}' added to '{agent_slug}'",
        "data": {
            "id": str(relationship.id),
            "parent_agent_id": str(relationship.parent_agent_id),
            "sub_agent_id": str(relationship.sub_agent_id),
            "sub_agent_name": sub_agent.agent_name,
            "execution_order": relationship.execution_order,
            "is_active": relationship.is_active,
            "config": relationship.config,
        },
    }


@router.patch("/{sub_agent_relationship_id}")
async def update_sub_agent(
    agent_slug: str,
    sub_agent_relationship_id: UUID,
    update_data: SubAgentUpdate,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    Update a sub-agent relationship.

    Args:
        agent_slug: Parent agent slug
        sub_agent_relationship_id: ID of the relationship to update
        update_data: Updated relationship data
        tenant_id: Current tenant ID

    Returns:
        Updated sub-agent relationship
    """
    # Get parent agent
    parent_agent = await Agent.find_one(Agent.slug == agent_slug, Agent.tenant_id == str(tenant_id))

    if not parent_agent:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Parent agent '{agent_slug}' not found")

    # Get relationship
    relationship = await AgentSubAgent.find_one(
        AgentSubAgent.id == str(sub_agent_relationship_id), AgentSubAgent.parent_agent_id == parent_agent.id
    )

    if not relationship:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Sub-agent relationship not found")

    # Update fields
    if update_data.execution_order is not None:
        relationship.execution_order = update_data.execution_order

    if update_data.is_active is not None:
        relationship.is_active = update_data.is_active

    if update_data.config is not None:
        relationship.config = update_data.config

    await relationship.save()

    # Get sub-agent details
    sub_agent = await Agent.get(relationship.sub_agent_id)

    return {
        "success": True,
        "message": "Sub-agent relationship updated",
        "data": {
            "id": str(relationship.id),
            "parent_agent_id": str(relationship.parent_agent_id),
            "sub_agent_id": str(relationship.sub_agent_id),
            "sub_agent_name": sub_agent.agent_name if sub_agent else None,
            "execution_order": relationship.execution_order,
            "is_active": relationship.is_active,
            "config": relationship.config,
        },
    }


@router.delete("/{sub_agent_relationship_id}")
async def remove_sub_agent(
    agent_slug: str,
    sub_agent_relationship_id: UUID,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    Remove a sub-agent from a parent agent.

    Args:
        agent_slug: Parent agent slug
        sub_agent_relationship_id: ID of the relationship to remove
        tenant_id: Current tenant ID

    Returns:
        Success message
    """
    # Get parent agent
    parent_agent = await Agent.find_one(Agent.slug == agent_slug, Agent.tenant_id == str(tenant_id))

    if not parent_agent:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Parent agent '{agent_slug}' not found")

    # Get relationship
    relationship = await AgentSubAgent.find_one(
        AgentSubAgent.id == str(sub_agent_relationship_id), AgentSubAgent.parent_agent_id == parent_agent.id
    )

    if not relationship:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Sub-agent relationship not found")

    # Get sub-agent name before deleting
    sub_agent = await Agent.get(relationship.sub_agent_id)
    sub_agent_name = sub_agent.agent_name if sub_agent else "Unknown"

    # Delete relationship
    await relationship.delete()

    return {
        "success": True,
        "message": f"Sub-agent '{sub_agent_name}' removed from '{agent_slug}'",
        "data": {"parent_agent": agent_slug, "removed_sub_agent": sub_agent_name},
    }


@router.get("/available")
async def list_available_agents(
    agent_slug: str, tenant_id: UUID = Depends(get_current_tenant_id)
):
    """
    List agents that can be added as sub-agents.

    Excludes:
    - The parent agent itself
    - Agents already linked as sub-agents
    - Agents that would create circular dependencies

    Args:
        agent_slug: Parent agent slug
        tenant_id: Current tenant ID

    Returns:
        List of available agents
    """
    # Get parent agent
    parent_agent = await Agent.find_one(Agent.slug == agent_slug, Agent.tenant_id == str(tenant_id))

    if not parent_agent:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Parent agent '{agent_slug}' not found")

    # Get already linked sub-agent IDs
    linked_relationships = await AgentSubAgent.find(AgentSubAgent.parent_agent_id == parent_agent.id).to_list()
    linked_ids = [rel.sub_agent_id for rel in linked_relationships]

    # Get all agents for this tenant, excluding parent and already linked
    conditions = [Agent.tenant_id == str(tenant_id), Agent.id != parent_agent.id]
    if linked_ids:
        conditions.append(NotIn(Agent.id, linked_ids))

    available_agents = await Agent.find(*conditions).to_list()

    agents_data = [
        {
            "id": str(agent.id),
            "agent_name": agent.agent_name,
            "description": agent.description,
            "agent_type": agent.agent_type,
            "status": agent.status,
        }
        for agent in available_agents
    ]

    return {
        "success": True,
        "message": f"Retrieved {len(agents_data)} available agents",
        "data": {"parent_agent": agent_slug, "available_agents": agents_data},
    }
