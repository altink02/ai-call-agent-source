"""Voice test console: type a message, hear the agent answer (spec: Phase B slice).

One endpoint combines the two halves the operator cares about:

1. the **agent reply** — the exact same console path as ``POST /agents/{id}/test``
   (same prompt, tools, provider router and state machine; a simulated provider
   says so via ``simulated``);
2. the **spoken audio** — local ``espeak-ng`` invoked as an *unmodified
   out-of-process CLI* (never imported: linking GPL code into the product would
   be the derivative-work trap the licence gate exists to prevent — see
   docs/OPEN_SOURCE_DECISIONS.md). Audio is only claimed when the bytes are a
   real RIFF/WAV; synthesis failures come back as ``voice.available=false``
   with a reason, never as fabricated audio.
"""

from __future__ import annotations

import base64
import io
import os
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path
from typing import Any

from fastapi import APIRouter
from sqlalchemy import select

from app.api.deps import DbSession, TenantPrincipal
from app.api.v1.agents import test_agent
from app.core.errors import Forbidden, NotFound
from app.core.logging import get_logger
from app.models.agent import Agent, AgentStatus
from app.models.provider import Voice
from app.schemas.agent import TestMessageRequest
from app.schemas.voice import (
    VoiceEngineInfo,
    VoiceSpeakRequest,
    VoiceSpeakResponse,
    VoiceTalkRequest,
    VoiceTalkResponse,
)

router = APIRouter(prefix="/voice", tags=["voice"])
logger = get_logger(__name__)

#: Explicit override for unusual installs; then PATH; then the usual user prefix.
_ESPEAK_ENV = "ESPEAK_NG_BIN"
_ESPEAK_FALLBACKS = (Path.home() / ".local" / "bin" / "espeak-ng",)

#: espeak voice codes per platform language. Codes verified against
#: ``espeak-ng --voices`` for 1.52.0 (de, sq, en-us all present).
_VOICE_BY_LANGUAGE = {"de": "de", "sq": "sq", "en": "en-us"}
_DEFAULT_VOICE = "en-us"

_ESPEAK_TIMEOUT_SECONDS = 20


def find_espeak() -> str | None:
    """Locate the espeak-ng CLI. None means synthesis is honestly unavailable."""
    override = os.environ.get(_ESPEAK_ENV, "").strip()
    if override:
        candidate = Path(override)
        if candidate.is_file():
            return str(candidate)
    on_path = shutil.which("espeak-ng")
    if on_path:
        return on_path
    for candidate in _ESPEAK_FALLBACKS:
        if candidate.is_file():
            return str(candidate)
    return None


