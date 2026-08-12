# MIGRATION STATUS: Partially migrated
# Some complex queries remain and need manual conversion:
# - func.count/sum/max/min → MongoDB aggregation pipeline
# - JOINs → MongoDB $lookup in aggregation
# - GROUP BY → MongoDB $group in aggregation
# - Complex WHERE → MongoDB query operators
# See MongoDB aggregation docs: https://docs.mongodb.com/manual/aggregation/

# TODO: Complex query migration needed - contains JOINs/aggregations
"""
Automation Schemas

Request/response schemas for automated follow-up sequences.
"""

from datetime import datetime
from typing import Dict, List, Optional

from pydantic import BaseModel, Field, field_validator

class AutomationStepSchema(BaseModel):
    """Schema for an automation step."""
    step_number: int = Field(..., ge=1, description="Step number in sequence")
    delay_hours: int = Field(..., ge=0, description="Hours to wait before executing")
    message_template: str = Field(..., min_length=1, description="Message template with placeholders")
    crm_action: Optional[str] = Field(None, description="CRM action: update_lead_status, add_comment, etc.")
    crm_action_data: Optional[Dict] = Field(None, description="Data for CRM action")
    additional_action: Optional[str] = Field(None, description="Additional action: notify_team, escalate_senior")
    additional_action_data: Optional[Dict] = Field(None, description="Data for additional action")
    is_final_step: bool = Field(default=False, description="Is this the final step")
    escalate_if_no_response: bool = Field(default=False, description="Escalate if client doesn't respond")
    notes: Optional[str] = None

class AutomationSequenceCreate(BaseModel):
    """Request to create an automation sequence."""
    tenant_id: str = Field(..., description="Tenant/Product ID")
    bot_id: Optional[str] = Field(None, description="Bot ID (overridden from verified query param)")
    name: str = Field(..., min_length=1, max_length=255, description="Sequence name")
    trigger_event: str = Field(..., description="Trigger event type")
    client_type: str = Field(default="all", description="Client type: new, recurring, all")
    description: Optional[str] = Field(None, description="Sequence description")
    priority: int = Field(default=10, ge=1, le=100, description="Priority (lower = higher)")
    steps: List[AutomationStepSchema] = Field(..., min_items=1, description="Sequence steps")
    
    @field_validator('trigger_event')
    @classmethod
    def validate_trigger(cls, v):
        # BRD F9's six defined sales-flow trigger events (H7), plus two more
        # that Engine Room's own Celery tasks actually fire
        # (`engine_room_tasks.py`'s proactive-sales and support-milestone
        # jobs) -- excluding these previously made it impossible to ever
        # create a sequence an admin could configure for them, since this
        # validator rejected anything outside the BRD F9 six.
        # `support_milestone_*` is templated per-milestone at trigger time
        # (first_week/two_weeks/three_weeks), so it's matched by prefix.
        fixed_triggers = {
            'mid_negotiation_silence',
            'post_quote_silence',
            'post_agreement_silence',
            'payment_link_sent_standard',
            'payment_link_sent_urgent',
            'missed_instalment',
            'proactive_sales',
        }
        if v in fixed_triggers or v.startswith('support_milestone_'):
            return v
        raise ValueError(
            f"trigger_event must be one of: {', '.join(sorted(fixed_triggers))}, "
            "or 'support_milestone_<name>'"
        )
    
    @field_validator('client_type')
    @classmethod
    def validate_client_type(cls, v):
        if v not in ['new', 'recurring', 'all']:
            raise ValueError('client_type must be one of: new, recurring, all')
        return v
    
    @field_validator('steps')
    @classmethod
    def validate_steps(cls, v):
        # Check step numbers are sequential
        step_numbers = [step.step_number for step in v]
        if step_numbers != list(range(1, len(step_numbers) + 1)):
            raise ValueError('Step numbers must be sequential starting from 1')
        return v

class AutomationSequenceUpdate(BaseModel):
    """Request to update an automation sequence."""
    name: Optional[str] = Field(None, min_length=1, max_length=255)
    description: Optional[str] = None
    client_type: Optional[str] = None
    priority: Optional[int] = Field(None, ge=1, le=100)
    is_active: Optional[bool] = None
    steps: Optional[List[AutomationStepSchema]] = None

class AutomationSequenceResponse(BaseModel):
    """Response with automation sequence details."""
    id: str
    tenant_id: str
    name: str
    trigger_event: str
    client_type: str
    is_active: bool
    priority: int
    description: Optional[str]
    steps: List[AutomationStepSchema]
    created_at: datetime
    updated_at: datetime
    
    class Config:
        from_attributes = True

