"""Users, sessions, invites and API keys."""

from __future__ import annotations

import enum
import uuid
from datetime import datetime

from sqlalchemy import Boolean, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, SoftDeleteMixin, TimestampMixin, UUIDPrimaryKeyMixin
from app.db.types import JSONType, StringEnum, TimestampType, UUIDType, utcnow


class InviteStatus(str, enum.Enum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    EXPIRED = "expired"
    REVOKED = "revoked"


class User(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "users"

    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_superadmin: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    email_verified_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    last_login_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    failed_login_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    totp_secret_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    totp_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    recovery_codes_hashed: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    locale: Mapped[str] = mapped_column(String(10), nullable=False, default="en")
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, default="UTC")
    preferences: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)

    @property
    def is_locked(self) -> bool:
        """True while a lockout is in force. Expiry is time-based, never permanent-by-accident."""
        if self.locked_until is None:
            return False
        now = utcnow()
        locked_until = self.locked_until
        if locked_until.tzinfo is None:
            locked_until = locked_until.replace(tzinfo=now.tzinfo)
        return locked_until > now


class SessionToken(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "session_tokens"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    token_hash: Mapped[str] = mapped_column(String(128), unique=True, index=True, nullable=False)
    replaced_by_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(400), nullable=True)
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(TimestampType, nullable=False, index=True)
    revoked_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)

    __table_args__ = (
        Index("ix_session_user_active", "user_id", "revoked_at"),
    )

    @property
    def is_active(self) -> bool:
        if self.revoked_at is not None:
            return False
        now = utcnow()
        expires_at = self.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=now.tzinfo)
        return expires_at > now


class PasswordResetToken(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "password_reset_tokens"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    token_hash: Mapped[str] = mapped_column(String(128), unique=True, index=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(TimestampType, nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)


class TenantInvite(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "tenant_invites"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    email: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    role: Mapped[str] = mapped_column(String(32), nullable=False, default="viewer")
    token_hash: Mapped[str] = mapped_column(String(128), unique=True, index=True, nullable=False)
    status: Mapped[InviteStatus] = mapped_column(
        StringEnum(InviteStatus), nullable=False, default=InviteStatus.PENDING
    )
    invited_by_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(TimestampType, nullable=False)
    accepted_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)

    __table_args__ = (
        UniqueConstraint("tenant_id", "email", name="uq_invite_tenant_email"),
    )


class ApiKey(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "api_keys"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    key_prefix: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    key_hash: Mapped[str] = mapped_column(String(128), unique=True, index=True, nullable=False)
    scopes: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    rate_limit_per_minute: Mapped[int] = mapped_column(Integer, nullable=False, default=60)
    allowed_ips: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)

    __table_args__ = (
        Index("ix_api_keys_tenant_active", "tenant_id", "revoked_at"),
    )

    @property
    def is_active(self) -> bool:
        """A key works until it is revoked or expires — ``None`` expiry means no expiry."""
        if self.revoked_at is not None:
            return False
        if self.expires_at is None:
            return True
        now = utcnow()
        expires_at = self.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=now.tzinfo)
        return expires_at > now


__all__ = ["ApiKey", "InviteStatus", "PasswordResetToken", "SessionToken", "TenantInvite", "User"]
