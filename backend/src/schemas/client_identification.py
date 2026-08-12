"""
Client Identification Schemas
"""

from typing import Optional, List, Dict, Any
from pydantic import BaseModel, Field

class ClientIdentificationRequest(BaseModel):
    """Request to identify a client."""
    phone_number: Optional[str] = Field(None, description="Client's phone number")
    session_id: Optional[str] = Field(None, description="CRM/app session ID")
    order_id: Optional[str] = Field(None, description="Order ID fallback")
    product_id: Optional[str] = Field(None, description="Product scope")

class NextDueAssignment(BaseModel):
    """Next due assignment details."""
    assignment_id: Optional[str] = None
    name: Optional[str] = None
    module: Optional[str] = None
    deadline: Optional[str] = None
    word_count: Optional[int] = None
    status: Optional[str] = None

class ClientContextResponse(BaseModel):
    """Client context response."""
    client_id: Optional[str] = None
    phone_number: Optional[str] = None
    email: Optional[str] = None
    name: Optional[str] = None
    is_recurring: bool = False
    total_orders: int = 0
    active_orders: int = 0
    university: Optional[str] = None
    degree_programme: Optional[str] = None
    module_schedule: List[Dict[str, Any]] = []
    next_due_assignment: Optional[Dict[str, Any]] = None
    product_id: Optional[str] = None
    identification_method: Optional[str] = None

class TagClientRequest(BaseModel):
    """Request to tag client to university + degree."""
    client_id: str
    university: str
    degree_programme: str
    product_id: Optional[str] = None

class TagClientResponse(BaseModel):
    """Response for tag client operation."""
    success: bool
    message: str
