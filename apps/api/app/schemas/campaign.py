"""Campaign and campaign-contact schemas (spec §27, §40)."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from app.models.campaign import CampaignStatus, ContactState
from app.schemas.common import ORMModel


class CampaignCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)
    agent_id: uuid.UUID
    trunk_id: uuid.UUID | None = None
    start_at: datetime | None = None
    end_at: datetime | None = None
    #: [{"start": "09:00", "end": "17:00"}] in the campaign's local time.
    calling_window: list[dict] = Field(default_factory=lambda: [{"start": "09:00", "end": "17:00"}])
    allowed_weekdays: list[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4])
    respect_contact_timezone: bool = True
    max_concurrency: int = Field(default=1, ge=1, le=200)
    max_retries: int = Field(default=2, ge=0, le=10)
    retry_spacing_minutes: int = Field(default=180, ge=5, le=10080)
    skip_dnc: bool = True
    require_consent: bool = True


class CampaignUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    start_at: datetime | None = None
    end_at: datetime | None = None
    calling_window: list[dict] | None = None
    allowed_weekdays: list[int] | None = None
    respect_contact_timezone: bool | None = None
    max_concurrency: int | None = Field(default=None, ge=1, le=200)
    max_retries: int | None = Field(default=None, ge=0, le=10)
    retry_spacing_minutes: int | None = Field(default=None, ge=5, le=10080)
    skip_dnc: bool | None = None
    require_consent: bool | None = None


class CampaignPublic(ORMModel):
    id: uuid.UUID
    agent_id: uuid.UUID
    trunk_id: uuid.UUID | None = None
    name: str
    description: str
    status: CampaignStatus
    start_at: datetime | None = None
    end_at: datetime | None = None
    calling_window: list = Field(default_factory=list)
    allowed_weekdays: list = Field(default_factory=list)
    respect_contact_timezone: bool
    max_concurrency: int
    max_retries: int
    retry_spacing_minutes: int
    skip_dnc: bool
    require_consent: bool
    total_contacts: int
    completed_contacts: int
    failed_contacts: int
    stats: dict = Field(default_factory=dict)
    created_at: datetime


class CampaignContactPublic(ORMModel):
    id: uuid.UUID
    campaign_id: uuid.UUID
    contact_id: uuid.UUID | None = None
    phone: str
    timezone: str | None = None
    state: ContactState
    attempts: int
    last_attempt_at: datetime | None = None
    next_attempt_at: datetime | None = None
    call_id: uuid.UUID | None = None
    skip_reason: str | None = None
    variables: dict = Field(default_factory=dict)
    created_at: datetime


class CampaignContactsAdd(BaseModel):
    contact_ids: list[uuid.UUID] = Field(default_factory=list)
    #: Raw numbers for a one-off list that is not in the CRM yet.
    phones: list[str] = Field(default_factory=list)
    default_timezone: str | None = None
    variables: dict = Field(default_factory=dict)
    #: Run the compliance and DNC filters and report what would be skipped.
    dry_run: bool = True


class CampaignContactsAddResult(BaseModel):
    requested: int
    added: int
    skipped: int
    skipped_detail: list[dict] = Field(default_factory=list)
    dry_run: bool = True


class CampaignActionResponse(BaseModel):
    campaign_id: uuid.UUID
    status: str
    detail: str = ""
    blocked_reason: str | None = None
    compliance_checked: bool = False
    simulated: bool = True
