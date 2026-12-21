"""Outbound campaigns and their per-contact queue rows."""

from __future__ import annotations

import enum
import uuid
from datetime import datetime

from sqlalchemy import Boolean, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, SoftDeleteMixin, TimestampMixin, UUIDPrimaryKeyMixin
from app.db.types import JSONType, StringEnum, TimestampType, UUIDType


class CampaignStatus(str, enum.Enum):
    DRAFT = "draft"
    SCHEDULED = "scheduled"
    RUNNING = "running"
    PAUSED = "paused"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class ContactState(str, enum.Enum):
    """Queue state of one phone number inside one campaign."""

    PENDING = "pending"
    QUEUED = "queued"
    ATTEMPTING = "attempting"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"
    SUPPRESSED = "suppressed"
    OPTED_OUT = "opted_out"


class Campaign(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "campaigns"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    agent_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("agents.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    trunk_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[CampaignStatus] = mapped_column(
        StringEnum(CampaignStatus),
        nullable=False,
        default=CampaignStatus.DRAFT,
        index=True,
    )
    start_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    end_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    calling_window: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    allowed_weekdays: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    respect_contact_timezone: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    max_concurrency: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    max_retries: Mapped[int] = mapped_column(Integer, nullable=False, default=2)
    retry_spacing_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=60)
    skip_dnc: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    require_consent: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    total_contacts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    completed_contacts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed_contacts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    stats: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)

    __table_args__ = (
        UniqueConstraint("tenant_id", "name", name="uq_campaign_tenant_name"),
        Index("ix_campaign_tenant_status", "tenant_id", "status"),
    )


class CampaignContact(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One queued recipient. The unique (campaign_id, phone) pair is what makes re-imports
    idempotent."""

    __tablename__ = "campaign_contacts"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    campaign_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("campaigns.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    contact_id: Mapped[uuid.UUID | None] = mapped_column(
        UUIDType,
        ForeignKey("contacts.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    phone: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    timezone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    state: Mapped[ContactState] = mapped_column(
        StringEnum(ContactState),
        nullable=False,
        default=ContactState.PENDING,
        index=True,
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_attempt_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    next_attempt_at: Mapped[datetime | None] = mapped_column(
        TimestampType, nullable=True, index=True
    )
    call_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True)
    skip_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    variables: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)

    __table_args__ = (
        UniqueConstraint("campaign_id", "phone", name="uq_campaign_contact_phone"),
        Index(
            "ix_campaign_contact_queue", "campaign_id", "state", "next_attempt_at"
        ),
    )


__all__ = ["Campaign", "CampaignContact", "CampaignStatus", "ContactState"]
