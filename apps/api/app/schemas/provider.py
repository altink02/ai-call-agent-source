"""Provider / model / voice schemas — the Model & Provider Center and Voice Lab (spec §12, §51, §66)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.models.provider import ProviderKindEnum
from app.schemas.common import ORMModel


class ProviderConfigCreate(BaseModel):
    provider_type: str = Field(min_length=1, max_length=64)
    kind: ProviderKindEnum
    display_name: str = Field(min_length=1, max_length=120)
    base_url: str | None = Field(default=None, max_length=400)
    api_key: str | None = Field(default=None, max_length=4000)
    default_model: str | None = Field(default=None, max_length=160)
    enabled: bool = True
    priority: int = Field(default=100, ge=0, le=10000)
    is_fallback: bool = False
    fallback_order: int = Field(default=0, ge=0, le=100)
    timeout_s: float = Field(default=20.0, gt=0, le=300)
    max_concurrency: int = Field(default=2, ge=1, le=100)
    max_cost_cents_per_day: int | None = Field(default=None, ge=0)
    is_local: bool = True
    model_path: str | None = Field(default=None, max_length=500)
    extra: dict = Field(default_factory=dict)


class ProviderConfigUpdate(BaseModel):
    display_name: str | None = None
    base_url: str | None = None
    api_key: str | None = None
    default_model: str | None = None
    enabled: bool | None = None
    priority: int | None = None
    is_fallback: bool | None = None
    fallback_order: int | None = None
    timeout_s: float | None = None
    max_concurrency: int | None = None
    max_cost_cents_per_day: int | None = None
    extra: dict | None = None


class ProviderConfigPublic(ORMModel):
    """Never includes the credential — only a masked hint (spec §24, §66)."""

    id: uuid.UUID
    provider_type: str
    kind: str
    display_name: str
    base_url: str | None = None
    default_model: str | None = None
    enabled: bool
    priority: int
    is_fallback: bool
    fallback_order: int
    timeout_s: float
    max_concurrency: int
    is_local: bool
    has_credential: bool = False
    credential_hint: str = ""
    last_health_state: str
    last_health_detail: str | None = None
    last_health_at: datetime | None = None
    last_latency_ms: float | None = None
    #: Last genuine inference test (None = never). An HTTP health response is not
    #: inference — Phase 2 keeps the two records apart on purpose.
    last_inference_at: datetime | None = None
    last_inference: dict = Field(default_factory=dict)
    #: Phase 3: non-credential provider settings (e.g. ``context_length`` used
    #: for prompt budgeting). Never contains secrets — credentials live only
    #: in the encrypted ``credential`` column and are never serialised.
    extra: dict = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime


class ProviderTestResult(BaseModel):
    ok: bool
    provider: str
    latency_ms: float | None = None
    detail: str = ""
    #: The model the configuration ASKS for (saved setting — not proof it loaded).
    model: str | None = None
    #: Always the configured request, so clients can compare it with whatever
    #: the provider reports as actually loaded (see ``detail``, e.g. "small loaded").
    requested_model: str | None = None
    sample: str | None = None


class DiscoveredModel(BaseModel):
    """One model as the runtime reports it. Fields are None when unknown — never invented."""

    id: str
    name: str = ""
    size_bytes: int | None = None
    family: str | None = None
    quantization: str | None = None
    #: Where the record came from: "openai_models" (GET /v1/models) or "ollama_tags".
    source: str = "openai_models"


class ProviderModelsResult(BaseModel):
    discovery: str  # ok | unsupported | failed
    provider: str
    endpoint: str  # the owner's own base_url — safe to display, never a credential
    detail: str = ""
    models: list[DiscoveredModel] = Field(default_factory=list)
    #: True when discovery is unavailable and the owner must enter a model id manually.
    manual_entry_required: bool = False


class InferenceTestRequest(BaseModel):
    model: str | None = Field(default=None, max_length=160)
    prompt: str = Field(default="Reply with exactly: OK", max_length=2000)


class InferenceTestResult(BaseModel):
    """A genuine generation request — the only thing that proves a model works."""

    ok: bool
    provider: str
    model: str | None = None
    reply_preview: str = ""
    latency_ms: float | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    simulated: bool = False
    detail: str = ""
    #: True when the outcome was persisted to provider_configs.last_inference.
    recorded: bool = False


class ModelPublic(ORMModel):
    id: uuid.UUID
    model_key: str
    display_name: str
    kind: str
    provider_type: str | None = None
    languages: list[str]
    size_mb: float | None = None
    min_ram_gb: float
    min_vram_gb: float
    context_length: int | None = None
    code_license: str
    weights_license: str | None = None
    commercial_allowed: bool
    license_risk: str
    attribution_required: bool
    license_notes: str | None = None
    is_installed: bool
    is_default: bool
    enabled: bool
    benchmark_latency_ms: float | None = None


class ModelWithFit(ModelPublic):
    """Adds the hardware-fit verdict so the UI can grey out impossible choices (ADR-008)."""

    fits_hardware: bool
    fit_reason: str
    blocked_commercially: bool = False
    blocked_reason: str | None = None


class VoicePublic(ORMModel):
    id: uuid.UUID
    voice_id: str
    name: str
    provider_type: str
    engine: str
    language: str
    language_variant: str | None = None
    gender: str
    style: str | None = None
    sample_url: str | None = None
    size_mb: float | None = None
    supports_speed: bool
    supports_emotion: bool
    default_speed: float
    code_license: str
    weights_license: str | None = None
    commercial_allowed: bool
    license_risk: str
    license_notes: str = ""
    is_clone: bool
    consent_id: uuid.UUID | None = None
    enabled: bool
    latency_ms_p50: float | None = None
    is_default: bool


class VoiceCreate(BaseModel):
    voice_id: str = Field(min_length=1, max_length=160)
    name: str = Field(min_length=1, max_length=200)
    provider_type: str = Field(min_length=1, max_length=64)
    engine: str = Field(default="sherpa-onnx", max_length=64)
    language: str = Field(min_length=2, max_length=16)
    language_variant: str | None = None
    gender: Literal["male", "female", "neutral", "unknown"] = "unknown"
    style: str | None = None
    model_path: str | None = None
    supports_speed: bool = True
    supports_emotion: bool = False
    code_license: str = "UNVERIFIED"
    weights_license: str | None = None
    commercial_allowed: bool = False
    license_risk: Literal["LOW", "MEDIUM", "HIGH", "BLOCKER"] = "BLOCKER"
    license_notes: str = Field(default="", max_length=4000)


class VoiceConsentCreate(BaseModel):
    voice_owner_name: str = Field(min_length=1, max_length=200)
    voice_owner_email: str | None = None
    consent_scope: str = Field(default="", max_length=4000)
    consent_text: str = Field(default="", max_length=20000)
    evidence_url: str | None = None
    expires_at: datetime | None = None


class LicenseAuditResponse(BaseModel):
    commercial_mode: bool
    development_mode: bool
    rejected: list[str]
    high_risk: list[str]
    attribution_required: list[str]
    known_models: int
    warnings: list[str] = Field(default_factory=list)
