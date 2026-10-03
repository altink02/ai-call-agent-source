"""Call state machine (spec §53) and layered end-of-turn detection (spec §11).

The spec is explicit that a call agent must not "rely only on free-form LLM conversation" and
must not "wait a fixed 2 seconds after every caller sentence". Both concerns live here, in pure
Python with no audio dependencies, so they are fully unit-testable on a machine with no
microphone and no GPU.
"""

from __future__ import annotations

import enum
import re
import time
from dataclasses import dataclass, field
from typing import Any


class CallState(str, enum.Enum):
    """Mirrors ``app.models.call.CallState`` but is usable without the ORM."""

    INITIALIZING = "initializing"
    RINGING = "ringing"
    ACTIVE = "active"
    LISTENING = "listening"
    THINKING = "thinking"
    TOOL_RUNNING = "tool_running"
    SPEAKING = "speaking"
    INTERRUPTED = "interrupted"
    HOLDING = "holding"
    TRANSFERRING = "transferring"
    ENDING = "ending"
    COMPLETED = "completed"
    FAILED = "failed"


#: Allowed transitions. Anything not listed is a bug and raises.
TRANSITIONS: dict[CallState, frozenset[CallState]] = {
    CallState.INITIALIZING: frozenset({CallState.RINGING, CallState.ACTIVE, CallState.FAILED}),
    CallState.RINGING: frozenset(
        {CallState.ACTIVE, CallState.FAILED, CallState.COMPLETED, CallState.ENDING}
    ),
    CallState.ACTIVE: frozenset(
        {
            CallState.LISTENING,
            CallState.SPEAKING,
            CallState.HOLDING,
            CallState.TRANSFERRING,
            CallState.ENDING,
            CallState.FAILED,
        }
    ),
    CallState.LISTENING: frozenset(
        {
            CallState.THINKING,
            CallState.SPEAKING,
            CallState.ENDING,
            CallState.HOLDING,
            CallState.FAILED,
        }
    ),
    CallState.THINKING: frozenset(
        {
            CallState.SPEAKING,
            CallState.TOOL_RUNNING,
            CallState.LISTENING,
            CallState.ENDING,
            CallState.FAILED,
        }
    ),
    CallState.TOOL_RUNNING: frozenset(
        {
            CallState.THINKING,
            CallState.SPEAKING,
            CallState.LISTENING,
            CallState.FAILED,
            CallState.ENDING,
        }
    ),
    CallState.SPEAKING: frozenset(
        {
            CallState.LISTENING,
            CallState.INTERRUPTED,
            CallState.ENDING,
            CallState.HOLDING,
            CallState.TRANSFERRING,
            CallState.FAILED,
        }
    ),
    CallState.INTERRUPTED: frozenset(
        {CallState.LISTENING, CallState.THINKING, CallState.ENDING, CallState.FAILED}
    ),
    CallState.HOLDING: frozenset(
        {CallState.ACTIVE, CallState.LISTENING, CallState.ENDING, CallState.FAILED}
    ),
    CallState.TRANSFERRING: frozenset(
        {CallState.ACTIVE, CallState.ENDING, CallState.COMPLETED, CallState.FAILED}
    ),
    CallState.ENDING: frozenset({CallState.COMPLETED, CallState.FAILED}),
    CallState.COMPLETED: frozenset(),
    CallState.FAILED: frozenset(),
}

TERMINAL_STATES = frozenset({CallState.COMPLETED, CallState.FAILED})


class InvalidTransition(RuntimeError):
    pass


@dataclass(slots=True)
class StateTransition:
    from_state: CallState
    to_state: CallState
    at_ms: int
    reason: str = ""


@dataclass
class CallStateMachine:
    """Guarded state machine with a full transition history for the call-review timeline."""

    state: CallState = CallState.INITIALIZING
    started_at: float = field(default_factory=time.monotonic)
    history: list[StateTransition] = field(default_factory=list)

    @property
    def elapsed_ms(self) -> int:
        return int((time.monotonic() - self.started_at) * 1000)

    @property
    def is_terminal(self) -> bool:
        return self.state in TERMINAL_STATES

    def can(self, target: CallState) -> bool:
        return target in TRANSITIONS.get(self.state, frozenset())

    def to(self, target: CallState, *, reason: str = "", force: bool = False) -> None:
        if target is self.state:
            return
        if not force and not self.can(target):
            raise InvalidTransition(
                f"illegal transition {self.state.value} -> {target.value} ({reason or 'no reason'})"
            )
        self.history.append(StateTransition(self.state, target, self.elapsed_ms, reason))
        self.state = target

    def fail(self, reason: str) -> None:
        self.to(CallState.FAILED, reason=reason, force=True)

    def end(self, reason: str = "completed") -> None:
        self.to(CallState.ENDING, reason=reason, force=True)
        self.to(CallState.COMPLETED, reason=reason, force=True)

    def transitions_dict(self) -> list[dict[str, Any]]:
        return [
            {
                "from": t.from_state.value,
                "to": t.to_state.value,
                "at_ms": t.at_ms,
                "reason": t.reason,
            }
            for t in self.history
        ]


# --------------------------------------------------------------------------------------
# Layered end-of-turn detection (spec §11)
# --------------------------------------------------------------------------------------


class TurnDecision(str, enum.Enum):
    COMPLETE = "complete"
    INCOMPLETE = "incomplete"
    UNCERTAIN = "uncertain"


