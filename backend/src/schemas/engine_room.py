"""
Engine Room Common Schemas

Shared schemas and standard response formats for all Engine Room endpoints.
"""

from datetime import datetime
from typing import Any, Generic, Optional, TypeVar

from pydantic import BaseModel, Field

# Generic type for data payload
T = TypeVar('T')

class StandardResponse(BaseModel, Generic[T]):
    """Standard API response envelope for all Engine Room endpoints."""
    success: bool = Field(..., description="Whether the operation succeeded")
    message: str = Field(..., description="Human-readable message")
    data: Optional[T] = Field(None, description="Response data payload")
    error_code: Optional[str] = Field(None, description="Error code if failed")
    timestamp: datetime = Field(default_factory=datetime.utcnow, description="Response timestamp")

class ErrorDetail(BaseModel):
    """Detailed error information."""
    field: Optional[str] = Field(None, description="Field that caused the error")
    message: str = Field(..., description="Error message")
    code: str = Field(..., description="Error code")

class ValidationErrorResponse(BaseModel):
    """Response for validation errors."""
    success: bool = Field(default=False)
    message: str = Field(default="Validation error")
    errors: list[ErrorDetail] = Field(..., description="List of validation errors")
    timestamp: datetime = Field(default_factory=datetime.utcnow)

class HealthCheckResponse(BaseModel):
    """Health check response for Engine Room services."""
    status: str = Field(..., description="healthy, degraded, unhealthy")
    version: str = Field(..., description="Engine Room version")
    services: dict[str, str] = Field(..., description="Status of individual services")
    timestamp: datetime = Field(default_factory=datetime.utcnow)

class PaginationParams(BaseModel):
    """Common pagination parameters."""
    page: int = Field(default=1, ge=1, description="Page number")
    page_size: int = Field(default=20, ge=1, le=100, description="Items per page")
    sort_by: Optional[str] = Field(None, description="Field to sort by")
    sort_order: str = Field(default="desc", description="Sort order: asc or desc")

class PaginatedResponse(BaseModel, Generic[T]):
    """Paginated response wrapper."""
    items: list[T] = Field(..., description="List of items")
    total_count: int = Field(..., description="Total number of items")
    page: int = Field(..., description="Current page number")
    page_size: int = Field(..., description="Items per page")
    total_pages: int = Field(..., description="Total number of pages")
    has_next: bool = Field(..., description="Whether there is a next page")
    has_previous: bool = Field(..., description="Whether there is a previous page")

class BulkOperationRequest(BaseModel):
    """Request for bulk operations."""
    tenant_id: str = Field(..., description="Tenant/Product ID")
    operation: str = Field(..., description="Operation to perform")
    ids: list[str] = Field(..., min_items=1, max_items=100, description="IDs to operate on")
    parameters: Optional[dict] = Field(None, description="Additional operation parameters")

class BulkOperationResponse(BaseModel):
    """Response for bulk operations."""
    success: bool
    total_requested: int = Field(..., description="Total items requested")
    successful: int = Field(..., description="Successfully processed")
    failed: int = Field(..., description="Failed to process")
    errors: list[dict] = Field(default_factory=list, description="Error details for failures")
    timestamp: datetime = Field(default_factory=datetime.utcnow)

class TenantContext(BaseModel):
    """Tenant context for multi-tenancy."""
    tenant_id: str = Field(..., description="Tenant/Product ID")
    tenant_name: Optional[str] = Field(None, description="Tenant name")
    tenant_plan: Optional[str] = Field(None, description="Subscription plan")

class ConversationContext(BaseModel):
    """Conversation context information."""
    conversation_id: str = Field(..., description="Unique conversation ID")
    client_id: str = Field(..., description="Client identifier")
    client_name: Optional[str] = Field(None, description="Client name")
    channel: Optional[str] = Field(None, description="Communication channel")
    language: Optional[str] = Field(None, description="Conversation language")

class OrderContext(BaseModel):
    """Order context information."""
    order_id: Optional[str] = Field(None, description="CRM Order ID")
    task_name: Optional[str] = Field(None, description="Task/service name")
    agreed_price: Optional[float] = Field(None, description="Agreed price")
    status: Optional[str] = Field(None, description="Order status")

# ============================================================================
# Standard Error Codes
# ============================================================================

class ErrorCodes:
    """Standard error codes for Engine Room API."""
    
    # General errors (1000-1099)
    INTERNAL_ERROR = "ERR_1000"
    INVALID_REQUEST = "ERR_1001"
    VALIDATION_ERROR = "ERR_1002"
    UNAUTHORIZED = "ERR_1003"
    FORBIDDEN = "ERR_1004"
    NOT_FOUND = "ERR_1005"
    RATE_LIMIT_EXCEEDED = "ERR_1006"
    
    # Pricing errors (1100-1199)
    PRICING_NOT_FOUND = "ERR_1100"
    PRICING_UPLOAD_FAILED = "ERR_1101"
    PRICING_EXCEL_INVALID = "ERR_1102"
    PRICING_CALCULATION_FAILED = "ERR_1103"
    
    # Negotiation errors (1200-1299)
    NEGOTIATION_NOT_FOUND = "ERR_1200"
    NEGOTIATION_ALREADY_EXISTS = "ERR_1201"
    NEGOTIATION_CANNOT_ADVANCE = "ERR_1202"
    NEGOTIATION_AT_BREAK_EVEN = "ERR_1203"
    NEGOTIATION_DISCOUNT_EXPIRED = "ERR_1204"
    
    # Payment errors (1300-1399)
    PAYMENT_NOT_FOUND = "ERR_1300"
    PAYMENT_LINK_GENERATION_FAILED = "ERR_1301"
    PAYMENT_PROVIDER_UNAVAILABLE = "ERR_1302"
    PAYMENT_WEBHOOK_VERIFICATION_FAILED = "ERR_1303"
    PAYMENT_ALREADY_COMPLETED = "ERR_1304"
    
    # Instalment errors (1400-1499)
    INSTALMENT_PLAN_NOT_FOUND = "ERR_1400"
    INSTALMENT_INVALID_CONFIGURATION = "ERR_1401"
    INSTALMENT_SCHEDULE_INVALID = "ERR_1402"
    INSTALMENT_ALREADY_PAID = "ERR_1403"
    
    # Automation errors (1500-1599)
    AUTOMATION_SEQUENCE_NOT_FOUND = "ERR_1500"
    AUTOMATION_EXECUTION_NOT_FOUND = "ERR_1501"
    AUTOMATION_ALREADY_RUNNING = "ERR_1502"
    AUTOMATION_TRIGGER_FAILED = "ERR_1503"
    
    # CRM errors (1600-1699)
    CRM_CLIENT_NOT_FOUND = "ERR_1600"
    CRM_ORDER_NOT_FOUND = "ERR_1601"
    CRM_CONNECTION_FAILED = "ERR_1602"
    CRM_OPERATION_FAILED = "ERR_1603"

class ErrorMessages:
    """Standard error messages for Engine Room API."""
    
    PRICING_NOT_FOUND = "Pricing rule not found for the specified task"
    NEGOTIATION_NOT_FOUND = "Negotiation state not found for this conversation"
    PAYMENT_LINK_FAILED = "Failed to generate payment link after retries"
    INSTALMENT_INVALID = "Invalid instalment plan configuration"
    AUTOMATION_FAILED = "Failed to trigger automation sequence"
    CRM_UNAVAILABLE = "CRM service is currently unavailable"
