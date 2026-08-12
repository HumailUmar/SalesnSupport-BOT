"""
Pricing Schemas

Request/response schemas for the Dynamic Pricing Engine.
"""

from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, Field, field_validator

class PricingCalculation(BaseModel):
    """Result of a pricing calculation with fees."""
    base_amount: float = Field(..., description="Base amount before fees", alias="subtotal")
    vat: float = Field(..., description="VAT amount (5%)")
    vat_percentage: float = Field(default=5.0, description="VAT percentage")
    transaction_fee: float = Field(..., description="Transaction fee (4%)")
    transaction_fee_percentage: float = Field(default=4.0, description="Transaction fee percentage")
    total: float = Field(..., description="Total amount including all fees")
    
    class Config:
        populate_by_name = True  # Allow both 'base_amount' and 'subtotal'

class PricingRequest(BaseModel):
    """Request to get pricing for a task."""
    tenant_id: Optional[str] = Field(None, description="Tenant/Product ID (overridden from auth)")
    bot_id: Optional[str] = Field(None, description="Bot ID (overridden from verified query param)")
    client_region: str = Field(..., description="Client region: UAE or International")
    task_name: str = Field(..., description="Name of the task/service")
    university: Optional[str] = Field(None, description="University name (if applicable)")
    degree: Optional[str] = Field(None, description="Degree type (if applicable)")
    is_recurring_client: bool = Field(default=False, description="Whether client is recurring")
    
    @field_validator('client_region')
    @classmethod
    def validate_region(cls, v):
        if v not in ['UAE', 'International']:
            raise ValueError('client_region must be either "UAE" or "International"')
        return v

class ModulePricingRequest(BaseModel):
    """Request to get pricing for a module/bundle of tasks."""
    tenant_id: str = Field(..., description="Tenant/Product ID")
    bot_id: Optional[str] = Field(None, description="Bot ID (overridden from verified query param)")
    client_region: str = Field(..., description="Client region: UAE or International")
    task_names: List[str] = Field(..., description="List of task names in the bundle")
    university: Optional[str] = Field(None, description="University name (if applicable)")
    degree: Optional[str] = Field(None, description="Degree type (if applicable)")

class PricingResponse(BaseModel):
    """Response with pricing information."""
    pricing_rule_id: str = Field(..., description="ID of the pricing rule used")
    task_name: str = Field(..., description="Task name")
    client_region: str = Field(..., description="Client region")
    university: Optional[str] = Field(None, description="University name")
    degree: Optional[str] = Field(None, description="Degree type")
    
    # Pricing stages
    opening_price: float = Field(..., description="Initial opening price")
    second_offer: float = Field(..., description="Second negotiation offer")
    third_offer: float = Field(..., description="Third negotiation offer (fixed cost)")
    first_discount: float = Field(..., description="First discount percentage")
    second_discount: float = Field(..., description="Second discount percentage")
    break_even_cost: float = Field(..., description="Break-even price (floor)")

    # The two discount fields above are PERCENTAGES, so a caller wanting the
    # actual figure had to compute third_offer x (1 - pct/100) itself. The bot
    # frequently didn't, and simply stopped negotiating at third_offer as though
    # it were the floor -- leaving two rungs and real margin unused. These are
    # the same numbers, pre-computed, so every rung of the ladder arrives as an
    # explicit price with no arithmetic required.
    opening_minus_10_price: float = Field(
        ..., description="Opening price less the standard 10% loyalty discount")
    first_discount_price: float = Field(
        ..., description="Third offer (fixed cost) less the first discount percentage")
    second_discount_price: float = Field(
        ..., description="Third offer (fixed cost) less the second discount percentage")
    price_ladder: list[float] = Field(
        ...,
        description=(
            "Every quotable figure, highest to lowest, in negotiation order: "
            "opening, opening-10%, second offer, fixed cost, fixed-1st discount, "
            "fixed-2nd discount, break-even. The last entry is the floor."
        ),
    )
    
    # Calculated totals (with fees)
    opening_total: PricingCalculation = Field(..., description="Opening price with fees")
    second_total: PricingCalculation = Field(..., description="Second offer with fees")
    third_total: PricingCalculation = Field(..., description="Third offer with fees")
    break_even_total: PricingCalculation = Field(..., description="Break-even with fees")
    
    # Service metadata
    is_assignment: bool = Field(default=True, description="Whether this is an assignment")
    is_semester_based: bool = Field(default=False, description="Whether pricing is semester-based")
    service_category: Optional[str] = Field(None, description="Service category")

