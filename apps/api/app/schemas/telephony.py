"""SIP trunk, phone number, routing rule and business-hours schemas (spec §28, §29, §49)."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from app.models.telephony import RoutingRuleType, TrunkDirection
from app.schemas.common import ORMModel


class SipTrunkCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    direction: TrunkDirection = TrunkDirection.BOTH
    host: str = Field(min_length=1, max_length=255)
    port: int = Field(default=5060, ge=1, le=65535)
    transport: str = Field(default="udp", max_length=8)
    auth_username: str | None = Field(default=None, max_length=160)
    #: Write-only. Stored encrypted, never returned (spec §24).
    auth_password: str | None = Field(default=None, max_length=500)
    from_number: str | None = Field(default=None, max_length=40)
    from_domain: str | None = Field(default=None, max_length=255)
    caller_id_name: str | None = Field(default=None, max_length=120)
    allowed_codecs: list[str] = Field(default_factory=lambda: ["opus", "pcmu", "pcma"])
    allowed_ips: list[str] = Field(default_factory=list)
    max_concurrent_calls: int = Field(default=2, ge=1, le=1000)
    enabled: bool = True


class SipTrunkUpdate(BaseModel):
    name: str | None = None
    direction: TrunkDirection | None = None
    host: str | None = None
    port: int | None = Field(default=None, ge=1, le=65535)
    transport: str | None = None
    auth_username: str | None = None
    auth_password: str | None = None
    from_number: str | None = None
    from_domain: str | None = None
    caller_id_name: str | None = None
    allowed_codecs: list[str] | None = None
    allowed_ips: list[str] | None = None
    max_concurrent_calls: int | None = Field(default=None, ge=1, le=1000)
    enabled: bool | None = None


class SipTrunkPublic(ORMModel):
    id: uuid.UUID
    name: str
    direction: TrunkDirection
    host: str
    port: int
    transport: str
    auth_username: str | None = None
    from_number: str | None = None
    from_domain: str | None = None
    caller_id_name: str | None = None
    allowed_codecs: list[str] = Field(default_factory=list)
    allowed_ips: list[str] = Field(default_factory=list)
    max_concurrent_calls: int
    enabled: bool
    has_credential: bool = False
    last_registered_at: datetime | None = None
    last_test_ok: bool | None = None
    last_test_detail: str | None = None
    created_at: datetime


class PhoneNumberCreate(BaseModel):
    number: str = Field(min_length=3, max_length=40)
    label: str = Field(default="", max_length=160)
    trunk_id: uuid.UUID | None = None
    country_code: str | None = Field(default=None, max_length=2)
    is_test_number: bool = False
    default_agent_id: uuid.UUID | None = None
    default_language: str | None = Field(default=None, max_length=8)
    enabled: bool = True


class PhoneNumberUpdate(BaseModel):
    label: str | None = None
    trunk_id: uuid.UUID | None = None
    is_test_number: bool | None = None
    default_agent_id: uuid.UUID | None = None
    default_language: str | None = None
    enabled: bool | None = None


class PhoneNumberPublic(ORMModel):
    id: uuid.UUID
    number: str
    label: str
    trunk_id: uuid.UUID | None = None
    country_code: str | None = None
    is_test_number: bool
    default_agent_id: uuid.UUID | None = None
    default_language: str | None = None
    enabled: bool
    created_at: datetime


class RoutingRuleCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    rule_type: RoutingRuleType
    priority: int = Field(default=100, ge=0, le=10000)
    enabled: bool = True
    conditions: dict = Field(default_factory=dict)
    action: dict = Field(default_factory=dict)


class RoutingRuleUpdate(BaseModel):
    name: str | None = None
    priority: int | None = Field(default=None, ge=0, le=10000)
    enabled: bool | None = None
    conditions: dict | None = None
    action: dict | None = None


class RoutingRulePublic(ORMModel):
    id: uuid.UUID
    name: str
    rule_type: RoutingRuleType
    priority: int
    enabled: bool
    conditions: dict = Field(default_factory=dict)
    action: dict = Field(default_factory=dict)
    created_at: datetime


class BusinessHoursUpsert(BaseModel):
    name: str = Field(default="default", max_length=120)
    timezone: str = Field(default="Europe/Berlin", max_length=64)
    #: {"monday": [{"start": "09:00", "end": "17:00"}], ...}
    weekly: dict = Field(default_factory=dict)
    holidays: list[dict] = Field(default_factory=list)
    after_hours_action: dict = Field(default_factory=dict)


class BusinessHoursPublic(ORMModel):
    id: uuid.UUID
    name: str
    timezone: str
    weekly: dict = Field(default_factory=dict)
    holidays: list[dict] = Field(default_factory=list)
    after_hours_action: dict = Field(default_factory=dict)
    created_at: datetime


class TrunkTestRequest(BaseModel):
    #: Optional override so an admin can probe a number without placing a real call.
    test_number: str | None = Field(default=None, max_length=40)
    dry_run: bool = True


class TrunkTestResponse(BaseModel):
    ok: bool
    reachable: bool = False
    registered: bool = False
    latency_ms: float | None = None
    detail: str = ""
    simulated: bool = True
    checks: list[dict] = Field(default_factory=list)


class TelephonyStatusResponse(BaseModel):
    """Honest answer to 'can this instance actually make a phone call?' (ADR-011)."""

    livekit_configured: bool = False
    livekit_reachable: bool | None = None
    sip_configured: bool = False
    sip_reachable: bool | None = None
    coturn_configured: bool = False
    trunks: int = 0
    enabled_trunks: int = 0
    phone_numbers: int = 0
    can_place_calls: bool = False
    can_receive_calls: bool = False
    webrtc_test_calls_available: bool = True
    degraded_reasons: list[str] = Field(default_factory=list)
