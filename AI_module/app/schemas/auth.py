"""Pydantic schemas for authentication and user management."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict


class BootstrapResponse(BaseModel):
    username: str
    password: str | None = None
    show_credentials: bool


class LoginRequest(BaseModel):
    username: str
    password: str


class RegisterRequest(BaseModel):
    username: str
    password: str
    display_name: str | None = None
    avatar_url: str | None = None


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str


class SetPasswordRequest(BaseModel):
    new_password: str
    current_password: str | None = None


class CreateUserRequest(BaseModel):
    username: str
    password: str
    role: str = "agent"
    display_name: str | None = None


class UpdateUserRequest(BaseModel):
    role: str | None = None
    display_name: str | None = None
    password: str | None = None


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    username: str
    role: str
    email: str | None = None
    account_status: str
    avatar_url: str | None = None
    display_name: str | None = None
    phone: str | None = None
    phone_verified_at: datetime | None = None
    external_provider: str | None = None
    external_id: str | None = None
    created_at: datetime
    updated_at: datetime
    can_set_password: bool = True


class TokenResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    access_token: str
    token_type: str = "bearer"
    user: UserResponse
