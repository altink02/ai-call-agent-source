"""Contacts, consent, DNC, and the sales/support records attached to a contact."""

from __future__ import annotations

import enum
import uuid
from datetime import datetime

from sqlalchemy import Boolean, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, SoftDeleteMixin, TimestampMixin, UUIDPrimaryKeyMixin
from app.db.types import JSONType, MoneyCents, StringEnum, TimestampType, UUIDType


class ConsentType(str, enum.Enum):
    MARKETING_CALL = "marketing_call"
    SERVICE_CALL = "service_call"
    FOLLOW_UP = "follow_up"
    SURVEY = "survey"
    APPOINTMENT_REMINDER = "appointment_reminder"


class DncReason(str, enum.Enum):
    CALLER_REQUEST = "caller_request"
    COMPLAINT = "complaint"
    WRONG_NUMBER = "wrong_number"
    EXPIRED_CONSENT = "expired_consent"
    EMPLOYEE_REQUEST = "employee_request"
    REGULATORY = "regulatory"


class AppointmentStatus(str, enum.Enum):
    SCHEDULED = "scheduled"
    CONFIRMED = "confirmed"
    RESCHEDULED = "rescheduled"
    CANCELLED = "cancelled"
    COMPLETED = "completed"
    NO_SHOW = "no_show"


class CallbackStatus(str, enum.Enum):
    PENDING = "pending"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    FAILED = "failed"


class LeadStatus(str, enum.Enum):
    NEW = "new"
    CONTACTED = "contacted"
    QUALIFIED = "qualified"
    UNQUALIFIED = "unqualified"
    PROPOSAL = "proposal"
    CONVERTED = "converted"
    LOST = "lost"


class QuoteStatus(str, enum.Enum):
    DRAFT = "draft"
    SENT = "sent"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    EXPIRED = "expired"


class TicketStatus(str, enum.Enum):
    OPEN = "open"
    IN_PROGRESS = "in_progress"
    WAITING_ON_CUSTOMER = "waiting_on_customer"
    RESOLVED = "resolved"
    CLOSED = "closed"


