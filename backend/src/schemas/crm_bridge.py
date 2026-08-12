"""
CRM Bridge Schemas

Request/response schemas for CodeIgniter 3.1 CRM operations.
Standard JSON format for all CRM interactions.
"""

from datetime import date, datetime
from typing import List, Optional, Dict, Any

from pydantic import BaseModel, Field, field_validator

# ============================================================================
# Client Operations
# ============================================================================

class ClientFindRequest(BaseModel):
    """Request to find a client by phone number."""
    phone_number: str = Field(..., description="Client phone number")
    tenant_id: str = Field(..., description="Tenant/Product ID")

class ClientCreateRequest(BaseModel):
    """Request to create a new client profile."""
    tenant_id: str = Field(..., description="Tenant/Product ID")
    bot_id: Optional[str] = Field(None, description="Bot ID (overridden from verified query param)")
    phone_number: str = Field(..., description="Client phone number")
    full_name: str = Field(..., min_length=1, description="Client full name")
    email: Optional[str] = Field(None, description="Client email")
    nationality: Optional[str] = Field(None, description="Client nationality")
    attributes: dict[str, str] = Field(
        default_factory=dict,
        description=(
            "Client details specific to your business — e.g. {'vehicle': 'Corolla'} or "
            "{'plan': 'Premium'}. Replaces the fixed university/degree fields."
        ),
    )
    university: Optional[str] = Field(
        None, description="DEPRECATED — send attributes['university'] instead. Still accepted and mirrored."
    )
    degree: Optional[str] = Field(
        None, description="DEPRECATED — send attributes['degree'] instead. Still accepted and mirrored."
    )
    category: Optional[str] = Field(None, description="Free-text client category")

class ClientSummary(BaseModel):
    """One row of the client roster returned by GET /crm/clients."""
    client_id: str
    name: str
    phone: str
    active_order_count: int
    last_order_at: Optional[datetime] = None

class ClientListResponse(BaseModel):
    """Response listing clients for a bot/tenant (SUPPORT_BOT_IMPLEMENTATION.md §12.3)."""
    clients: List[ClientSummary]

class ClientUpdateRequest(BaseModel):
    """Request to update client profile."""
    client_id: str = Field(..., description="Client ID")
    tenant_id: str = Field(..., description="Tenant/Product ID")
    full_name: Optional[str] = None
    email: Optional[str] = None
    nationality: Optional[str] = None
    attributes: Optional[dict[str, str]] = Field(
        None, description="Replaces the whole map when set — send the full set, not a patch."
    )
    university: Optional[str] = None
    degree: Optional[str] = None
    category: Optional[str] = None

class ClientResponse(BaseModel):
    """Response with client details."""
    client_id: str
    phone_number: str
    full_name: str
    email: Optional[str]
    nationality: Optional[str]
    attributes: dict[str, str] = Field(default_factory=dict)
    # Mirrored out of `attributes` for callers that predate it.
    university: Optional[str] = None
    degree: Optional[str] = None
    category: Optional[str]
    is_recurring: bool = Field(..., description="Whether client has previous orders")
    total_orders: int
    created_at: datetime

# ============================================================================
# Order Operations
# ============================================================================

class OrderCreateRequest(BaseModel):
    """Request to create a new order in CRM."""
    tenant_id: str = Field(..., description="Tenant/Product ID")
    bot_id: Optional[str] = Field(None, description="Bot ID (overridden from verified query param)")
    client_id: str = Field(..., description="Client ID")
    conversation_id: str = Field(..., description="Conversation ID for tracking")
    
    task_name: str = Field(..., description="Task/service name")
    task_type: str = Field(..., description="Type: assignment, thesis, dissertation, support")
    
    agreed_price: float = Field(..., gt=0, description="Final agreed price")
    payment_status: str = Field(default="pending", description="Payment status")
    
    deadline: date = Field(..., description="Delivery deadline")
    attributes: dict[str, str] = Field(
        default_factory=dict,
        description="Order details specific to your business. Replaces the fixed university/degree fields.",
    )
    university: Optional[str] = Field(None, description="DEPRECATED — use attributes['university'].")
    degree: Optional[str] = Field(None, description="DEPRECATED — use attributes['degree'].")

    # Instalment info
    is_instalment: bool = Field(default=False)
    instalment_plan_id: Optional[str] = None
    
    # Additional details
    special_instructions: Optional[str] = None
    urgency_level: str = Field(default="normal", description="normal, urgent, very_urgent")

