"""
Client Identification & Lookup Service

Unified client lookup by phone number, session, or Order ID.
Determines new vs recurring client status.
Loads module schedules and tracks next due assignments.
Part of the Engine Room module.
"""

import logging
from typing import Optional, Dict, Any, List
from uuid import UUID
from datetime import datetime

from src.services.crm_bridge_service import CRMBridgeService

logger = logging.getLogger(__name__)


class ClientContext:
    """Client context with identification and schedule data."""
    
    def __init__(self):
        self.client_id: Optional[str] = None
        self.phone_number: Optional[str] = None
        self.email: Optional[str] = None
        self.name: Optional[str] = None
        self.is_recurring: bool = False
        self.total_orders: int = 0
        self.active_orders: int = 0
        # Tenant-defined client details. `university`/`degree_programme` below
        # are two possible keys in here, kept as named attributes so anything
        # still reading them works, and mirrored in `to_dict`.
        self.attributes: Dict[str, str] = {}
        self.university: Optional[str] = None
        self.degree_programme: Optional[str] = None
        # A returning customer's known schedule of upcoming purchases. The idea
        # is industry-neutral — a clinic's follow-up appointments, a supplier's
        # reorder cycle — even though it was written for coursework deadlines.
        # `upcoming_items`/`next_due_item` are the neutral names; the academic
        # ones are retained as aliases.
        self.module_schedule: List[Dict[str, Any]] = []
        self.next_due_assignment: Optional[Dict[str, Any]] = None
        self.product_id: Optional[str] = None
        self.tenant_id: Optional[str] = None
        self.identification_method: Optional[str] = None  # phone, session, order_id
        
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary for API responses."""
        return {
            "client_id": self.client_id,
            "phone_number": self.phone_number,
            "email": self.email,
            "name": self.name,
            "is_recurring": self.is_recurring,
            "total_orders": self.total_orders,
            "active_orders": self.active_orders,
            "attributes": self.effective_attributes(),
            # Neutral names for the same data, so a non-academic tenant's bot
            # never sees "module" or "assignment" in its context payload.
            "upcoming_items": self.module_schedule,
            "next_due_item": self.next_due_assignment,
            # Retained aliases — the Bot Engine and AI_module read these today.
            "university": self.university,
            "degree_programme": self.degree_programme,
            "module_schedule": self.module_schedule,
            "next_due_assignment": self.next_due_assignment,
            "product_id": self.product_id,
            "identification_method": self.identification_method
        }

    def effective_attributes(self) -> Dict[str, str]:
        """Attributes, with the legacy named fields folded in.

        A client record written before Phase F carries only `university` and
        `degree_programme`, so they're merged here rather than surfacing as an
        empty map. Explicit `attributes` always wins.
        """
        merged = dict(self.attributes)
        for key, value in (
            ("university", self.university),
            ("degree", self.degree_programme),
        ):
            if value and key not in merged:
                merged[key] = value
        return merged


class ClientIdentificationService:
    """
    Unified client identification and context loading service.
    
    Provides multiple lookup strategies:
    1. Phone number (primary)
    2. Session ID (CRM/mobile app login)
    3. Order ID (fallback)
    
    Multi-product isolation enforced.
    """
    
    def __init__(self):
        self.crm_service = CRMBridgeService()
    
    async def identify_client(
        self,
        phone_number: Optional[str] = None,
        session_id: Optional[str] = None,
        order_id: Optional[str] = None,
        product_id: Optional[str] = None,
        tenant_id: Optional[str] = None
    ) -> Optional[ClientContext]:
        """
        Identify client using multiple strategies.
        
        Priority order:
        1. Phone number lookup
        2. Session ID lookup
        3. Order ID lookup
        
        Args:
            phone_number: Client's phone number
            session_id: CRM/app session identifier
            order_id: Order identifier
            product_id: Product scope for multi-product isolation
            tenant_id: Tenant identifier
            
        Returns:
            ClientContext if found, None otherwise
        """
        context = ClientContext()
        context.product_id = product_id
        context.tenant_id = tenant_id
        
        # Strategy 1: Phone number lookup (primary)
        if phone_number:
            logger.info(f"Attempting client identification by phone: {phone_number}")
            client = await self._lookup_by_phone(phone_number, product_id, tenant_id)
            if client:
                context.identification_method = "phone"
                await self._populate_context(context, client, tenant_id)
                return context
        
        # Strategy 2: Session ID lookup
        if session_id:
            logger.info(f"Attempting client identification by session: {session_id}")
            client = await self._lookup_by_session(session_id, product_id, tenant_id)
            if client:
                context.identification_method = "session"
                await self._populate_context(context, client, tenant_id)
                return context
        
        # Strategy 3: Order ID lookup (fallback)
        if order_id:
            logger.info(f"Attempting client identification by order: {order_id}")
            client = await self._lookup_by_order(order_id, product_id, tenant_id)
            if client:
                context.identification_method = "order_id"
                await self._populate_context(context, client, tenant_id)
                return context
        
        logger.warning(f"Client identification failed for tenant {tenant_id}")
        return None
    
    async def _lookup_by_phone(
        self,
        phone_number: str,
        product_id: Optional[str],
        tenant_id: Optional[str]
    ) -> Optional[Dict[str, Any]]:
        """Lookup client by phone number."""
        try:
            client = await self.crm_service.find_client(
                phone_number=phone_number,
                product_id=product_id,
                tenant_id=tenant_id
            )
            return client
        except Exception as e:
            logger.error(f"Phone lookup failed: {e}")
            return None
    
    async def _lookup_by_session(
        self,
        session_id: str,
        product_id: Optional[str],
        tenant_id: Optional[str]
    ) -> Optional[Dict[str, Any]]:
        """Lookup client by session ID (CRM/mobile app login)."""
        try:
            # This would call a CRM endpoint that maps session → client
            # For now, placeholder logic
            # TODO: Implement CRM session lookup endpoint
            logger.warning("Session lookup not yet implemented in CRM")
            return None
        except Exception as e:
            logger.error(f"Session lookup failed: {e}")
            return None
    
    async def _lookup_by_order(
        self,
        order_id: str,
        product_id: Optional[str],
        tenant_id: Optional[str]
    ) -> Optional[Dict[str, Any]]:
        """Lookup client by Order ID (fallback)."""
        try:
            # Get order from CRM
            order = await self.crm_service.get_order(
                order_id=order_id,
                tenant_id=tenant_id
            )
            
            if not order or "client_id" not in order:
                return None
            
            # Get client from order's client_id
            client = await self.crm_service.find_client(
                client_id=order["client_id"],
                product_id=product_id,
                tenant_id=tenant_id
            )
            
            return client
        except Exception as e:
            logger.error(f"Order lookup failed: {e}")
            return None
    
    async def _populate_context(
        self,
        context: ClientContext,
        client: Dict[str, Any],
        tenant_id: Optional[str]
    ) -> None:
        """Populate client context with full data."""
        # Basic client info
        context.client_id = client.get("client_id")
        context.phone_number = client.get("phone_number")
        context.email = client.get("email")
        context.name = client.get("name")
        context.university = client.get("university")
        context.degree_programme = client.get("degree_programme")
        
        # Determine new vs recurring status
        await self._determine_recurring_status(context, tenant_id)
        
        # Load module schedule if university + degree tagged
        if context.university and context.degree_programme:
            await self._load_module_schedule(context, tenant_id)
            await self._identify_next_due_assignment(context, tenant_id)
    
    async def _determine_recurring_status(
        self,
        context: ClientContext,
        tenant_id: Optional[str]
    ) -> None:
        """Determine if client is new or recurring."""
        try:
            # Get all orders for this client
            orders = await self.crm_service.list_orders(
                client_id=context.client_id,
                product_id=context.product_id,
                tenant_id=tenant_id
            )
            
            if orders:
                context.total_orders = len(orders)
                context.active_orders = len([o for o in orders if o.get("status") in ["Pending", "In Progress"]])
                
                # Recurring = has at least one completed order
                completed_orders = [o for o in orders if o.get("status") == "Completed"]
                context.is_recurring = len(completed_orders) > 0
            else:
                context.is_recurring = False
                context.total_orders = 0
                context.active_orders = 0
                
        except Exception as e:
            logger.error(f"Error determining recurring status: {e}")
            context.is_recurring = False
    
    async def _load_module_schedule(
        self,
        context: ClientContext,
        tenant_id: Optional[str]
    ) -> None:
        """Load full module/service schedule for client's university + degree."""
        try:
            schedule = await self.crm_service.get_recurring_schedule(
                client_id=context.client_id,
                university=context.university,
                degree=context.degree_programme,
                tenant_id=tenant_id
            )
            
            if schedule:
                context.module_schedule = schedule.get("assignments", [])
                
        except Exception as e:
            logger.error(f"Error loading module schedule: {e}")
            context.module_schedule = []
    
    async def _identify_next_due_assignment(
        self,
        context: ClientContext,
        tenant_id: Optional[str]
    ) -> None:
        """Identify next due assignment for instant recurring quoting."""
        try:
            if not context.module_schedule:
                return
            
            # Filter out completed assignments
            pending_assignments = [
                a for a in context.module_schedule
                if a.get("status") != "Completed"
            ]
            
            # Sort by deadline (earliest first)
            pending_assignments.sort(
                key=lambda x: x.get("deadline", "9999-12-31")
            )
            
            if pending_assignments:
                context.next_due_assignment = pending_assignments[0]
                
        except Exception as e:
            logger.error(f"Error identifying next due assignment: {e}")
            context.next_due_assignment = None
    
    async def tag_client_to_university(
        self,
        client_id: str,
        university: str,
        degree_programme: str,
        product_id: Optional[str],
        tenant_id: Optional[str]
    ) -> bool:
        """
        Tag client to university + degree programme on first order.
        Triggers module schedule loading.
        """
        try:
            result = await self.crm_service.tag_client_to_product(
                client_id=client_id,
                product_code=degree_programme or university,
                tenant_id=tenant_id,
                metadata={
                    "tag_type": "university_degree",
                    "university": university,
                    "degree_programme": degree_programme,
                    "product_id": product_id,
                },
            )
            success = bool(result) and "error" not in result
            
            if success:
                logger.info(f"Client {client_id} tagged to {university} - {degree_programme}")
            
            return success
            
        except Exception as e:
            logger.error(f"Error tagging client to university: {e}")
            return False
