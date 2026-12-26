"""Wires the Phase 2 conversation engine and provider router into a voice session.

Nothing here re-implements conversation logic: the voice pipeline drives the same
``AgentSession`` (same prompt builder, same tool loop, same provider router with
``include_scripted=False``) the text console uses. This module only resolves the
configured STT/TTS providers and validates that the requested voice and language exist,
returning actionable messages when they do not.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, cast

from provider_sdk import ProviderKind
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.conversation import AgentSession
from app.api.v1.agents import (
    _load_active_agent,
    _load_approved_examples,
    _session_config,
)
from app.db.session import get_sessionmaker
from app.models.agent import AgentToolBinding
from app.services.provider_manager import build_router_for_tenant
from app.services.retrieval import DbRetriever
from app.services.tool_catalogue import get_tool_registry
from app.services.tool_services import build_tool_services
from app.voice.tickets import VoiceTicket

#: Stand-ins that must never be used as the voice path's ears or mouth.
_STANDIN_STT = {"scripted-stt"}
_STANDIN_TTS = {"tone-tts"}


class VoiceNotReady(Exception):
    """A required voice component is missing; ``actionable`` says what to do about it."""

    def __init__(self, code: str, message: str, actionable: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.actionable = actionable


@dataclass(slots=True)
class VoicePrincipal:
    """Minimal principal snapshot carried by a voice ticket (no cookie, no long-lived token)."""

    tenant_id: uuid.UUID
    user_id: uuid.UUID
    permissions: frozenset[str]

    def can(self, permission: str) -> bool:
        return "*" in self.permissions or permission in self.permissions


@dataclass(slots=True)
class PreparedVoiceSession:
    session: AgentSession
    config_source: str
    config_version: int | None
    stt: Any
    tts: Any
    voice_id: str
    language: str
    stt_language: str | None
    auto_language: bool
    streaming_allowed: bool = True
    #: Domain/decoding hint for the speech recognizer (target-language words
    #: only; never a cross-language prompt that could pull Whisper into the
    #: wrong language).
    stt_prompt: str = ""


# Per-language decoding hints for faster-whisper. Generic customer-service
# vocabulary only, written in the session language so the initial prompt
# reinforces (never fights) the forced language and improves word/punctuation
# accuracy on short telephony utterances.
_STT_HINTS: dict[str, str] = {
    "de": "Telefonischer Kundenservice. Begriffe: Termin, Rückruf, Support-Ticket, Öffnungszeiten, Preis, Beratung.",
    "en": "Phone customer service. Terms: appointment, callback, support ticket, opening hours, price, booking.",
    "sq": "Shërbim klientësh në telefon. Terma: termin, thirrje, biletë, orar, çmim, rezervim.",
}


def stt_prompt_for(language: str, agent: Any | None = None) -> str:
    """Decoding hint: the target-language service vocabulary.

    V2.2 Phase B: the agent's service names are appended ONLY for German
    sessions. Owner service names are usually German (``Damenhaarschnitt``);
    listing them in an English or Albanian hint steered Whisper toward German
    spellings for en/sq callers (the V2.1 acceptance finding). The session
    language itself is forced separately — this prompt is only a spelling
    hint, never a language switch.
    """
    hint_lang = _base_language(language)
    if hint_lang == "gheg":
        hint_lang = "sq"  # Kosovo-Gheg sessions decode against the Albanian hint
    base = _STT_HINTS.get(hint_lang, "")
    if hint_lang != "de":
        return base
    names: list[str] = []
    facts = getattr(agent, "business_facts", None) or {}
    services = facts.get("services") if isinstance(facts, dict) else None
    if isinstance(services, list):
        for item in services[:10]:
            if isinstance(item, dict):
                name = str(item.get("name") or "").strip()
                if name:
                    names.append(name.split("(")[0].strip())
    if names:
        return f"{base} {' , '.join(names)}".replace(" , ", ", ")[:300]
    return base


def _base_language(value: str | None) -> str:
    return (value or "").strip().lower().replace("_", "-").split("-")[0]


async def _select_stt(router: Any) -> Any:
    for provider in router.chain(ProviderKind.STT):
        info = provider.info()
        if info.name in _STANDIN_STT:
            continue
        return provider
    raise VoiceNotReady(
        "stt_not_configured",
        "No local speech-recognition provider is configured.",
        "Settings → Providers: add a faster-whisper provider and run its test.",
    )


async def _select_tts(router: Any) -> Any:
    for provider in router.chain(ProviderKind.TTS):
        info = provider.info()
        if info.name in _STANDIN_TTS:
            continue
        return provider
    raise VoiceNotReady(
        "tts_not_configured",
        "No local neural speech provider is configured.",
        "Settings → Providers: add a Piper provider with a voice folder and run its test.",
    )


def _lang_base(value: str | None) -> str:
    return (value or "").strip().lower().replace("_", "-").split("-")[0]


def _lang_full(value: str | None) -> str:
    """Full normalized locale ("de-de"), empty when the value has no region."""
    return (value or "").strip().lower().replace("_", "-")


async def _resolve_voice(tts: Any, requested: str | None, language: str) -> str:
    """Resolve the session voice, refusing any silent cross-language fallback.

    Phase 3.1 merge fix #2: the previous resolver fell back to the first installed
    voice when none matched the session language, so English or Albanian text was
    spoken with German pronunciation and the readiness panel still looked healthy.
    Now:

    * an explicit choice must be installed **and** speak the session language
      (base-language match; ``mul`` is the only multi-language marker accepted);
    * an implicit choice picks an installed voice of the session language only;
    * otherwise a clear ``voice_language_missing`` / ``voice_language_mismatch``
      error states exactly what to install or configure — never a wrong-language
      voice, never a fake success.
    """
    try:
        voices = await tts.list_voices()
    except Exception:
        voices = []
    ids = [v.id for v in voices]
    want = _lang_base(language)
    want_full = _lang_full(language)

    def speaks(voice: Any) -> str:
        return _lang_base(getattr(voice, "language", "") or "")

    def speaks_full(voice: Any) -> str:
        return _lang_full(getattr(voice, "language", "") or "")

    if requested:
        match = next((v for v in voices if v.id == requested), None)
        if match is None:
            raise VoiceNotReady(
                "voice_not_installed",
                f"The selected voice '{requested}' is not installed.",
                f"Installed voices: {', '.join(ids) or 'none'}. Choose one in the Voice tab or install the .onnx file.",
            )
        raw_lang = str(getattr(match, "language", "") or "").strip()
        if not raw_lang:
            # Missing voice-language metadata is UNVERIFIED, never "compatible".
            raise VoiceNotReady(
                "voice_language_unverified",
                f"Voice '{requested}' has no language metadata — it cannot be verified to "
                "speak this conversation's language.",
                "Re-download the voice with its .onnx.json sidecar, or pick a verified voice "
                "in the Voice tab.",
            )
        voice_lang = speaks(match)
        if voice_lang and voice_lang not in {want, "mul"}:
            raise VoiceNotReady(
                "voice_language_mismatch",
                f"Voice '{requested}' speaks '{voice_lang or 'unknown'}', but this conversation "
                f"runs in '{want}' — it would mispronounce the language.",
                f"Pick an installed {want} voice in the Voice tab"
                + (f" (installed: {', '.join(ids)})" if ids else f", or install a {want} .onnx voice"),
            )
        return requested

    # Exact locale first (a requested "en-us" prefers an en-us voice), then any
    # voice of the same base language, then a genuinely multi-language voice.
    # Callers surface which tier matched so a base-language fallback is visible,
    # never silent.
    candidates = [v for v in voices if speaks(v) in {want, "mul"}]
    if want_full and want_full != want:
        exact = next((v for v in candidates if speaks_full(v) == want_full), None)
        if exact is not None:
            return exact.id
    same_base = next((v for v in candidates if speaks(v) == want), None)
    if same_base is not None:
        return same_base.id
    for voice in candidates:
        if speaks(voice) == "mul":
            return voice.id
    if not voices:
        raise VoiceNotReady(
            "voice_not_installed",
            "No neural voice file is installed.",
            "Put a Piper voice (.onnx + .onnx.json) into the configured voices folder.",
        )
    installed = ", ".join(f"{v.id} ({getattr(v, 'language', '?') or '?'})" for v in voices)
    raise VoiceNotReady(
        "voice_language_missing",
        f"No installed voice speaks '{want}'.",
        f"Install a {want} voice (.onnx + .onnx.json) into the voices folder — installed: {installed}.",
    )


async def prepare_voice_session(
    db: AsyncSession, ticket: VoiceTicket, *, require_tts: bool = True
) -> PreparedVoiceSession:
    """Load the agent (draft or published), the router and the STT/TTS providers.

    ``require_tts=False`` lets the one-shot audio simulation run when only STT
    is configured: the result then reports TTS as honestly unavailable instead
    of refusing the whole run.
    """
    principal = VoicePrincipal(
        tenant_id=ticket.tenant_id, user_id=ticket.user_id, permissions=ticket.permissions
    )
    agent = await _load_active_agent(db, principal.tenant_id, ticket.agent_id)

    overlay: dict | None = None
    config_source = "draft"
    config_version: int | None = None
    if ticket.use_published:
        from app.core.errors import Conflict
        from app.models.agent import AgentVersion

        if agent.current_version_id is None:
            raise Conflict("this agent has no published version yet")
        version = (
            await db.execute(select(AgentVersion).where(AgentVersion.id == agent.current_version_id))
        ).scalar_one()
        overlay = dict(version.config or {})
        config_source = "published"
        config_version = version.version_number

    bindings = (
        (
            await db.execute(
                select(AgentToolBinding).where(
                    AgentToolBinding.agent_id == ticket.agent_id,
                    AgentToolBinding.enabled.is_(True),
                )
            )
        )
        .scalars()
        .all()
    )
    examples = await _load_approved_examples(db, principal.tenant_id, ticket.agent_id)
    config = _session_config(
        agent,
        cast("Any", principal),
        bindings,
        model_override=ticket.model,
        overlay=overlay,
        # the ticket's caller line is authenticated session metadata, never
        # something the model produced
        caller_number=ticket.caller_number,
    )
    config.approved_examples = examples

    supported = [_base_language(x) for x in (config.supported_languages or [])]
    default_language = _base_language(config.default_language) or "de"
    requested_language = _base_language(ticket.language)
    if requested_language:
        if supported and requested_language not in supported:
            raise VoiceNotReady(
                "language_not_supported",
                f"Language '{requested_language}' is not enabled for this agent.",
                f"Enable it in Agent Studio → Overview (currently: {', '.join(supported)}).",
            )
        language = requested_language
    else:
        language = default_language

    built = await build_router_for_tenant(db, principal.tenant_id, include_scripted=False)
    stt = await _select_stt(built.router)
    tts: Any
    if require_tts:
        tts = await _select_tts(built.router)
    else:
        try:
            tts = await _select_tts(built.router)
        except VoiceNotReady:
            tts = None
    # Only stream speech while the model writes when the router can serve a real LLM;
    # a stand-in (if one ever slipped through) is detected after the turn and never spoken.
    streaming_allowed = any(
        p.info().name not in {"scripted", "scripted-stt", "tone-tts"}
        for p in built.router.chain(ProviderKind.LLM)
    )
    voice_id = (
        await _resolve_voice(tts, ticket.voice_id, language)
        if tts is not None
        else (ticket.voice_id or "").strip()
    )

    registry = get_tool_registry()
    session = AgentSession(
        config,
        router=built.router,
        tools=registry,
        # Phase 3.1 merge fix #1: the SAME database-backed retrieval the text
        # console uses, opened per query on a short-lived session (the WebSocket's
        # setup session must not be pinned for the whole conversation).
        retriever=DbRetriever(
            get_sessionmaker(),
            principal.tenant_id,
            agent_id=ticket.agent_id,
        ),
        commercial_mode=principal.tenant_id is not None,
        tool_services=build_tool_services(
            db,
            principal.tenant_id,
            actor_user_id=principal.user_id,
            timezone=getattr(config, "timezone", None),
        ),
    )
    session.start(language=language)

    return PreparedVoiceSession(
        session=session,
        config_source=config_source,
        config_version=config_version,
        stt=stt,
        tts=tts,
        voice_id=voice_id,
        language=language,
        stt_language=language if not ticket.auto_language else None,
        auto_language=bool(ticket.auto_language),
        streaming_allowed=streaming_allowed,
        stt_prompt=stt_prompt_for(language, agent),
    )
