"""Speech-to-text provider contract.

Two shapes of provider exist and the interface supports both:

* **Streaming** — the provider accepts audio frames and emits partial hypotheses as they firm up
  (sherpa-onnx, most cloud APIs). ``capabilities.streaming = True``.
* **Chunked** — the provider needs a complete utterance (faster-whisper, whisper.cpp). The worker
  drives it from the VAD segmenter; ``transcribe_segment`` is the entry point.

The agent loop only ever needs: *partial text* (for early LLM speculation and for the live
transcript UI) and *final text + confidence* (to decide whether to ask for clarification).
"""

from __future__ import annotations

import abc
from collections.abc import AsyncIterator
from typing import Any

from pydantic import BaseModel, Field

from .types import HealthReport, ProviderInfo


class TranscriptionSegment(BaseModel):
    text: str
    start_ms: int = 0
    end_ms: int = 0
    confidence: float | None = None
    #: True when the model flagged this as low-confidence / hallucination-prone (spec §10).
    uncertain: bool = False
    language: str | None = None
    words: list[dict[str, Any]] = Field(default_factory=list)


class TranscriptionResult(BaseModel):
    text: str
    language: str | None = None
    language_probability: float | None = None
    segments: list[TranscriptionSegment] = Field(default_factory=list)
    confidence: float | None = None
    duration_ms: int = 0
    #: end-of-speech -> final transcript, the metric the spec calls out first (spec §14)
    latency_ms: float = 0.0
    provider: str | None = None
    model: str | None = None
    simulated: bool = False


class STTProvider(abc.ABC):
    name: str = "unnamed-stt"

    @abc.abstractmethod
    def info(self) -> ProviderInfo: ...

    @abc.abstractmethod
    async def transcribe_segment(
        self,
        audio: bytes,
        *,
        sample_rate: int = 16000,
        language: str | None = None,
        hotwords: list[str] | None = None,
        prompt: str | None = None,
    ) -> TranscriptionResult:
        """Transcribe one VAD-delimited utterance."""

    @abc.abstractmethod
    async def health(self) -> HealthReport: ...

    def stream(
        self,
        *,
        sample_rate: int = 16000,
        language: str | None = None,
        hotwords: list[str] | None = None,
    ) -> AsyncIterator[TranscriptionSegment]:
        """Streaming recognition. Providers that cannot stream raise via ``info()`` instead."""
        raise NotImplementedError(
            f"{self.name} does not support streaming transcription; "
            "drive it from the VAD segmenter via transcribe_segment()"
        )

    async def aclose(self) -> None:
        return None

    async def warmup(self) -> None:
        """Optional preload (V2.2 Phase B): load the model before the first
        utterance so the first caller doesn't pay the load cost. Providers
        without a load step keep the no-op default."""
        return None
