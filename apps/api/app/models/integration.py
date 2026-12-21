"""Durable jobs, webhooks and their delivery attempts — the database is the queue."""

from __future__ import annotations

import enum
import uuid
from datetime import datetime

from sqlalchemy import Boolean, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, SoftDeleteMixin, TimestampMixin, UUIDPrimaryKeyMixin
from app.db.types import JSONType, StringEnum, TimestampType, UUIDType


class JobStatus(str, enum.Enum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class DeliveryStatus(str, enum.Enum):
    PENDING = "pending"
    DELIVERING = "delivering"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    DEAD_LETTER = "dead_letter"


class IntegrationKind(str, enum.Enum):
    CRM = "crm"
    CALENDAR = "calendar"
    MESSAGING = "messaging"
    TELEPHONY = "telephony"
    STORAGE = "storage"
    HELPDESK = "helpdesk"


class ScheduledJob(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A durable background job. Claiming is a conditional UPDATE — see ``app.worker``."""

    __tablename__ = "scheduled_jobs"

    tenant_id: Mapped[uuid.UUID | None] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    job_type: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    status: Mapped[JobStatus] = mapped_column(
        StringEnum(JobStatus), nullable=False, default=JobStatus.PENDING, index=True
    )
    payload: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    run_at: Mapped[datetime] = mapped_column(TimestampType, nullable=False, index=True)
    started_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    result: Mapped[dict | None] = mapped_column(JSONType, nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(
        String(200), nullable=True, unique=True
    )

    __table_args__ = (
        Index("ix_job_queue", "status", "run_at"),
    )


class RetentionJob(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One run of the retention purge — the ledger that proves what was deleted, when, and
    how many bytes were freed."""

    __tablename__ = "retention_jobs"

    tenant_id: Mapped[uuid.UUID | None] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    kind: Mapped[str] = mapped_column(StringEnum(length=64), nullable=False, default="calls")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending", index=True)
    cutoff_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    items_affected: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    bytes_freed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    dry_run: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    started_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    detail: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)


class Webhook(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "webhooks"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    url: Mapped[str] = mapped_column(String(1000), nullable=False)
    events: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    secret_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    enabled: Mapped[bool] = mapped_column(default=True, nullable=False)
    max_retries: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    timeout_s: Mapped[float] = mapped_column(Float, nullable=False, default=10.0)
    headers: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    allowed_hosts: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)

    __table_args__ = (
        UniqueConstraint("tenant_id", "name", name="uq_webhook_tenant_name"),
    )


class WebhookDelivery(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "webhook_deliveries"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    webhook_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("webhooks.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    event_type: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    payload: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    status: Mapped[DeliveryStatus] = mapped_column(
        StringEnum(DeliveryStatus),
        nullable=False,
        default=DeliveryStatus.PENDING,
        index=True,
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_attempt_at: Mapped[datetime | None] = mapped_column(
        TimestampType, nullable=True, index=True
    )
    response_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    response_body: Mapped[str | None] = mapped_column(Text, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    signature: Mapped[str | None] = mapped_column(String(200), nullable=True)
    delivered_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)

    __table_args__ = (
        Index("ix_webhook_delivery_queue", "status", "next_attempt_at"),
        Index("ix_webhook_delivery_tenant", "tenant_id", "created_at"),
    )


class IntegrationConfig(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "integration_configs"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    kind: Mapped[IntegrationKind] = mapped_column(
        StringEnum(IntegrationKind), nullable=False, default=IntegrationKind.CRM
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    provider_type: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    base_url: Mapped[str | None] = mapped_column(String(600), nullable=True)
    credential_id: Mapped[uuid.UUID | None] = mapped_column(
        UUIDType,
        ForeignKey("provider_credentials.id", ondelete="SET NULL"),
        nullable=True,
    )
    config: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    enabled: Mapped[bool] = mapped_column(default=True, nullable=False)
    last_test_ok: Mapped[bool | None] = mapped_column(nullable=True)
    last_test_detail: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        UniqueConstraint("tenant_id", "name", name="uq_integration_tenant_name"),
    )


__all__ = [
    "DeliveryStatus",
    "IntegrationConfig",
    "IntegrationKind",
    "JobStatus",
    "RetentionJob",
    "ScheduledJob",
    "Webhook",
    "WebhookDelivery",
]
