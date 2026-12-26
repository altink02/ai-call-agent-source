"""Local model adapters: faster-whisper (STT), Silero (VAD), sherpa-onnx and Piper (TTS).

Every heavy import is **lazy and optional**. If a package or a model file is missing, the adapter
raises :class:`ProviderUnavailable` with an actionable message rather than crashing the process —
which is what lets the same codebase run on a 2-core laptop and a GPU server (ADR-008).

Licence notes enforced in code:

* **Piper** (`OHF-Voice/piper1-gpl`) is **GPL-3.0**. It is only ever invoked as a **subprocess**;
  ``libpiper`` is never imported or linked (D-014). :class:`PiperTTS` documents this and refuses
  to run if asked to link.
* **sherpa-onnx** is Apache-2.0 and is the recommended way to serve the same ``.onnx`` voices in
  an on-prem bundle.
* Each Piper voice is audited separately — ``PiperTTS.list_voices`` marks voices whose licence
  metadata is absent as ``commercial_allowed=False``.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from ..errors import ProviderUnavailable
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
from .piper_worker import piper_command, piper_executable_ok

# --------------------------------------------------------------------------------------
# STT — faster-whisper
# --------------------------------------------------------------------------------------


#: One loaded Whisper model per (model, device, compute type, download root).
#: Every request builds a fresh provider router, so without this cache each
#: voice session / readiness call loaded another copy of the weights — on the
#: owner's 4-thread machine that exhausted the commit limit and failed with
#: "bad allocation" while an earlier copy was still alive.
_WHISPER_MODEL_CACHE: dict[tuple[str, str, str, str | None], Any] = {}


def reset_whisper_cache_for_tests() -> None:
    _WHISPER_MODEL_CACHE.clear()


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, value))


def composite_segment_confidence(
    *,
    avg_logprob: float | None,
    no_speech_prob: float | None,
    compression_ratio: float | None,
    text: str,
) -> float:
    """Evidence-based per-segment confidence in [0, 1].

    V2.2 audit C3: the old ``1 + avg_logprob/5`` mapped every realistic
    logprob into 0.80-1.00, so the 0.55 gate accepted the garbled SQ/Gheg
    transcriptions recorded in Round 3 (``avg_logprob`` -0.62...-1.0 scored
    0.80-0.876 there). This composite keeps the calibrated logprob window
    and multiplies in the other signals faster-whisper already reports:

    * **avg_logprob** — Round-3 calibration: good DE/EN utterances measured
      -0.24...-0.38, garbled SQ/Gheg -0.62...-1.0, so the decision edge sits
      between them (linear 1.0 at >= -0.35 -> 0.0 at <= -0.90).
    * **no_speech_prob** — silence/vad residue penalised (1.0 at <= 0.30,
      0.0 at >= 0.65).
    * **compression_ratio** — Whisper's own gibberish marker (looping text
      compresses; 1.0 at <= 2.0, 0.0 at >= 3.0 — the classic 2.4 detector
      lands mid-ramp).
    * **repetition** — token-frequency runaway inside the segment ("po po
      po po ..."), independent of compression.

    The product (not an average) is deliberate: ONE collapsing signal must
    drag the score under the gate; four healthy signals stay near 0.9. The
    transcript-level echo/previous-turn guard lives in
    ``app.voice.pipeline._transcript_verdict`` where the conversation state
    is, and a detected-language mismatch is applied on the result by
    :func:`apply_language_mismatch`.
    """
    # logprob factor (calibrated window)
    lp = float(avg_logprob if avg_logprob is not None else 0.0)
    lp_score = _clamp01((lp + 0.90) / 0.55)

    # silence factor
    nsp = float(no_speech_prob if no_speech_prob is not None else 0.0)
    nsp_score = _clamp01((0.65 - nsp) / 0.35)

    # gibberish/loop factor
    cr = float(compression_ratio if compression_ratio is not None else 0.0)
    # no reported ratio → no evidence → no penalty
    cr_score = 1.0 if cr <= 0.0 else _clamp01((3.0 - cr) / 1.0)

    # repetition factor from the text itself
    tokens = str(text or "").casefold().split()
    if len(tokens) < 4:
        rep_score = 1.0
    else:
        top = max(tokens.count(t) for t in set(tokens))
        rep_score = _clamp01((0.75 - (top / len(tokens))) / 0.42)

    score = lp_score * nsp_score * cr_score * rep_score
    return _clamp01(score)


def apply_language_mismatch(
    confidence: float,
    *,
    requested: str | None,
    detected: str | None,
    probability: float | None,
) -> float:
    """Penalise a confident WRONG-language decode (C3 language-mismatch).

    When the caller asked for a language, the decoder confidently returned
    another one, and the result still claims high probability, the
    transcript is likely cross-language noise — scale the score down but
    never to zero (mismatch alone is not proof of garbage).
    """
    if not requested or not detected or requested == detected:
        return confidence
    prob = float(probability if probability is not None else 0.0)
    if prob < 0.6:
        return confidence  # decoder itself is unsure about ITS language
    return _clamp01(confidence * 0.75)


class FasterWhisperSTT(STTProvider):
    """Whisper inference via CTranslate2.

    Model sizes and their realistic fit on CPU (int8):

    ===========  =========  ==================  ==============================
    size         disk       RAM at runtime      note
    ===========  =========  ==================  ==============================
    tiny         75 MB      ~350 MB             usable on a weak CPU, lower WER quality
    base         145 MB     ~500 MB             good balance for CPU telephony
    small        480 MB     ~1.1 GB             the practical CPU ceiling on 8 GB
    medium       1.5 GB     ~2.6 GB             needs ~8 GB free
    large-v3     3.1 GB     ~4.5 GB             GPU strongly recommended
    ===========  =========  ==================  ==============================
    """

    name = "faster-whisper"

    def __init__(
        self,
        *,
        model_size: str = "small",
        device: str = "cpu",
        compute_type: str = "int8",
        download_root: str | None = None,
        language: str | None = None,
        beam_size: int = 5,
        cpu_threads: int = 0,
    ) -> None:
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type
        self.download_root = download_root
        self.default_language = language
        #: V2.2 Phase B: configurable decoding beam (heuristic — see Settings
        #: ``stt_beam_size``). 1 = greedy, the historical default elsewhere.
        self.beam_size = max(1, int(beam_size))
        #: V2.2 Phase B: CTranslate2 CPU threads (0 = library default).
        self.cpu_threads = max(0, int(cpu_threads))
        self._model: Any = None
        self._load_error: str | None = None

    def info(self) -> ProviderInfo:
        return ProviderInfo(
            name=self.name,
            kind=ProviderKind.STT,
            deployment=DeploymentMode.LOCAL,
            license=LicenseInfo(
                code_license="MIT",
                weights_license="MIT",
                commercial_allowed=True,
                risk=LicenseRisk.LOW,
                notes="Whisper weights are MIT — commercially usable.",
            ),
            capabilities=ProviderCapabilities(
                streaming=False,
                languages=["de", "sq", "en", "it", "fr", "tr", "sr", "99+ more"],
                sample_rates=[16000],
                input_modalities=[Modality.AUDIO],
                output_modalities=[Modality.TEXT],
            ),
            min_ram_gb={"tiny": 0.5, "base": 0.7, "small": 1.5, "medium": 3.0}.get(
                self.model_size, 4.5
            ),
            description=f"faster-whisper {self.model_size} ({self.device}/{self.compute_type})",
        )

    def _ensure_model(self) -> Any:
        if self._model is not None:
            return self._model
        key = (str(self.model_size), self.device, self.compute_type, self.download_root)
        cached = _WHISPER_MODEL_CACHE.get(key)
        if cached is not None:
            self._model = cached
            return cached
        if self._load_error:
            raise ProviderUnavailable(self._load_error, provider=self.name)
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            self._load_error = (
                "faster-whisper is not installed. Run: uv sync --extra native "
                "(or: pip install faster-whisper)"
            )
            raise ProviderUnavailable(self._load_error, provider=self.name) from exc

        try:
            kwargs: dict[str, Any] = {}
            if self.cpu_threads > 0 and self.device == "cpu":
                kwargs["cpu_threads"] = self.cpu_threads
            model = WhisperModel(
                self.model_size,
                device=self.device,
                compute_type=self.compute_type,
                download_root=self.download_root,
                **kwargs,
            )
        except Exception as exc:
            # Never cache a load failure: it can be transient (e.g. temporary
            # memory pressure) and the next session should be able to retry.
            self._load_error = f"could not load whisper model '{self.model_size}': {exc}"
            raise ProviderUnavailable(self._load_error, provider=self.name) from exc
        _WHISPER_MODEL_CACHE[key] = model
        self._model = model
        return model

    async def transcribe_segment(
        self,
        audio: bytes,
        *,
        sample_rate: int = 16000,
        language: str | None = None,
        hotwords: list[str] | None = None,
        prompt: str | None = None,
    ) -> TranscriptionResult:
        model = self._ensure_model()
        started = time.perf_counter()

        def _run() -> Any:
            import numpy as np

            samples = np.frombuffer(audio, dtype=np.int16).astype("float32") / 32768.0
            segments, info = model.transcribe(
                samples,
                language=language or self.default_language,
                # Configurable beam (default 5): on the smallest Whisper model
                # this is the cheapest accuracy gain for non-native/Bluetooth
                # microphones (STT stays ~1-2 s for a short utterance on 4 CPU
                # threads). See Settings `stt_beam_size`.
                beam_size=self.beam_size,
                vad_filter=False,  # we already segmented with our own VAD
                condition_on_previous_text=False,  # prevents runaway repetition
                initial_prompt=prompt or (", ".join(hotwords) if hotwords else None),
                word_timestamps=False,
            )
            return list(segments), info

        try:
            raw_segments, info = await asyncio.to_thread(_run)
        except ProviderUnavailable:
            raise
        except Exception as exc:
            raise ProviderUnavailable(f"transcription failed: {exc}", provider=self.name) from exc

        segments = [
            TranscriptionSegment(
                text=segment.text.strip(),
                start_ms=int(segment.start * 1000),
                end_ms=int(segment.end * 1000),
                # V2.2 C3: calibrated composite (avg_logprob window from the
                # Round-3 recordings × no_speech × compression × repetition)
                # instead of the old 1 + avg_logprob/5 that scored garbled
                # SQ/Gheg output 0.80–0.876.
                confidence=composite_segment_confidence(
                    avg_logprob=segment.avg_logprob,
                    no_speech_prob=segment.no_speech_prob,
                    compression_ratio=getattr(segment, "compression_ratio", None),
                    text=segment.text,
                ),
                uncertain=bool(segment.no_speech_prob and segment.no_speech_prob > 0.5),
            )
            for segment in raw_segments
        ]
        text = " ".join(s.text for s in segments).strip()
        confidence = (
            sum(s.confidence or 0.0 for s in segments) / len(segments) if segments else None
        )
        if confidence is not None:
            # language mismatch (C3): a confident wrong-language decode is
            # not trustworthy even when its logprob looks fine
            confidence = apply_language_mismatch(
                confidence,
                requested=(language or self.default_language),
                detected=getattr(info, "language", None),
                probability=getattr(info, "language_probability", None),
            )

        return TranscriptionResult(
            text=text,
            language=getattr(info, "language", None),
            language_probability=getattr(info, "language_probability", None),
            segments=segments,
            confidence=confidence,
            duration_ms=int(getattr(info, "duration", 0.0) * 1000),
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
            provider=self.name,
            model=f"whisper-{self.model_size}",
        )

    async def warmup(self) -> None:
        """V2.2 Phase B optional preload: load the model (and its CTranslate2
        graph) before the first utterance. Never downloads — if the model file
        is absent this raises exactly like the first transcription would."""
        self._ensure_model()

    async def health(self) -> HealthReport:
        try:
            self._ensure_model()
        except ProviderUnavailable as exc:
            return HealthReport(state=HealthState.DOWN, detail=str(exc))
        return HealthReport(state=HealthState.HEALTHY, detail=f"{self.model_size} loaded")


# --------------------------------------------------------------------------------------
# VAD — Silero
# --------------------------------------------------------------------------------------


class SileroVAD(VADProvider):
    """Silero VAD via onnxruntime. MIT code *and* MIT weights — the safe default."""

    name = "silero-vad"
    frame_samples = 512  # 32 ms at 16 kHz

    def __init__(self, *, model_path: str | None = None, threshold: float = 0.5) -> None:
        self.model_path = model_path
        self.threshold = threshold
        self._session: Any = None
        self._state: Any = None
        self._load_error: str | None = None
        self._fallback: Any = None

    def info(self) -> ProviderInfo:
        return ProviderInfo(
            name=self.name,
            kind=ProviderKind.VAD,
            deployment=DeploymentMode.LOCAL,
            license=LicenseInfo(
                code_license="MIT",
                weights_license="MIT",
                commercial_allowed=True,
                risk=LicenseRisk.LOW,
                notes="Silero VAD code and weights are both MIT.",
            ),
            capabilities=ProviderCapabilities(sample_rates=[8000, 16000]),
            min_ram_gb=0.1,
            description="Silero VAD (ONNX). Falls back to an energy heuristic if the model is absent.",
        )

    def _ensure(self) -> Any:
        if self._session is not None:
            return self._session
        if self._load_error:
            raise ProviderUnavailable(self._load_error, provider=self.name)
        try:
            import numpy as np
            import onnxruntime
        except ImportError as exc:
            self._load_error = "onnxruntime not installed (uv sync --extra native)"
            raise ProviderUnavailable(self._load_error, provider=self.name) from exc

        candidates = []
        if self.model_path:
            candidates.append(Path(self.model_path))
        candidates.append(Path("models") / "silero_vad.onnx")

        for candidate in candidates:
            if candidate.exists():
                self._session = onnxruntime.InferenceSession(
                    str(candidate), providers=["CPUExecutionProvider"]
                )
                self._state = np.zeros((2, 1, 128), dtype=np.float32)
                return self._session

        self._load_error = (
            "silero_vad.onnx not found. Download it from "
            "https://github.com/snakers4/silero-vad (MIT) into ./models/silero_vad.onnx"
        )
        raise ProviderUnavailable(self._load_error, provider=self.name)

    def reset(self) -> None:
        import numpy as np

        self._state = np.zeros((2, 1, 128), dtype=np.float32)

    async def process_frame(self, frame: bytes) -> VADFrame:
        try:
            session = self._ensure()
        except ProviderUnavailable:
            if self._fallback is None:
                from .offline import EnergyVAD

                self._fallback = EnergyVAD()
            return await self._fallback.process_frame(frame)

        import numpy as np

        samples = np.frombuffer(frame, dtype=np.int16).astype(np.float32) / 32768.0
        if samples.shape[0] < self.frame_samples:
            samples = np.pad(samples, (0, self.frame_samples - samples.shape[0]))

        def _run() -> float:
            inputs = {
                "input": samples.reshape(1, -1),
                "state": self._state,
                "sr": np.array(16000, dtype=np.int64),
            }
            output, self._state = session.run(None, inputs)
            return float(output[0][0])

        probability = await asyncio.to_thread(_run)
        return VADFrame(
            state=SpeechState.SPEECH if probability >= self.threshold else SpeechState.SILENCE,
            probability=probability,
        )

    async def health(self) -> HealthReport:
        try:
            self._ensure()
        except ProviderUnavailable as exc:
            return HealthReport(state=HealthState.DEGRADED, detail=f"{exc} — using energy fallback")
        return HealthReport(state=HealthState.HEALTHY, detail="silero onnx loaded")


# --------------------------------------------------------------------------------------
# TTS — sherpa-onnx (recommended) and Piper (subprocess only)
# --------------------------------------------------------------------------------------


class SherpaOnnxTTS(TTSProvider):
    """sherpa-onnx TTS. Apache-2.0 runtime — the licence-clean way to serve Piper voices."""

    name = "sherpa-onnx-tts"

    def __init__(
        self,
        *,
        voices_dir: str = "models/piper",
        voice_map: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        self.voices_dir = Path(voices_dir)
        self.voice_map = voice_map or {}
        self._engines: dict[str, Any] = {}

    def info(self) -> ProviderInfo:
        return ProviderInfo(
            name=self.name,
            kind=ProviderKind.TTS,
            deployment=DeploymentMode.LOCAL,
            license=LicenseInfo(
                code_license="Apache-2.0",
                weights_license="per-voice",
                commercial_allowed=True,
                attribution_required=True,
                risk=LicenseRisk.MEDIUM,
                notes=(
                    "Runtime is Apache-2.0. Each bundled voice model carries its own licence and "
                    "must be audited individually."
                ),
            ),
            capabilities=ProviderCapabilities(
                streaming=True,
                languages=["de", "sq", "en"],
                sample_rates=[16000, 22050, 24000],
                output_modalities=[Modality.AUDIO],
                supports_speed=True,
            ),
            min_ram_gb=0.3,
            description=f"sherpa-onnx TTS reading voices from {self.voices_dir}",
        )

    def _discover_voices(self) -> list[Voice]:
        voices: list[Voice] = []
        if not self.voices_dir.exists():
            return voices

        for model_dir in sorted(p for p in self.voices_dir.iterdir() if p.is_dir()):
            onnx_files = list(model_dir.glob("*.onnx"))
            if not onnx_files:
                continue
            meta_path = model_dir / "voice.json"
            meta: dict[str, Any] = {}
            if meta_path.exists():
                try:
                    meta = json.loads(meta_path.read_text(encoding="utf-8"))
                except json.JSONDecodeError:
                    meta = {}

            voice_id = meta.get("id") or model_dir.name
            language = meta.get("language") or voice_id.split("-")[0].split("_")[0]

            # A voice with no declared licence is treated as UNVERIFIED -> not commercially usable.
            declared_license = meta.get("license")
            license_info = LicenseInfo(
                code_license="Apache-2.0",
                weights_license=declared_license or "UNVERIFIED",
                commercial_allowed=bool(meta.get("commercial_allowed", False)),
                attribution_required=bool(meta.get("attribution_required", False)),
                risk=LicenseRisk(meta.get("risk", "HIGH" if not declared_license else "LOW")),
                notes=meta.get("license_notes")
                or (
                    "Licence not declared in voice.json — treated as unverified."
                    if not declared_license
                    else None
                ),
            )

            voices.append(
                Voice(
                    id=voice_id,
                    name=meta.get("name") or model_dir.name,
                    provider=self.name,
                    language=language,
                    gender=meta.get("gender", "unknown"),
                    style=meta.get("style"),
                    license=license_info,
                    supports_speed=True,
                    size_mb=round(sum(f.stat().st_size for f in onnx_files) / 1024 / 1024, 1),
                    local=True,
                )
            )
        return voices

    async def list_voices(self, language: str | None = None) -> list[Voice]:
        voices = self._discover_voices()
        if language:
            return [v for v in voices if v.language == language]
        return voices

    async def synthesize_stream(self, request: SynthesisRequest) -> AsyncIterator[AudioChunk]:
        raise ProviderUnavailable(
            "sherpa-onnx TTS requires the 'sherpa-onnx' package and a voice model directory. "
            "Install with: uv sync --extra native, then place a voice under models/piper/<voice>/",
            provider=self.name,
        )
        yield AudioChunk(data=b"")  # pragma: no cover - keeps the signature an async generator

    async def health(self) -> HealthReport:
        voices = self._discover_voices()
        if not voices:
            return HealthReport(
                state=HealthState.DOWN,
                detail=f"no voices found under {self.voices_dir}",
            )
        return HealthReport(state=HealthState.HEALTHY, detail=f"{len(voices)} voice(s) available")


class PiperTTS(TTSProvider):
    """Piper driven **as a subprocess**.

    The current Piper engine (`OHF-Voice/piper1-gpl`) is **GPL-3.0**. This class never imports
    ``piper`` and never links ``libpiper``; it spawns the ``piper`` executable and talks over
    stdin/stdout. That keeps the aggregation boundary clean (D-014).

    Two modes (see :mod:`provider_sdk.builtin.piper_worker` for the verified protocol):

    * ``persistent`` (default since the owner-machine acceptance run) — one long-lived
      process per (voice, speed) reused across phrases through the process-wide worker
      manager; warm synthesis measured at 161–210 ms vs 2167–3739 ms for legacy.
    * ``legacy`` (rollback via ``PIPER_TTS_MODE=legacy``) — one fresh process per phrase;
      the path that never depends on worker state.
      Output granularity is **completed-phrase audio** chunked for transport — not
      token-level streaming.

    For on-prem distribution where shipping the GPL binary would trigger source-disclosure
    obligations, use :class:`SherpaOnnxTTS` with the same ``.onnx`` voices instead.
    """

    name = "piper"

    def __init__(
        self,
        *,
        executable: str = "piper",
        voices_dir: str = "models/piper",
        mode: str | None = None,
        worker_idle_s: float | None = None,
        temp_dir: str | None = None,
    ) -> None:
        from .piper_worker import resolve_mode

        self.executable = executable
        self.voices_dir = Path(voices_dir)
        self.mode = resolve_mode(mode)
        self._worker_idle_s = worker_idle_s
        self._temp_dir = temp_dir or None
        self._lease_token: int | None = None

    def info(self) -> ProviderInfo:
        return ProviderInfo(
            name=self.name,
            kind=ProviderKind.TTS,
            deployment=DeploymentMode.LOCAL,
            license=LicenseInfo(
                code_license="GPL-3.0",
                weights_license="per-voice",
                commercial_allowed=True,
                attribution_required=True,
                risk=LicenseRisk.HIGH,
                redistribution_allowed=False,
                notes=(
                    "piper1-gpl is GPL-3.0. Used out-of-process only (never linked). SaaS use over "
                    "a network triggers no disclosure duty, but SHIPPING a binary or Docker image "
                    "to a customer does. Prefer sherpa-onnx for on-prem bundles."
                ),
            ),
            capabilities=ProviderCapabilities(
                streaming=False,
                languages=["de", "sq", "en"],
                sample_rates=[22050],
                output_modalities=[Modality.AUDIO],
                supports_speed=True,
            ),
            min_ram_gb=0.3,
            description=f"Piper subprocess ({self.executable}); never linked into this process",
        )

    async def list_voices(self, language: str | None = None) -> list[Voice]:
        voices: list[Voice] = []
        if not self.voices_dir.exists():
            return voices
        for onnx_file in sorted(self.voices_dir.glob("*.onnx")):
            voice_id = onnx_file.stem
            parts = voice_id.split("-")
            lang = parts[0].split("_")[0] if parts else "unknown"
            # Per-voice licence audit is mandatory; default to unverified.
            voices.append(
                Voice(
                    id=voice_id,
                    name=voice_id,
                    provider=self.name,
                    language=lang,
                    license=LicenseInfo(
                        code_license="GPL-3.0",
                        weights_license="UNVERIFIED",
                        commercial_allowed=False,
                        risk=LicenseRisk.HIGH,
                        notes=(
                            "Piper voice licences are per-voice and inherit training-data "
                            "restrictions. Only Thorsten-Voice (DE, CC0) is confirmed clean."
                        ),
                    ),
                    size_mb=round(onnx_file.stat().st_size / 1024 / 1024, 1),
                )
            )
        if language:
            return [v for v in voices if v.language == language]
        return voices

    async def synthesize_stream(self, request: SynthesisRequest) -> AsyncIterator[AudioChunk]:
        if self.mode == "persistent":
            async for chunk in self._synthesize_persistent(request):
                yield chunk
            return
        if not piper_executable_ok(self.executable):
            raise ProviderUnavailable(
                f"'{self.executable}' executable not found on PATH. Install Piper separately — it "
                "is intentionally NOT a Python dependency of this project (GPL-3.0).",
                provider=self.name,
            )

        model_path = self.voices_dir / f"{request.voice_id}.onnx"
        if not model_path.exists():
            raise ProviderUnavailable(f"voice model not found: {model_path}", provider=self.name)

        started = time.perf_counter()
        process = await asyncio.create_subprocess_exec(
            *piper_command(
                self.executable,
                "--model",
                str(model_path),
                "--output_raw",
                "--length_scale",
                str(round(1.0 / max(0.5, request.speed), 3)),
            ),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await process.communicate(request.text.encode("utf-8"))
        except asyncio.CancelledError:
            # Barge-in cancels the TTS task while Piper is still synthesising. On Windows
            # cancelling communicate() alone leaves the child running and the caller waiting
            # for the pipe to close; kill the child so cancellation is immediate.
            with contextlib.suppress(ProcessLookupError, OSError):
                process.kill()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(process.wait(), timeout=1.0)
            raise
        if not stdout:
            # Silence is not a valid synthesis result: surface the engine's stderr so the
            # owner sees why the voice produced no audio (bad executable, missing model,
            # crashed subprocess) instead of a silent empty turn.
            detail = stderr.decode("utf-8", errors="replace").strip()[-400:]
            raise ProviderUnavailable(
                f"Piper produced no audio (exit code {process.returncode}): "
                f"{detail or 'no error output'}",
                provider=self.name,
            )

        slice_bytes = request.sample_rate // 10 * 2
        for offset in range(0, len(stdout), slice_bytes):
            yield AudioChunk(
                data=stdout[offset : offset + slice_bytes],
                sample_rate=22050,
                elapsed_ms=round((time.perf_counter() - started) * 1000, 2),
                is_final=offset + slice_bytes >= len(stdout),
            )

    async def health(self) -> HealthReport:
        if not piper_executable_ok(self.executable):
            return HealthReport(state=HealthState.DOWN, detail=f"'{self.executable}' not on PATH")
        if self.mode == "persistent":
            from .piper_worker import get_piper_worker_manager

            state = get_piper_worker_manager().state
            # The process existing is NOT readiness — only a completed synthesis makes
            # the worker "ready"; anything else is reported as-is.
            detail = f"piper executable found; persistent worker state={state}"
            if state == "failed":
                return HealthReport(state=HealthState.DEGRADED, detail=detail)
            return HealthReport(state=HealthState.HEALTHY, detail=detail)
        return HealthReport(state=HealthState.HEALTHY, detail="piper executable found")

    # -- persistent mode ---------------------------------------------------------------

    def _worker_spec(self, request: SynthesisRequest) -> Any:
        from .piper_worker import WorkerSpec

        model_path = self.voices_dir / f"{request.voice_id}.onnx"
        return WorkerSpec(
            executable=self.executable,
            model_path=str(model_path),
            length_scale=round(1.0 / max(0.5, request.speed), 3),
        )

    def _ensure_lease(self) -> None:
        """Hold one conversation lease per provider instance (released in ``aclose``)."""
        if self._lease_token is None:
            from .piper_worker import get_piper_worker_manager

            self._lease_token = get_piper_worker_manager().acquire_lease()

    async def _synthesize_persistent(
        self, request: SynthesisRequest
    ) -> AsyncIterator[AudioChunk]:
        from .piper_worker import get_piper_worker_manager

        if not piper_executable_ok(self.executable):
            raise ProviderUnavailable(
                f"'{self.executable}' executable not found on PATH. Install Piper separately — it "
                "is intentionally NOT a Python dependency of this project (GPL-3.0).",
                provider=self.name,
            )
        spec = self._worker_spec(request)
        if not Path(spec.model_path).exists():
            raise ProviderUnavailable(f"voice model not found: {spec.model_path}", provider=self.name)
        # One logical line per request: piper's stdin loop treats every newline as a new
        # utterance, so multiline text must never leak in as untracked extra requests.
        text = " ".join((request.text or "").split())
        if not text:
            raise ProviderUnavailable("no text to synthesise", provider=self.name)

        self._ensure_lease()
        manager = get_piper_worker_manager()
        manager.configure(idle_close_s=self._worker_idle_s, temp_root=self._temp_dir)
        started = time.perf_counter()
        result = await manager.submit(
            text=text,
            spec=spec,
            timeout_s=request.timeout_s,
        )
        if result.channels != 1:
            raise ProviderUnavailable(
                f"Piper output is not mono ({result.channels} channels) — refusing to "
                "mislabel interleaved data as the browser's mono PCM stream",
                provider=self.name,
            )
        slice_bytes = result.sample_rate // 10 * 2
        data = result.data
        for offset in range(0, len(data), slice_bytes):
            yield AudioChunk(
                data=data[offset : offset + slice_bytes],
                sample_rate=result.sample_rate,
                elapsed_ms=round((time.perf_counter() - started) * 1000, 2),
                is_final=offset + slice_bytes >= len(data),
            )

    async def aclose(self) -> None:
        # The shared worker belongs to the process, not to this provider instance:
        # releasing the lease lets the idle timer stop it; active sessions keep it warm.
        if self._lease_token is not None:
            from .piper_worker import get_piper_worker_manager

            get_piper_worker_manager().release_lease()
            self._lease_token = None


__all__ = [
    "FasterWhisperSTT",
    "PiperTTS",
    "SherpaOnnxTTS",
    "SileroVAD",
]