class Contact(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "contacts"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    first_name: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    last_name: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    company: Mapped[str | None] = mapped_column(String(200), nullable=True)
    phone: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    phone_alt: Mapped[str | None] = mapped_column(String(32), nullable=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    language: Mapped[str] = mapped_column(String(10), nullable=False, default="de")
    timezone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    address: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    is_vip: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_blocked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    source: Mapped[str | None] = mapped_column(String(64), nullable=True)
    external_id: Mapped[str | None] = mapped_column(String(200), nullable=True, index=True)
    custom_fields: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    last_contacted_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    call_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    __table_args__ = (
        UniqueConstraint("tenant_id", "phone", name="uq_contact_tenant_phone"),
        Index("ix_contact_tenant_name", "tenant_id", "last_name", "first_name"),
    )

    # lazy="selectin" is load-bearing: the API serialises tags straight after a write, and a lazy
    # loader on an async session raises MissingGreenlet there.
    tags: Mapped[list[ContactTag]] = relationship(
        back_populates="contact",
        lazy="selectin",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class ContactTag(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "contact_tags"

    contact_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("contacts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    tag: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    color: Mapped[str | None] = mapped_column(String(16), nullable=True)

    __table_args__ = (
        UniqueConstraint("contact_id", "tag", name="uq_contact_tag"),
    )

    contact: Mapped[Contact] = relationship(back_populates="tags")


class ContactConsent(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One consent record per (contact, type). Revocation is a row update, never a delete —
    the absence of consent must remain provable."""

    __tablename__ = "contact_consents"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    contact_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("contacts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    consent_type: Mapped[ConsentType] = mapped_column(
        StringEnum(ConsentType), nullable=False
    )
    granted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    granted_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    source: Mapped[str | None] = mapped_column(String(120), nullable=True)
    evidence: Mapped[str | None] = mapped_column(Text, nullable=True)
    call_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True)

    __table_args__ = (
        Index("ix_consent_contact_type", "contact_id", "consent_type", "revoked_at"),
    )


class CallPermissionStatus(str, enum.Enum):
    """WhatsApp *call* permission for one contact (Meta's per-user grant).

    Distinct from ``ContactConsent``: consent is our own policy record, while this
    mirrors Meta's platform state — without it ``POST /calls`` fails with 138006.
    Rows are created on request/reply; absence of a row means ``NONE``.
    """

    PENDING = "pending"  # request sent, no reply yet
    GRANTED = "granted"  # valid while (permanent or now < expires_at)
    REJECTED = "rejected"  # user declined the request
    REVOKED = "revoked"  # user revoked, or Meta auto-revoked after 4 unanswered


class CallPermission(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One WhatsApp call-permission record per (tenant, contact).

    Meta rules encoded here (see docs/WHATSAPP_OUTBOUND.md): temporary grants last
    7 calendar days; permission requests are throttled to 1/24h and 2/7d per user;
    4 consecutive unanswered business-initiated calls auto-revoke the grant (Meta
    also sends a ``reject/automatic`` reply webhook — both paths land here).
    """

    __tablename__ = "call_permissions"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    contact_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("contacts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    status: Mapped[CallPermissionStatus] = mapped_column(
        StringEnum(CallPermissionStatus),
        nullable=False,
        default=CallPermissionStatus.PENDING,
    )
    permanent: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    granted_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    #: Temporary grants only; ``permanent`` rows ignore this. No webhook fires on
    #: natural expiry — validity is checked against this timestamp at dispatch time.
    expires_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    #: request | inbound_call | profile | callback_auto — how the grant arrived.
    source: Mapped[str | None] = mapped_column(String(40), nullable=True)
    request_sent_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    #: Rolling counters for the 1/24h + 2/7d request throttle (pruned at read time).
    request_dates: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    #: Consecutive unanswered BIC calls; 4 ⇒ Meta auto-revokes (webhook confirms).
    unanswered_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        UniqueConstraint("tenant_id", "contact_id", name="uq_perm_tenant_contact"),
    )


class DoNotCallEntry(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "do_not_call_entries"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    phone: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    reason: Mapped[DncReason] = mapped_column(
        StringEnum(DncReason), nullable=False, default=DncReason.CALLER_REQUEST
    )
    scope: Mapped[str] = mapped_column(String(16), nullable=False, default="tenant")
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    added_by_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)

    __table_args__ = (
        UniqueConstraint("tenant_id", "phone", name="uq_dnc_tenant_phone"),
    )


class Appointment(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "appointments"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    contact_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True, index=True)
    call_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True)
    staff_member_id: Mapped[uuid.UUID | None] = mapped_column(
        UUIDType, nullable=True, index=True
    )
    location: Mapped[str | None] = mapped_column(String(200), nullable=True)
    service: Mapped[str | None] = mapped_column(String(200), nullable=True)
    status: Mapped[AppointmentStatus] = mapped_column(
        StringEnum(AppointmentStatus),
        nullable=False,
        default=AppointmentStatus.SCHEDULED,
        index=True,
    )
    start_at: Mapped[datetime] = mapped_column(TimestampType, nullable=False, index=True)
    end_at: Mapped[datetime] = mapped_column(TimestampType, nullable=False)
    duration_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    external_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    reminder_sent_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)

    __table_args__ = (
        Index("ix_appointment_tenant_start", "tenant_id", "start_at"),
        Index("ix_appointment_tenant_status", "tenant_id", "status"),
    )


class Callback(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "callbacks"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    contact_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True, index=True)
    call_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True)
    #: Owner-visible reference announced by the assistant ("R-XXXXXXXX"). NULL only for
    #: rows written before Phase 3.1 correctness round. Idempotent retries match on it.
    reference: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    phone: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    status: Mapped[CallbackStatus] = mapped_column(
        StringEnum(CallbackStatus),
        nullable=False,
        default=CallbackStatus.PENDING,
        index=True,
    )
    scheduled_at: Mapped[datetime | None] = mapped_column(
        TimestampType, nullable=True, index=True
    )
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    preferred_language: Mapped[str | None] = mapped_column(String(10), nullable=True)
    assigned_agent_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    completed_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)

    __table_args__ = (
        Index(
            "ix_callback_tenant_status_sched", "tenant_id", "status", "scheduled_at"
        ),
        # One row per (tenant, reference): retried submissions collide here
        # instead of creating duplicate callback records (Phase 3.1 correctness).
        Index("uq_callbacks_tenant_reference", "tenant_id", "reference", unique=True),
    )


class Lead(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "leads"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    contact_id: Mapped[uuid.UUID | None] = mapped_column(
        UUIDType,
        ForeignKey("contacts.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    call_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True)
    status: Mapped[LeadStatus] = mapped_column(
        StringEnum(LeadStatus), nullable=False, default=LeadStatus.NEW, index=True
    )
    stage: Mapped[str | None] = mapped_column(String(64), nullable=True)
    score: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    source: Mapped[str | None] = mapped_column(String(64), nullable=True)
    assigned_to_id: Mapped[uuid.UUID | None] = mapped_column(
        UUIDType, nullable=True, index=True
    )
    qualification: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    next_action_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)

    __table_args__ = (
        Index("ix_lead_tenant_status_score", "tenant_id", "status", "score"),
    )


class Quote(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "quotes"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    contact_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True, index=True)
    lead_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True)
    call_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True)
    reference: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    status: Mapped[QuoteStatus] = mapped_column(
        StringEnum(QuoteStatus), nullable=False, default=QuoteStatus.DRAFT, index=True
    )
    line_items: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    total_cents: Mapped[int] = mapped_column(MoneyCents, nullable=False, default=0)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="EUR")
    valid_until: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)

    __table_args__ = (
        UniqueConstraint("tenant_id", "reference", name="uq_quote_reference"),
    )