#: German, Albanian and English connectives that signal the caller is NOT finished.
TRAILING_CONNECTIVES: tuple[str, ...] = (
    # German
    "und",
    "oder",
    "aber",
    "also",
    "ähm",
    "äh",
    "genau",
    "das heißt",
    "beziehungsweise",
    "sowie",
    "dann",
    "weil",
    "wenn",
    "dass",
    # Albanian
    "dhe",
    "ose",
    "por",
    "pra",
    "domethënë",
    "pastaj",
    "sepse",
    "nëse",
    "që",
    "hmm",
    # English
    "and",
    "or",
    "but",
    "so",
    "because",
    "if",
    "that",
    "um",
    "uh",
    "well",
)

#: Words that strongly signal the turn is over.
CLOSING_CUES: tuple[str, ...] = (
    "danke",
    "vielen dank",
    "das war alles",
    "das wär's",
    "das wäre alles",
    "auf wiederhören",
    "tschuess",
    "tschüss",
    "servus",
    "wiedersehen",
    "faleminderit",
    "kaq",
    "mirupafshim",
    "tung",
    "thank you",
    "thanks",
    "that's all",
    "that is all",
    "goodbye",
    "bye",
)

_SENTENCE_END = re.compile(r"[.!?…]\s*$")


@dataclass(slots=True)
class TurnSignal:
    decision: TurnDecision
    confidence: float
    reason: str
    hold_ms: int = 0
    simulated: bool = False


@dataclass
class LayeredTurnDetector:
    """Four layers, evaluated in order. Pure Python; no model required.

    Layer 1 (frame VAD) happens upstream — this class is given ``silence_ms``. Layers 2-4 are
    here: adaptive pause timing, a semantic heuristic, and a contextual override.
    """

    language: str = "de"
    #: Baseline pause considered a turn end when we have no better information.
    base_pause_ms: int = 550
    #: Never wait longer than this, however uncertain we are (spec: no fixed 2 s wait).
    max_pause_ms: int = 1400

    def adaptive_pause_ms(self, speech_rate_wps: float | None) -> int:
        """Faster speakers get a shorter pause budget; slow speakers get a longer one."""
        if not speech_rate_wps or speech_rate_wps <= 0:
            return self.base_pause_ms
        # 2.0 w/s (brisk) -> ~430 ms; 1.0 w/s (measured) -> ~700 ms; 0.6 w/s (slow) -> ~900 ms.
        scaled = self.base_pause_ms * (1.35 - 0.45 * min(speech_rate_wps, 3.0))
        return int(max(320, min(self.max_pause_ms, scaled)))

    def decide(
        self,
        partial_transcript: str,
        *,
        silence_ms: int,
        speech_rate_wps: float | None = None,
    ) -> TurnSignal:
        text = (partial_transcript or "").strip()
        lowered = text.lower().rstrip(" .,!?…")
        pause_budget = self.adaptive_pause_ms(speech_rate_wps)

        # Layer 4a: explicit closing cue — the caller is done regardless of pause length.
        if lowered and any(lowered.endswith(cue) for cue in CLOSING_CUES):
            return TurnSignal(TurnDecision.COMPLETE, 0.95, "closing cue detected", hold_ms=0)

        # Layer 4b: trailing connective — the caller is mid-thought.
        last_word = lowered.split()[-1] if lowered.split() else ""
        if last_word and last_word in TRAILING_CONNECTIVES:
            return TurnSignal(
                TurnDecision.INCOMPLETE,
                0.8,
                f"trailing connective '{last_word}'",
                hold_ms=self.max_pause_ms,
            )

        # Layer 3: sentence-final punctuation is a strong (but not absolute) signal.
        if _SENTENCE_END.search(text):
            if silence_ms >= pause_budget:
                return TurnSignal(TurnDecision.COMPLETE, 0.85, "terminal punctuation + pause")
            return TurnSignal(
                TurnDecision.UNCERTAIN,
                0.5,
                "terminal punctuation but short pause",
                hold_ms=pause_budget - silence_ms,
            )

        # Layer 2: pause timing alone.
        if silence_ms >= pause_budget:
            # A very long silence is a turn end even without punctuation.
            if silence_ms >= self.max_pause_ms:
                return TurnSignal(
                    TurnDecision.COMPLETE, 0.7, "long silence exceeded maximum pause budget"
                )
            # A short utterance with a full pause is probably complete.
            if len(text.split()) <= 6:
                return TurnSignal(TurnDecision.COMPLETE, 0.65, "short utterance + pause")
            return TurnSignal(
                TurnDecision.UNCERTAIN, 0.45, "pause reached but utterance looks open", hold_ms=200
            )

        return TurnSignal(
            TurnDecision.INCOMPLETE,
            0.6,
            f"still speaking (silence {silence_ms}ms < budget {pause_budget}ms)",
            hold_ms=max(0, pause_budget - silence_ms),
        )


# --------------------------------------------------------------------------------------
# Backchannels
# --------------------------------------------------------------------------------------

#: Short acknowledgements, varied so the agent does not repeat itself (spec §2, §54).
BACKCHANNELS: dict[str, tuple[str, ...]] = {
    "de": ("Mhm.", "Verstanden.", "Alles klar.", "Ja, gerne.", "Notiert.", "Genau."),
    "sq": ("Në rregull.", "Kuptohet.", "Po, vazhdoni.", "Shënova.", "Mirë."),
    "en": ("Mm-hm.", "Got it.", "Right.", "Okay.", "Noted."),
}

#: Fillers we explicitly discourage, kept here so tests can assert the prompt forbids them.
DISCOURAGED_PHRASES: tuple[str, ...] = (
    "als KI-Sprachmodell",
    "as an AI language model",
    "as an AI assistant",
    "ich bin nur ein Programm",
    "how can I assist you today",
    "wie kann ich Ihnen heute helfen",
)


def pick_backchannel(language: str, turn_index: int) -> str:
    """Deterministic-but-varied backchannel so behaviour is testable."""
    options = BACKCHANNELS.get(language, BACKCHANNELS["en"])
    return options[turn_index % len(options)]