class OrderUpdateRequest(BaseModel):
    """Request to update order status."""
    order_id: str = Field(..., description="CRM Order ID")
    tenant_id: str = Field(..., description="Tenant/Product ID")
    
    status: Optional[str] = Field(None, description="New status")
    payment_status: Optional[str] = None
    deadline: Optional[date] = None
    revised_deadline: Optional[date] = None
    special_instructions: Optional[str] = None

class OrderAddCommentRequest(BaseModel):
    """Request to add a comment/note to an order."""
    order_id: str = Field(..., description="Order ID")
    tenant_id: str = Field(..., description="Tenant/Product ID")
    comment: str = Field(..., min_length=1, description="Comment text")
    comment_type: str = Field(default="note", description="note, feedback, revision, escalation")
    added_by: str = Field(default="bot", description="Who added the comment")

class OrderResponse(BaseModel):
    """Response with order details."""
    order_id: str
    client_id: str
    conversation_id: Optional[str]
    
    task_name: str
    task_type: str
    agreed_price: float
    
    status: str
    payment_status: str
    
    deadline: date
    revised_deadline: Optional[date]

    attributes: dict[str, str] = Field(default_factory=dict)
    # Mirrored out of `attributes` for callers that predate it.
    university: Optional[str] = None
    degree: Optional[str] = None

    is_instalment: bool
    urgency_level: str
    
    created_at: datetime
    updated_at: datetime

class OrderListRequest(BaseModel):
    """Request to list orders for a client."""
    client_id: str = Field(..., description="Client ID")
    tenant_id: str = Field(..., description="Tenant/Product ID")
    status: Optional[str] = Field(None, description="Filter by status")
    active_only: bool = Field(default=True, description="Only active orders")

class OrderListResponse(BaseModel):
    """Response with list of orders."""
    orders: List[OrderResponse]
    total_count: int
    active_count: int

# ============================================================================
# Lead Operations
# ============================================================================

class LeadUpdateStatusRequest(BaseModel):
    """Request to update lead status."""
    client_id: str = Field(..., description="Client ID")
    tenant_id: str = Field(..., description="Tenant/Product ID")
    conversation_id: Optional[str] = None
    lead_status: str = Field(..., description="New lead status")
    notes: Optional[str] = Field(None, description="Status change notes")

class LeadAddCommentRequest(BaseModel):
    """Request to add a comment to a lead."""
    client_id: str = Field(..., description="Client ID")
    tenant_id: str = Field(..., description="Tenant/Product ID")
    comment: str = Field(..., min_length=1, description="Comment text")
    comment_type: str = Field(default="note", description="note, followup, escalation")

# ============================================================================
# Feedback Operations
# ============================================================================

class FeedbackLogRequest(BaseModel):
    """Request to log feedback against an order."""
    order_id: str = Field(..., description="Order ID")
    tenant_id: str = Field(..., description="Tenant/Product ID")
    feedback_text: str = Field(..., min_length=1, description="Client feedback")
    feedback_type: str = Field(default="revision", description="revision, complaint, question")
    revised_deadline: Optional[date] = Field(None, description="New deadline after revision")

class FeedbackResponse(BaseModel):
    """Response with feedback details."""
    feedback_id: str
    order_id: str
    feedback_text: str
    feedback_type: str
    revised_deadline: Optional[date]
    status: str
    created_at: datetime

# ============================================================================
# Credentials Operations
# ============================================================================

class CredentialsRequest(BaseModel):
    """Request to get client credentials."""
    client_id: str = Field(..., description="Client ID")
    tenant_id: str = Field(..., description="Tenant/Product ID")

class CredentialsResponse(BaseModel):
    """Response with client credentials."""
    client_id: str
    username: str
    password: str
    portal_url: str

