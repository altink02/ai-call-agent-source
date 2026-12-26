"""Lightweight energy VAD for the CPU voice baseline.

Why an own VAD instead of Silero here: the browser streams 20 ms PCM16 frames over a
WebSocket and we need a deterministic, dependency-free segmenter that works with zero
model downloads and is unit-testable. :class:`provider_sdk.builtin.SileroVAD` stays
available in the provider catalogue as an upgrade path; this module is the fallback the
default router already selects when no Silero model file exists.

Behaviour:

* adaptive noise floor (exponential moving average while idle) so a noisy room does not
  keep the microphone "open" forever;
* a higher threshold while the assistant is speaking (``sensitivity < 1``) reduces
  self-triggering when browser echo cancellation leaves residual echo;
* pre-roll ring buffer so the first syllable of an utterance is not clipped;
* minimum speech duration filters clicks; maximum utterance length forces a segment.
"""

from __future__ import annotations

import array
import math
import time
from dataclasses import dataclass, field


@dataclass(slots=True)
class VadConfig:
    sample_rate: int = 16000
    frame_ms: int = 20
    threshold: float = 0.018
    speech_start_ms: int = 100
    silence_ms: int = 650
    min_speech_ms: int = 200
    max_utterance_ms: int = 20000
    preroll_ms: int = 240
    adaptive: bool = True


@dataclass(slots=True)
class VadEvent:
    kind: str  # "speech_start" | "speech_end"
    #: Latency instrumentation (V2 §8): perf_counter span from the FIRST loud
    #: frame of this utterance to the event — detection delay, not audio length.
    onset_to_start_ms: float | None = None
    onset_to_end_ms: float | None = None
    audio: bytes = b""
    duration_ms: int = 0
    #: Phase 3.1 — how long the detector waited after the last voiced frame
    #: before firing speech_end (the configured silence window, measured).
    end_of_turn_ms: int = 0


def _rms(pcm: bytes) -> float:
    if len(pcm) < 2:
        return 0.0
    samples = array.array("h")
    samples.frombytes(pcm[: len(pcm) - (len(pcm) % 2)])
    if not samples:
        return 0.0
    acc = 0.0
    for s in samples:
        v = s / 32768.0
        acc += v * v
    return math.sqrt(acc / len(samples))


@dataclass
class EnergyVad:
    config: VadConfig = field(default_factory=VadConfig)

    def __post_init__(self) -> None:
        c = self.config
        self._frame_bytes = max(2, c.sample_rate * c.frame_ms // 1000 * 2)
        self._preroll_frames = max(1, c.preroll_ms // c.frame_ms)
        self._start_frames_needed = max(1, c.speech_start_ms // c.frame_ms)
        self._silence_frames_needed = max(1, c.silence_ms // c.frame_ms)
        self._min_speech_frames = max(1, c.min_speech_ms // c.frame_ms)
        self._max_frames = max(1, c.max_utterance_ms // c.frame_ms)
        self._pending = bytearray()
        self._preroll: list[bytes] = []
        self._noise_floor = 0.002
        self._in_speech = False
        self._speech_run = 0
        self._silence_run = 0
        self._speech_frames = 0
        self._voiced_frames = 0
        self._utterance = bytearray()
        self._sensitivity = 1.0
        self._onset_at: float | None = None

    @property
    def in_speech(self) -> bool:
        return self._in_speech

    def set_sensitivity(self, sensitivity: float) -> None:
        """1.0 = normal; <1.0 = need louder speech (used while the assistant speaks)."""
        self._sensitivity = max(0.1, min(3.0, sensitivity))

    def feed(self, pcm: bytes, *, sensitivity: float | None = None) -> list[VadEvent]:
        if sensitivity is not None:
            self.set_sensitivity(sensitivity)
        events: list[VadEvent] = []
        self._pending.extend(pcm)
        while len(self._pending) >= self._frame_bytes:
            frame = bytes(self._pending[: self._frame_bytes])
            del self._pending[: self._frame_bytes]
            events.extend(self._process_frame(frame))
        return events

    def flush(self) -> list[VadEvent]:
        """Force the open utterance to end (client pressed "send" / session closing)."""
        if not self._in_speech:
            return []
        return [self._finish_utterance()]

    def reset(self) -> None:
        self._pending.clear()
        self._preroll.clear()
        self._utterance.clear()
        self._in_speech = False
        self._speech_run = 0
        self._silence_run = 0
        self._speech_frames = 0
        self._onset_at = None

    # -- internals ---------------------------------------------------------------------

    def _effective_threshold(self) -> float:
        if self.config.adaptive:
            return max(self.config.threshold, self._noise_floor * 3.0) / self._sensitivity
        return self.config.threshold / self._sensitivity

    def _process_frame(self, frame: bytes) -> list[VadEvent]:
        level = _rms(frame)
        threshold = self._effective_threshold()
        loud = level >= threshold
        events: list[VadEvent] = []

        if not self._in_speech:
            if self.config.adaptive and not loud:
                self._noise_floor = 0.95 * self._noise_floor + 0.05 * level
            self._preroll.append(frame)
            if len(self._preroll) > self._preroll_frames:
                self._preroll.pop(0)
            if loud and self._speech_run == 0:
                self._onset_at = time.perf_counter()
            self._speech_run = self._speech_run + 1 if loud else 0
            if self._speech_run >= self._start_frames_needed:
                self._in_speech = True
                self._utterance = bytearray(b"".join(self._preroll))
                self._speech_frames = len(self._preroll)
                self._voiced_frames = self._speech_run
                self._silence_run = 0
                onset_to_start = (
                    round((time.perf_counter() - self._onset_at) * 1000, 1)
                    if self._onset_at is not None
                    else None
                )
                events.append(
                    VadEvent(kind="speech_start", onset_to_start_ms=onset_to_start)
                )
            return events

        self._utterance.extend(frame)
        self._speech_frames += 1
        if loud:
            self._silence_run = 0
            self._voiced_frames += 1
        else:
            self._silence_run += 1
        if (
            self._silence_run >= self._silence_frames_needed
            or self._speech_frames >= self._max_frames
        ):
            events.append(self._finish_utterance())
        return events

    def _finish_utterance(self) -> VadEvent:
        audio = bytes(self._utterance)
        frames = self._speech_frames
        voiced = self._voiced_frames
        duration_ms = frames * self.config.frame_ms
        end_of_turn_ms = self._silence_run * self.config.frame_ms
        onset_to_end = (
            round((time.perf_counter() - self._onset_at) * 1000, 1)
            if self._onset_at is not None
            else None
        )
        self._onset_at = None
        self._in_speech = False
        self._utterance = bytearray()
        self._speech_frames = 0
        self._voiced_frames = 0
        self._speech_run = 0
        self._silence_run = 0
        self._preroll.clear()
        if voiced < self._min_speech_frames:
            # Too short to be speech (a click, a cough): treat as noise, not an utterance.
            return VadEvent(
                kind="discarded",
                audio=b"",
                duration_ms=duration_ms,
                onset_to_end_ms=onset_to_end,
            )
        return VadEvent(
            kind="speech_end",
            audio=audio,
            duration_ms=duration_ms,
            end_of_turn_ms=end_of_turn_ms,
            onset_to_end_ms=onset_to_end,
        )
