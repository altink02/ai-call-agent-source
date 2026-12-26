"""Tenants (organisations), memberships, plans, roles and feature flags."""

from __future__ import annotations

import enum
import uuid
from datetime import datetime

from sqlalchemy import Boolean, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, SoftDeleteMixin, TimestampMixin, UUIDPrimaryKeyMixin
from app.db.types import JSONType, MoneyCents, StringEnum, TimestampType, UUIDType


class TenantStatus(str, enum.Enum):
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CANCELLED = "cancelled"


class Role(str, enum.Enum):
    """Organisation roles. Values are lowercase so JSON and the UI read naturally."""

    SUPERADMIN = "superadmin"
    OWNER = "owner"
    ADMIN = "admin"
    MANAGER = "manager"
    ANALYST = "analyst"
    VIEWER = "viewer"


#: Capability matrix. Keys are roles, values are permission sets. ``Principal.can`` also
#: understands wildcards (``"agent:*"``), and superadmins bypass this table entirely — it exists
#: so ``GET /system/roles`` can publish the matrix instead of hard-coding it in the UI.
_READ_RESOURCES = (
    "agent",
    "call",
    "campaign",
    "contact",
    "eval",
    "integration",
    "knowledge",
    "provider",
    "telephony",
    "tenant",
    "user",
    "voice",
    "webhook",
    "audit",
    "analytics",
)

_ALL_PERMISSIONS: frozenset[str] = frozenset(
    {f"{r}:{a}" for r in _READ_RESOURCES for a in ("read", "write")}
    | {
        "eval:run",
        "analytics:read",
        "audit:read",
    }
)

_READ_ONLY: frozenset[str] = frozenset(
    {f"{r}:read" for r in _READ_RESOURCES} | {"audit:read", "analytics:read"}
)

#: Analysts can read operational data and run evaluations, but never change configuration.
_ANALYST: frozenset[str] = _READ_ONLY | {"eval:run"}

#: Managers operate the call centre day to day: everything except identity, tenant settings
#: and provider credentials.
_MANAGER: frozenset[str] = (
    _READ_ONLY
    | {
        "agent:write",
        "call:write",
        "campaign:write",
        "contact:write",
        "knowledge:write",
        "integration:write",
        "telephony:write",
        "webhook:write",
    }
)

ROLE_PERMISSIONS: dict[Role, frozenset[str]] = {
    Role.SUPERADMIN: frozenset({"*"}),
    Role.OWNER: _ALL_PERMISSIONS,
    Role.ADMIN: _ALL_PERMISSIONS,
    Role.MANAGER: _MANAGER,
    Role.ANALYST: _ANALYST,
    Role.VIEWER: _READ_ONLY,
}


class Plan(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "plans"

    key: Mapped[str] = mapped_column(String(40), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    price_cents: Mapped[int] = mapped_column(MoneyCents, nullable=False, default=0)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="EUR")
    billing_period: Mapped[str] = mapped_column(String(16), nullable=False, default="monthly")
    max_agents: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    max_concurrent_calls: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    monthly_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    storage_mb: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    features: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    is_public: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class Permission(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A single capability key. The live matrix is ``ROLE_PERMISSIONS``; this table is the
    catalogue the admin UI lists."""

    __tablename__ = "permissions"

    key: Mapped[str] = mapped_column(String(80), unique=True, index=True, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    category: Mapped[str] = mapped_column(String(40), nullable=False, default="general")


class Tenant(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "tenants"

    name: Mapped[str] = mapped_column(String(200), nullable=False)
    slug: Mapped[str] = mapped_column(String(80), unique=True, index=True, nullable=False)
    status: Mapped[TenantStatus] = mapped_column(
        StringEnum(TenantStatus), nullable=False, default=TenantStatus.ACTIVE, index=True
    )
    plan_id: Mapped[uuid.UUID | None] = mapped_column(
        UUIDType,
        ForeignKey("plans.id", ondelete="SET NULL"),
        nullable=True,
    )
    default_locale: Mapped[str] = mapped_column(String(10), nullable=False, default="en")
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, default="Europe/Belgrade")
    branding: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    country_code: Mapped[str] = mapped_column(String(2), nullable=False, default="")
    jurisdiction: Mapped[str | None] = mapped_column(String(64), nullable=True)
    recording_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    recording_retention_days: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    transcript_retention_days: Mapped[int] = mapped_column(Integer, nullable=False, default=365)
    disclosure_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    pii_redaction_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    data_processing_agreement_signed_at: Mapped[datetime | None] = mapped_column(
        TimestampType, nullable=True
    )
    max_agents: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    max_concurrent_calls: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    monthly_minutes_quota: Mapped[int] = mapped_column(Integer, nullable=False, default=500)
    storage_quota_mb: Mapped[int] = mapped_column(Integer, nullable=False, default=5120)
    api_access_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    settings: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)

    __table_args__ = (
        Index("ix_tenants_status_deleted", "status", "deleted_at"),
    )


class TenantMembership(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "tenant_memberships"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    role: Mapped[Role] = mapped_column(StringEnum(Role), nullable=False, default=Role.VIEWER)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    invited_by_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True)
    invited_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    accepted_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    last_active_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)

    __table_args__ = (
        UniqueConstraint("tenant_id", "user_id", name="uq_membership_tenant_user"),
        Index("ix_membership_tenant_role", "tenant_id", "role"),
    )


class FeatureFlag(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "feature_flags"

    key: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    rollout_percentage: Mapped[int] = mapped_column(Integer, nullable=False, default=100)

    __table_args__ = (
        UniqueConstraint("key", "tenant_id", name="uq_feature_flag_key_tenant"),
    )


__all__ = [
    "FeatureFlag",
    "Permission",
    "Plan",
    "ROLE_PERMISSIONS",
    "Role",
    "Tenant",
    "TenantMembership",
    "TenantStatus",
]
