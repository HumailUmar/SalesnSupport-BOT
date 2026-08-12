"""Agent versioning service."""

import logging

from src.models_mongo.agent import Agent
from src.models_mongo.agent_version import AgentVersion

logger = logging.getLogger(__name__)

# Fields to capture in snapshot (exclude system fields)
SNAPSHOT_FIELDS = [
    "agent_name",
    "description",
    "system_prompt",
    "llm_config",
    "tools_config",
    "observability_config",
    "suggestion_prompts",
    "voice_enabled",
    "voice_config",
    "is_public",
    "avatar",
    "category",
    "tags",
    "workflow_type",
    "workflow_config",
    "routing_mode",
    "routing_config",
    "execution_backend",
    "agent_metadata",
]


async def create_version(
    agent: Agent,
    account_id,
    change_description: str | None = None,
) -> AgentVersion:
    """Snapshot the current agent state as a new version."""
    # Get next version number for this agent
    latest = await AgentVersion.find(AgentVersion.agent_id == agent.id).sort(-AgentVersion.version_number).first_or_none()
    next_version = (latest.version_number if latest else 0) + 1

    # Build snapshot from agent fields that exist
    snapshot = {}
    for field in SNAPSHOT_FIELDS:
        val = getattr(agent, field, None)
        if val is not None:
            # Convert UUID and non-serializable types to str
            snapshot[field] = str(val) if hasattr(val, "hex") else val

    version = AgentVersion(
        agent_id=agent.id,
        tenant_id=agent.tenant_id,
        created_by=str(account_id),
        version_number=next_version,
        change_description=change_description,
        snapshot=snapshot,
    )
    await version.insert()
    return version


async def list_versions(
    agent_id,
    tenant_id,
    limit: int = 50,
) -> list[AgentVersion]:
    """List versions for an agent, newest first."""
    return (
        await AgentVersion.find(AgentVersion.agent_id == str(agent_id), AgentVersion.tenant_id == str(tenant_id))
        .sort(-AgentVersion.version_number)
        .limit(limit)
        .to_list()
    )


async def restore_version(
    agent: Agent,
    version: AgentVersion,
    account_id,
) -> AgentVersion:
    """Restore agent to a previous version snapshot, creating a new version entry."""
    snapshot = version.snapshot or {}
    for field, value in snapshot.items():
        if hasattr(agent, field):
            setattr(agent, field, value)

    # Record the restore as a new version
    return await create_version(
        agent,
        account_id,
        change_description=f"Restored to version {version.version_number}",
    )
