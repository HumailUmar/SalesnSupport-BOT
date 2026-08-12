"""Pydantic schemas for user-uploaded local embedding models."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict


class EmbeddingModelResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    name: str
    status: str
    dimension: int
    file_size: int
    error_message: str | None = None
    created_at: datetime
    updated_at: datetime


class EmbeddingModelUploadResponse(BaseModel):
    model: EmbeddingModelResponse
    message: str
