"""Pydantic schemas for chat conversations and messages."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, model_validator


class ModelCapabilitiesResponse(BaseModel):
    supports_attachments: bool
    supports_vision: bool


class MessageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    conversation_id: str
    user_id: str | None = None
    role: str
    content: str
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    extra_data: dict | None = None
    created_at: datetime

    # ── TRD §4.2.4 schema parity ──
    message_type: str | None = None
    language: str | None = None
    message_id: str | None = None
    sender: str | None = None
    content_english: str | None = None
    # Declared purely so `from_attributes` validation actually reads it off
    # the Message document (which only has `external_message_id`, the
    # unified schema's rename of this same field) -- see the validator below.
    external_message_id: str | None = None

    @model_validator(mode="after")
    def _backfill_pre_unification_field_names(self) -> "MessageResponse":
        """Mongo cutover: `Message.message_id` was renamed to
        `external_message_id` in the unified schema (avoids confusion with
        the document's own `_id`) -- backfill here so this response's
        existing `message_id` field keeps working."""
        if self.message_id is None and self.external_message_id:
            self.message_id = self.external_message_id
        return self


class ConversationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str | None = None
    ai_config_id: str | None = None
    customer_id: str | None = None
    visitor_id: str | None = None
    client_ip: str | None = None
    title: str | None = None
    status: str
    contact_info: str | None = None
    created_at: datetime
    updated_at: datetime
    last_seen_at: datetime | None = None

    # ── TRD §4.2.4 schema parity ──
    order_id: str | None = None
    mode: str | None = None
    client_id: str | None = None
    product_id: str | None = None
    started_at: datetime | None = None
    last_activity_at: datetime | None = None
    session_timeout: int | None = None
    is_active: bool = True

    user_message_count: int = 0
    ai_message_count: int = 0
    total_message_count: int = 0
    conversation_type: str = "chat"
    first_user_message_preview: str | None = None
    username: str | None = None
    ai_capabilities: ModelCapabilitiesResponse | None = None
    messages: list[MessageResponse] = []

    @model_validator(mode="after")
    def _backfill_pre_unification_field_names(self) -> "ConversationResponse":
        """Mongo cutover: the unified `Conversation` document only carries
        `client_id`/`product_id` now (the pre-unification `visitor_id`/
        `customer_id` mirror fields were collapsed into these during the
        Backend+AI schema merge, see UNIFIED_DATABASE_SCHEMA.md). Backfill
        the old field names here so this API response's existing external
        contract doesn't silently drop them."""
        if self.visitor_id is None and self.client_id is not None:
            self.visitor_id = self.client_id
        if self.customer_id is None and self.product_id is not None:
            self.customer_id = self.product_id
        if self.last_seen_at is None and self.last_activity_at is not None:
            self.last_seen_at = self.last_activity_at
        return self


class ConversationList(BaseModel):
    items: list[ConversationResponse]
    total: int


class ConversationStatsResponse(BaseModel):
    total: int
    active: int
    closed: int


class CreateConversationRequest(BaseModel):
    title: str | None = None
    ai_config_id: str | None = None
    visitor_id: str | None = None
    customer_id: str | None = None


class InitConversationRequest(BaseModel):
    visitor_id: str | None = None
    title: str | None = None
    ai_config_id: str | None = None
    contact_info: str | None = None


class MessageCreate(BaseModel):
    conversation_id: str | None = None
    content: str
    role: str = "user"
    extra_data: dict | None = None


class ConversationSummaryResponse(BaseModel):
    """TRD §5.1 ``GET /api/v1/conversation/{client_id}/summary``."""

    conversation_id: str
    summary: str | None = None
    covers_message_count: int = 0
    generated_at: datetime | None = None


class ConversationMemoryResponse(BaseModel):
    """TRD §5.1 ``GET /api/v1/memory/{client_id}``."""

    conversation_id: str
    memory_window_n: int
    recent_message_count: int
    total_message_count: int
    has_summary: bool
    session_timeout_hours: int
    session_expired: bool
    last_seen_at: datetime
