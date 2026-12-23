"""Voice test schemas: type a message, hear the agent answer.

The response deliberately separates three honesty questions that a combined
"it talked" flag would blur: what the *agent* said (reply), whether the reply
came from a real model or the scripted stand-in (simulated), and whether the
*audio* was actually produced by a local TTS engine (voice.available).
"""

from __future__ import annotations

import uuid

from pydantic import BaseModel, Field


class VoiceTalkRequest(BaseModel):
    """One turn of the text-to-speech test console."""

    message: str = Field(min_length=1, max_length=4000)
    #: Pick the tenant's agent when omitted (first published, else first created).
    agent_id: uuid.UUID | None = None
    language: str | None = None
    #: Continue an existing console session; omit to start a new one.
    session_id: str | None = None
    #: Lab opt-in to the scripted stand-in — the owner UI never sets this.
    allow_simulated: bool = False


class VoiceEngineInfo(BaseModel):
    """What produced (or failed to produce) the audio — never invented."""

    engine: str = "espeak-ng"
    version: str | None = None
    #: The espeak voice code actually used, e.g. ``de``, ``sq``, ``en-us``.
    voice: str | None = None
    #: GPL-3.0-or-later, invoked as an unmodified out-of-process CLI — see
    #: docs/OPEN_SOURCE_DECISIONS.md for why that aggregation is acceptable
    #: here (same posture as the audit's out-of-process GPL softswitch note).
    licence: str = "GPL-3.0-or-later (out-of-process CLI, unmodified)"
    #: Robotic formant synthesis: honest quality label, never "natural".
    quality: str = "experimental"
    available: bool = False
    #: Populated only when available is False (binary missing, synth failed...).
    reason: str | None = None


class VoiceSpeakRequest(BaseModel):
    """Synthesise ONE already-approved reply — replay/read-aloud, never a new turn.

    No session, no model, no tools: the response can only ever be audio of the
    exact text sent, so replaying a reply can never re-run the language model or
    duplicate a business action (V2 §6 Mode A).
    """

    text: str = Field(min_length=1, max_length=4000)
    language: str | None = None
    #: Resolve the agent's configured voice when given; otherwise the tenant default.
    agent_id: uuid.UUID | None = None


class VoiceSpeakResponse(BaseModel):
    """Audio for one fixed text, with honest engine provenance."""

    audio_b64: str | None = None
    audio_mime: str = "audio/wav"
    language: str = "de"
    #: Provider name actually used (e.g. "piper"); None when unavailable.
    engine: str | None = None
    #: The configured voice_id that was synthesised.
    voice: str | None = None
    available: bool = False
    #: Exact failure reason when available is False (never smoothed over).
    reason: str | None = None
    #: Provider detail (e.g. simulated stand-in wording) — honesty passthrough.
    detail: str | None = None
    latency_ms: float | None = None


class VoiceTalkResponse(BaseModel):
    session_id: str
    reply: str
    language: str
    simulated: bool = False
    latency: dict = Field(default_factory=dict)
    provider: str | None = None
    model: str | None = None
    #: Base64 WAV of the reply, or None when synthesis was unavailable.
    audio_b64: str | None = None
    audio_mime: str = "audio/wav"
    voice: VoiceEngineInfo
