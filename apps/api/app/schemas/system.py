"""System, capability, hardware and analytics schemas (spec §14, §22, §34, §75)."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, EmailStr, Field

from app.schemas.common import ORMModel


class HardwareResponse(BaseModel):
    os_name: str
    os_version: str
    arch: str
    cpu_name: str
    cpu_cores: int
    cpu_threads: int
    #: False when ``cpu_cores`` is actually the logical processor count because physical cores
    #: could not be probed. Callers must not present an inexact figure as exact.
    cpu_cores_exact: bool = True
    ram_total_gb: float
    ram_available_gb: float
    disk_free_gb: float
    disk_total_gb: float
    profile: str
    warnings: list[str] = Field(default_factory=list)
    recommended_concurrent_calls: int
    gpus: list[dict] = Field(default_factory=list)
    summary: str
    #: Honest statement of what this machine can and cannot do (ADR-011).
    degraded_reasons: list[str] = Field(default_factory=list)


class ChannelReadiness(BaseModel):
    """Readiness of ONE delivery channel, independent of every other channel.

    This exists because readiness used to be a single global verdict driven by LiveKit and
    SIP: with audio transport off, the text console, knowledge search, campaigns and
    evaluations all looked "unavailable" even though they work. Each channel now answers
    for itself — ready, and if not ready, exactly what is missing.
    """

    ready: bool
    detail: str = ""


class CapabilitiesResponse(BaseModel):
    """What the running instance can actually do right now.

    The dashboard uses this to disable features rather than letting a user click into a
    dead end.
    """

    profile: str
    degraded: bool
    degraded_reasons: list[str] = Field(default_factory=list)
    features: dict[str, bool] = Field(default_factory=dict)
    providers: dict[str, list[str]] = Field(default_factory=dict)
    external_ai_configured: bool = False
    livekit_enabled: bool = False
    sip_enabled: bool = False
    local_models_installed: list[str] = Field(default_factory=list)
    channels: dict[str, ChannelReadiness] = Field(default_factory=dict)


class DashboardSummary(BaseModel):
    calls_today: int = 0
    calls_yesterday: int = 0
    inbound_today: int = 0
    outbound_today: int = 0
    answer_rate: float | None = None
    average_duration_seconds: float | None = None
    successful_outcomes: int = 0
    conversions: int = 0
    transfers: int = 0
    failures: int = 0
    average_latency_ms: float | None = None
    external_cost_cents: int = 0
    local_compute_seconds: int = 0
    language_distribution: dict[str, int] = Field(default_factory=dict)
    outcome_distribution: dict[str, int] = Field(default_factory=dict)
    live_calls: int = 0
    active_agents: int = 0
    data_available: bool = True


class TimeseriesPoint(BaseModel):
    bucket: str
    value: float


class AnalyticsResponse(BaseModel):
    metric: str
    granularity: str
    points: list[TimeseriesPoint] = Field(default_factory=list)
    total: float = 0.0


class AuditLogPublic(ORMModel):
    id: object
    action: str
    resource_type: str
    resource_id: str | None = None
    actor_email: str | None = None
    actor_type: str
    description: str
    ip_address: str | None = None
    request_id: str | None = None
    success: bool
    created_at: datetime


class TenantPublic(ORMModel):
    id: object
    name: str
    slug: str
    status: str
    country_code: str
    timezone: str
    default_locale: str
    recording_enabled: bool
    disclosure_required: bool
    max_agents: int
    max_concurrent_calls: int
    monthly_minutes_quota: int
    created_at: datetime


class TenantCreateRequest(BaseModel):
    """Onboard a new organisation (spec §24, §50).

    Platform-operator only. Deliberately does **not** accept a password: an owner account is
    invited, not created with a credential chosen by an operator. That keeps the operator out of
    the customer's credential path and reuses the already-audited invite flow.
    """

    name: str = Field(min_length=2, max_length=160)
    slug: str | None = Field(default=None, max_length=80, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    owner_email: EmailStr
    owner_full_name: str = Field(default="", max_length=160)
    country_code: str = Field(default="DE", min_length=2, max_length=2)
    timezone: str = Field(default="Europe/Berlin", max_length=64)
    default_locale: str = Field(default="de", max_length=8)
    plan_key: str = Field(default="local", max_length=40)
    max_agents: int | None = Field(default=None, ge=1, le=10_000)
    max_concurrent_calls: int | None = Field(default=None, ge=1, le=10_000)
    monthly_minutes_quota: int | None = Field(default=None, ge=0)


class TenantCreatedResponse(BaseModel):
    """The new organisation plus a one-time invite link for its owner.

    ``accept_url`` is returned exactly once. In production it would be e-mailed; the platform
    never stores the raw token (only its hash), so it cannot be re-read later.
    """

    tenant: TenantPublic
    owner_email: str
    owner_role: str = "owner"
    invite_id: str
    accept_url: str
    expires_at: datetime
    note: str
