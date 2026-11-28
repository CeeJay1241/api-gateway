"""Pydantic schemas for request/response validation."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, EmailStr

from app.models import TierEnum


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------

class RegisterRequest(BaseModel):
    email: EmailStr
    password: str


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


# ---------------------------------------------------------------------------
# API Keys
# ---------------------------------------------------------------------------

class CreateKeyRequest(BaseModel):
    label: str | None = None
    tier: TierEnum = TierEnum.free


class ApiKeyResponse(BaseModel):
    id: UUID
    key: str
    label: str | None
    tier: TierEnum
    is_active: bool
    created_at: datetime

    model_config = {"from_attributes": True}


# ---------------------------------------------------------------------------
# Analytics
# ---------------------------------------------------------------------------

class HourlyBucket(BaseModel):
    hour: str          # ISO-formatted hour start
    count: int


class AnalyticsResponse(BaseModel):
    api_key_id: UUID
    total_requests_today: int
    rate_limited_today: int
    hourly_breakdown: list[HourlyBucket]
    current_window_remaining: int
    tier: TierEnum
    window_seconds: int
    max_requests_per_window: int
