# MIGRATION STATUS: Partially migrated
# Some complex queries remain and need manual conversion:
# - func.count/sum/max/min → MongoDB aggregation pipeline
# - JOINs → MongoDB $lookup in aggregation
# - GROUP BY → MongoDB $group in aggregation
# - Complex WHERE → MongoDB query operators
# See MongoDB aggregation docs: https://docs.mongodb.com/manual/aggregation/

# TODO: Complex query migration needed - contains JOINs/aggregations
"""
Negotiation Schemas

Request/response schemas for the 13-stage Negotiation Manager.
"""

from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, Field, field_validator

class PriceHistoryEntry(BaseModel):
    """A single price offer in the negotiation history."""
    stage: int = Field(..., description="Negotiation stage when this price was offered")
    price: float = Field(..., description="Price offered")
    timestamp: str = Field(..., description="When the price was offered (ISO format)")

class NegotiationStartRequest(BaseModel):
    """Request to start a new negotiation."""
    tenant_id: str = Field(..., description="Tenant/Product ID")
    bot_id: Optional[str] = Field(None, description="Bot ID (overridden from verified query param)")
    conversation_id: str = Field(..., description="Unique conversation ID")
    client_id: str = Field(..., description="Client identifier")
    task_name: str = Field(..., description="Task name")
    client_region: str = Field(..., description="UAE or International")
    pricing_rule_id: Optional[str] = Field(None, description="Specific pricing rule to use")
    
    is_recurring_client: bool = Field(default=False, description="Is this a recurring client")
    is_urgent: bool = Field(default=False, description="Is this an urgent order")
    client_stated_budget: Optional[float] = Field(None, description="Budget stated by client")
    
    # Module/bundle pricing
    is_module_pricing: bool = Field(default=False, description="Is this bundle pricing")
    module_tasks: Optional[List[str]] = Field(None, description="List of tasks in bundle")
    
    @field_validator('client_region')
    @classmethod
    def validate_region(cls, v):
        if v not in ['UAE', 'International']:
            raise ValueError('client_region must be either "UAE" or "International"')
        return v

class NegotiationAdvanceRequest(BaseModel):
    """Request to advance negotiation to next stage."""
    conversation_id: str = Field(..., description="Conversation ID")
    client_objection: Optional[str] = Field(None, description="Client's objection/reason for not accepting")
    new_price: Optional[float] = Field(None, description="New price to offer (if different from default)")
    client_stated_budget: Optional[float] = Field(
        None,
        description="Budget the client just stated (TRD §4.2.1 stage 11 -> 12/13). "
        "Applied to the negotiation state before computing this stage's price.",
    )

class NegotiationOfferInstalmentRequest(BaseModel):
    """Request to offer instalment plan during negotiation."""
    conversation_id: str = Field(..., description="Conversation ID")
    order_type: str = Field(..., description="Order type: dba_thesis, mba_dissertation, single_assignment")
    
    @field_validator('order_type')
    @classmethod
    def validate_order_type(cls, v):
        valid_types = ['dba_thesis', 'mba_dissertation', 'single_assignment']
        if v not in valid_types:
            raise ValueError(f'order_type must be one of: {", ".join(valid_types)}')
        return v

class NegotiationCompleteRequest(BaseModel):
    """Request to complete negotiation."""
    conversation_id: str = Field(..., description="Conversation ID")
    result: str = Field(..., description="Result: agreed, rejected, escalated")
    agreed_price: Optional[float] = Field(None, description="Final agreed price")
    
    @field_validator('result')
    @classmethod
    def validate_result(cls, v):
        valid_results = ['agreed', 'rejected', 'escalated', 'expired']
        if v not in valid_results:
            raise ValueError(f'result must be one of: {", ".join(valid_results)}')
        return v

class NegotiationResetRequest(BaseModel):
    """Request to reset negotiation to initial state."""
    conversation_id: str = Field(..., description="Conversation ID")

class NegotiationStartResponse(BaseModel):
    """Response after starting a new negotiation."""
    success: bool = Field(..., description="Whether negotiation was started successfully")
    negotiation_id: str = Field(..., description="Unique negotiation ID")
    conversation_id: str = Field(..., description="Conversation ID")
    initial_price: float = Field(..., description="Initial price offered")
    recommendation: str = Field(..., description="Recommended message/action for bot")
    stage: int = Field(..., description="Current negotiation stage")

class NegotiationStateResponse(BaseModel):
    """Response with current negotiation state."""
    id: str
    tenant_id: str
    conversation_id: str
    client_id: str
    
    # Current stage
    current_stage: int = Field(..., description="Current negotiation stage (1-13)")
    max_stage: int = Field(..., description="Maximum stages allowed")
    can_advance: bool = Field(..., description="Whether negotiation can advance")
    
    # Pricing
    task_name: str
    client_region: str
    initial_price: float
    current_price: float
    break_even_price: float
    agreed_price: Optional[float]
    
    # Price history
    price_history: List[PriceHistoryEntry] = Field(default_factory=list)
    
    # Discount tracking
    last_discount_offered: Optional[float]
    discount_valid_until: Optional[datetime]
    discount_is_valid: bool = Field(..., description="Whether current discount is still valid")
    
    # Client info
    client_stated_budget: Optional[float]
    is_urgent: bool
    is_recurring_client: bool
    
    # Instalment
    instalment_offered: bool
    instalment_stage: Optional[int]
    
    # Status
    status: str = Field(..., description="active, completed, abandoned, escalated")
    negotiation_result: Optional[str]
    
    # Flags
    is_at_break_even: bool = Field(..., description="Whether current price is at break-even")
    has_university_exception: bool
    is_module_pricing: bool
    
    # Timestamps
    created_at: datetime
    updated_at: datetime
    completed_at: Optional[datetime]
    
    class Config:
        from_attributes = True

class NegotiationAdvanceResponse(BaseModel):
    """Response after advancing negotiation stage."""
    success: bool
    message: str
    new_stage: int
    new_price: float
    discount_applied: Optional[float]
    discount_valid_until: Optional[datetime]
    recommendation: str = Field(..., description="Recommended action/message for bot")
    can_offer_instalment: bool
    is_at_break_even: bool

class NegotiationRecommendation(BaseModel):
    """Negotiation recommendation for AI to use."""
    stage: int
    action: str = Field(..., description="Action to take: offer_discount, emphasize_value, offer_instalment, accept")
    message_template: str = Field(..., description="Suggested message template")
    price_to_offer: Optional[float]
    discount_percentage: Optional[float]
    validity_hours: Optional[int]
    instalment_available: bool
    notes: Optional[str]

class NegotiationStageConfig(BaseModel):
    """Configuration for a negotiation stage."""
    stage_number: int
    stage_name: str
    default_action: str
    can_offer_discount: bool
    can_offer_instalment: bool
    discount_percentage: Optional[float]
    message_focus: str = Field(..., description="What to focus on: value, urgency, discount, instalment")
    escalate_if_rejected: bool

class NegotiationConfigResponse(BaseModel):
    """Response with negotiation configuration."""
    total_stages: int
    stages: List[NegotiationStageConfig]
    discount_validity_hours: int
    break_even_enforcement: bool
    instalment_offer_stage: int
