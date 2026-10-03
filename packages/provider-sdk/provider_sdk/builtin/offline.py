"""Offline / dependency-free providers.

These exist so the platform is **runnable and testable on any machine**, including one with no
GPU, no model files and no network. They are honest about what they are:

* every result carries ``simulated=True``
* :meth:`info` sets ``license.notes`` explaining the limitation
* the API surfaces ``simulated`` to the UI, so nothing pretends to be a real model

They are **not** a substitute for real STT/TTS/LLM. They are what makes it possible to test the
call state machine, the tool executor, the compliance engine and the whole API surface on a
2-core laptop (ADR-011).
"""

from __future__ import annotations

import asyncio
import hashlib
import math
import re
import time
from collections.abc import AsyncIterator

from ..embedding import EmbeddingProvider, EmbeddingResult
from ..llm import (
    ChatMessage,
    ChatRole,
    FinishReason,
    LLMChunk,
    LLMProvider,
    LLMRequest,
    LLMResponse,
    TokenUsage,
    ToolCall,
)
from ..stt import STTProvider, TranscriptionResult, TranscriptionSegment
from ..tts import AudioChunk, SynthesisRequest, TTSProvider, Voice
from ..types import (
    DeploymentMode,
    HealthReport,
    HealthState,
    LicenseInfo,
    LicenseRisk,
    Modality,
    ProviderCapabilities,
    ProviderInfo,
    ProviderKind,
)
from ..vad import SpeechState, VADFrame, VADProvider

_SIMULATED_LICENSE = LicenseInfo(
    code_license="MIT",
    weights_license=None,
    commercial_allowed=True,
    risk=LicenseRisk.LOW,
    notes="No model weights — this is a deterministic in-process simulation for development.",
)


# --------------------------------------------------------------------------------------
# LLM
# --------------------------------------------------------------------------------------


