"""Provider configuration, encrypted credentials, the model catalogue and voices."""

from __future__ import annotations

import enum
import uuid
from datetime import datetime

from sqlalchemy import Boolean, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, SoftDeleteMixin, TimestampMixin, UUIDPrimaryKeyMixin
from app.db.types import JSONType, MoneyCents, StringEnum, TimestampType, UUIDType


class ProviderKindEnum(str, enum.Enum):
    LLM = "llm"
    STT = "stt"
    TTS = "tts"
    EMBEDDING = "embedding"
    VAD = "vad"
    TURN_DETECTOR = "turn_detector"
    RERANKER = "reranker"
    TELEPHONY = "telephony"
    MESSAGING = "messaging"
    CALENDAR = "calendar"
    CRM = "crm"
    STORAGE = "storage"


class ProviderCredential(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    """A server-side secret. The value is encrypted at rest; only a hint and a prefix are ever
    shown in the UI or returned by the API."""

    __tablename__ = "provider_credentials"

    tenant_id: Mapped[uuid.UUID | None] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    provider_kind: Mapped[ProviderKindEnum] = mapped_column(
        StringEnum(ProviderKindEnum), nullable=False, index=True
    )
    encrypted_value: Mapped[str] = mapped_column(Text, nullable=False)
    key_hint: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    rotated_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)

    __table_args__ = (
        UniqueConstraint("tenant_id", "name", name="uq_credential_tenant_name"),
    )


class ProviderConfig(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "provider_configs"

    tenant_id: Mapped[uuid.UUID | None] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    provider_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    kind: Mapped[ProviderKindEnum] = mapped_column(
        StringEnum(ProviderKindEnum), nullable=False, index=True
    )
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    base_url: Mapped[str | None] = mapped_column(String(400), nullable=True)
    credential_id: Mapped[uuid.UUID | None] = mapped_column(
        UUIDType,
        ForeignKey("provider_credentials.id", ondelete="SET NULL"),
        nullable=True,
    )
    default_model: Mapped[str | None] = mapped_column(String(160), nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    is_fallback: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    fallback_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    timeout_s: Mapped[float] = mapped_column(Float, nullable=False, default=30.0)
    max_concurrency: Mapped[int] = mapped_column(Integer, nullable=False, default=4)
    max_cost_cents_per_day: Mapped[int | None] = mapped_column(MoneyCents, nullable=True)
    rate_limit_per_minute: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_local: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    model_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    extra: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    last_health_state: Mapped[str] = mapped_column(
        String(20), nullable=False, default="unknown"
    )
    last_health_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_health_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    last_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    #: When the last *genuine inference* test ran (POST /providers/{id}/inference-test).
    #: Distinct from last_health_at: an HTTP 200 is not a model generating text.
    last_inference_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    last_inference: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict, server_default="{}")

    __table_args__ = (
        UniqueConstraint("tenant_id", "display_name", name="uq_provider_config_tenant_name"),
        Index(
            "ix_provider_config_tenant_kind_enabled", "tenant_id", "kind", "enabled"
        ),
    )


class ModelConfig(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    """One row per known model. Global catalogue rows have ``tenant_id IS NULL``; a tenant row
    overrides the global entry for that tenant only."""

    __tablename__ = "model_configs"

    tenant_id: Mapped[uuid.UUID | None] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    model_key: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    display_name: Mapped[str] = mapped_column(String(200), nullable=False)
    kind: Mapped[ProviderKindEnum] = mapped_column(
        StringEnum(ProviderKindEnum), nullable=False, index=True
    )
    provider_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    languages: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    size_mb: Mapped[float | None] = mapped_column(Float, nullable=True)
    min_ram_gb: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    min_vram_gb: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    context_length: Mapped[int | None] = mapped_column(Integer, nullable=True)
    code_license: Mapped[str] = mapped_column(String(120), nullable=False, default="unknown")
    weights_license: Mapped[str | None] = mapped_column(String(120), nullable=True)
    commercial_allowed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    license_risk: Mapped[str] = mapped_column(String(16), nullable=False, default="UNKNOWN")
    attribution_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    license_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_installed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    download_url: Mapped[str | None] = mapped_column(String(600), nullable=True)
    local_path: Mapped[str | None] = mapped_column(String(600), nullable=True)
    checksum_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    installed_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    benchmark_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    benchmark_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    __table_args__ = (
        UniqueConstraint("tenant_id", "model_key", "kind", name="uq_model_tenant_key_kind"),
        Index("ix_model_kind_default", "kind", "is_default"),
    )


class UsageRecord(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One metered period of consumption. Unique per (tenant, period_start) so re-aggregation
    is idempotent."""

    __tablename__ = "usage_records"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    period_start: Mapped[datetime] = mapped_column(
        TimestampType, nullable=False, index=True
    )
    period_end: Mapped[datetime] = mapped_column(TimestampType, nullable=False)
    call_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    llm_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    stt_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    tts_characters: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    storage_mb: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    external_cost_cents: Mapped[int] = mapped_column(MoneyCents, nullable=False, default=0)
    local_compute_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    __table_args__ = (
        UniqueConstraint("tenant_id", "period_start", name="uq_usage_tenant_period"),
    )


class VoiceConsent(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Recorded permission to use a specific person's voice. Required before any clone."""

    __tablename__ = "voice_consents"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    voice_owner_name: Mapped[str] = mapped_column(String(200), nullable=False)
    voice_owner_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    consent_scope: Mapped[str] = mapped_column(Text, nullable=False, default="")
    consent_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    evidence_url: Mapped[str | None] = mapped_column(String(600), nullable=True)
    signed_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    recorded_by_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True)


class Voice(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "voices"

    tenant_id: Mapped[uuid.UUID | None] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    voice_id: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    provider_type: Mapped[str] = mapped_column(String(64), nullable=False, default="offline")
    engine: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    language: Mapped[str] = mapped_column(String(16), nullable=False, default="mul", index=True)
    language_variant: Mapped[str | None] = mapped_column(String(32), nullable=True)
    gender: Mapped[str] = mapped_column(String(16), nullable=False, default="unknown")
    style: Mapped[str | None] = mapped_column(String(64), nullable=True)
    sample_url: Mapped[str | None] = mapped_column(String(600), nullable=True)
    model_path: Mapped[str | None] = mapped_column(String(600), nullable=True)
    size_mb: Mapped[float | None] = mapped_column(Float, nullable=True)
    supports_speed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    supports_emotion: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    default_speed: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    code_license: Mapped[str] = mapped_column(String(120), nullable=False, default="unknown")
    weights_license: Mapped[str | None] = mapped_column(String(120), nullable=True)
    commercial_allowed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    license_risk: Mapped[str] = mapped_column(String(16), nullable=False, default="UNKNOWN")
    license_notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    is_clone: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    consent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUIDType,
        ForeignKey("voice_consents.id", ondelete="SET NULL"),
        nullable=True,
    )
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    latency_ms_p50: Mapped[float | None] = mapped_column(Float, nullable=True)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    __table_args__ = (
        UniqueConstraint("tenant_id", "voice_id", name="uq_voice_tenant_voice_id"),
        Index("ix_voice_language_enabled", "language", "enabled"),
    )


__all__ = [
    "ModelConfig",
    "ProviderConfig",
    "ProviderCredential",
    "ProviderKindEnum",
    "UsageRecord",
    "Voice",
    "VoiceConsent",
]
