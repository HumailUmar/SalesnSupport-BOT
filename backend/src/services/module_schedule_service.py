"""
Module Schedule Service

Manages client module/assignment schedules for recurring clients.
Enables instant quoting by tracking next due assignments.
"""

import logging
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional
from uuid import UUID


from src.models_mongo.client_module_schedule import ClientModuleSchedule

logger = logging.getLogger(__name__)


class ModuleScheduleService:
    """Service for managing client module schedules."""

    async def load_schedule_from_crm(
        self,
        tenant_id: UUID,
        client_id: str,
        crm_client_id: str,
        university: Optional[str] = None,
        degree: Optional[str] = None,
        attributes: Optional[Dict[str, str]] = None,
    ) -> List[ClientModuleSchedule]:
        """
        Load a returning client's schedule of upcoming items from CRM.

        `university` and `degree` used to be **required positional arguments**,
        which made this method uncallable for any business that doesn't have
        them. They are now optional and folded into `attributes`, which is
        purely descriptive context — the CRM lookup itself keys off
        `crm_client_id` and never needed them.

        Args:
            tenant_id: Tenant ID
            client_id: Internal client ID
            crm_client_id: CRM client ID
            university: DEPRECATED — pass attributes={'university': ...}
            degree: DEPRECATED — pass attributes={'degree': ...}
            attributes: Tenant-defined client details, for logging/context

        Returns:
            List of ClientModuleSchedule entries created
        """
        context = dict(attributes or {})
        if university and "university" not in context:
            context["university"] = university
        if degree and "degree" not in context:
            context["degree"] = degree

        logger.info(
            "Loading schedule from CRM for client %s (CRM ID: %s)%s",
            client_id,
            crm_client_id,
            f" [{', '.join(f'{k}={v}' for k, v in context.items())}]" if context else "",
        )
        
        from src.services.crm_bridge_service import CRMBridgeService
        crm = CRMBridgeService()
        
        try:
            # Fetch recurring schedule from CRM
            schedule_response = await crm.get_recurring_schedule(
                client_id=crm_client_id,
                tenant_id=str(tenant_id)
            )
            
            # If no services, return empty
            if not schedule_response or not schedule_response.services:
                return []
                
            # Convert CRM response to format expected by bulk_create_from_schedule_data
            schedule_data = []
            for service in schedule_response.services:
                schedule_data.append({
                    "module_name": service.task_name,
                    "assignment_type": service.task_name,
                    "due_date": service.due_date,
                    "order_id": service.service_id if service.status != "pending" else None
                })
                
            if not schedule_data:
                return []
                
            # Use existing bulk creation logic
            return await self.bulk_create_from_schedule_data(
                tenant_id=tenant_id,
                client_id=client_id,
                schedule_data=schedule_data,
                university=context.get("university"),
                degree=context.get("degree"),
            )
            
        except Exception as e:
            logger.error(f"Failed to load schedule from CRM: {e}", exc_info=True)
            return []
    
    async def get_next_due_assignment(
        self,
        tenant_id: UUID,
        client_id: str,
        status: str = 'scheduled'
    ) -> Optional[ClientModuleSchedule]:
        """
        Get the next due assignment for a recurring client.
        
        This enables instant price quoting without asking the client
        what assignment they need help with.
        
        Args:
            tenant_id: Tenant ID
            client_id: Client ID
            status: Assignment status (default: scheduled)
        
        Returns:
            Next due ClientModuleSchedule or None
        """
        today = date.today()

        return await ClientModuleSchedule.find(
            ClientModuleSchedule.tenant_id == str(tenant_id),
            ClientModuleSchedule.client_id == client_id,
            ClientModuleSchedule.status == status,
            ClientModuleSchedule.due_date >= today,
        ).sort(+ClientModuleSchedule.due_date).first_or_none()
    
    async def get_upcoming_assignments(
        self,
        tenant_id: UUID,
        client_id: str,
        days_ahead: int = 30,
        status: str = 'scheduled'
    ) -> List[ClientModuleSchedule]:
        """
        Get all upcoming assignments for a client within specified days.
        
        Args:
            tenant_id: Tenant ID
            client_id: Client ID
            days_ahead: Number of days to look ahead
            status: Assignment status filter
        
        Returns:
            List of upcoming assignments
        """
        today = date.today()
        future_date = today + timedelta(days=days_ahead)

        return await ClientModuleSchedule.find(
            ClientModuleSchedule.tenant_id == str(tenant_id),
            ClientModuleSchedule.client_id == client_id,
            ClientModuleSchedule.status == status,
            ClientModuleSchedule.due_date >= today,
            ClientModuleSchedule.due_date <= future_date,
        ).sort(+ClientModuleSchedule.due_date).to_list()
    
    async def get_overdue_assignments(
        self,
        tenant_id: UUID,
        client_id: Optional[str] = None
    ) -> List[ClientModuleSchedule]:
        """
        Get overdue assignments for a client or all clients.
        
        Args:
            tenant_id: Tenant ID
            client_id: Optional client ID filter
        
        Returns:
            List of overdue assignments
        """
        today = date.today()

        conditions = [
            ClientModuleSchedule.tenant_id == str(tenant_id),
            ClientModuleSchedule.status == 'scheduled',
            ClientModuleSchedule.due_date < today
        ]

        if client_id:
            conditions.append(ClientModuleSchedule.client_id == client_id)

        return await ClientModuleSchedule.find(*conditions).sort(+ClientModuleSchedule.due_date).to_list()
    
    async def create_schedule_entry(
        self,
        tenant_id: UUID,
        client_id: str,
        module_name: str,
        assignment_type: str,
        due_date: date,
        university: Optional[str] = None,
        degree: Optional[str] = None,
        **kwargs
    ) -> ClientModuleSchedule:
        """
        Create a new module schedule entry.
        
        Args:
            tenant_id: Tenant ID
            client_id: Client ID
            university: University name
            degree: Degree program
            module_name: Module/course name
            assignment_type: Type of assignment
            due_date: Assignment due date
            **kwargs: Additional optional fields
        
        Returns:
            Created ClientModuleSchedule
        """
        schedule = ClientModuleSchedule(
            tenant_id=str(tenant_id),
            client_id=client_id,
            university=university,
            degree=degree,
            module_name=module_name,
            assignment_type=assignment_type,
            due_date=due_date,
            status='scheduled',
            **kwargs
        )

        await schedule.insert()

        logger.info(f"Created schedule entry for client {client_id}: {module_name} due {due_date}")

        return schedule
    
    async def update_schedule_entry(
        self,
        schedule_id: UUID,
        **updates
    ) -> Optional[ClientModuleSchedule]:
        """
        Update a module schedule entry.
        
        Args:
            schedule_id: Schedule entry ID
            **updates: Fields to update
        
        Returns:
            Updated ClientModuleSchedule or None
        """
        schedule = await ClientModuleSchedule.get(str(schedule_id))

        if not schedule:
            return None

        for key, value in updates.items():
            if hasattr(schedule, key):
                setattr(schedule, key, value)

        await schedule.save()

        return schedule
    
    async def mark_as_in_progress(
        self,
        schedule_id: UUID,
        order_id: str,
        order_placed_date: Optional[date] = None
    ) -> Optional[ClientModuleSchedule]:
        """
        Mark schedule entry as in progress when order is placed.
        
        Args:
            schedule_id: Schedule entry ID
            order_id: Order ID
            order_placed_date: Date order was placed
        
        Returns:
            Updated ClientModuleSchedule or None
        """
        return await self.update_schedule_entry(
            schedule_id=schedule_id,
            status='in_progress',
            order_id=order_id,
            order_placed_date=order_placed_date or date.today()
        )
    
    async def mark_as_completed(
        self,
        schedule_id: UUID,
        order_completed_date: Optional[date] = None
    ) -> Optional[ClientModuleSchedule]:
        """
        Mark schedule entry as completed.
        
        Args:
            schedule_id: Schedule entry ID
            order_completed_date: Date order was completed
        
        Returns:
            Updated ClientModuleSchedule or None
        """
        return await self.update_schedule_entry(
            schedule_id=schedule_id,
            status='completed',
            order_completed_date=order_completed_date or date.today()
        )
    
    async def get_client_schedule(
        self,
        tenant_id: UUID,
        client_id: str,
        status: Optional[str] = None
    ) -> List[ClientModuleSchedule]:
        """
        Get all schedule entries for a client.
        
        Args:
            tenant_id: Tenant ID
            client_id: Client ID
            status: Optional status filter
        
        Returns:
            List of schedule entries
        """
        conditions = [
            ClientModuleSchedule.tenant_id == str(tenant_id),
            ClientModuleSchedule.client_id == client_id
        ]

        if status:
            conditions.append(ClientModuleSchedule.status == status)

        return await ClientModuleSchedule.find(*conditions).sort(+ClientModuleSchedule.due_date).to_list()
    
    async def bulk_create_from_schedule_data(
        self,
        tenant_id: UUID,
        client_id: str,
        schedule_data: List[dict],
        university: Optional[str] = None,
        degree: Optional[str] = None,
    ) -> List[ClientModuleSchedule]:
        """
        Bulk create schedule entries from CRM or uploaded data.

        `university`/`degree` became optional in Phase F — they are descriptive
        labels carried onto each entry, never used to look anything up, so
        requiring them locked this out of any non-academic business.

        Args:
            tenant_id: Tenant ID
            client_id: Client ID
            schedule_data: List of schedule entry dicts
            university: DEPRECATED optional label
            degree: DEPRECATED optional label
        
        Returns:
            List of created schedule entries
        """
        schedules = []

        for entry in schedule_data:
            schedule = ClientModuleSchedule(
                tenant_id=str(tenant_id),
                client_id=client_id,
                university=university,
                degree=degree,
                module_name=entry.get('module_name'),
                assignment_type=entry.get('assignment_type', 'Assignment'),
                due_date=entry.get('due_date'),
                module_code=entry.get('module_code'),
                course_code=entry.get('course_code'),
                course_name=entry.get('course_name'),
                assignment_number=entry.get('assignment_number'),
                semester=entry.get('semester'),
                academic_year=entry.get('academic_year'),
                is_urgent=entry.get('is_urgent', False),
                is_bundle_part=entry.get('is_bundle_part', False),
                crm_client_id=entry.get('crm_client_id'),
                status='scheduled'
            )
            await schedule.insert()
            schedules.append(schedule)

        logger.info(f"Bulk created {len(schedules)} schedule entries for client {client_id}")

        return schedules
    
    async def find_by_client_phone(
        self,
        tenant_id: UUID,
        phone: str
    ) -> List[ClientModuleSchedule]:
        """
        Find schedule entries by client phone number.
        
        Args:
            tenant_id: Tenant ID
            phone: Client phone number
        
        Returns:
            List of schedule entries
        """
        return await ClientModuleSchedule.find(
            ClientModuleSchedule.tenant_id == str(tenant_id),
            ClientModuleSchedule.client_phone == phone,
        ).sort(+ClientModuleSchedule.due_date).to_list()
