"""VAD + semantic end-of-turn contracts (spec §11).

The spec is explicit: *do not wait a fixed 2 seconds after every caller sentence*. The layered
design implemented here is:

1. frame-level VAD (Silero) -> speech/silence per 20-32 ms frame
2. pause timing -> adaptive, learned from the caller's own speech rate
3. semantic end-of-turn -> SmartTurn-style model, or a heuristic scorer when absent
4. contextual override -> trailing connectives suppress EOU, terminal punctuation accelerates it

Only step 1 is a provider; steps 2-4 are policy and live in the voice worker so they can be
unit-tested without audio.
"""

from __future__ import annotations

import abc
import enum

from pydantic import BaseModel

from .types import HealthReport, ProviderInfo


class SpeechState(str, enum.Enum):
    SILENCE = "silence"
    SPEECH = "speech"
    UNKNOWN = "unknown"


class VADFrame(BaseModel):
    state: SpeechState
    probability: float = 0.0
    timestamp_ms: int = 0


class VADProvider(abc.ABC):
    name: str = "unnamed-vad"
    #: Frame size the provider expects, in samples at 16 kHz.
    frame_samples: int = 512

    @abc.abstractmethod
    def info(self) -> ProviderInfo: ...

    @abc.abstractmethod
    async def process_frame(self, frame: bytes) -> VADFrame:
        """Classify one fixed-size PCM16 frame."""

    @abc.abstractmethod
    async def health(self) -> HealthReport: ...

    def reset(self) -> None:
        """Clear internal RNN state between calls.

        An intentionally empty hook rather than an abstract method: most VAD implementations are
        stateless, so forcing every provider to implement this would be noise. Stateful ones
        (Silero's RNN mode, for example) override it.
        """
        return None

    async def aclose(self) -> None:
        return None


class TurnDecision(str, enum.Enum):
    COMPLETE = "complete"  # the caller has finished; the agent should respond
    INCOMPLETE = "incomplete"  # keep listening
    UNCERTAIN = "uncertain"  # wait a little longer / use a short backchannel


class TurnSignal(BaseModel):
    decision: TurnDecision
    confidence: float = 0.0
    reason: str = ""
    #: Suggested extra wait before forcing a decision, in ms.
    hold_ms: int = 0
    simulated: bool = False


class TurnDetector(abc.ABC):
    name: str = "unnamed-turn-detector"

    @abc.abstractmethod
    def info(self) -> ProviderInfo: ...

    @abc.abstractmethod
    async def decide(
        self,
        partial_transcript: str,
        *,
        silence_ms: int,
        language: str = "de",
        speech_rate_wps: float | None = None,
    ) -> TurnSignal:
        """Decide whether the caller has finished their turn."""

    async def health(self) -> HealthReport:
        from .types import HealthState

        return HealthReport(state=HealthState.HEALTHY, detail="in-process")

    async def aclose(self) -> None:
        return None