class SupportTicket(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "support_tickets"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    contact_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True, index=True)
    call_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True)
    reference: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    subject: Mapped[str] = mapped_column(String(300), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[TicketStatus] = mapped_column(
        StringEnum(TicketStatus), nullable=False, default=TicketStatus.OPEN, index=True
    )
    priority: Mapped[str] = mapped_column(String(16), nullable=False, default="normal", index=True)
    category: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    assigned_to_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True)
    escalated_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    attachments: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)

    __table_args__ = (
        UniqueConstraint("tenant_id", "reference", name="uq_ticket_reference"),
        Index("ix_ticket_tenant_status", "tenant_id", "status"),
    )


class Opportunity(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    """A sales opportunity carried forward from a qualified lead."""

    __tablename__ = "opportunities"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    lead_id: Mapped[uuid.UUID | None] = mapped_column(
        UUIDType,
        ForeignKey("leads.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    contact_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    stage: Mapped[str] = mapped_column(String(64), nullable=False, default="new", index=True)
    value_cents: Mapped[int] = mapped_column(MoneyCents, nullable=False, default=0)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="EUR")
    probability: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    expected_close_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    competitor: Mapped[str | None] = mapped_column(String(200), nullable=True)
    objections: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)


class DataSubjectRequest(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """GDPR-style access/erasure requests. ``kind`` is stored through a bare StringEnum because
    no dedicated Python enum is referenced by the application yet."""

    __tablename__ = "data_subject_requests"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    contact_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True, index=True)
    kind: Mapped[str] = mapped_column(StringEnum(length=64), nullable=False, default="access")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="open", index=True)
    requested_by_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    due_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    export_storage_key: Mapped[str | None] = mapped_column(String(600), nullable=True)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")


__all__ = [
    "Appointment",
    "AppointmentStatus",
    "Callback",
    "CallbackStatus",
    "ConsentType",
    "Contact",
    "ContactConsent",
    "ContactTag",
    "DataSubjectRequest",
    "DncReason",
    "DoNotCallEntry",
    "Lead",
    "LeadStatus",
    "Opportunity",
    "Quote",
    "QuoteStatus",
    "SupportTicket",
    "TicketStatus",
]