class ScriptedLLM(LLMProvider):
    """A deterministic, rule-based conversational stand-in.

    It is not a language model. It follows the *shape* of an agent turn so that the call state
    machine, tool-calling loop, latency accounting and the whole API can be exercised without a
    GPU. Recognisable intents produce recognisable answers; anything else gets a clarification
    prompt, which is exactly the behaviour the spec requires when the agent does not know.
    """

    name = "scripted"

    #: (pattern, reply template, optional tool to call)
    RULES: tuple[tuple[str, str, str | None], ...] = (
        (
            r"\b(hallo|guten tag|hi|hallo zusammen)\b",
            "Guten Tag, Sie sprechen mit einem automatischen Sprachassistenten. "
            "Wie kann ich Ihnen helfen?",
            None,
        ),
        (
            r"\b(përshëndetje|tung|alo)\b",
            "Përshëndetje, po bisedoni me një asistent automatik zanor. Si mund t'ju ndihmoj?",
            None,
        ),
        (
            r"\b(hello|good morning|good afternoon)\b",
            "Hello, you are speaking with an automated voice assistant. How can I help you?",
            None,
        ),
        (
            r"\b(termin|appointment|termin vereinbaren)\b",
            "Gerne. Für welchen Tag passt es Ihnen am besten?",
            "list_available_slots",
        ),
        (
            r"\b(bestellung|order|sendung)\b",
            "Ich schaue das gerne nach. Wie lautet Ihre Bestellnummer?",
            "find_order",
        ),
        (
            r"\b(rechnung|invoice|zahlung)\b",
            "Ich prüfe das für Sie. Wie lautet Ihre Kundennummer?",
            "get_invoice_status",
        ),
        (
            r"\b(preis|kosten|price|cost)\b",
            "Das kann ich Ihnen sagen. Um welches Produkt geht es?",
            "get_product_price",
        ),
        (
            r"\b(öffnungszeiten|opening hours|geöffnet)\b",
            "Einen Moment, ich sehe nach.",
            "get_business_hours",
        ),
        (
            r"\b(mitarbeiter|mensch|person|human|agent)\b",
            "Ich verbinde Sie gerne mit einer Kollegin oder einem Kollegen.",
            "transfer_call",
        ),
        (r"\b(danke|thank|faleminderit)\b", "Sehr gerne. Kann ich sonst noch etwas tun?", None),
        (
            r"\b(auf wiederhören|goodbye|mirupafshim)\b",
            "Vielen Dank für Ihren Anruf. Auf Wiederhören!",
            "end_call",
        ),
    )

    def __init__(self, *, latency_ms: float = 60.0, token_delay_ms: float = 18.0) -> None:
        self.latency_ms = latency_ms
        self.token_delay_ms = token_delay_ms

    def info(self) -> ProviderInfo:
        return ProviderInfo(
            name=self.name,
            kind=ProviderKind.LLM,
            deployment=DeploymentMode.LOCAL,
            license=_SIMULATED_LICENSE,
            simulated=True,
            capabilities=ProviderCapabilities(
                streaming=True,
                tool_calling=True,
                json_mode=True,
                languages=["de", "sq", "en"],
                max_output_tokens=512,
            ),
            description=(
                "Deterministic rule-based stand-in. NOT a language model — for testing the call "
                "loop and the platform without a GPU."
            ),
        )

    def _respond(self, request: LLMRequest) -> tuple[str, list[ToolCall]]:
        last_user = next(
            (m for m in reversed(request.messages) if m.role in (ChatRole.USER, ChatRole.TOOL)),
            None,
        )
        if last_user is None:
            return "Guten Tag, wie kann ich Ihnen helfen?", []

        text = (last_user.content or "").lower()

        # A tool result just came back: summarise it rather than calling another tool.
        if last_user.role is ChatRole.TOOL:
            payload = last_user.content[:300]
            return f"Verstanden. {payload}", []

        for pattern, reply, tool in self.RULES:
            if re.search(pattern, text):
                calls: list[ToolCall] = []
                if tool and request.tools and any(t.name == tool for t in request.tools):
                    calls.append(
                        ToolCall(
                            id=f"call_{abs(hash(tool)) % 10**6}",
                            name=tool,
                            arguments=self._default_args(tool),
                        )
                    )
                return reply, calls

        # Unknown intent -> ask a short clarifying question (spec §52).
        return (
            "Das habe ich nicht ganz verstanden. Können Sie das bitte kurz wiederholen?",
            [],
        )

    @staticmethod
    def _default_args(tool: str) -> dict:
        if tool == "find_order":
            return {"order_number": "DEMO-1001"}
        if tool == "get_business_hours":
            return {}
        if tool == "transfer_call":
            return {"target": "support", "warm": True}
        return {}

    async def generate(self, request: LLMRequest) -> LLMResponse:
        started = time.perf_counter()
        await asyncio.sleep(self.latency_ms / 1000)
        reply, calls = self._respond(request)
        return LLMResponse(
            message=ChatMessage(role=ChatRole.ASSISTANT, content=reply, tool_calls=calls),
            usage=TokenUsage(
                prompt_tokens=sum(len(m.content.split()) for m in request.messages),
                completion_tokens=len(reply.split()),
            ),
            finish_reason=FinishReason.TOOL_CALLS if calls else FinishReason.STOP,
            first_token_ms=self.latency_ms,
            total_ms=round((time.perf_counter() - started) * 1000, 2),
            model="scripted",
            provider=self.name,
        )

    async def stream(self, request: LLMRequest) -> AsyncIterator[LLMChunk]:
        started = time.perf_counter()
        await asyncio.sleep(self.latency_ms / 1000)
        reply, calls = self._respond(request)

        for word in reply.split(" "):
            yield LLMChunk(
                text=word + " ",
                elapsed_ms=round((time.perf_counter() - started) * 1000, 2),
            )
            await asyncio.sleep(self.token_delay_ms / 1000)

        for call in calls:
            yield LLMChunk(
                tool_call_delta=call, elapsed_ms=round((time.perf_counter() - started) * 1000, 2)
            )

        yield LLMChunk(
            finish_reason=FinishReason.TOOL_CALLS if calls else FinishReason.STOP,
            usage=TokenUsage(completion_tokens=len(reply.split())),
            elapsed_ms=round((time.perf_counter() - started) * 1000, 2),
        )

    async def health(self) -> HealthReport:
        return HealthReport(state=HealthState.HEALTHY, detail="in-process", latency_ms=0.0)


# --------------------------------------------------------------------------------------
# STT
# --------------------------------------------------------------------------------------


