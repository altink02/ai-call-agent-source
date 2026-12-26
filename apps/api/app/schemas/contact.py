"""Contact, consent, DNC, lead and CRM schemas (spec §26, §27, §38)."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field, field_validator

from app.models.contact import (
    AppointmentStatus,
    CallbackStatus,
    ConsentType,
    DncReason,
    LeadStatus,
    QuoteStatus,
    TicketStatus,
)
from app.schemas.common import ORMModel


class ContactCreate(BaseModel):
    first_name: str = Field(default="", max_length=120)
    last_name: str = Field(default="", max_length=120)
    company: str | None = Field(default=None, max_length=200)
    phone: str = Field(min_length=3, max_length=40)
    phone_alt: str | None = Field(default=None, max_length=40)
    email: str | None = Field(default=None, max_length=254)
    language: str = Field(default="de", max_length=8)
    timezone: str | None = Field(default=None, max_length=64)
    address: dict = Field(default_factory=dict)
    is_vip: bool = False
    source: str | None = Field(default=None, max_length=80)
    external_id: str | None = Field(default=None, max_length=120)
    custom_fields: dict = Field(default_factory=dict)
    notes: str = Field(default="", max_length=8000)
    tags: list[str] = Field(default_factory=list)


class ContactUpdate(BaseModel):
    first_name: str | None = None
    last_name: str | None = None
    company: str | None = None
    phone: str | None = None
    phone_alt: str | None = None
    email: str | None = None
    language: str | None = None
    timezone: str | None = None
    address: dict | None = None
    is_vip: bool | None = None
    is_blocked: bool | None = None
    custom_fields: dict | None = None
    notes: str | None = None


class ContactTagPublic(ORMModel):
    id: uuid.UUID
    tag: str
    color: str | None = None


class ContactPublic(ORMModel):
    id: uuid.UUID
    first_name: str
    last_name: str
    company: str | None = None
    phone: str
    phone_alt: str | None = None
    email: str | None = None
    language: str
    timezone: str | None = None
    is_vip: bool
    is_blocked: bool
    source: str | None = None
    external_id: str | None = None
    notes: str
    last_contacted_at: datetime | None = None
    call_count: int
    created_at: datetime
    #: WhatsApp call-permission snapshot (null when no record exists) — the
    #: dispatch gate's state surfaced so the UI can show why a contact cannot
    #: be dialled yet. Populated by the list endpoint in one batched query.
    wa_call_permission: dict | None = None


class ContactDetail(ContactPublic):
    address: dict = Field(default_factory=dict)
    custom_fields: dict = Field(default_factory=dict)
    tags: list[ContactTagPublic] = Field(default_factory=list)
    consents: list[dict] = Field(default_factory=list)
    is_on_dnc: bool = False


class ConsentCreate(BaseModel):
    consent_type: ConsentType
    granted: bool = True
    source: str | None = Field(default=None, max_length=80)
    evidence: str | None = Field(default=None, max_length=4000)
    call_id: uuid.UUID | None = None


class DncCreate(BaseModel):
    phone: str = Field(min_length=3, max_length=40)
    reason: DncReason = DncReason.CALLER_REQUEST
    scope: str = Field(default="tenant", max_length=40)
    note: str | None = Field(default=None, max_length=2000)
    expires_at: datetime | None = None


class DncPublic(ORMModel):
    id: uuid.UUID
    phone: str
    reason: DncReason
    scope: str
    note: str | None = None
    expires_at: datetime | None = None
    created_at: datetime


class ContactImportRequest(BaseModel):
    """CSV import. Rows are validated before anything is written (spec §26)."""

    csv_text: str = Field(min_length=1, max_length=5_000_000)
    has_header: bool = True
    default_language: str = Field(default="de", max_length=8)
    #: Column name -> contact field. When omitted, the header names are used directly.
    column_map: dict[str, str] = Field(default_factory=dict)
    #: Skip numbers present on the do-not-call list instead of failing the row.
    skip_dnc: bool = True
    dry_run: bool = True


class ContactImportResult(BaseModel):
    total_rows: int
    imported: int
    skipped: int
    failed: int
    errors: list[str] = Field(default_factory=list)
    dry_run: bool = True
    preview: list[dict] = Field(default_factory=list)


class LeadPublic(ORMModel):
    id: uuid.UUID
    contact_id: uuid.UUID | None = None
    call_id: uuid.UUID | None = None
    status: LeadStatus
    stage: str | None = None
    score: int | None = None
    source: str | None = None
    qualification: dict = Field(default_factory=dict)
    notes: str
    next_action_at: datetime | None = None
    created_at: datetime


class LeadCreate(BaseModel):
    contact_id: uuid.UUID | None = None
    call_id: uuid.UUID | None = None
    status: LeadStatus = LeadStatus.NEW
    stage: str | None = None
    score: int | None = Field(default=None, ge=0, le=100)
    source: str | None = None
    qualification: dict = Field(default_factory=dict)
    notes: str = ""


class LeadUpdate(BaseModel):
    status: LeadStatus | None = None
    stage: str | None = None
    score: int | None = Field(default=None, ge=0, le=100)
    qualification: dict | None = None
    notes: str | None = None
    next_action_at: datetime | None = None
    assigned_to_id: uuid.UUID | None = None


class AppointmentPublic(ORMModel):
    id: uuid.UUID
    contact_id: uuid.UUID | None = None
    call_id: uuid.UUID | None = None
    location: str | None = None
    service: str | None = None
    status: AppointmentStatus
    start_at: datetime
    end_at: datetime
    duration_minutes: int
    notes: str
    created_at: datetime


class SupportTicketPublic(ORMModel):
    id: uuid.UUID
    contact_id: uuid.UUID | None = None
    call_id: uuid.UUID | None = None
    reference: str
    subject: str
    status: TicketStatus
    priority: str
    category: str | None = None
    created_at: datetime


class CallbackPublic(ORMModel):
    id: uuid.UUID
    contact_id: uuid.UUID | None = None
    call_id: uuid.UUID | None = None
    reference: str | None = None
    phone: str
    status: CallbackStatus
    scheduled_at: datetime | None = None
    reason: str | None = None
    preferred_language: str | None = None
    attempts: int
    created_at: datetime


class QuotePublic(ORMModel):
    id: uuid.UUID
    contact_id: uuid.UUID | None = None
    lead_id: uuid.UUID | None = None
    reference: str
    status: QuoteStatus
    line_items: list = Field(default_factory=list)
    total_cents: int
    currency: str
    valid_until: datetime | None = None
    created_at: datetime


class PhoneNormalizeRequest(BaseModel):
    phone: str
    default_region: str = Field(default="DE", max_length=2)


class PhoneNormalizeResponse(BaseModel):
    input: str
    e164: str | None = None
    valid: bool
    region: str | None = None
    country_code: str | None = None
    national: str | None = None
    detail: str = ""


class DncCheckResponse(BaseModel):
    phone: str
    blocked: bool
    reason: str | None = None
    scope: str | None = None
    expires_at: datetime | None = None
    checked_globally: bool = True
    checked_tenant: bool = True

    @field_validator("phone")
    @classmethod
    def _strip(cls, value: str) -> str:
        return value.strip()