class ModulePricingResponse(BaseModel):
    """Response with module/bundle pricing."""
    tasks: List[PricingResponse] = Field(..., description="Individual task pricing")
    bundle_base_price: float = Field(..., description="Sum of all fixed costs")
    bundle_total: PricingCalculation = Field(..., description="Bundle total with fees")
    task_count: int = Field(..., description="Number of tasks in bundle")

class PricingUploadRequest(BaseModel):
    """Request to upload a new pricing Excel file."""
    tenant_id: str = Field(..., description="Tenant/Product ID")
    file_name: str = Field(..., description="Name of the uploaded Excel file")
    replace_existing: bool = Field(default=True, description="Whether to replace existing pricing rules")

class PricingUploadResponse(BaseModel):
    """Response after uploading pricing file."""
    success: bool = Field(..., description="Whether upload was successful")
    rules_created: int = Field(..., description="Number of pricing rules created")
    rules_updated: int = Field(..., description="Number of pricing rules updated")
    rules_deactivated: int = Field(..., description="Number of old rules deactivated")
    errors: List[str] = Field(default_factory=list, description="Any errors encountered")
    file_name: str = Field(..., description="Name of the processed file")
    uploaded_at: datetime = Field(..., description="Upload timestamp")

class PricingRuleCreate(BaseModel):
    """Schema for creating a pricing rule manually."""
    tenant_id: Optional[str] = Field(None, description="Tenant ID (auto-filled from auth)")
    bot_id: Optional[str] = Field(None, description="Bot ID (auto-filled from verified query param)")
    client_region: str = Field(..., description="UAE or International")
    task_name: str = Field(..., description="Task name")
    university: Optional[str] = Field(None, description="University name")
    degree: Optional[str] = Field(None, description="Degree type")
    
    opening_price: float = Field(..., gt=0, description="Opening price (Extra Amount 1)")
    second_offer: float = Field(..., gt=0, description="Second offer (Extra Amount 2)")
    third_offer: float = Field(..., gt=0, description="Third offer (Fixed Cost)")
    first_discount: float = Field(..., ge=0, le=100, description="1st Discount -- percentage off Fixed Cost")
    second_discount: float = Field(..., ge=0, le=100, description="2nd Discount -- percentage off Fixed Cost")
    break_even_cost: float = Field(..., gt=0, description="Break-even cost (floor)")
    
    is_assignment: bool = Field(default=True, description="Is assignment")
    is_semester_based: bool = Field(default=False, description="Is semester-based")
    is_module: bool = Field(default=False, description="Is module pricing")
    service_category: Optional[str] = Field(None, description="Service category")
    
    @field_validator('client_region')
    @classmethod
    def validate_region(cls, v):
        if v not in ['UAE', 'International']:
            raise ValueError('client_region must be either "UAE" or "International"')
        return v
    
    @field_validator('break_even_cost')
    @classmethod
    def validate_break_even(cls, v, info):
        # Break-even should be less than third offer
        if 'third_offer' in info.data and v >= info.data['third_offer']:
            raise ValueError('break_even_cost must be less than third_offer')
        return v

class PricingRuleUpdate(BaseModel):
    """Schema for updating a pricing rule."""
    opening_price: Optional[float] = Field(None, gt=0)
    second_offer: Optional[float] = Field(None, gt=0)
    third_offer: Optional[float] = Field(None, gt=0)
    first_discount: Optional[float] = Field(None, ge=0, le=100)
    second_discount: Optional[float] = Field(None, ge=0, le=100)
    break_even_cost: Optional[float] = Field(None, gt=0)
    is_active: Optional[bool] = None
    notes: Optional[str] = None

class PricingRuleResponse(BaseModel):
    """Response with pricing rule details."""
    id: str
    tenant_id: str
    client_region: str
    university: Optional[str]
    degree: Optional[str]
    task_name: str
    opening_price: float
    second_offer: float
    third_offer: float
    first_discount: float
    second_discount: float
    break_even_cost: float
    is_assignment: bool
    is_semester_based: bool
    is_module: bool
    service_category: Optional[str]
    is_active: bool
    excel_file_name: Optional[str]
    excel_upload_date: Optional[datetime]
    created_at: datetime
    updated_at: datetime
    
    class Config:
        from_attributes = True
