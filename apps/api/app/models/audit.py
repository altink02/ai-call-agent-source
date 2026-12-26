"""Audit log and system events."""

from __future__ import annotations

import enum
import uuid
from datetime import datetime

from sqlalchemy import Boolean, ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.db.types import JSONType, StringEnum, TimestampType, UUIDType


class AuditAction(str, enum.Enum):
    CREATE = "create"
    UPDATE = "update"
    DELETE = "delete"
    IMPORT = "import"
    LOGIN = "login"
    LOGIN_FAILED = "login_failed"
    LOGOUT = "logout"
    PUBLISH = "publish"
    ROLLBACK = "rollback"
    SECRET_READ = "secret_read"
    CONSENT_RECORDED = "consent_recorded"
    OPT_OUT = "opt_out"
    EXPORT = "export"
    DOWNLOAD = "download"
    CALL_STARTED = "call_started"
    CAMPAIGN_STARTED = "campaign_started"


class SystemEventLevel(str, enum.Enum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


class AuditLog(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Who did what, to which resource. Content is deliberately factual: no conversation text,
    no model output — the audit trail must not become a second copy of personal data."""

    __tablename__ = "audit_logs"

    tenant_id: Mapped[uuid.UUID | None] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True, index=True)
    actor_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    actor_type: Mapped[str] = mapped_column(String(16), nullable=False, default="user")
    action: Mapped[AuditAction] = mapped_column(
        StringEnum(AuditAction), nullable=False, index=True
    )
    resource_type: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    resource_id: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    changes: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(400), nullable=True)
    request_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    success: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    __table_args__ = (
        Index("ix_audit_resource", "resource_type", "resource_id"),
        Index("ix_audit_tenant_created", "tenant_id", "created_at"),
    )


class SystemEvent(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """An operator-facing event: a provider went stale, a queue stalled, a backup failed."""

    __tablename__ = "system_events"

    level: Mapped[SystemEventLevel] = mapped_column(
        StringEnum(SystemEventLevel),
        nullable=False,
        default=SystemEventLevel.INFO,
        index=True,
    )
    source: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    event_type: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    message: Mapped[str] = mapped_column(Text, nullable=False, default="")
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True, index=True)
    call_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True, index=True)
    detail: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    resolved_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)

    __table_args__ = (
        Index("ix_system_event_level_created", "level", "created_at"),
    )


__all__ = ["AuditAction", "AuditLog", "SystemEvent", "SystemEventLevel"]
