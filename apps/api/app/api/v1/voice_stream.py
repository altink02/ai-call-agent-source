"""Real-time voice endpoints (Phase 3): ticket, WebSocket stream, readiness, transcript.

Transport: the browser captures microphone PCM16 (16 kHz mono) and sends binary frames;
the server answers with JSON control events and binary TTS PCM frames. Every assistant
utterance has an ``utt`` id; ``audio_stop`` invalidates all older audio (barge-in).

Auth: the WebSocket never accepts a long-lived credential. A single-use ticket is minted
through ``POST /voice/stream-ticket`` (Bearer auth, ``agent:read``) and consumed once on
connect; it carries the tenant, user, agent and voice/language selection.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
import time
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from provider_sdk import SynthesisRequest
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.deps import DbSession, TenantPrincipal
from app.core.config import settings
from app.core.errors import Conflict, Forbidden, NotFound
from app.core.logging import get_logger
from app.db.session import get_sessionmaker
from app.models.agent import Agent, AgentStatus
from app.models.provider import ProviderConfig
from app.voice.pipeline import VoiceHooks, VoicePipeline
from app.voice.recorder import sessions
from app.voice.runtime import PreparedVoiceSession, VoiceNotReady, prepare_voice_session
from app.voice.tickets import VoiceTicket, tickets

router = APIRouter(prefix="/voice", tags=["voice"])
logger = get_logger(__name__)

_STT_SAMPLE_RATE = 16000
_MAX_TICKET_AGENTS = 200


class StreamTicketRequest(BaseModel):
    agent_id: uuid.UUID
    language: str | None = Field(default=None, max_length=16)
    voice_id: str | None = Field(default=None, max_length=160)
    use_published: bool = False
    model: str | None = Field(default=None, max_length=160)
    auto_language: bool = False
    #: The calling line for THIS session — session metadata supplied by the
    #: authenticated dashboard request (never model output). Trusted-source
    #: policy: app/agent/provenance.py documents why operator/session
    #: metadata is trusted while model-generated digits are not.
    caller_number: str | None = Field(default=None, max_length=40)


class StreamTicketResponse(BaseModel):
    ticket: str
    expires_in: float
    ws_path: str


class VoiceReadinessItem(BaseModel):
    key: str
    label: str
    status: str  # ready | missing | not_installed | not_tested | failed | client
    detail: str = ""
    action: str = ""


class VoiceReadinessResponse(BaseModel):
    agent_id: str
    language: str
    items: list[VoiceReadinessItem]
    voices: list[dict[str, str]]
    verified: bool = False


# --------------------------------------------------------------------------------------
# Ticket
# --------------------------------------------------------------------------------------


@router.post("/stream-ticket", response_model=StreamTicketResponse)
async def create_stream_ticket(
    payload: StreamTicketRequest,
    principal: TenantPrincipal,
    db: DbSession,
) -> StreamTicketResponse:
    if not principal.can("agent:read"):
        raise Forbidden("missing permission agent:read")
    agent = (
        await db.execute(
            select(Agent).where(
                Agent.id == payload.agent_id,
                Agent.tenant_id == principal.tenant_id,
                Agent.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if agent is None:
        raise NotFound("agent not found")
    if agent.status == AgentStatus.ARCHIVED:
        raise Conflict("agent is disabled (archived) — restore it before a voice session")
    ticket = tickets.issue(
        user_id=principal.user_id,  # type: ignore[arg-type]
        tenant_id=principal.tenant_id,  # type: ignore[arg-type]
        permissions=frozenset(principal.permissions),
        agent_id=agent.id,
        language=payload.language,
        voice_id=payload.voice_id,
        use_published=payload.use_published,
        model=payload.model,
        auto_language=payload.auto_language,
        caller_number=(payload.caller_number or "").strip() or None,
    )
    return StreamTicketResponse(
        ticket=ticket.ticket,
        expires_in=round(ticket.expires_at - ticket.created_at, 1),
        ws_path=f"/api/v1/voice/stream?ticket={ticket.ticket}",
    )


# --------------------------------------------------------------------------------------
# Transcript of the current (ephemeral) test session
# --------------------------------------------------------------------------------------


@router.get("/sessions/{session_id}/transcript")
async def get_session_transcript(
    session_id: str,
    principal: TenantPrincipal,
) -> dict[str, Any]:
    if not principal.can("agent:read"):
        raise Forbidden("missing permission agent:read")
    recorder = sessions.get(session_id, tenant_id=str(principal.tenant_id))
    if recorder is None:
        raise NotFound("voice session not found (sessions are kept in memory only)")
    return recorder.to_dict()


# --------------------------------------------------------------------------------------
# Readiness
# --------------------------------------------------------------------------------------


def _extra(row: ProviderConfig) -> dict[str, Any]:
    value = row.extra
    return dict(value) if isinstance(value, dict) else {}


@router.get("/readiness", response_model=VoiceReadinessResponse)
async def voice_readiness(
    principal: TenantPrincipal,
    db: DbSession,
    agent_id: uuid.UUID | None = None,
) -> VoiceReadinessResponse:
    if not principal.can("agent:read"):
        raise Forbidden("missing permission agent:read")
    rows = (
        (
            await db.execute(
                select(ProviderConfig).where(
                    ProviderConfig.tenant_id == principal.tenant_id,
                    ProviderConfig.deleted_at.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )
    enabled = [r for r in rows if r.enabled]
    agent: Agent | None = None
    if agent_id is not None:
        agent = (
            await db.execute(
                select(Agent).where(
                    Agent.id == agent_id,
                    Agent.tenant_id == principal.tenant_id,
                    Agent.deleted_at.is_(None),
                )
            )
        ).scalar_one_or_none()
    language = (agent.default_language if agent is not None else "de") or "de"
    items: list[VoiceReadinessItem] = []

    # 1 — language model
    llm_rows = [r for r in enabled if r.kind == "llm"]
    verified_llm = None
    for row in llm_rows:
        info = row.last_inference if isinstance(row.last_inference, dict) else {}
        if info.get("ok") is True:
            verified_llm = row
            break
    if verified_llm is not None:
        items.append(
            VoiceReadinessItem(
                key="llm",
                label="Language model ready",
                status="ready",
                detail=f"{verified_llm.display_name} ({verified_llm.default_model or 'model'}) — real inference verified",
            )
        )
    elif llm_rows:
        items.append(
            VoiceReadinessItem(
                key="llm",
                label="Language model ready",
                status="not_tested",
                detail=f"{llm_rows[0].display_name} is configured but real inference has not been verified",
                action="Settings → AI Models → press 'Test model'.",
            )
        )
    else:
        items.append(
            VoiceReadinessItem(
                key="llm",
                label="Language model ready",
                status="missing",
                detail="No language-model provider is configured.",
                action="Start llama.cpp or Ollama, then add a local provider in Settings → AI Models.",
            )
        )

    # 2 — speech recognition engine + model
    stt_rows = [r for r in enabled if r.kind == "stt" and r.provider_type != "scripted_stt"]
    stt_ready = None
    for row in stt_rows:
        extra = _extra(row)
        model_ref = str(extra.get("model_size") or "")
        if row.provider_type == "faster_whisper" and model_ref:
            path = Path(model_ref)
            looks_like_dir = path.is_dir() and any(path.glob("model.bin"))
            looks_like_name = not path.drive and not path.is_absolute() and "/" not in model_ref
            if looks_like_dir or looks_like_name:
                stt_ready = (row, model_ref)
                break
        elif row.provider_type != "faster_whisper":
            stt_ready = (row, model_ref or row.default_model or "")
            break
    if stt_rows:
        items.append(
            VoiceReadinessItem(
                key="stt_engine",
                label="Recognition engine ready",
                status="ready",
                detail=f"{stt_rows[0].display_name} ({stt_rows[0].provider_type})",
            )
        )
    else:
        items.append(
            VoiceReadinessItem(
                key="stt_engine",
                label="Recognition engine ready",
                status="missing",
                detail="No local speech-recognition provider is configured.",
                action="Settings → Providers → add 'faster_whisper' (local, CPU).",
            )
        )
    if stt_ready is not None:
        items.append(
            VoiceReadinessItem(
                key="stt_model",
                label="Recognition model installed",
                status="ready",
                detail=f"Model: {stt_ready[1]}",
            )
        )
        # V2.2 Phase B: the ACTIVE speech runtime knobs (heuristics — the
        # owner sees exactly what the session will use; per-turn transcript
        # confidence + latency travel with each `transcript` WS event).
        items.append(
            VoiceReadinessItem(
                key="stt_runtime",
                label="Speech runtime settings",
                status="ready",
                detail=(
                    f"beam={settings.stt_beam_size}, cpu_threads="
                    f"{settings.stt_cpu_threads or 'default'}, warmup="
                    f"{'on' if settings.stt_warmup_enabled else 'off'}, "
                    f"low_confidence_threshold="
                    f"{settings.stt_low_confidence_threshold}, "
                    f"echo_guard="
                    f"{'on' if settings.stt_echo_guard_enabled else 'off'}, "
                    f"endpoint_silence_ms={settings.vad_endpoint_silence_ms}"
                ),
            )
        )
    else:
        items.append(
            VoiceReadinessItem(
                key="stt_model",
                label="Recognition model installed",
                status="not_installed",
                detail="The faster-whisper model folder was not found.",
                action="Download the model to LucidLink/local disk and set 'model_size' to the model folder.",
            )
        )

    # 3 — speech engine + selected voice
    tts_rows = [r for r in enabled if r.kind == "tts" and r.provider_type != "tone_tts"]
    tts_row = tts_rows[0] if tts_rows else None
    voices: list[dict[str, str]] = []
    tts_problem: tuple[str, str, str] | None = None
    if tts_row is None:
        tts_problem = (
            "missing",
            "No neural speech provider is configured.",
            "Settings → Providers → add 'piper' with the piper executable and the voices folder.",
        )
    else:
        extra = _extra(tts_row)
        exe = str(extra.get("executable") or "piper")
        exe_ok = Path(exe).is_file() or bool(Path(exe).exists())
        voices_dir = Path(str(extra.get("voices_dir") or "models/piper"))
        if voices_dir.is_dir():
            for onnx_file in sorted(voices_dir.glob("*.onnx")):
                parts = onnx_file.stem.split("-")
                # Voice Library metadata from the .onnx.json sidecar — only keys
                # that actually exist there; gender/emotion are NOT claimed
                # (Piper voices do not carry them) — Phase 3.1 §5 honesty.
                meta: dict[str, Any] = {}
                sidecar = onnx_file.parent / f"{onnx_file.name}.json"
                if sidecar.is_file():
                    try:
                        loaded = json.loads(sidecar.read_text(encoding="utf-8"))
                        if isinstance(loaded, dict):
                            meta = loaded
                    except Exception:
                        meta = {}
                raw_audio = meta.get("audio")
                audio: dict[str, Any] = raw_audio if isinstance(raw_audio, dict) else {}
                # Phase 3.1 §5: a voice's language counts as VERIFIED only when the
                # installed filename declares it in the standard <lang>_<REGION>-… form.
                # Anything else stays "" (unverified) — the resolver refuses it rather
                # than guessing compatibility from a random stem.
                stem_base = parts[0].split("_")[0] if parts else ""
                language_verified = bool(re.fullmatch(r"[a-z]{2,3}", stem_base or ""))
                entry: dict[str, str] = {
                    "id": onnx_file.stem,
                    "language": stem_base if language_verified else "",
                    "language_verified": "true" if language_verified else "false",
                    "name": onnx_file.stem,
                    "size_mb": str(round(onnx_file.stat().st_size / 1048576, 1)),
                    "license": "per-voice — THIRD_PARTY_LICENSE_AUDIT",
                }
                sample_rate = str(audio.get("sample_rate") or "").strip()
                if sample_rate:
                    entry["sample_rate"] = sample_rate
                dataset = str(meta.get("dataset") or "").strip()
                if dataset:
                    entry["dataset"] = dataset
                voices.append(entry)
        if not exe_ok:
            tts_problem = (
                "missing",
                f"Piper executable not found: {exe}",
                "Install piper-tts in its own venv and point the provider's 'executable' at piper.exe.",
            )
        elif not voices:
            tts_problem = (
                "not_installed",
                "The Piper voices folder contains no .onnx voice.",
                f"Put a voice (.onnx + .onnx.json) into {voices_dir}.",
            )
    if tts_problem is None:
        # Phase 3.1 §5 honesty: show which installed voices actually carry a
        # verifiable language instead of implying every file on disk is usable.
        unverified = [v["id"] for v in voices if v.get("language_verified") != "true"]
        if unverified:
            items.append(
                VoiceReadinessItem(
                    key="voice_language_metadata",
                    label="Voice language metadata",
                    status="not_tested",
                    detail=(
                        "These installed voices do not declare a language in the "
                        "<lang>_<REGION>-name form: "
                        + ", ".join(unverified)
                        + ". The resolver treats them as unverified and will not "
                        "select them for a language match."
                    ),
                    action=(
                        "Rename to the standard form (e.g. de_DE-kerstin-low.onnx) "
                        "or install voices that carry language metadata."
                    ),
                )
            )
        items.append(
            VoiceReadinessItem(
                key="tts_engine",
                label="Speech engine ready",
                status="ready",
                detail=f"{tts_row.display_name if tts_row else 'Piper'} — {len(voices)} voice(s) installed",
            )
        )
        selected = (agent.voice_id if agent is not None else None) or ""
        installed_ids = {v["id"] for v in voices}
        if selected and selected not in installed_ids:
            items.append(
                VoiceReadinessItem(
                    key="tts_voice",
                    label="Selected voice installed",
                    status="not_installed",
                    detail=f"The agent's voice '{selected}' is not installed.",
                    action=f"Install it or pick one of: {', '.join(sorted(installed_ids))}.",
                )
            )
        else:
            items.append(
                VoiceReadinessItem(
                    key="tts_voice",
                    label="Selected voice installed",
                    status="ready",
                    detail=(
                        f"Voice: {selected}"
                        if selected
                        else f"Automatic by language ({language}) — installed: {', '.join(sorted(installed_ids))}"
                    ),
                )
            )
        # Phase 3.1: language-specific availability. A German voice must not make an
        # English or Albanian session look ready — the resolver refuses to fall back.
        supported = {
            str(lang or "").strip().lower().split("_")[0].split("-")[0]
            for lang in (getattr(agent, "supported_languages", None) or [])
            if lang
        } or {language}
        installed_langs = {str(v.get("language") or "").lower() for v in voices} - {""}
        missing_langs = sorted(supported - installed_langs - {"mul"})
        if missing_langs:
            items.append(
                VoiceReadinessItem(
                    key="voice_language",
                    label="Voice for each conversation language",
                    status="not_installed",
                    detail=(
                        "No installed voice speaks: "
                        + ", ".join(missing_langs)
                        + f". Installed languages: {', '.join(sorted(installed_langs)) or 'none'}."
                    ),
                    action=(
                        "Install a .onnx + .onnx.json voice for each missing language "
                        "(standard German, US English, Standard Albanian) into the voices folder."
                    ),
                )
            )
        else:
            items.append(
                VoiceReadinessItem(
                    key="voice_language",
                    label="Voice for each conversation language",
                    status="ready",
                    detail=f"Installed voices cover: {', '.join(sorted(supported))}.",
                )
            )
    else:
        status, detail, action = tts_problem
        items.append(
            VoiceReadinessItem(key="tts_engine", label="Speech engine ready", status=status, detail=detail, action=action)
        )
        items.append(
            VoiceReadinessItem(
                key="tts_voice",
                label="Selected voice installed",
                status=status,
                detail="No usable voice until the speech engine is ready.",
                action=action,
            )
        )

    # 3b — speech worker diagnostics (compact: mode, state, voice, recent error).
    # Never claims readiness from a merely-existing process: "ready" requires a
    # completed synthesis; before that the persistent worker reports not_tested.
    if tts_row is not None and tts_row.provider_type == "piper":
        from provider_sdk.builtin.piper_worker import get_piper_worker_manager

        snap = get_piper_worker_manager().snapshot()
        mode = settings.piper_tts_mode
        recent_error = str(snap.get("last_error") or "").strip()
        if mode == "legacy":
            worker_status = "ready"
            detail = (
                "mode=legacy — one piper process per phrase "
                "(explicit rollback; default is persistent since the acceptance run)"
            )
            action = ""
        elif snap["state"] == "failed":
            worker_status = "failed"
            detail = f"mode=persistent, state=failed — {recent_error[:160] or 'unknown error'}"
            action = "Restart the API after checking the piper executable and voice file."
        elif snap["state"] in ("ready", "busy"):
            worker_status = "ready"
            detail = (
                f"mode=persistent, state={snap['state']}, voice={snap['voice'] or '—'}, "
                f"restarts={snap['restarts']}, queue={snap['queue_depth']}/{snap['queue_max']}, "
                f"last_error={recent_error[:160] or '—'}"
            )
            action = ""
        else:
            worker_status = "not_tested"
            detail = (
                f"mode=persistent, state={snap['state']} — no completed synthesis yet "
                f"(readiness follows real output, not a running process)"
            )
            action = "Start a voice conversation; the worker reports ready after real synthesis."
        items.append(
            VoiceReadinessItem(
                key="tts_worker",
                label="Speech worker",
                status=worker_status,
                detail=detail,
                action=action,
            )
        )

    # 4 — client-side checks (the server cannot know these; the browser fills them in)
    items.append(
        VoiceReadinessItem(
            key="microphone",
            label="Microphone permission",
            status="client",
            detail="Checked in the browser when you press Start conversation.",
        )
    )
    items.append(
        VoiceReadinessItem(
            key="transport",
            label="Audio transport connected",
            status="client",
            detail="Checked when the voice WebSocket connects.",
        )
    )

    verified = False
    for rec in list(sessions._items.values()):
        if (
            rec.tenant_id == str(principal.tenant_id)
            and (agent is None or rec.agent_id == str(agent.id))
            and any(e.get("kind") == "first_audio" for e in rec.events)
        ):
            verified = True
            break
    items.append(
        VoiceReadinessItem(
            key="verified",
            label="Genuine voice conversation verified",
            status="ready" if verified else "not_tested",
            detail=(
                "A completed voice session produced a real model reply and synthesized audio (no audio is stored)."
                if verified
                else "No completed voice turn has been observed in this API process yet."
            ),
            action="" if verified else "Open the Voice tab and run one real conversation.",
        )
    )

    return VoiceReadinessResponse(
        agent_id=str(agent.id) if agent is not None else "",
        language=language,
        items=items,
        voices=voices,
        verified=verified,
    )


# --------------------------------------------------------------------------------------
# WebSocket stream
# --------------------------------------------------------------------------------------


async def _warm_engines(prepared: PreparedVoiceSession) -> None:
    """Trigger STT model load + one tiny TTS synthesis (Phase 3.1)."""
    stt = prepared.stt
    health = getattr(stt, "health", None)
    if callable(health):
        with contextlib.suppress(Exception):
            await health()
    with contextlib.suppress(Exception):
        request = SynthesisRequest(
            text=".",
            voice_id=prepared.voice_id,
            language=prepared.language,
            speed=1.0,
        )
        async for _chunk in prepared.tts.synthesize_stream(request):
            pass


def _hooks_for(prepared: PreparedVoiceSession) -> VoiceHooks:
    stt = prepared.stt
    tts = prepared.tts
    voice_id = prepared.voice_id

    async def transcribe(pcm: bytes, language: str | None) -> Any:
        return await stt.transcribe_segment(
            pcm,
            sample_rate=_STT_SAMPLE_RATE,
            language=language,
            prompt=prepared.stt_prompt or None,
        )

    async def respond(text: str, language: str, on_delta: Any) -> Any:
        return await prepared.session.respond(text, language=language, on_delta=on_delta)

    async def synthesize(text: str, requested_voice: str, language: str, speed: float) -> Any:
        request = SynthesisRequest(
            text=text,
            voice_id=requested_voice or voice_id,
            language=language,
            speed=speed,
        )
        async for chunk in tts.synthesize_stream(request):
            yield chunk

    return VoiceHooks(transcribe=transcribe, respond=respond, synthesize=synthesize)


@router.websocket("/stream")
async def voice_stream(websocket: WebSocket) -> None:
    ticket_value = websocket.query_params.get("ticket", "")
    await websocket.accept()
    ticket: VoiceTicket | None = tickets.consume(ticket_value)
    if ticket is None:
        await websocket.send_json(
            {
                "type": "error",
                "stage": "auth",
                "message": "The voice session ticket is invalid, expired or already used. Start the conversation again.",
                "code": "invalid_ticket",
            }
        )
        await websocket.close(code=4401)
        return

    send_lock = asyncio.Lock()

    async def send_json(payload: dict[str, Any]) -> None:
        async with send_lock:
            await websocket.send_text(json.dumps(payload, ensure_ascii=False))

    async def send_audio(data: bytes) -> None:
        async with send_lock:
            await websocket.send_bytes(data)

    pipeline: VoicePipeline | None = None
    warm_task: asyncio.Task[Any] | None = None
    prepared_tts: Any = None
    try:
        async with get_sessionmaker()() as db:
            try:
                prepared = await prepare_voice_session(db, ticket)
            except VoiceNotReady as exc:
                await send_json(
                    {
                        "type": "error",
                        "stage": "setup",
                        "code": exc.code,
                        "message": exc.message,
                        "actionable": exc.actionable,
                    }
                )
                await websocket.close(code=4403)
                return
            except Exception as exc:
                await send_json(
                    {
                        "type": "error",
                        "stage": "setup",
                        "code": "setup_failed",
                        "message": str(exc),
                    }
                )
                await websocket.close(code=4403)
                return

            prepared_tts = prepared.tts
            recorder = sessions.create(
                agent_id=str(ticket.agent_id),
                tenant_id=str(ticket.tenant_id),
                language=prepared.language,
                voice_id=prepared.voice_id,
                config_source=prepared.config_source,
                config_version=prepared.config_version,
            )
            recorder.add(
                "session_started",
                provider=prepared.session.config.llm_model,
                stt=getattr(prepared.stt, "name", "stt"),
                tts=getattr(prepared.tts, "name", "tts"),
                voice_id=prepared.voice_id,
                language=prepared.language,
                config_source=prepared.config_source,
                config_version=prepared.config_version,
            )
            pipeline = VoicePipeline(
                recorder=recorder,
                hooks=_hooks_for(prepared),
                send_json=send_json,
                send_audio=send_audio,
                # With auto_language the pipeline starts without a fixed language so the
                # STT-detected language of each utterance drives the reply and the voice.
                language="" if prepared.auto_language else prepared.language,
                voice_id=prepared.voice_id,
                stt_language=prepared.stt_language,
                auto_language=prepared.auto_language,
                sample_rate=_STT_SAMPLE_RATE,
                streaming_allowed=prepared.streaming_allowed,
            )
            await pipeline.start()

            # Phase 3.1 (latency): pay the cold start now — the faster-whisper
            # model load and the first Piper process+model load happen while the
            # caller is still granting the microphone, not inside the first
            # answer. Best-effort: a warm-up failure surfaces as a real error on
            # the first turn, never as a fake success here.
            # V2.2 Phase B: the preload is optional (Settings
            # `stt_warmup_enabled`) for machines that prefer to defer the load.
            warm_task = (
                asyncio.create_task(_warm_engines(prepared))
                if settings.stt_warmup_enabled
                else None
            )

            while True:
                message = await websocket.receive()
                if message.get("type") == "websocket.disconnect":
                    break
                raw_bytes = message.get("bytes")
                raw_text = message.get("text")
                if raw_bytes:
                    await pipeline.feed_audio(raw_bytes)
                    continue
                if not raw_text:
                    continue
                try:
                    control = json.loads(raw_text)
                except json.JSONDecodeError:
                    continue
                kind = control.get("type")
                if kind == "stop_playback":
                    await pipeline.stop_playback()
                elif kind == "barge_in":
                    await pipeline.on_client_barge_in()
                elif kind == "commit":
                    await pipeline.flush_utterance()
                elif kind == "playback_metrics":
                    # Client-reported playback timing (Phase 3.1 §2 / V2 §8) —
                    # stored on the in-memory recorder only, never audio, and
                    # echoed back so the metrics panel shows the browser's own
                    # measurement (arrival_ms = first chunk received → scheduled).
                    playback_utt = int(control.get("utt") or 0)
                    playback_queue = float(control.get("queue_ms") or 0.0)
                    arrival_raw = control.get("arrival_ms")
                    playback_arrival = (
                        float(arrival_raw) if arrival_raw is not None else None
                    )
                    pipeline.recorder.add(
                        "playback_metrics",
                        utt=playback_utt,
                        queue_ms=playback_queue,
                        arrival_ms=playback_arrival,
                    )
                    await send_json(
                        {
                            "type": "playback_metrics",
                            "utt": playback_utt,
                            "queue_ms": playback_queue,
                            "arrival_ms": playback_arrival,
                        }
                    )
                elif kind == "playback_started":
                    # Browser timer fired at the scheduled AudioContext start —
                    # an ESTIMATE of audible onset (schedule truth), never a
                    # measurement of physical speaker output.
                    started_utt = int(control.get("utt") or 0)
                    audible_raw = control.get("audible_ms")
                    audible_ms = float(audible_raw) if audible_raw is not None else None
                    pipeline.recorder.add(
                        "playback_started",
                        utt=started_utt,
                        audible_ms=audible_ms,
                        estimated=True,
                    )
                    await send_json(
                        {
                            "type": "playback_started",
                            "utt": started_utt,
                            "audible_ms": audible_ms,
                            "estimated": True,
                        }
                    )
                elif kind == "ping":
                    await send_json({"type": "pong", "at": time.time()})
                elif kind == "end":
                    break
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        logger.warning("voice stream failed", error=str(exc))
        with contextlib.suppress(Exception):
            await websocket.send_json(
                {"type": "error", "stage": "transport", "message": "The voice session ended unexpectedly."}
            )
    finally:
        if warm_task is not None and not warm_task.done():
            warm_task.cancel()
        if pipeline is not None:
            with contextlib.suppress(Exception):
                await pipeline.close()
        # Release the persistent-worker lease for this conversation (no-op in legacy
        # mode); the idle timer then stops an unused worker after the configured period.
        if prepared_tts is not None:
            with contextlib.suppress(Exception):
                await prepared_tts.aclose()
        with contextlib.suppress(Exception):
            await websocket.close()


__all__ = ["router"]
