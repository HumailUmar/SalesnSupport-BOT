"""
CRM Bridge Service

Thin API layer for CodeIgniter 3.1 CRM operations.
Never modifies CI3 codebase directly - all interactions via HTTP API.
"""

import logging
from datetime import date, datetime
from typing import List, Optional

import httpx
from beanie.operators import Or

from src.core.config import settings
from src.models_mongo.crm_fallback import LocalCrmClient, LocalCrmOrder
from src.schemas.crm_bridge import (
    ClientCreateRequest,
    ClientResponse,
    CRMResponse,
    CredentialsResponse,
    FeedbackLogRequest,
    FeedbackResponse,
    LeadAddCommentRequest,
    LeadUpdateStatusRequest,
    MarkPriorityRequest,
    MarkPriorityResponse,
    OrderAddCommentRequest,
    OrderCreateRequest,
    OrderDeadlineResponse,
    OrderGradesResponse,
    OrderListResponse,
    OrderResponse,
    OrderSubmissionResponse,
    OrderUpdateRequest,
    RecurringServiceScheduleResponse,
    TeamNotificationRequest,
    TeamNotificationResponse,
)

logger = logging.getLogger(__name__)


# Fields that used to be first-class on every client and order because this
# platform served one academic-writing business. They are now just two of the
# possible keys in a tenant-defined `attributes` map — kept as columns, written
# in lockstep, so external CRM payloads and any caller still reading them keep
# working while tenants migrate.
_LEGACY_ATTRIBUTE_FIELDS = ("university", "degree")


def merge_attributes(
    attributes: dict | None, **legacy_values: str | None
) -> dict[str, str]:
    """Combine an explicit `attributes` map with any legacy named fields.

    Explicit `attributes` always wins: a caller that has migrated and sends
    `{"university": "X"}` is not overridden by a stale `university=Y` on the
    same request. Legacy values only fill keys the map doesn't already carry.
    """
    merged = dict(attributes or {})
    for key, value in legacy_values.items():
        if value and key not in merged:
            merged[key] = str(value)
    return merged


def legacy_field(attributes: dict | None, key: str) -> str | None:
    """Read one legacy named field back out of an attributes map, so responses
    can keep populating `university`/`degree` for callers that predate them."""
    return (attributes or {}).get(key)