class ScriptedSTT(STTProvider):
    """Returns a canned transcript. Honest about being a simulation.

    Used by the text-mode console and the test suite to drive the pipeline without audio.
    """

    name = "scripted-stt"

    def __init__(self, transcript: str = "Guten Tag, ich brauche einen Termin.") -> None:
        self.transcript = transcript

    def info(self) -> ProviderInfo:
        return ProviderInfo(
            name=self.name,
            kind=ProviderKind.STT,
            deployment=DeploymentMode.LOCAL,
            license=_SIMULATED_LICENSE,
            simulated=True,
            capabilities=ProviderCapabilities(
                streaming=False, languages=["de", "sq", "en"], sample_rates=[16000]
            ),
            description="Canned-transcript stand-in. NOT a speech recogniser.",
        )

    async def transcribe_segment(
        self,
        audio: bytes,
        *,
        sample_rate: int = 16000,
        language: str | None = None,
        hotwords: list[str] | None = None,
        prompt: str | None = None,
    ) -> TranscriptionResult:
        started = time.perf_counter()
        duration_ms = int(len(audio) / max(1, sample_rate * 2) * 1000)
        return TranscriptionResult(
            text=self.transcript,
            language=language or "de",
            segments=[
                TranscriptionSegment(
                    text=self.transcript, start_ms=0, end_ms=max(duration_ms, 1), confidence=0.99
                )
            ],
            confidence=0.99,
            duration_ms=duration_ms,
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
            provider=self.name,
            simulated=True,
        )

    async def health(self) -> HealthReport:
        return HealthReport(state=HealthState.HEALTHY, detail="in-process (simulated)")


# --------------------------------------------------------------------------------------
# TTS
# --------------------------------------------------------------------------------------