# ============================================================================
# Recurring Service Operations
# ============================================================================

class RecurringServiceScheduleRequest(BaseModel):
    """Request to get recurring service schedule."""
    client_id: str = Field(..., description="Client ID")
    tenant_id: str = Field(..., description="Tenant/Product ID")

class RecurringServiceItem(BaseModel):
    """A recurring service item."""
    service_id: str
    task_name: str
    due_date: date
    status: str
    price: float

class RecurringServiceScheduleResponse(BaseModel):
    """Response with recurring service schedule."""
    client_id: str
    category: str
    services: List[RecurringServiceItem]
    next_due_service: Optional[RecurringServiceItem]

class WriteInstalmentScheduleRequest(BaseModel):
    """Request to write instalment schedule to CRM."""
    tenant_id: str
    client_id: str
    order_id: Optional[str] = None
    plan_id: str
    total_amount: float
    order_type: str
    instalments: List[Dict[str, Any]]

# ============================================================================
# Notification Operations
# ============================================================================

class TeamNotificationRequest(BaseModel):
    """Request to send a notification to the team."""
    tenant_id: str = Field(..., description="Tenant/Product ID")
    notification_type: str = Field(..., description="Type: escalation, priority, feedback, unrecognised")
    order_id: Optional[str] = None
    client_id: str = Field(..., description="Client ID")
    conversation_id: Optional[str] = None
    
    title: str = Field(..., min_length=1, description="Notification title")
    message: str = Field(..., min_length=1, description="Notification message")
    priority: str = Field(default="normal", description="low, normal, high, urgent")
    
    additional_data: Optional[dict] = Field(default_factory=dict, description="Additional context data")

class TeamNotificationResponse(BaseModel):
    """Response after sending team notification."""
    success: bool
    message: str
    notification_id: str
    sent_at: datetime

# ============================================================================
# Support-Specific Operations
# ============================================================================

class OrderDeadlineRequest(BaseModel):
    """Request to get order deadline."""
    order_id: str = Field(..., description="Order ID")
    tenant_id: str = Field(..., description="Tenant/Product ID")

class OrderDeadlineResponse(BaseModel):
    """Response with order deadline information."""
    order_id: str
    original_deadline: date
    revised_deadline: Optional[date]
    current_deadline: date
    days_remaining: int
    is_overdue: bool

class OrderGradesRequest(BaseModel):
    """Request to get order grades/results."""
    order_id: str = Field(..., description="Order ID")
    tenant_id: str = Field(..., description="Tenant/Product ID")

class OrderGradesResponse(BaseModel):
    """Response with order grades/results."""
    order_id: str
    has_grades: bool
    grade: Optional[str]
    marks: Optional[str]
    result_date: Optional[date]
    notes: Optional[str]

class OrderSubmissionRequest(BaseModel):
    """Request to check order submission status."""
    order_id: str = Field(..., description="Order ID")
    tenant_id: str = Field(..., description="Tenant/Product ID")

class OrderSubmissionResponse(BaseModel):
    """Response with submission status."""
    order_id: str
    is_submitted: bool
    submission_date: Optional[date]
    submitted_by: Optional[str]
    submission_notes: Optional[str]

# ============================================================================
# Priority Marking
# ============================================================================

class MarkPriorityRequest(BaseModel):
    """Request to mark an order as priority."""
    order_id: str = Field(..., description="Order ID")
    tenant_id: str = Field(..., description="Tenant/Product ID")
    priority_level: str = Field(default="high", description="Priority level")
    reason: str = Field(..., min_length=1, description="Reason for priority marking")
    escalate_to_lead: bool = Field(default=True, description="Escalate to Team Lead")

class MarkPriorityResponse(BaseModel):
    """Response after marking as priority."""
    success: bool
    message: str
    order_id: str
    priority_level: str
    team_lead_notified: bool

# ============================================================================
# Standard Response Envelope
# ============================================================================

class CRMResponse(BaseModel):
    """Standard CRM response envelope."""
    success: bool
    message: str
    data: Optional[dict] = None
    error_code: Optional[str] = None
    timestamp: datetime = Field(default_factory=datetime.utcnow)
