"""Text-to-speech provider contract.

The telephone use case cares about **time to first audio chunk**, not total synthesis time, so
``synthesize_stream`` is the primary method: the worker starts playing the first sentence while
the rest is still being generated.

``Voice`` carries the licence metadata for the *voice weights*, which are audited separately from
the engine (see THIRD_PARTY_LICENSE_AUDIT §5). A voice with ``license.safe_for_commercial == False``
is selectable in development mode only and is blocked when ``COMMERCIAL_MODE=true``.
"""

from __future__ import annotations

import abc
import enum
from collections.abc import AsyncIterator

from pydantic import BaseModel, Field

from .types import HealthReport, LicenseInfo, ProviderInfo


class VoiceGender(str, enum.Enum):
    MALE = "male"
    FEMALE = "female"
    NEUTRAL = "neutral"
    UNKNOWN = "unknown"


class Voice(BaseModel):
    """A selectable voice. The Voice Lab UI renders exactly these fields (spec §12)."""

    id: str
    name: str
    provider: str
    language: str
    gender: str = "unknown"
    style: str | None = None
    sample_url: str | None = None
    license: LicenseInfo = Field(default_factory=LicenseInfo)
    supports_speed: bool = False
    supports_emotion: bool = False
    is_clone: bool = False
    #: Consent record id — required for cloned voices (spec §2, §12).
    consent_id: str | None = None
    #: Measured, not guessed. Populated by the TTS benchmark.
    latency_ms_p50: float | None = None
    size_mb: float | None = None
    local: bool = True

    @property
    def usable_commercially(self) -> bool:
        return self.license.safe_for_commercial and (not self.is_clone or bool(self.consent_id))


class SynthesisRequest(BaseModel):
    text: str
    voice_id: str
    language: str = "de"
    speed: float = 1.0
    pitch: float = 0.0
    emotion: str | None = None
    sample_rate: int = 24000
    output_format: str = "pcm_s16le"
    timeout_s: float = 20.0
    call_id: str | None = None
    tenant_id: str | None = None


class AudioChunk(BaseModel):
    data: bytes
    sample_rate: int = 24000
    channels: int = 1
    #: ms since synthesis started — feeds the latency waterfall.
    elapsed_ms: float = 0.0
    is_final: bool = False


class TTSProvider(abc.ABC):
    name: str = "unnamed-tts"

    @abc.abstractmethod
    def info(self) -> ProviderInfo: ...

    @abc.abstractmethod
    async def list_voices(self, language: str | None = None) -> list[Voice]:
        """Enumerate installed voices with their licence metadata."""

    @abc.abstractmethod
    def synthesize_stream(self, request: SynthesisRequest) -> AsyncIterator[AudioChunk]:
        """Yield audio incrementally. Must not wait for the full utterance."""

    @abc.abstractmethod
    async def health(self) -> HealthReport: ...

    async def synthesize(self, request: SynthesisRequest) -> bytes:
        """Whole-utterance convenience wrapper (benchmarks, voice samples)."""
        buffer = bytearray()
        async for chunk in self.synthesize_stream(request):
            buffer.extend(chunk.data)
        return bytes(buffer)

    async def aclose(self) -> None:
        return None