class CRMBridgeService:
    """Service for interacting with CodeIgniter 3.1 CRM."""
    
    def __init__(self):
        # Environment defaults. In a real multi-tenant deployment every tenant
        # has their own CRM, so `use_tenant_credentials` overrides these — a
        # single global CRM URL means two tenants share one customer database.
        self.crm_base_url = getattr(settings, 'crm_api_url', 'http://localhost:8080/api')
        self.crm_api_key = getattr(settings, 'crm_api_key', None)
        self.timeout = 30.0

    async def use_tenant_credentials(self, tenant_id) -> None:
        """Point this service at `tenant_id`'s own CRM, if they have one.

        Falls back to the platform CRM when the tenant hasn't configured one,
        so existing deployments are unaffected.
        """
        from src.services.integrations.tenant_credentials import get_crm_credentials

        credentials = await get_crm_credentials(tenant_id)
        self.crm_base_url = credentials["base_url"]
        self.crm_api_key = credentials["api_key"]
    
    def _get_headers(self) -> dict:
        """Get HTTP headers for CRM API requests."""
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json"
        }
        
        if self.crm_api_key:
            headers["X-API-Key"] = self.crm_api_key
        
        return headers
    
    async def _make_request(
        self,
        method: str,
        endpoint: str,
        data: Optional[dict] = None,
        params: Optional[dict] = None
    ) -> dict:
        """Make HTTP request to CRM API."""
        url = f"{self.crm_base_url}/{endpoint.lstrip('/')}"
        
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                if method.upper() == "GET":
                    response = await client.get(url, headers=self._get_headers(), params=params)
                elif method.upper() == "POST":
                    response = await client.post(url, headers=self._get_headers(), json=data)
                elif method.upper() == "PUT":
                    response = await client.put(url, headers=self._get_headers(), json=data)
                elif method.upper() == "DELETE":
                    response = await client.delete(url, headers=self._get_headers(), params=params)
                else:
                    raise ValueError(f"Unsupported HTTP method: {method}")
                
                response.raise_for_status()
                return response.json()
                
        except httpx.HTTPError as e:
            logger.error(f"CRM API request failed: {method} {endpoint}, error={e}", exc_info=True)
            raise ValueError(f"CRM API error: {str(e)}")
        except Exception as e:
            logger.error(f"Unexpected error calling CRM API: {e}", exc_info=True)
            raise
    
    # ========================================================================
    # Client Operations
    # ========================================================================
    
    async def find_client(self, phone_number: str, tenant_id: str, bot_id: Optional[str] = None) -> Optional[ClientResponse]:
        """Find client by phone number.

        Checks the real CRM first; falls back to a locally-created client
        (`create_client`'s own fallback below) when the real CRM is
        unreachable or has no record -- without this, a client created
        locally while the CRM was down would never be recognised as
        "already known" on their next message, and support-mode order
        lookup (`list_orders` below) would never find their orders either.
        """
        try:
            result = await self._make_request(
                "GET",
                f"clients/find",
                params={"phone_number": phone_number, "tenant_id": tenant_id}
            )

            if result.get("success") and result.get("data"):
                return ClientResponse(**result["data"])

        except Exception as e:
            logger.warning(f"CRM unavailable finding client (falling back to local): {e}")

        _client_filters = [
            LocalCrmClient.tenant_id == tenant_id,
            LocalCrmClient.phone_number == phone_number,
        ]
        if bot_id:
            # A client untagged (bot_id is None) predates the multi-bot
            # migration and must still resolve for every bot's workspace —
            # a strict == excluded those rows entirely (SUPPORT_BOT_
            # IMPLEMENTATION.md §12.2), same OR-NULL fix already applied to
            # every bot-scoped query in dashboard_controller.py.
            _client_filters.append(Or(LocalCrmClient.bot_id == bot_id, LocalCrmClient.bot_id == None))  # noqa: E711
        local = await LocalCrmClient.find_one(*_client_filters)
        if not local:
            return None
        order_count = await LocalCrmOrder.find(
            LocalCrmOrder.tenant_id == tenant_id, LocalCrmOrder.client_id == str(local.id)
        ).count()
        return ClientResponse(
            client_id=str(local.id),
            phone_number=local.phone_number,
            full_name=local.full_name,
            email=local.email,
            nationality=local.nationality,
            attributes=local.attributes,
            university=legacy_field(local.attributes, "university"),
            degree=legacy_field(local.attributes, "degree"),
            category=local.category,
            is_recurring=order_count > 0,
            total_orders=order_count,
            created_at=local.created_at,
        )
    
    async def create_client(self, request: ClientCreateRequest) -> ClientResponse:
        """Create a new client profile.

        Falls back to a local, clearly-marked client record (``LOCAL-<uuid>``)
        when the external CI3 CRM is unreachable or rejects the request --
        same demo-safe degradation `create_order` below already has (``TEMP-``
        order ids + Celery retry). Without this, a client with no CRM
        connection configured can never get past "payment confirmed" to an
        actual order, since `order_fulfillment_service.
        confirm_payment_and_create_order` (AI_module) always calls this first
        for a brand-new client. Once real `CRM_API_URL`/`CRM_API_KEY` are
        configured, new clients are created for real -- this only affects
        clients created while the CRM was unreachable.
        """
        try:
            result = await self._make_request(
                "POST",
                "clients/create",
                data=request.dict()
            )

            if not result.get("success"):
                raise ValueError(result.get("message", "Failed to create client"))

            return ClientResponse(**result["data"])
        except Exception as e:
            logger.warning(
                f"CRM unavailable during client creation ({e}); "
                f"creating local fallback client for phone={request.phone_number}"
            )
            existing = await LocalCrmClient.find_one(
                LocalCrmClient.tenant_id == request.tenant_id,
                LocalCrmClient.phone_number == request.phone_number,
            )
            local = existing or LocalCrmClient(
                tenant_id=request.tenant_id,
                bot_id=request.bot_id,
                phone_number=request.phone_number,
                full_name=request.full_name,
                email=request.email,
                nationality=request.nationality,
                attributes=merge_attributes(
                    request.attributes, university=request.university, degree=request.degree
                ),
                university=request.university,
                degree=request.degree,
                category=request.category,
            )
            if not existing:
                await local.insert()
            return ClientResponse(
                client_id=str(local.id),
                phone_number=local.phone_number,
                full_name=local.full_name,
                email=local.email,
                nationality=local.nationality,
                attributes=local.attributes,
                university=legacy_field(local.attributes, "university"),
                degree=legacy_field(local.attributes, "degree"),
                category=local.category,
                is_recurring=False,
                total_orders=0,
                created_at=local.created_at,
            )

    async def list_clients(
        self,
        tenant_id: str,
        bot_id: Optional[str] = None,
        has_orders: bool = False,
        limit: int = 50,
    ) -> "ClientListResponse":
        """Enumerate clients for a bot/tenant (SUPPORT_BOT_IMPLEMENTATION.md §12.3).

        The external CI3 CRM has no bulk "list clients" call today, so this
        is served from the local fallback store only, scoped the same
        OR-NULL bot_id way `find_client` is.
        """
        from src.schemas.crm_bridge import ClientListResponse, ClientSummary

        filters = [LocalCrmClient.tenant_id == tenant_id]
        if bot_id:
            filters.append(Or(LocalCrmClient.bot_id == bot_id, LocalCrmClient.bot_id == None))  # noqa: E711

        local_clients = await LocalCrmClient.find(*filters).sort(-LocalCrmClient.created_at).to_list()

        summaries: List[ClientSummary] = []
        for client in local_clients:
            orders = await LocalCrmOrder.find(
                LocalCrmOrder.tenant_id == tenant_id, LocalCrmOrder.client_id == str(client.id)
            ).sort(-LocalCrmOrder.created_at).to_list()

            if has_orders and not orders:
                continue

            summaries.append(ClientSummary(
                client_id=str(client.id),
                name=client.full_name,
                phone=client.phone_number,
                active_order_count=sum(1 for o in orders if o.is_active_status()),
                last_order_at=orders[0].created_at if orders else None,
            ))
            if len(summaries) >= limit:
                break

        return ClientListResponse(clients=summaries)

    async def update_client(self, request) -> ClientResponse:
        """Update client profile."""
        result = await self._make_request(
            "PUT",
            f"clients/{request.client_id}",
            data=request.dict(exclude={"client_id"})
        )
        
        if not result.get("success"):
            raise ValueError(result.get("message", "Failed to update client"))
        
        return ClientResponse(**result["data"])
    
    # ========================================================================
    # Order Operations
    # ========================================================================
    
    async def create_order(self, request: OrderCreateRequest) -> OrderResponse:
        """Create a new order in CRM."""
        try:
            # mode="json" (not the default "python") so `deadline` (a `date`)
            # serializes to an ISO string -- httpx's json= param uses stdlib
            # json.dumps, which can't encode a raw `date` object, so plain
            # `.dict()`/`.model_dump()` here always raised a TypeError before
            # ever reaching the CRM, masking every real CRM error underneath.
            result = await self._make_request(
                "POST",
                "orders/create",
                data=request.model_dump(mode="json")
            )
            
            if not result.get("success"):
                raise ValueError(result.get("message", "Failed to create order"))
            
            logger.info(
                f"Created CRM order: order_id={result['data'].get('order_id')}, "
                f"client_id={request.client_id}, task={request.task_name}"
            )

            order_response = OrderResponse(**result["data"])

            # Sales team notified to review and complete remaining fields
            # (TRD S6 / SALES_BOT_IMPLEMENTATION.md G4). Best-effort: a
            # notification failure must never undo or fail order creation,
            # since the order itself already succeeded in the CRM.
            try:
                await self.send_team_notification(
                    TeamNotificationRequest(
                        tenant_id=request.tenant_id,
                        notification_type="new_order",
                        order_id=order_response.order_id,
                        client_id=request.client_id,
                        conversation_id=request.conversation_id,
                        title="New order created — review required",
                        message=(
                            f"New order {order_response.order_id} created for task "
                            f"'{request.task_name}' at AED {request.agreed_price}. "
                            "Please review and complete any remaining fields."
                        ),
                        priority="normal",
                    )
                )
            except Exception as notify_error:
                logger.warning(
                    f"Order {order_response.order_id} created but sales team "
                    f"notification failed: {notify_error}"
                )

            return order_response
        except Exception as e:
            logger.warning(f"CRM unavailable during order creation ({e}); creating local fallback order.")

            # Persist a real local order (not just a pseudo response) so a
            # later "what's the status of my order?" -- possibly in a new
            # conversation -- can actually find it via list_orders/get_order
            # below, instead of only the one conversation that created it
            # ever knowing about it.
            local_order = LocalCrmOrder(
                tenant_id=request.tenant_id,
                bot_id=request.bot_id,
                client_id=request.client_id,
                conversation_id=request.conversation_id,
                task_name=request.task_name,
                task_type=request.task_type,
                agreed_price=request.agreed_price,
                status="Pending_CRM_Sync",
                payment_status=request.payment_status,
                deadline=request.deadline,
                attributes=merge_attributes(
                    request.attributes, university=request.university, degree=request.degree
                ),
                university=request.university,
                degree=request.degree,
                is_instalment=request.is_instalment,
                urgency_level=request.urgency_level,
            )
            await local_order.insert()

            # Queue to celery to retry every 5 mins -- best-effort, a broker
            # hiccup here shouldn't also break the fallback response above.
            try:
                from src.tasks.engine_room_tasks import retry_crm_order_creation_task
                retry_crm_order_creation_task.apply_async(
                    kwargs={"request_data": request.dict(), "temp_order_id": str(local_order.id)},
                    countdown=300
                )
            except Exception as queue_err:
                logger.warning(f"Could not queue CRM order retry: {queue_err}")

            return OrderResponse(
                order_id=str(local_order.id),
                client_id=local_order.client_id,
                conversation_id=local_order.conversation_id,
                task_name=local_order.task_name,
                task_type=local_order.task_type,
                agreed_price=local_order.agreed_price,
                status=local_order.status,
                payment_status=local_order.payment_status,
                deadline=local_order.deadline,
                revised_deadline=local_order.revised_deadline,
                attributes=local_order.attributes,
                university=legacy_field(local_order.attributes, "university"),
                degree=legacy_field(local_order.attributes, "degree"),
                is_instalment=local_order.is_instalment,
                urgency_level=local_order.urgency_level,
                created_at=local_order.created_at,
                updated_at=local_order.updated_at,
            )
    
    async def update_order(self, request: OrderUpdateRequest) -> OrderResponse:
        """Update order status and details.

        Same demo-safe fallback as `create_order`/`create_client` above when
        the external CRM is unreachable -- most orders being updated here
        were themselves created via `create_order`'s own ``TEMP-`` fallback
        (no real CRM record to update in the first place), so raising would
        just be a second failure on top of the first.
        """
        try:
            result = await self._make_request(
                "PUT",
                f"orders/{request.order_id}",
                data=request.dict(exclude={"order_id", "tenant_id"})
            )

            if not result.get("success"):
                raise ValueError(result.get("message", "Failed to update order"))
        except Exception as e:
            logger.warning(
                f"CRM unavailable during order update ({e}); "
                f"applying status={request.status} locally for order={request.order_id}"
            )
            local = await LocalCrmOrder.find_one(
                LocalCrmOrder.id == request.order_id, LocalCrmOrder.tenant_id == request.tenant_id
            )
            if local:
                if request.status:
                    local.status = request.status
                if request.payment_status:
                    local.payment_status = request.payment_status
                if request.revised_deadline:
                    local.revised_deadline = request.revised_deadline
                await local.save()
                return self._local_order_response(local)

            now = datetime.utcnow()
            return OrderResponse(
                order_id=request.order_id,
                client_id="",
                conversation_id=None,
                task_name="",
                task_type="assignment",
                agreed_price=0.0,
                status=request.status or "Pending_CRM_Sync",
                payment_status=request.payment_status or "pending",
                deadline=request.deadline or now.date(),
                revised_deadline=request.revised_deadline,
                university=None,
                degree=None,
                is_instalment=False,
                urgency_level="normal",
                created_at=now,
                updated_at=now,
            )

        return OrderResponse(**result["data"])
    
    async def add_order_comment(self, request: OrderAddCommentRequest) -> dict:
        """Add a comment/note to an order.

        Same demo-safe fallback as `create_order`/`update_order` -- a note
        logged against a ``TEMP-`` fallback order has no real CRM record to
        write to anyway.
        """
        try:
            return await self._make_request(
                "POST",
                f"orders/{request.order_id}/comments",
                data=request.dict(exclude={"order_id"})
            )
        except Exception as e:
            logger.warning(
                f"CRM unavailable while adding order comment ({e}); "
                f"comment recorded locally only for order={request.order_id}"
            )
            local = await LocalCrmOrder.find_one(
                LocalCrmOrder.id == request.order_id, LocalCrmOrder.tenant_id == request.tenant_id
            )
            if local:
                local.comments.append(request.comment)
                await local.save()
            return {"success": True, "local_fallback": True, "order_id": request.order_id}
    
    def _local_order_response(self, local: LocalCrmOrder) -> OrderResponse:
        return OrderResponse(
            order_id=str(local.id),
            client_id=local.client_id,
            conversation_id=local.conversation_id,
            task_name=local.task_name,
            task_type=local.task_type,
            agreed_price=local.agreed_price,
            status=local.status,
            payment_status=local.payment_status,
            deadline=local.deadline,
            revised_deadline=local.revised_deadline,
            attributes=local.attributes,
            university=legacy_field(local.attributes, "university"),
            degree=legacy_field(local.attributes, "degree"),
            is_instalment=local.is_instalment,
            urgency_level=local.urgency_level,
            created_at=local.created_at,
            updated_at=local.updated_at,
        )

    async def get_order(self, order_id: str, tenant_id: str) -> Optional[OrderResponse]:
        """Get order details. Falls back to a locally-created order
        (`create_order`'s own fallback above) when the real CRM is
        unreachable or doesn't recognise this id -- covers both a
        ``TEMP-``-era id and this service's own local order id."""
        try:
            result = await self._make_request(
                "GET",
                f"orders/{order_id}",
                params={"tenant_id": tenant_id}
            )

            if result.get("success") and result.get("data"):
                return OrderResponse(**result["data"])

        except Exception as e:
            logger.warning(f"CRM unavailable getting order (falling back to local): {e}")

        local = await LocalCrmOrder.find_one(
            LocalCrmOrder.id == order_id, LocalCrmOrder.tenant_id == tenant_id
        )
        return self._local_order_response(local) if local else None

    async def list_orders(self, client_id: str, tenant_id: str, status: Optional[str] = None, active_only: bool = True) -> OrderListResponse:
        """List orders for a client. Falls back to locally-created orders
        (`create_order`'s own fallback above) when the real CRM is
        unreachable -- without this, a client whose order was only ever
        created locally could never have it found again by support-mode
        order lookup (`order_identifier.py` on the Bot Engine side) on a
        later message or conversation.
        """
        params = {
            "client_id": client_id,
            "tenant_id": tenant_id,
            "active_only": str(active_only).lower()
        }

        if status:
            params["status"] = status

        try:
            result = await self._make_request("GET", "orders/list", params=params)

            if not result.get("success"):
                raise ValueError(result.get("message", "Failed to list orders"))

            return OrderListResponse(**result["data"])
        except Exception as e:
            logger.warning(f"CRM unavailable listing orders (falling back to local): {e}")

        locals_ = await LocalCrmOrder.find(
            LocalCrmOrder.tenant_id == tenant_id, LocalCrmOrder.client_id == client_id
        ).sort(-LocalCrmOrder.created_at).to_list()

        if status:
            locals_ = [o for o in locals_ if o.status == status]
        elif active_only:
            locals_ = [o for o in locals_ if o.is_active_status()]

        orders = [self._local_order_response(o) for o in locals_]
        return OrderListResponse(
            orders=orders,
            total_count=len(orders),
            active_count=sum(1 for o in locals_ if o.is_active_status()),
        )
    
    # ========================================================================
    # Lead Operations
    # ========================================================================
    
    async def update_lead_status(self, request: LeadUpdateStatusRequest) -> dict:
        """Update lead status."""
        result = await self._make_request(
            "PUT",
            f"leads/{request.client_id}/status",
            data=request.dict(exclude={"client_id"})
        )
        
        logger.info(
            f"Updated lead status: client_id={request.client_id}, "
            f"status={request.lead_status}"
        )
        
        return result
    
    async def add_lead_comment(self, request: LeadAddCommentRequest) -> dict:
        """Add a comment to a lead."""
        result = await self._make_request(
            "POST",
            f"leads/{request.client_id}/comments",
            data=request.dict(exclude={"client_id"})
        )
        
        return result
    
    # ========================================================================
    # Feedback Operations
    # ========================================================================
    
    async def log_feedback(self, request: FeedbackLogRequest) -> FeedbackResponse:
        """Log feedback against an order and move it to the ``Feedback`` status.

        SUPPORT_BOT_IMPLEMENTATION.md §7.3/§7.4: a feedback record and the
        order's status change are one action from the client's point of
        view, so this does both instead of leaving the status change to a
        caller that historically never made it. Same demo-safe local
        fallback as `create_order`/`update_order` when the external CRM is
        unreachable.
        """
        try:
            result = await self._make_request(
                "POST",
                f"orders/{request.order_id}/feedback",
                data=request.dict(exclude={"order_id"})
            )

            if not result.get("success"):
                raise ValueError(result.get("message", "Failed to log feedback"))

            feedback = FeedbackResponse(**result["data"])
        except Exception as e:
            logger.warning(
                f"CRM unavailable logging feedback ({e}); recording locally for order={request.order_id}"
            )
            now = datetime.utcnow()
            local = await LocalCrmOrder.find_one(
                LocalCrmOrder.id == request.order_id, LocalCrmOrder.tenant_id == request.tenant_id
            )
            if local:
                local.comments.append(f"[FEEDBACK:{request.feedback_type}] {request.feedback_text}")
                if request.revised_deadline:
                    local.revised_deadline = request.revised_deadline
                await local.save()
            feedback = FeedbackResponse(
                feedback_id=f"LOCAL-{request.order_id}-{int(now.timestamp())}",
                order_id=request.order_id,
                feedback_text=request.feedback_text,
                feedback_type=request.feedback_type,
                revised_deadline=request.revised_deadline,
                status="Feedback",
                created_at=now,
            )

        logger.info(
            f"Logged feedback: order_id={request.order_id}, "
            f"type={request.feedback_type}"
        )

        # §7.4 — move the order itself into the Feedback status. Best-effort:
        # a failure here must not undo the feedback record that already
        # succeeded above.
        try:
            await self.update_order(OrderUpdateRequest(
                order_id=request.order_id,
                tenant_id=request.tenant_id,
                status="Feedback",
                revised_deadline=request.revised_deadline,
            ))
        except Exception as e:
            logger.warning(f"Feedback logged but order status update to 'Feedback' failed: {e}")

        return feedback
    
    # ========================================================================
    # Credentials Operations
    # ========================================================================
    
    async def get_credentials(self, client_id: str, tenant_id: str) -> CredentialsResponse:
        """Get client credentials for portal access with 30-sec retry loop."""
        import asyncio
        
        max_attempts = 5
        for attempt in range(max_attempts):
            try:
                result = await self._make_request(
                    "GET",
                    f"clients/{client_id}/credentials",
                    params={"tenant_id": tenant_id}
                )
                
                if result.get("success") and result.get("data"):
                    # Assuming data contains username/password or similar fields
                    data = result["data"]
                    if data.get("username") and data.get("password"):
                        return CredentialsResponse(**data)
            except Exception as e:
                logger.warning(f"Failed to fetch credentials on attempt {attempt+1}: {e}")
                
            if attempt < max_attempts - 1:
                logger.info(f"Credentials not ready for {client_id}. Retrying in 30 seconds...")
                await asyncio.sleep(30)
                
        # If we exit the loop, we failed to get them
        logger.error(f"Failed to fetch credentials for {client_id} after {max_attempts} attempts. Escalating.")
        
        # Trigger escalation
        from src.schemas.crm_bridge import TeamNotificationRequest
        try:
            await self.send_team_notification(TeamNotificationRequest(
                tenant_id=tenant_id,
                notification_type="escalation",
                client_id=client_id,
                title="CREDENTIAL FETCH FAILED",
                message=f"Failed to fetch or generate credentials for client {client_id} after {max_attempts} attempts.",
                priority="urgent"
            ))
        except Exception as e:
            logger.error(f"Failed to send escalation notification for credentials: {e}")
            
        raise ValueError("Failed to get credentials after 5 attempts.")
    
    # ========================================================================
    # Recurring Service Operations
    # ========================================================================
    
    async def get_recurring_schedule(self, client_id: str, tenant_id: str) -> RecurringServiceScheduleResponse:
        """Get recurring service schedule for a client."""
        result = await self._make_request(
            "GET",
            f"clients/{client_id}/recurring-schedule",
            params={"tenant_id": tenant_id}
        )
        
        if not result.get("success"):
            raise ValueError(result.get("message", "Failed to get recurring schedule"))
        
        return RecurringServiceScheduleResponse(**result["data"])
        
    async def write_instalment_schedule(self, request: 'WriteInstalmentScheduleRequest') -> dict:
        """Write an instalment schedule to CRM."""
        result = await self._make_request(
            "POST",
            f"orders/{request.order_id or 'new'}/instalments",
            data=request.dict()
        )
        
        if not result.get("success"):
            logger.error(f"Failed to write instalment schedule to CRM: {result.get('message')}")
            # Do not raise exception here, as local schedule is already generated.
            return {"success": False, "message": result.get("message")}
            
        return result

    async def read_instalment_schedule(self, order_id: str, tenant_id: str) -> dict:
        """Read the full instalment schedule for an order (TRD §4.6.2)."""
        result = await self._make_request(
            "GET",
            f"orders/{order_id}/instalments",
            params={"tenant_id": tenant_id},
        )
        if not result.get("success"):
            raise ValueError(result.get("message", "Failed to read instalment schedule"))
        return result.get("data", {})

    async def update_instalment_status(
        self,
        order_id: str,
        instalment_number: int,
        new_status: str,
        tenant_id: str,
        paid_at: Optional[str] = None,
    ) -> dict:
        """Update a single instalment's status (Paid / Overdue) — TRD §4.6.2."""
        payload = {
            "tenant_id": tenant_id,
            "status": new_status,
        }
        if paid_at:
            payload["paid_at"] = paid_at
        result = await self._make_request(
            "PATCH",
            f"orders/{order_id}/instalments/{instalment_number}",
            data=payload,
        )
        if not result.get("success"):
            raise ValueError(result.get("message", "Failed to update instalment status"))
        return result.get("data", {})

    async def get_next_due_assignment(self, client_id: str, tenant_id: str) -> dict:
        """Return the client's next due assignment — TRD §4.6.2 (schedule/next).

        This is used by the sales bot for recurring-client instant quoting.
        """
        result = await self._make_request(
            "GET",
            f"clients/{client_id}/schedule/next",
            params={"tenant_id": tenant_id},
        )
        if not result.get("success"):
            raise ValueError(result.get("message", "Failed to get next due assignment"))
        return result.get("data", {})
    
    # ========================================================================
    # Notification Operations
    # ========================================================================
    
    async def send_team_notification(self, request: TeamNotificationRequest) -> TeamNotificationResponse:
        """Send a notification to the team."""
        result = await self._make_request(
            "POST",
            "notifications/team",
            data=request.dict()
        )
        
        if not result.get("success"):
            raise ValueError(result.get("message", "Failed to send notification"))
        
        logger.info(
            f"Sent team notification: type={request.notification_type}, "
            f"client_id={request.client_id}"
        )
        
        return TeamNotificationResponse(**result["data"])
    
    # ========================================================================
    # Support-Specific Operations
    # ========================================================================
    
    async def get_order_deadline(self, order_id: str, tenant_id: str) -> OrderDeadlineResponse:
        """Get order deadline information."""
        result = await self._make_request(
            "GET",
            f"orders/{order_id}/deadline",
            params={"tenant_id": tenant_id}
        )
        
        if not result.get("success"):
            raise ValueError(result.get("message", "Failed to get order deadline"))
        
        return OrderDeadlineResponse(**result["data"])
    
    async def get_order_grades(self, order_id: str, tenant_id: str) -> OrderGradesResponse:
        """Get order grades/results."""
        result = await self._make_request(
            "GET",
            f"orders/{order_id}/grades",
            params={"tenant_id": tenant_id}
        )
        
        if not result.get("success"):
            raise ValueError(result.get("message", "Failed to get order grades"))
        
        return OrderGradesResponse(**result["data"])
    
    async def get_order_submission(self, order_id: str, tenant_id: str) -> OrderSubmissionResponse:
        """Check order submission status."""
        result = await self._make_request(
            "GET",
            f"orders/{order_id}/submission",
            params={"tenant_id": tenant_id}
        )
        
        if not result.get("success"):
            raise ValueError(result.get("message", "Failed to get submission status"))
        
        return OrderSubmissionResponse(**result["data"])
    
    # ========================================================================
    # Priority Marking
    # ========================================================================
    
    async def mark_priority(self, request: MarkPriorityRequest) -> MarkPriorityResponse:
        """Mark an order as priority."""
        result = await self._make_request(
            "POST",
            f"orders/{request.order_id}/priority",
            data=request.dict(exclude={"order_id"})
        )
        
        if not result.get("success"):
            raise ValueError(result.get("message", "Failed to mark as priority"))
        
        logger.warning(
            f"Marked order as priority: order_id={request.order_id}, "
            f"level={request.priority_level}, reason={request.reason}"
        )
        
        return MarkPriorityResponse(**result["data"])
    
    # ========================================================================
    # Client Tagging
    # ========================================================================
    
    async def tag_client_to_product(
        self,
        client_id: str,
        product_code: str,
        tenant_id: str,
        metadata: Optional[dict] = None
    ) -> dict:
        """
        Tag client to a specific product/module for marketing and analytics.
        
        Used to track client interest in specific products (e.g., Leicester modules,
        DBA thesis, MBA dissertation) for targeted follow-ups and reporting.
        
        Args:
            client_id: Client identifier
            product_code: Product/module code (e.g., "MN3509", "DBA_THESIS")
            tenant_id: Tenant identifier
            metadata: Additional metadata (conversation_id, negotiation_stage, etc.)
            
        Returns:
            dict: Success status and tag information
        """
        data = {
            "client_id": client_id,
            "product_code": product_code,
            "tenant_id": tenant_id,
            "tagged_at": datetime.utcnow().isoformat(),
            "metadata": metadata or {}
        }
        
        try:
            result = await self._make_request(
                "POST",
                f"clients/{client_id}/tags",
                data=data
            )
            
            logger.info(
                f"Tagged client to product: client_id={client_id}, "
                f"product={product_code}"
            )
            
            return result
            
        except Exception as e:
            logger.error(
                f"Failed to tag client {client_id} to product {product_code}: {e}",
                exc_info=True
            )
            # Don't raise - tagging failure should not break main flow
            return {"success": False, "error": str(e)}
    
    async def get_client_tags(self, client_id: str, tenant_id: str) -> dict:
        """
        Get all product tags for a client.
        
        Args:
            client_id: Client identifier
            tenant_id: Tenant identifier
            
        Returns:
            dict: List of product tags with timestamps
        """
        try:
            result = await self._make_request(
                "GET",
                f"clients/{client_id}/tags",
                params={"tenant_id": tenant_id}
            )
            
            return result
            
        except Exception as e:
            logger.error(f"Failed to get client tags: {e}")
            return {"success": False, "tags": []}
