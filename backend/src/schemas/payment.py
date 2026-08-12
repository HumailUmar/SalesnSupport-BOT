"""
Payment Schemas

Request/response schemas for Stripe and Meezan Bank payment processing.
"""

from datetime import datetime
from typing import Dict, Optional

from pydantic import BaseModel, Field, field_validator

class PaymentLinkRequest(BaseModel):
    """Request to generate a payment link."""
    tenant_id: Optional[str] = Field(None, description="Tenant/Product ID (overridden from auth)")
    bot_id: Optional[str] = Field(None, description="Bot ID (overridden from verified query param)")
    conversation_id: Optional[str] = Field(None, description="Conversation ID (generated if omitted)")
    client_id: Optional[str] = Field(None, description="Client identifier (derived if omitted)")
    
    amount: float = Field(..., gt=0, description="Payment amount")
    currency: str = Field(default="AED", description="Currency code")
    
    provider: Optional[str] = Field(None, description="Preferred provider: stripe or meezan")
    
    # Order context
    order_id: Optional[str] = Field(None, description="CRM Order ID")
    negotiation_state_id: Optional[str] = Field(None, description="Negotiation state ID")
    
    # Instalment context
    is_instalment: bool = Field(default=False, description="Is this an instalment payment")
    instalment_plan_id: Optional[str] = Field(None, description="Instalment plan ID")
    instalment_number: Optional[int] = Field(None, description="Which instalment (1, 2, 3...)")
    
    # Additional metadata
    client_name: Optional[str] = Field(None, description="Client name")
    client_email: Optional[str] = Field(None, description="Client email")
    description: Optional[str] = Field(None, description="Payment description")
    
    @field_validator('provider')
    @classmethod
    def validate_provider(cls, v):
        if v and v not in ['stripe', 'meezan']:
            raise ValueError('provider must be either "stripe" or "meezan"')
        return v

class PaymentLinkResponse(BaseModel):
    """Response with generated payment link."""
    payment_id: str = Field(..., description="Internal payment ID")
    provider: str = Field(..., description="Payment provider used")
    payment_link: str = Field(..., description="Payment link URL")
    payment_link_id: str = Field(..., description="Provider's link ID")
    amount: float
    currency: str
    status: str = Field(..., description="Payment status")
    expires_at: Optional[datetime] = Field(None, description="Link expiration time")
    created_at: datetime

class PaymentStatusRequest(BaseModel):
    """Request to check payment status."""
    payment_id: Optional[str] = Field(None, description="Internal payment ID")
    payment_link_id: Optional[str] = Field(None, description="Provider's link ID")
    conversation_id: Optional[str] = Field(None, description="Conversation ID")
    
    @field_validator('payment_id')
    @classmethod
    def validate_identifiers(cls, v, info):
        # At least one identifier must be provided
        if not v and not info.data.get('payment_link_id') and not info.data.get('conversation_id'):
            raise ValueError('At least one identifier must be provided')
        return v

class PaymentStatusResponse(BaseModel):
    """Response with payment status."""
    payment_id: str
    provider: str
    amount: float
    currency: str
    status: str = Field(..., description="pending, link_generated, payment_succeeded, payment_failed, expired")
    payment_link: Optional[str]
    payment_link_id: Optional[str]
    
    # Order context
    order_id: Optional[str]
    conversation_id: str
    client_id: str
    
    # Instalment context
    is_instalment: bool
    instalment_number: Optional[int]
    
    # Status details
    failure_reason: Optional[str]
    webhook_received: bool
    
    # Timestamps
    created_at: datetime
    updated_at: datetime
    completed_at: Optional[datetime]
    expires_at: Optional[datetime]
    
    class Config:
        from_attributes = True

class PaymentReceiptResponse(BaseModel):
    """Public (no-auth) payment transcript — what the client sees on the
    post-checkout success/failed redirect page. Deliberately narrower than
    PaymentStatusResponse: no tenant_id/conversation_id/webhook internals,
    since this is served to an anonymous client via a guessable-only-by-UUID
    URL, not an authenticated console user."""
    payment_id: str
    provider: str
    status: str = Field(..., description="pending, link_generated, payment_succeeded, payment_failed, abandoned, expired")

    amount: float
    vat_amount: float
    transaction_fee_amount: float
    total_amount: float
    currency: str

    order_id: Optional[str]
    is_instalment: bool
    instalment_number: Optional[int]

    failure_reason: Optional[str]

    created_at: datetime
    completed_at: Optional[datetime]
    payment_failed_at: Optional[datetime]

    class Config:
        from_attributes = True

class PaymentReceiptResponse(BaseModel):
    """Public (no-auth) payment transcript for the post-checkout redirect pages.

    Deliberately narrower than PaymentStatusResponse — no tenant_id/client_id/
    conversation_id — since this is served to the anonymous paying client, not an
    authenticated console user. payment_id itself (a UUID) is the only credential
    guarding it, same trust model as the existing no-auth `/{payment_id}/open`
    click-tracking redirect.
    """
    payment_id: str
    provider: str
    status: str = Field(..., description="pending, link_generated, payment_succeeded, payment_failed, abandoned, expired")
    amount: float
    vat_amount: float
    transaction_fee_amount: float
    total_amount: float
    currency: str
    order_id: Optional[str]
    is_instalment: bool
    instalment_number: Optional[int]
    failure_reason: Optional[str]
    created_at: datetime
    completed_at: Optional[datetime]

    class Config:
        from_attributes = True

class StripeWebhookEvent(BaseModel):
    """Stripe webhook event payload."""
    id: str = Field(..., description="Stripe event ID")
    type: str = Field(..., description="Event type")
    data: Dict = Field(..., description="Event data")
    created: int = Field(..., description="Event creation timestamp")

class MeezanWebhookEvent(BaseModel):
    """Meezan Bank webhook event payload."""
    transaction_id: str = Field(..., description="Meezan transaction ID")
    status: str = Field(..., description="Transaction status")
    amount: float
    currency: str
    reference: str = Field(..., description="Payment reference/link ID")
    timestamp: str = Field(..., description="Transaction timestamp")
    signature: str = Field(..., description="Webhook signature")

class WebhookProcessingResponse(BaseModel):
    """Response after processing a webhook."""
    success: bool
    message: str
    payment_id: Optional[str]
    order_id: Optional[str]
    status: Optional[str]
    processed_at: datetime

class PaymentRetryRequest(BaseModel):
    """Request to retry a failed payment."""
    payment_id: str = Field(..., description="Payment ID to retry")
    new_provider: Optional[str] = Field(None, description="Try different provider")

class PaymentEscalationContext(BaseModel):
    """Context for payment escalation to human agent."""
    payment_id: str
    client_id: str
    client_name: Optional[str]
    amount: float
    currency: str
    provider: str
    failure_reason: str
    retry_count: int
    conversation_id: str
    order_id: Optional[str]
    escalated_at: datetime
