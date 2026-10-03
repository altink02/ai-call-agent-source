"""Authentication and onboarding schemas (spec §22, §50)."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, EmailStr, Field

from app.schemas.common import ORMModel


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)
    totp_code: str | None = Field(default=None, max_length=10)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    #: Present only when the user belongs to exactly one tenant, or when one was selected.
    tenant_id: uuid.UUID | None = None
    role: str | None = None
    requires_tenant_selection: bool = False


class UserPublic(ORMModel):
    id: uuid.UUID
    email: str
    full_name: str
    is_active: bool
    is_superadmin: bool
    locale: str
    timezone: str
    totp_enabled: bool
    last_login_at: datetime | None = None


class MembershipPublic(ORMModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    role: str
    is_default: bool


class MeResponse(BaseModel):
    user: UserPublic
    memberships: list[MembershipPublic] = Field(default_factory=list)
    active_tenant_id: uuid.UUID | None = None
    role: str | None = None
    permissions: list[str] = Field(default_factory=list)


class SetupStatusResponse(BaseModel):
    """Drives the first-run wizard (spec §50)."""

    needs_setup: bool
    has_users: bool
    has_tenants: bool
    has_admin: bool
    hardware_profile: str
    hardware_summary: str
    warnings: list[str] = Field(default_factory=list)
    next_step: str


class FirstAdminRequest(BaseModel):
    """Create the first organisation + owner in one step."""

    email: EmailStr
    password: str = Field(min_length=10, max_length=256)
    full_name: str = Field(default="", max_length=200)
    organization_name: str = Field(min_length=1, max_length=200)
    organization_slug: str | None = Field(default=None, max_length=80)
    country_code: str = Field(default="DE", min_length=2, max_length=2)
    timezone: str = Field(default="Europe/Berlin", max_length=64)
    default_locale: str = Field(default="de", max_length=10)
    #: Optional: accept the detected hardware profile instead of overriding it.
    accept_hardware_warnings: bool = False


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=10, max_length=256)


class InviteCreateRequest(BaseModel):
    email: EmailStr
    role: str = Field(default="viewer", max_length=32)


class InviteAcceptRequest(BaseModel):
    token: str
    password: str = Field(min_length=10, max_length=256)
    full_name: str = Field(default="", max_length=200)


class ApiKeyCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    scopes: list[str] = Field(default_factory=list)
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)
    rate_limit_per_minute: int = Field(default=120, ge=1, le=10000)
    allowed_ips: list[str] = Field(default_factory=list)


class ApiKeyCreated(BaseModel):
    """Returned exactly once — the plaintext key is never retrievable again."""

    id: uuid.UUID
    name: str
    key: str
    key_prefix: str
    scopes: list[str]
    expires_at: datetime | None = None


class ApiKeyPublic(ORMModel):
    id: uuid.UUID
    name: str
    key_prefix: str
    scopes: list[str]
    last_used_at: datetime | None = None
    expires_at: datetime | None = None
    revoked_at: datetime | None = None
    rate_limit_per_minute: int