def _espeak_version(binary: str) -> str | None:
    try:
        out = subprocess.run(
            [binary, "--version"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    line = (out.stdout or out.stderr or "").strip().splitlines()
    return line[0] if line else None


def _voice_for_language(language: str) -> str:
    base = (language or "").lower().split("-")[0].split("_")[0]
    return _VOICE_BY_LANGUAGE.get(base, _DEFAULT_VOICE)


def synthesize(text: str, language: str) -> tuple[bytes | None, VoiceEngineInfo]:
    """Render ``text`` to WAV. Returns (wav_bytes, info) — bytes are None on any
    failure, with the reason recorded in ``info`` so the caller never has to
    guess."""
    binary = find_espeak()
    if binary is None:
        return None, VoiceEngineInfo(
            available=False,
            reason=(
                "espeak-ng CLI not found. Install espeak-ng or set "
                f"{_ESPEAK_ENV}; the text reply above is still valid."
            ),
        )

    voice = _voice_for_language(language)
    info = VoiceEngineInfo(voice=voice, version=_espeak_version(binary))
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        out_path = Path(tmp.name)
    try:
        proc = subprocess.run(
            [binary, "-v", voice, "-w", str(out_path), "--stdin"],
            input=text.encode("utf-8"),
            capture_output=True,
            timeout=_ESPEAK_TIMEOUT_SECONDS,
            check=False,
        )
        if proc.returncode != 0:
            detail = (proc.stderr or b"").decode("utf-8", "replace").strip()
            info.available = False
            info.reason = f"espeak-ng exited {proc.returncode}: {detail[:400] or 'no output'}"
            return None, info
        wav = out_path.read_bytes()
        # Claim audio only when the bytes actually look like a WAV: a binary that
        # exits 0 but writes nothing must not be reported as available.
        if len(wav) < 44 or wav[:4] != b"RIFF" or wav[8:12] != b"WAVE":
            info.available = False
            info.reason = "espeak-ng produced output that is not a RIFF/WAVE file"
            return None, info
        info.available = True
        return wav, info
    except subprocess.TimeoutExpired:
        info.available = False
        info.reason = f"espeak-ng timed out after {_ESPEAK_TIMEOUT_SECONDS}s"
        return None, info
    except OSError as exc:
        info.available = False
        info.reason = f"could not run espeak-ng: {exc}"
        return None, info
    finally:
        out_path.unlink(missing_ok=True)


async def _resolve_agent(db: DbSession, tenant_id, agent_id) -> Agent:
    """Explicit id wins; otherwise prefer a published agent, else any agent."""
    if agent_id is not None:
        agent = (
            await db.execute(
                select(Agent).where(
                    Agent.id == agent_id,
                    Agent.tenant_id == tenant_id,
                    Agent.deleted_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        if agent is None:
            raise NotFound("agent not found")
        return agent

    published = (
        await db.execute(
            select(Agent)
            .where(
                Agent.tenant_id == tenant_id,
                Agent.deleted_at.is_(None),
                Agent.status == AgentStatus.PUBLISHED,
            )
            .order_by(Agent.created_at)
            .limit(1)
        )
    ).scalar_one_or_none()
    if published is not None:
        return published

    any_agent = (
        await db.execute(
            select(Agent)
            .where(Agent.tenant_id == tenant_id, Agent.deleted_at.is_(None))
            .order_by(Agent.created_at)
            .limit(1)
        )
    ).scalar_one_or_none()
    if any_agent is None:
        raise NotFound("no agent exists yet — create and publish an agent first")
    return any_agent


@router.post("/talk", response_model=VoiceTalkResponse)
async def voice_talk(
    payload: VoiceTalkRequest,
    principal: TenantPrincipal,
    db: DbSession,
) -> VoiceTalkResponse:
    """Reply with the real agent console path, then speak the reply locally.

    The reply half reuses ``test_agent`` directly so there is exactly one
    conversation implementation in the codebase — the voice console cannot drift
    from the text console.
    """
    if not principal.can("agent:read"):
        raise Forbidden("missing permission agent:read")

    agent = await _resolve_agent(db, principal.tenant_id, payload.agent_id)

    # The console switches language only when the override is a base code
    # ("en") contained in the agent's supported_languages — a region tag like
    # "en-us" would never match and the request would silently fall back to
    # the agent default. Normalize before handing it over.
    requested = (payload.language or "").strip().lower()
    base_language = requested.split("-")[0].split("_")[0] or None

    turn = await test_agent(
        agent_id=agent.id,
        payload=TestMessageRequest(
            message=payload.message,
            language=base_language,
            session_id=payload.session_id,
            # Lab opt-in only — the owner console never sets this (Phase 2).
            allow_simulated=payload.allow_simulated,
        ),
        principal=principal,
        db=db,
    )

    wav, engine = synthesize(turn.reply, turn.language)
    if not engine.available:
        # Loud enough to be noticed in logs, but never fatal: the text reply is
        # still a real result and the UI shows the reason next to it.
        logger.warning(
            "voice synthesis unavailable",
            reason=engine.reason,
            language=turn.language,
        )

    return VoiceTalkResponse(
        session_id=turn.session_id,
        reply=turn.reply,
        language=turn.language,
        simulated=turn.simulated,
        latency=turn.latency,
        provider=turn.provider,
        model=turn.model,
        audio_b64=base64.b64encode(wav).decode("ascii") if wav else None,
        voice=engine,
    )


def _pcm_to_wav(pcm: bytes, sample_rate: int = 22050, channels: int = 1, width: int = 2) -> bytes:
    """Wrap raw 16-bit PCM in a RIFF/WAVE container for browser playback."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(channels)
        wav.setsampwidth(width)
        wav.setframerate(sample_rate)
        wav.writeframes(pcm)
    return buf.getvalue()


async def _select_speak_voice(
    db: DbSession,
    tenant_id: Any,
    agent: Agent | None,
    language: str,
    provider_name: str,
) -> Voice | None:
    """Pick the voice row for replay synthesis.

    Priority: explicit agent voice -> tenant+language+active provider ->
    language+active provider -> tenant+language -> language -> tenant+provider ->
    provider -> any non-offline. Global seed voices must never shadow the
    tenant's installed Piper voices just because they are older.
    """
    conditions = [
        (Voice.tenant_id == tenant_id) | (Voice.tenant_id.is_(None)),
        Voice.deleted_at.is_(None),
    ]
    if agent is not None and agent.voice_id:
        row = (
            await db.execute(
                select(Voice).where(*conditions, Voice.voice_id == agent.voice_id).limit(1)
            )
        ).scalars().first()
        if row is not None:
            return row
    tenant_only = Voice.tenant_id == tenant_id
    tiers = [
        [tenant_only, Voice.language == language, Voice.provider_type == provider_name],
        [Voice.language == language, Voice.provider_type == provider_name],
        [tenant_only, Voice.language == language],
        [Voice.language == language],
        [tenant_only, Voice.provider_type == provider_name],
        [Voice.provider_type == provider_name],
        [Voice.provider_type != "offline"],
    ]
    for extra in tiers:
        row = (
            await db.execute(
                select(Voice)
                .where(*conditions, *extra)
                .order_by(Voice.created_at)
                .limit(1)
            )
        ).scalars().first()
        if row is not None:
            return row
    return None


@router.post("/speak", response_model=VoiceSpeakResponse)
async def voice_speak(
    payload: VoiceSpeakRequest,
    principal: TenantPrincipal,
    db: DbSession,
) -> VoiceSpeakResponse:
    """Synthesise one fixed reply through the real configured TTS provider.

    This is the read-aloud/replay half of Chat & Listen (V2 §6 Mode A). It is
    deliberately NOT ``/voice/talk``: no language model runs, no session is
    touched and no tool can execute, so replaying a reply can never re-run the
    model, duplicate a ticket or repeat a booking. Synthesis goes through the
    tenant's provider chain (the installed Piper adapter when configured) — the
    eSpeak console path is never used here.
    """
    if not principal.can("agent:read"):
        raise Forbidden("missing permission agent:read")

    import time as _time

    from provider_sdk import ProviderKind, SynthesisRequest

    from app.services.provider_manager import build_router_for_tenant

    requested = (payload.language or "").strip().lower()
    base_language = requested.split("-")[0].split("_")[0] if requested else None

    agent: Agent | None = None
    if payload.agent_id is not None:
        agent = await _resolve_agent(db, principal.tenant_id, payload.agent_id)
    language = base_language or (agent.default_language if agent else None) or "de"

    try:
        built = await build_router_for_tenant(db, principal.tenant_id)
        tts = built.router.chain(ProviderKind.TTS)
    except Exception as exc:
        return VoiceSpeakResponse(
            language=language,
            available=False,
            reason=f"TTS provider could not be loaded: {exc}",
        )
    if not tts:
        return VoiceSpeakResponse(
            language=language,
            available=False,
            reason=(
                "No TTS provider is configured. Install/configure Piper (isolated) "
                "or another approved provider under Settings → AI & Voice."
            ),
        )

    provider = tts[0]
    info = provider.info()

    voice_row = await _select_speak_voice(
        db, principal.tenant_id, agent, language, info.name
    )
    if voice_row is None:
        return VoiceSpeakResponse(
            language=language,
            available=False,
            reason="No voice is configured for this tenant — add one under AI & Voice settings.",
        )

    request = SynthesisRequest(
        text=payload.text,
        voice_id=voice_row.voice_id,
        language=language,
        speed=voice_row.default_speed,
    )
    started = _time.perf_counter()
    try:
        buffer = bytearray()
        sample_rate = 22050
        async for chunk in provider.synthesize_stream(request):
            buffer.extend(chunk.data)
            if getattr(chunk, "sample_rate", None):
                sample_rate = int(chunk.sample_rate)
        audio = bytes(buffer)
    except Exception as exc:
        return VoiceSpeakResponse(
            language=language,
            engine=info.name,
            voice=voice_row.voice_id,
            available=False,
            reason=f"synthesis failed: {exc}",
        )
    elapsed_ms = round((_time.perf_counter() - started) * 1000, 2)
    if not audio:
        return VoiceSpeakResponse(
            language=language,
            engine=info.name,
            voice=voice_row.voice_id,
            available=False,
            reason="the provider returned no audio bytes",
            latency_ms=elapsed_ms,
        )
    # TTS providers stream raw PCM; browsers need a container for <audio>/Replay.
    wav_bytes = audio if audio[:4] == b"RIFF" else _pcm_to_wav(audio, sample_rate)
    return VoiceSpeakResponse(
        audio_b64=base64.b64encode(wav_bytes).decode("ascii"),
        language=language,
        engine=info.name,
        voice=voice_row.voice_id,
        available=True,
        detail=("simulated stand-in output — not intelligible speech" if info.simulated else None),
        latency_ms=elapsed_ms,
    )


__all__ = ["find_espeak", "router", "synthesize"]
