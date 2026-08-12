"""
Project Service

Service for managing lightweight projects.
Projects group agents and provide shared context without built-in task management.
Task management uses existing Jira/ClickUp/GitHub integrations.
"""

import logging
import re
from typing import Any

from beanie.operators import In, Or, RegEx

from src.models_mongo.agent import Agent
from src.models_mongo.project import Project, ProjectStatus
from src.models_mongo.project_agent import ProjectAgent

logger = logging.getLogger(__name__)


class ProjectService:
    """Service for managing projects and project-agent associations."""

    async def create_project(
        self,
        tenant_id: str,
        name: str,
        description: str | None = None,
        status: str = ProjectStatus.ACTIVE.value,
        knowledge_base_id: str | None = None,
        external_project_ref: dict[str, str] | None = None,
        project_settings: dict[str, Any] | None = None,
    ) -> Project:
        """
        Create a new project.

        Args:
            tenant_id: Tenant identifier
            name: Project name
            description: Project description
            status: Project status
            knowledge_base_id: Optional shared knowledge base
            external_project_ref: External PM tool references
            project_settings: Project-specific settings

        Returns:
            Created Project instance
        """
        project = Project(
            tenant_id=str(tenant_id),
            name=name,
            description=description,
            status=status,
            knowledge_base_id=knowledge_base_id,
            external_project_ref=external_project_ref or {},
            shared_context={},
            project_settings=project_settings or {},
        )

        await project.insert()

        logger.info(f"Created project: {name} (id={project.id})")
        return project

    async def get_project(self, project_id: str) -> Project | None:
        """Get a project by ID."""
        return await Project.get(str(project_id))

    async def _agents_for_project_ids(self, project_ids: list[str]) -> dict[str, list[Agent]]:
        """Batch-load agents for a set of project IDs, keyed by project_id (no relationship eager-load in Mongo)."""
        if not project_ids:
            return {}

        links = await ProjectAgent.find(In(ProjectAgent.project_id, project_ids)).to_list()
        if not links:
            return {}

        agent_ids = list({link.agent_id for link in links})
        agents = await Agent.find(In(Agent.id, agent_ids)).to_list()
        agents_by_id = {a.id: a for a in agents}

        result: dict[str, list[Agent]] = {}
        for link in links:
            agent = agents_by_id.get(link.agent_id)
            if agent:
                result.setdefault(link.project_id, []).append(agent)
        return result

    async def get_project_with_agents(self, project_id: str) -> dict[str, Any] | None:
        """
        Get a project with its associated agents.

        Args:
            project_id: Project ID

        Returns:
            Dictionary with project data and agents list
        """
        project = await Project.get(str(project_id))
        if not project:
            return None

        agents_by_project = await self._agents_for_project_ids([project.id])
        agents = [
            {
                "id": str(agent.id),
                "name": agent.agent_name,
                "type": agent.agent_type,
                "role_id": str(agent.role_id) if agent.role_id else None,
                "human_contact_id": str(agent.human_contact_id) if agent.human_contact_id else None,
            }
            for agent in agents_by_project.get(project.id, [])
        ]

        return {"project": project.to_dict(), "agents": agents}

    async def list_projects(
        self, tenant_id: str, status: str | None = None, search: str | None = None
    ) -> list[Project]:
        """
        List projects for a tenant.

        Args:
            tenant_id: Tenant identifier
            status: Optional status filter
            search: Optional search string

        Returns:
            List of Project instances
        """
        conditions = [Project.tenant_id == str(tenant_id)]

        if status:
            conditions.append(Project.status == status)

        if search:
            pattern = re.escape(search)
            conditions.append(Or(RegEx(Project.name, pattern, "i"), RegEx(Project.description, pattern, "i")))

        return await Project.find(*conditions).sort(-Project.created_at).to_list()

    async def get_agents_for_projects(self, project_ids: list[str]) -> dict[str, list[Agent]]:
        """Batch-load agents for multiple projects (public wrapper for controller use)."""
        return await self._agents_for_project_ids(project_ids)

    async def update_project(self, project_id: str, tenant_id: str, **kwargs) -> Project | None:
        """
        Update a project.

        Args:
            project_id: Project ID to update
            tenant_id: Tenant ID for validation
            **kwargs: Fields to update

        Returns:
            Updated Project or None if not found
        """
        project = await Project.find_one(Project.id == str(project_id), Project.tenant_id == str(tenant_id))

        if not project:
            logger.warning(f"Project not found or access denied: {project_id}")
            return None

        # Update allowed fields
        allowed_fields = {
            "name",
            "description",
            "status",
            "knowledge_base_id",
            "external_project_ref",
            "project_settings",
        }

        for key, value in kwargs.items():
            if key in allowed_fields:
                setattr(project, key, value)

        await project.save()

        logger.info(f"Updated project: {project_id}")
        return project

    async def delete_project(self, project_id: str, tenant_id: str) -> bool:
        """
        Delete a project.

        Args:
            project_id: Project ID to delete
            tenant_id: Tenant ID for validation

        Returns:
            True if deleted, False otherwise
        """
        project = await Project.find_one(Project.id == str(project_id), Project.tenant_id == str(tenant_id))

        if not project:
            logger.warning(f"Project not found or access denied: {project_id}")
            return False

        await project.delete()

        logger.info(f"Deleted project: {project_id}")
        return True

    async def archive_project(self, project_id: str, tenant_id: str) -> Project | None:
        """Archive a project instead of deleting."""
        return await self.update_project(project_id, tenant_id, status=ProjectStatus.ARCHIVED.value)

    # Shared Context Management

    async def get_context(self, project_id: str) -> dict[str, Any] | None:
        """
        Get shared context for a project.

        Args:
            project_id: Project ID

        Returns:
            Shared context dictionary or None if project not found
        """
        project = await self.get_project(project_id)
        if not project:
            return None
        return project.shared_context or {}

    async def update_context(self, project_id: str, tenant_id: str, context: dict[str, Any]) -> Project | None:
        """
        Replace shared context for a project.

        Args:
            project_id: Project ID
            tenant_id: Tenant ID for validation
            context: New context dictionary

        Returns:
            Updated Project or None
        """
        project = await Project.find_one(Project.id == str(project_id), Project.tenant_id == str(tenant_id))

        if not project:
            return None

        project.shared_context = context
        await project.save()

        logger.info(f"Updated context for project: {project_id}")
        return project

    async def set_context_value(self, project_id: str, tenant_id: str, key: str, value: Any) -> Project | None:
        """
        Set a single value in shared context.

        Args:
            project_id: Project ID
            tenant_id: Tenant ID for validation
            key: Context key
            value: Value to set

        Returns:
            Updated Project or None
        """
        project = await Project.find_one(Project.id == str(project_id), Project.tenant_id == str(tenant_id))

        if not project:
            return None

        if project.shared_context is None:
            project.shared_context = {}

        project.shared_context[key] = value
        await project.save()

        logger.debug(f"Set context key '{key}' for project: {project_id}")
        return project

    async def delete_context_key(self, project_id: str, tenant_id: str, key: str) -> Project | None:
        """
        Delete a key from shared context.

        Args:
            project_id: Project ID
            tenant_id: Tenant ID for validation
            key: Context key to delete

        Returns:
            Updated Project or None
        """
        project = await Project.find_one(Project.id == str(project_id), Project.tenant_id == str(tenant_id))

        if not project or not project.shared_context:
            return project

        if key in project.shared_context:
            del project.shared_context[key]
            await project.save()

        return project

    # Project-Agent Management

    async def add_agent_to_project(self, project_id: str, agent_id: str, tenant_id: str) -> ProjectAgent | None:
        """
        Add an agent to a project.

        Args:
            project_id: Project ID
            agent_id: Agent ID to add
            tenant_id: Tenant ID for validation

        Returns:
            Created ProjectAgent association or None
        """
        # Validate project belongs to tenant
        project = await Project.find_one(Project.id == str(project_id), Project.tenant_id == str(tenant_id))

        if not project:
            logger.warning(f"Project not found or access denied: {project_id}")
            return None

        # Validate agent belongs to tenant
        agent = await Agent.find_one(Agent.id == str(agent_id), Agent.tenant_id == str(tenant_id))

        if not agent:
            logger.warning(f"Agent not found or access denied: {agent_id}")
            return None

        # Check if already linked
        existing = await ProjectAgent.find_one(
            ProjectAgent.project_id == str(project_id), ProjectAgent.agent_id == str(agent_id)
        )

        if existing:
            logger.debug(f"Agent {agent_id} already in project {project_id}")
            return existing

        # Create association
        project_agent = ProjectAgent(project_id=str(project_id), agent_id=str(agent_id))
        await project_agent.insert()

        logger.info(f"Added agent {agent_id} to project {project_id}")
        return project_agent

    async def remove_agent_from_project(self, project_id: str, agent_id: str, tenant_id: str) -> bool:
        """
        Remove an agent from a project.

        Args:
            project_id: Project ID
            agent_id: Agent ID to remove
            tenant_id: Tenant ID for validation

        Returns:
            True if removed, False otherwise
        """
        # Validate project belongs to tenant
        project = await Project.find_one(Project.id == str(project_id), Project.tenant_id == str(tenant_id))

        if not project:
            return False

        # Find and delete association
        project_agent = await ProjectAgent.find_one(
            ProjectAgent.project_id == str(project_id), ProjectAgent.agent_id == str(agent_id)
        )

        if not project_agent:
            return False

        await project_agent.delete()

        logger.info(f"Removed agent {agent_id} from project {project_id}")
        return True

    async def get_project_agents(self, project_id: str) -> list[Agent]:
        """
        Get all agents for a project.

        Args:
            project_id: Project ID

        Returns:
            List of Agent instances
        """
        agents_by_project = await self._agents_for_project_ids([str(project_id)])
        return agents_by_project.get(str(project_id), [])

    async def get_agent_projects(self, agent_id: str) -> list[Project]:
        """
        Get all projects an agent is part of.

        Args:
            agent_id: Agent ID

        Returns:
            List of Project instances
        """
        links = await ProjectAgent.find(ProjectAgent.agent_id == str(agent_id)).to_list()
        if not links:
            return []

        project_ids = list({link.project_id for link in links})
        return await Project.find(In(Project.id, project_ids)).to_list()