class ToneTTS(TTSProvider):
    """Emits a quiet, shaped tone whose length is proportional to the text.

    This is deliberately **not** intelligible speech. Its purpose is to exercise the audio
    pipeline, barge-in and the latency waterfall with real bytes on a machine that has no TTS
    model. Every result is flagged ``simulated``.
    """

    name = "tone-tts"

    def __init__(self, ms_per_character: float = 55.0) -> None:
        self.ms_per_character = ms_per_character

    def info(self) -> ProviderInfo:
        return ProviderInfo(
            name=self.name,
            kind=ProviderKind.TTS,
            deployment=DeploymentMode.LOCAL,
            license=_SIMULATED_LICENSE,
            simulated=True,
            capabilities=ProviderCapabilities(
                streaming=True,
                languages=["de", "sq", "en"],
                sample_rates=[16000, 24000],
                output_modalities=[Modality.AUDIO],
                supports_speed=True,
            ),
            description="Tone generator. NOT intelligible speech — pipeline testing only.",
        )

    async def list_voices(self, language: str | None = None) -> list[Voice]:
        voices = [
            Voice(
                id="tone-de",
                name="Tone (German)",
                provider=self.name,
                language="de",
                license=_SIMULATED_LICENSE,
            ),
            Voice(
                id="tone-sq",
                name="Tone (Albanian)",
                provider=self.name,
                language="sq",
                license=_SIMULATED_LICENSE,
            ),
            Voice(
                id="tone-en",
                name="Tone (English)",
                provider=self.name,
                language="en",
                license=_SIMULATED_LICENSE,
            ),
        ]
        return [v for v in voices if language is None or v.language == language]

    async def synthesize_stream(self, request: SynthesisRequest) -> AsyncIterator[AudioChunk]:
        import struct

        started = time.perf_counter()
        total_ms = min(8000.0, len(request.text) * self.ms_per_character / max(0.5, request.speed))
        sample_rate = request.sample_rate
        slice_ms = 100
        slices = max(1, int(total_ms // slice_ms))

        for index in range(slices):
            frames = int(sample_rate * slice_ms / 1000)
            amplitude = 2200
            frequency = 170 + (index % 5) * 20
            data = bytearray()
            for n in range(frames):
                t = (index * frames + n) / sample_rate
                # A gentle envelope keeps this from being an unpleasant square tone.
                envelope = 0.55 + 0.45 * math.sin(2 * math.pi * 3 * t)
                sample = int(amplitude * envelope * math.sin(2 * math.pi * frequency * t))
                data += struct.pack("<h", max(-32768, min(32767, sample)))
            yield AudioChunk(
                data=bytes(data),
                sample_rate=sample_rate,
                elapsed_ms=round((time.perf_counter() - started) * 1000, 2),
                is_final=index == slices - 1,
            )
            await asyncio.sleep(0)  # yield control so barge-in can interrupt

    async def health(self) -> HealthReport:
        return HealthReport(state=HealthState.HEALTHY, detail="in-process (simulated)")


# --------------------------------------------------------------------------------------
# VAD
# --------------------------------------------------------------------------------------


class EnergyVAD(VADProvider):
    """RMS-threshold voice activity detection. No model, no dependencies.

    Honest limitation: it cannot distinguish speech from any other loud noise. It exists so the
    segmenter, the barge-in logic and the state machine can be tested; Silero VAD is the
    production default.
    """

    name = "energy-vad"
    frame_samples = 512  # 32 ms at 16 kHz

    def __init__(self, threshold: float = 0.012, hangover_frames: int = 8) -> None:
        self.threshold = threshold
        self.hangover_frames = hangover_frames
        self._hangover = 0

    def info(self) -> ProviderInfo:
        return ProviderInfo(
            name=self.name,
            kind=ProviderKind.VAD,
            deployment=DeploymentMode.LOCAL,
            license=_SIMULATED_LICENSE,
            simulated=True,
            capabilities=ProviderCapabilities(sample_rates=[16000]),
            description="RMS energy VAD. Heuristic, not a speech model.",
        )

    def reset(self) -> None:
        self._hangover = 0

    async def process_frame(self, frame: bytes) -> VADFrame:
        import struct

        count = len(frame) // 2
        if count == 0:
            return VADFrame(state=SpeechState.SILENCE, probability=0.0)
        samples = struct.unpack(f"<{count}h", frame[: count * 2])
        mean_square = sum(s * s for s in samples) / count
        rms = math.sqrt(mean_square) / 32768.0

        if rms > self.threshold:
            self._hangover = self.hangover_frames
            return VADFrame(state=SpeechState.SPEECH, probability=min(1.0, rms / 0.1))
        if self._hangover > 0:
            self._hangover -= 1
            return VADFrame(state=SpeechState.SPEECH, probability=0.3)
        return VADFrame(state=SpeechState.SILENCE, probability=min(1.0, rms / 0.1))

    async def health(self) -> HealthReport:
        return HealthReport(state=HealthState.HEALTHY, detail="in-process (heuristic)")


# --------------------------------------------------------------------------------------
# Embeddings
# --------------------------------------------------------------------------------------


class HashingEmbedding(EmbeddingProvider):
    """Deterministic hashing embedding — a real lexical signal, not a semantic one.

    Uses a signed hashing trick over word unigrams and character 3-grams. It captures surface
    overlap between a query and a document, which is genuinely useful for keyword-ish retrieval
    and for testing the RAG plumbing. It does **not** understand meaning, so it is flagged
    accordingly and BGE-M3 is the production default.
    """

    name = "hashing-embedding"

    def __init__(self, dimensions: int = 1024) -> None:
        self.dimensions = dimensions

    def info(self) -> ProviderInfo:
        return ProviderInfo(
            name=self.name,
            kind=ProviderKind.EMBEDDING,
            deployment=DeploymentMode.LOCAL,
            license=_SIMULATED_LICENSE,
            simulated=True,
            capabilities=ProviderCapabilities(
                languages=["de", "sq", "en"], output_modalities=[Modality.TEXT]
            ),
            description=(
                "Deterministic lexical hashing embedding. Captures word/character overlap only — "
                "no semantic understanding. Use BGE-M3 for production retrieval."
            ),
        )

    async def embed(self, texts: list[str], *, kind: str = "document") -> EmbeddingResult:
        started = time.perf_counter()
        vectors = [self._vector(text) for text in texts]
        return EmbeddingResult(
            vectors=vectors,
            model=self.name,
            dimensions=self.dimensions,
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
        )

    def _vector(self, text: str) -> list[float]:
        vector = [0.0] * self.dimensions
        tokens = re.findall(r"\w+", text.lower())
        features: list[str] = list(tokens)
        for token in tokens:
            padded = f"^{token}$"
            features.extend(padded[i : i + 3] for i in range(max(1, len(padded) - 2)))
        for feature in features:
            digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
            value = int.from_bytes(digest, "big")
            index = value % self.dimensions
            sign = 1.0 if (value >> 63) & 1 else -1.0
            vector[index] += sign
        norm = math.sqrt(sum(v * v for v in vector)) or 1.0
        return [v / norm for v in vector]

    async def health(self) -> HealthReport:
        return HealthReport(state=HealthState.HEALTHY, detail="in-process")


__all__ = [
    "EnergyVAD",
    "HashingEmbedding",
    "ScriptedLLM",
    "ScriptedSTT",
    "ToneTTS",
]
