"""Schemas for industry-neutral pricing (`PricingItem`).

Everything domain-specific about the old pricing schemas — required
`university`/`degree`/`task_name`, the six named price fields, the
`client_region` enum — is replaced here by two open dicts plus an optional
free-text segment.
"""

from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, Field


class PricingItemCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, description="Human label for this priced item")
    attributes: dict[str, str] = Field(
        default_factory=dict,
        description="Tenant-defined lookup keys, e.g. {'make': 'Toyota', 'model': 'Corolla'}",
    )
    price_points: dict[str, float] = Field(
        default_factory=dict,
        description="Tenant-named price tiers, e.g. {'opening': 1000, 'floor': 650}",
    )
    segment: Optional[str] = Field(
        None, description="Optional grouping dimension — region, market, plan tier, whatever fits"
    )
    floor_price_point: Optional[str] = Field(
        None, description="Which price_points key a negotiation must not go below. Null disables the floor."
    )
    currency: str = "AED"
    vat_rate: float = 0.05
    transaction_fee_rate: float = 0.04


class PricingItemUpdateRequest(BaseModel):
    """Partial update — only fields explicitly set are applied.

    Note that `attributes` and `price_points` are replaced wholesale when
    present, not merged, so a key removed from the map is genuinely removed.
    """

    name: Optional[str] = Field(None, min_length=1)
    attributes: Optional[dict[str, str]] = None
    price_points: Optional[dict[str, float]] = None
    segment: Optional[str] = None
    floor_price_point: Optional[str] = None
    currency: Optional[str] = None
    vat_rate: Optional[float] = None
    transaction_fee_rate: Optional[float] = None
    is_active: Optional[bool] = None


class PricingItemResponse(BaseModel):
    id: str
    tenant_id: str
    bot_id: Optional[str] = None
    name: str
    segment: Optional[str] = None
    attributes: dict[str, str] = Field(default_factory=dict)
    price_points: dict[str, float] = Field(default_factory=dict)
    floor_price_point: Optional[str] = None
    currency: str
    vat_rate: float
    transaction_fee_rate: float
    is_active: Optional[bool] = True
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class PricingSchemaResponse(BaseModel):
    """What this bot's pricing table is shaped like. Drives the dynamic admin
    table, the add-item form, and the negotiation stage price-point dropdown."""

    attribute_keys: list[str]
    price_point_keys: list[str]
    segments: list[str]
    item_count: int


class ExcelColumnInfo(BaseModel):
    name: str
    suggested_role: str = Field(..., description='"price_point" or "attribute" — a suggestion only')
    sample_values: list[str]


class ExcelSheetInfo(BaseModel):
    sheet_name: str
    row_count: int
    columns: list[ExcelColumnInfo]
    preview: list[dict[str, str]]


class ExcelInspectResponse(BaseModel):
    """Step 1 of import: what's actually in the uploaded workbook."""

    sheets: list[ExcelSheetInfo]
    saved_mapping: Optional[dict[str, Any]] = Field(
        None, description="This bot's previously confirmed mapping, if any — pre-fills the mapping UI"
    )


class PricingColumnMapping(BaseModel):
    """Step 2 of import: how the admin says the workbook's columns map on."""

    name_column: str = Field(..., description="Column holding each row's human label")
    attribute_columns: list[str] = Field(default_factory=list)
    price_point_columns: dict[str, str] = Field(
        ..., description="{excel column name: price point key}"
    )
    floor_price_point: Optional[str] = None


class PricingImportRequest(BaseModel):
    mapping: PricingColumnMapping
    replace_existing: bool = Field(
        True, description="Deactivate (never delete) existing rows before importing"
    )
    currency: str = "AED"
    vat_rate: float = 0.05
    transaction_fee_rate: float = 0.04


class PricingImportResponse(BaseModel):
    success: bool
    items_created: int
    per_sheet: dict[str, int]
    errors: list[str] = Field(default_factory=list)
