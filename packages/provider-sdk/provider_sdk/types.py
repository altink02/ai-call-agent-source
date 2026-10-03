"""Shared provider metadata types.

Everything a provider must declare about itself — including its *licence* — lives here.
The licence fields are not decoration: `ProviderRouter` refuses to route to a provider whose
licence forbids commercial use when ``COMMERCIAL_MODE=true`` (see ADR-007 and the
THIRD_PARTY_LICENSE_AUDIT).
"""

from __future__ import annotations

import enum
import time
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, Field

# --------------------------------------------------------------------------------------
# Enumerations
# --------------------------------------------------------------------------------------


class ProviderKind(str, enum.Enum):
    LLM = "llm"
    STT = "stt"
    TTS = "tts"
    EMBEDDING = "embedding"
    RERANKER = "reranker"
    VAD = "vad"
    TURN_DETECTOR = "turn_detector"
    TELEPHONY = "telephony"
    STORAGE = "storage"
    MESSAGING = "messaging"
    CALENDAR = "calendar"
    CRM = "crm"


class LicenseRisk(str, enum.Enum):
    LOW = "LOW"  # permissive, no conditions
    MEDIUM = "MEDIUM"  # permissive + attribution / naming / jurisdiction conditions
    HIGH = "HIGH"  # copyleft, or network-copyleft, or distribution-sensitive
    BLOCKER = "BLOCKER"  # non-commercial or unknown -> must never reach a commercial build


class DeploymentMode(str, enum.Enum):
    LOCAL = "local"  # runs on our own hardware
    SELF_HOSTED = "self_hosted"
    EXTERNAL = "external"  # third-party API over the network


class HealthState(str, enum.Enum):
    UNKNOWN = "unknown"
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    DOWN = "down"


class Modality(str, enum.Enum):
    TEXT = "text"
    AUDIO = "audio"
    IMAGE = "image"


# --------------------------------------------------------------------------------------
# Licence descriptor
# --------------------------------------------------------------------------------------


class LicenseInfo(BaseModel):
    """Licence facts about a provider implementation **and** its weights.

    A repository's code licence says nothing about its model weights — the two are recorded
    separately because that distinction is where most of this project's legal risk lives.
    """

    code_license: str = "UNVERIFIED"
    weights_license: str | None = None
    commercial_allowed: bool = False
    attribution_required: bool = False
    redistribution_allowed: bool = True
    saas_allowed: bool = True
    derivative_restrictions: str | None = None
    risk: LicenseRisk = LicenseRisk.BLOCKER
    notes: str | None = None

    @property
    def safe_for_commercial(self) -> bool:
        """Conservative gate used by the router and by CI."""
        return (
            self.commercial_allowed
            and self.risk is not LicenseRisk.BLOCKER
            and self.code_license.upper() != "UNVERIFIED"
        )


# --------------------------------------------------------------------------------------
# Capabilities
# --------------------------------------------------------------------------------------


class ProviderCapabilities(BaseModel):
    """What a provider can actually do. Drives routing, UI affordances and validation."""

    streaming: bool = False
    tool_calling: bool = False
    json_mode: bool = False
    structured_output: bool = False
    cancellation: bool = True
    languages: list[str] = Field(default_factory=list)  # BCP-47 / ISO-639-1
    sample_rates: list[int] = Field(default_factory=list)
    # NOTE: default_factory must be a callable. A bare list literal here raises
    # "'list' object is not callable" the first time a ProviderCapabilities is constructed.
    input_modalities: list[Modality] = Field(default_factory=lambda: [Modality.TEXT])
    output_modalities: list[Modality] = Field(default_factory=lambda: [Modality.TEXT])
    max_input_tokens: int | None = None
    max_output_tokens: int | None = None
    supports_speed: bool = False
    supports_emotion: bool = False
    supports_voice_cloning: bool = False
    supports_dtmf: bool = False
    supports_transfer: bool = False
    supports_recording: bool = False


# --------------------------------------------------------------------------------------
# Provider info / health
# --------------------------------------------------------------------------------------


class ProviderInfo(BaseModel):
    name: str
    kind: ProviderKind
    version: str = "0.0.0"
    deployment: DeploymentMode = DeploymentMode.LOCAL
    license: LicenseInfo = Field(default_factory=LicenseInfo)
    capabilities: ProviderCapabilities = Field(default_factory=ProviderCapabilities)
    #: Hardware floor for local providers, used by the hardware-aware selector (ADR-008).
    min_ram_gb: float = 0.0
    min_vram_gb: float = 0.0
    description: str | None = None
    #: True for the built-in stand-ins (scripted LLM, tone TTS, energy VAD, hashing embedding,
    #: console messaging). Any result produced by a simulated provider must be reported as such —
    #: see spec §61 on never claiming an implementation that does not exist.
    simulated: bool = False

    @property
    def is_local(self) -> bool:
        """True when the provider runs on our own hardware rather than over the network."""
        return self.deployment in (DeploymentMode.LOCAL, DeploymentMode.SELF_HOSTED)


class HealthReport(BaseModel):
    state: HealthState = HealthState.UNKNOWN
    latency_ms: float | None = None
    detail: str | None = None
    checked_at: float = Field(default_factory=time.time)

    @property
    def ok(self) -> bool:
        return self.state is HealthState.HEALTHY


# --------------------------------------------------------------------------------------
# Cost model — local inference is never "free", it is just not billed per token
# --------------------------------------------------------------------------------------


class CostModel(BaseModel):
    """Per-unit cost. Local providers report compute cost, external ones report money."""

    unit: Literal["token", "second", "character", "request", "minute"] = "request"
    price_per_unit_usd: float = 0.0
    #: Rough local compute estimate, kept separate so the dashboard can show "€0 API cost,
    #: X minutes of compute" (spec §42).
    local_compute_seconds_per_unit: float = 0.0


# --------------------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------------------


@dataclass(slots=True)
class ProviderCallStats:
    """Lightweight per-call accounting, aggregated into `call_metrics`."""

    provider: str
    kind: ProviderKind
    calls: int = 0
    errors: int = 0
    total_ms: float = 0.0
    units: float = 0.0
    extra: dict[str, Any] = field(default_factory=dict)

    def record(self, elapsed_ms: float, units: float = 0.0) -> None:
        self.calls += 1
        self.total_ms += elapsed_ms
        self.units += units

    @property
    def avg_ms(self) -> float:
        return self.total_ms / self.calls if self.calls else 0.0