class AutomationTriggerRequest(BaseModel):
    """Request to trigger an automation sequence."""
    tenant_id: str = Field(..., description="Tenant/Product ID")
    bot_id: Optional[str] = Field(None, description="Bot ID (overridden from verified query param)")
    sequence_id: Optional[str] = Field(None, description="Specific sequence to trigger")
    trigger_event: Optional[str] = Field(None, description="Trigger event (if not using sequence_id)")
    
    conversation_id: str = Field(..., description="Conversation ID")
    client_id: str = Field(..., description="Client identifier")
    order_id: Optional[str] = Field(None, description="Order ID")
    
    # Client classification
    is_recurring_client: bool = Field(default=False, description="Is recurring client")
    
    # Context data for template replacement
    context_data: Dict = Field(
        default_factory=dict,
        description="Data for template placeholders: client_name, amount, order_id, etc."
    )
    
    @field_validator('sequence_id')
    @classmethod
    def validate_identifiers(cls, v, info):
        # Either sequence_id or trigger_event must be provided
        if not v and not info.data.get('trigger_event'):
            raise ValueError('Either sequence_id or trigger_event must be provided')
        return v

class AutomationTriggerResponse(BaseModel):
    """Response after triggering an automation sequence."""
    success: bool
    message: str
    execution_id: str
    sequence_id: str
    sequence_name: str
    total_steps: int
    first_step_at: datetime
    next_step_at: Optional[datetime]

class AutomationExecutionStatusRequest(BaseModel):
    """Request to check automation execution status."""
    execution_id: Optional[str] = Field(None, description="Execution ID")
    conversation_id: Optional[str] = Field(None, description="Conversation ID")
    
    @field_validator('execution_id')
    @classmethod
    def validate_identifiers(cls, v, info):
        if not v and not info.data.get('conversation_id'):
            raise ValueError('Either execution_id or conversation_id must be provided')
        return v

class StepCompletionDetail(BaseModel):
    """Details of a completed step."""
    step: int
    completed_at: str
    message_sent: bool
    crm_updated: bool

class AutomationExecutionStatusResponse(BaseModel):
    """Response with automation execution status."""
    id: str
    sequence_id: str
    conversation_id: str
    client_id: str
    order_id: Optional[str]
    
    status: str = Field(..., description="active, completed, stopped, paused")
    current_step: int
    next_step_at: Optional[datetime]
    
    stopped_at: Optional[datetime]
    stop_reason: Optional[str]
    
    steps_completed: List[StepCompletionDetail]
    
    created_at: datetime
    updated_at: datetime
    completed_at: Optional[datetime]
    
    class Config:
        from_attributes = True

class AutomationStopRequest(BaseModel):
    """Request to stop an automation sequence."""
    execution_id: Optional[str] = Field(None, description="Execution ID")
    conversation_id: Optional[str] = Field(None, description="Conversation ID")
    reason: str = Field(..., description="Reason for stopping: client_responded, manually_stopped, error")
    
    @field_validator('reason')
    @classmethod
    def validate_reason(cls, v):
        valid_reasons = ['client_responded', 'manually_stopped', 'error', 'escalated']
        if v not in valid_reasons:
            raise ValueError(f'reason must be one of: {", ".join(valid_reasons)}')
        return v

class AutomationStopResponse(BaseModel):
    """Response after stopping an automation sequence."""
    success: bool
    message: str
    execution_id: str
    stopped_at: datetime
    stop_reason: str

class AutomationSequenceListRequest(BaseModel):
    """Request to list automation sequences."""
    tenant_id: str
    trigger_event: Optional[str] = None
    client_type: Optional[str] = None
    is_active: Optional[bool] = None

class AutomationSequenceListResponse(BaseModel):
    """Response with list of automation sequences."""
    sequences: List[AutomationSequenceResponse]
    total_count: int

class AutomationExecutionListRequest(BaseModel):
    """Request to list automation executions."""
    tenant_id: str
    status: Optional[str] = None
    conversation_id: Optional[str] = None
    client_id: Optional[str] = None
    active_only: bool = Field(default=False, description="Only return active executions")

class AutomationExecutionListResponse(BaseModel):
    """Response with list of automation executions."""
    executions: List[AutomationExecutionStatusResponse]
    total_count: int
    active_count: int

class AutomationTemplateVariables(BaseModel):
    """Available template variables for messages."""
    client_name: str = Field(..., description="Client's name")
    client_id: str = Field(..., description="Client identifier")
    order_id: Optional[str] = Field(None, description="Order ID")
    amount: Optional[float] = Field(None, description="Amount")
    due_date: Optional[str] = Field(None, description="Due date")
    task_name: Optional[str] = Field(None, description="Task name")
    payment_link: Optional[str] = Field(None, description="Payment link")
    instalment_number: Optional[int] = Field(None, description="Instalment number")
    custom_fields: Optional[Dict] = Field(default_factory=dict, description="Custom fields")
