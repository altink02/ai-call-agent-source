"""Shared real-time voice runtime (Phase 3).

Pipeline modules:

* :mod:`.vad` — energy VAD with adaptive noise floor and barge-in sensitivity;
* :mod:`.sentences` — incremental sentence segmentation for streamed synthesis;
* :mod:`.pipeline` — transport-agnostic turn loop (VAD → STT → Phase-2 agent → TTS);
* :mod:`.tickets` — single-use WebSocket tickets;
* :mod:`.recorder` — ephemeral session transcript/event record;
* :mod:`.runtime` — wires the Phase 2 provider router, agent config and providers.
"""

from app.voice.pipeline import VoiceHooks, VoicePipeline
from app.voice.recorder import VoiceSessionRecorder, sessions
from app.voice.tickets import TicketStore, VoiceTicket, tickets

__all__ = [
    "TicketStore",
    "VoiceHooks",
    "VoicePipeline",
    "VoiceSessionRecorder",
    "VoiceTicket",
    "sessions",
    "tickets",
]
