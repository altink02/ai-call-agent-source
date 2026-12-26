"""The agent turn loop.

This is the piece that turns "an LLM" into "a telephone agent". It is transport-agnostic: the
text console drives it directly, and the voice worker drives it with transcripts from STT and
feeds its output to TTS. That is deliberate — it means the entire conversational behaviour is
testable on a machine with no microphone (ADR-010).

What it implements from the spec:

* streaming generation with first-token latency accounting (§9, §14)
* cancellation on barge-in (§2, §9)
* a bounded tool-execution loop with per-call audit records (§19)
* retrieval-augmented grounding, with retrieved text wrapped as untrusted data (§20, §38)
* language detection and mid-call switching (§23, §56)
* backchannels and adaptive verbosity (§2, §54)
* compliance disclosures injected outside the model's control (§2, ADR-009)
* "say you don't know" rather than hallucinate (§20, §52)
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from provider_sdk import (
    ChatMessage,
    ChatRole,
    FinishReason,
    LLMProvider,
    LLMRequest,
    ProviderError,
    ProviderKind,
    ProviderNotConfigured,
    ProviderRouter,
    ToolCall,
    ToolSpec,
)
from tool_sdk import ToolContext, ToolRegistry, ToolResult

from app.agent.action_state import (
    TERMINAL_STATUSES,
    ActionOutcome,
    ActionStatus,
    BookingDraft,
    missing_info_reply,
    outcome_reply,
)
from app.agent.fact_guard import (
    FactIndex,
    TurnGuard,
    _lang_of,
    _norm,
    _scrub_iso_datetimes,
    booking_refusal,
    evidence_from_executions,
    neutral,
    service_duration,
)
from app.agent.intent import Intent, detect_intent, tool_priority_for
from app.agent.prompt import (
    PromptInputs,
    build_messages,
    build_system_prompt,
    default_developer_policy,
    wrap_untrusted,
)
from app.agent.provenance import (
    normalize_digits,
    transcript_digits,
    verify_destination_phone,
)
from app.agent.state import CallStateMachine, LayeredTurnDetector, pick_backchannel
from app.core.logging import get_logger
from app.models.call import ToolInvocation

logger = get_logger(__name__)


# --------------------------------------------------------------------------------------
# Language handling
# --------------------------------------------------------------------------------------

#: Cheap, dependency-free language cue sets. Deliberately small and high-precision: the goal is
#: to notice an obvious switch, not to be a language identifier.
LANGUAGE_CUES: dict[str, tuple[str, ...]] = {
    "de": (
        "ich",
        "sie",
        "und",
        "der",
        "die",
        "das",
        "nicht",
        "bitte",
        "danke",
        "guten",
        "haben",
        "möchte",
        "brauche",
        "kann",
        "ist",
        "wäre",
        "termin",
        "bestellung",
    ),
    "sq": (
        "unë",
        "ju",
        "dhe",
        "nuk",
        "faleminderit",
        "përshëndetje",
        "dua",
        "kam",
        "është",
        "mund",
        "takim",
        "porosi",
        "mirë",
        "kam nevojë",
        "flas",
        "shqip",
    ),
    "en": (
        "i",
        "you",
        "and",
        "the",
        "not",
        "please",
        "thanks",
        "hello",
        "have",
        "would",
        "need",
        "can",
        "is",
        "appointment",
        "order",
    ),
}

#: Albanian-specific characters are a very strong signal.
_ALBANIAN_MARKERS = re.compile(r"[ëçÇË]|\b(shqip|faleminderit|përshëndetje|takim)\b", re.IGNORECASE)


def _canonical_language(tag: str | None) -> str:
    """Base language for rendering: en-US -> en, gheg/tosk/sq-* -> sq."""
    raw = str(tag or "").strip().replace("_", "-").lower()
    primary = raw.split("-")[0] if raw else ""
    return "sq" if primary in {"sq", "gheg", "tosk"} else primary


def _resolve_supported_language(requested: str | None, supported: list[str]) -> str | None:
    """Canonical requested language if this agent offers it, else None.

    Matching is on the base language (``en-US`` satisfies an ``en`` agent,
    ``gheg`` an ``sq`` agent) — an exact-string miss must never silently
    degrade to the default (V2.3 B6).
    """
    canon = _canonical_language(requested)
    if not canon:
        return None
    offered = {_canonical_language(item) for item in (supported or [])}
    return canon if canon in offered else None


def _canonical_supported(supported: list[str] | None, default: str) -> list[str]:
    out: list[str] = []
    for item in supported or []:
        canon = _canonical_language(item)
        if canon and canon not in out:
            out.append(canon)
    if not out:
        fallback = _canonical_language(default)
        out = [fallback] if fallback else ["de"]
    return out


#: Language names a caller may ask to switch to (folded spellings via _norm).
_LANGUAGE_REQUEST_NAMES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("fr", ("franzosisch", "francais", "french")),
    ("it", ("italienisch", "italiano", "italian")),
    ("es", ("spanisch", "espanol", "spanish")),
    ("tr", ("turkisch", "turkce", "turkish")),
    ("pt", ("portugiesisch", "portugues", "portuguese")),
    ("de", ("deutsch", "german", "gjermanisht")),
    ("en", ("englisch", "english", "anglisht")),
    ("gheg", ("gheg",)),
    ("sq", ("albanisch", "albanian", "shqip")),
)
_LANGUAGE_SWITCH_CUE = re.compile(
    r"\b(?:sprechen|wechseln|switch|change|speak|talk|continue|weiter|flasim|vazhdoj\w*|kaloj\w*|mundemi)\b"
)

_OPTION_NAMES: dict[str, dict[str, str]] = {
    "de": {"de": "Deutsch", "en": "Englisch", "sq": "Albanisch"},
    "en": {"de": "German", "en": "English", "sq": "Albanian"},
    "sq": {"de": "Gjermanisht", "en": "Anglisht", "sq": "Shqip"},
}
_REQUESTED_NAMES: dict[str, dict[str, str]] = {
    "de": {"fr": "Französisch", "it": "Italienisch", "es": "Spanisch", "tr": "Türkisch", "pt": "Portugiesisch"},
    "en": {"fr": "French", "it": "Italian", "es": "Spanish", "tr": "Turkish", "pt": "Portuguese"},
    "sq": {"fr": "Frëngjisht", "it": "Italisht", "es": "Spanjisht", "tr": "Turqisht", "pt": "Portugalisht"},
}


def _language_request_code(text: str) -> str | None:
    """Language code named in an explicit switch request, else None."""
    norm = _norm(text or "")
    if not norm or not _LANGUAGE_SWITCH_CUE.search(norm):
        return None
    for code, names in _LANGUAGE_REQUEST_NAMES:
        if any(re.search(rf"\b{re.escape(name)}\b", norm) for name in names):
            return code
    return None


def unsupported_language_reply(requested: str | None, current: str | None, supported: list[str]) -> str:
    """Explicit, localized "that language is not offered" sentence (V2.3 B6)."""
    lang = _lang_of(current)
    requested_canon = _canonical_language(requested) or (requested or "")
    requested_name = _REQUESTED_NAMES.get(lang, {}).get(
        requested_canon, _REQUESTED_NAMES["en"].get(requested_canon, requested_canon)
    )
    offered = _canonical_supported(supported, current or "de")
    options = ", ".join(_OPTION_NAMES.get(lang, _OPTION_NAMES["de"]).get(code, code) for code in offered)
    if lang == "en":
        return f"That language ({requested_name}) isn't offered. We can continue in {options}."
    if lang == "sq":
        return f"Kjo gjuhë ({requested_name}) nuk ofrohet. Mund të vazhdojmë në {options}."
    return f"Diese Sprache ({requested_name}) wird nicht angeboten. Wir können auf {options} weitersprechen."


def detect_language(text: str, *, supported: list[str], fallback: str = "de") -> str:
    """Best-effort language detection restricted to the agent's supported languages."""
    offered = _canonical_supported(supported, fallback)
    fallback_canon = _resolve_supported_language(fallback, supported) or offered[0]
    if not text.strip():
        return fallback_canon
    if _ALBANIAN_MARKERS.search(text) and "sq" in offered:
        return "sq"

    tokens = set(re.findall(r"\w+", text.lower()))
    scores: dict[str, int] = {}
    for language in offered:
        cues = LANGUAGE_CUES.get(language, ())
        scores[language] = sum(1 for cue in cues if cue in tokens)
    best = max(scores, key=lambda k: scores[k], default=fallback_canon)
    return best if scores.get(best, 0) > 0 else fallback_canon


# --------------------------------------------------------------------------------------
# Results
# --------------------------------------------------------------------------------------


@dataclass(slots=True)
class ToolExecution:
    name: str
    arguments: dict[str, Any]
    ok: bool
    result: dict[str, Any]
    error: str | None
    duration_ms: float
    spoken: str | None = None
    simulated: bool = False


@dataclass(slots=True)
class TurnResult:
    reply: str
    language: str
    tool_executions: list[ToolExecution] = field(default_factory=list)
    retrieved: list[dict[str, Any]] = field(default_factory=list)
    latency: dict[str, float] = field(default_factory=dict)
    provider: str | None = None
    model: str | None = None
    finish_reason: str = FinishReason.STOP.value
    interrupted: bool = False
    tokens: int = 0
    #: True when the reply came from a simulated component (scripted LLM, heuristic retrieval).
    simulated: bool = False
    blocked_reason: str | None = None


# --------------------------------------------------------------------------------------
# Retrieval
# --------------------------------------------------------------------------------------


@dataclass(slots=True)
class RetrievalHit:
    text: str
    source_name: str | None = None
    source_uri: str | None = None
    score: float = 0.0


#: Bilingual cue table for tool relevance (Phase 3.1): caller-language token →
#: English terms that appear in tool names/descriptions. Conservative on purpose —
#: only clear business synonyms, never a guess that could select a wrong tool.
_TOOL_SYNONYMS: dict[str, tuple[str, ...]] = {
    "termin": ("appointment", "book"),
    "termine": ("appointment", "book"),
    "vereinbaren": ("appointment", "book"),
    "buchen": ("appointment", "book"),
    "gebucht": ("appointment", "book"),
    "preis": ("price", "cost"),
    "preise": ("price", "cost"),
    "kosten": ("price", "cost"),
    "kostet": ("price", "cost"),
    "kostenlos": ("price", "cost"),
    "rückruf": ("callback",),
    "rueckruf": ("callback",),
    "anrufen": ("callback", "call"),
    "wissen": ("knowledge",),
    "kunde": ("customer", "lookup"),
    "kunden": ("customer", "lookup"),
    "telefon": ("phone", "call"),
    "nummer": ("phone", "number"),
    "sprache": ("language",),
    "offenlegung": ("disclosure",),
    "auflegen": ("end_call", "close"),
    "geöffnet": ("hours", "calling"),
    "oeffnen": ("hours", "calling"),
    "zeiten": ("hours", "calling"),
    "uhrzeit": ("hours", "calling"),
    # indirect phrasings the round-2 acceptance showed the model missing
    "appointment": ("book_appointment", "list_available_slots", "request_callback"),
    "book": ("book_appointment", "list_available_slots"),
    "schedule": ("book_appointment", "list_available_slots"),
    "reschedule": ("reschedule_appointment", "list_available_slots"),
    "umbuchen": ("reschedule_appointment",),
    "verschieben": ("reschedule_appointment",),
    "stornieren": ("cancel_appointment",),
    "absagen": ("cancel_appointment",),
    "cancel": ("cancel_appointment",),
    "ruf": ("request_callback",),
    "zurückrufen": ("request_callback",),
    "callback": ("request_callback",),
    "melden": ("request_callback",),
    "problem": ("create_support_ticket",),
    "beschwerde": ("create_support_ticket",),
    "complaint": ("create_support_ticket",),
    "ticket": ("create_support_ticket",),
    "anliegen": ("create_support_ticket",),
    "wunsch": ("request_callback", "create_support_ticket"),
    "wish": ("request_callback",),
    "frage": ("search_knowledge",),
    "question": ("search_knowledge",),
    "informacion": ("search_knowledge",),
    "sa": ("search_knowledge",),
    "öffnungszeiten": ("check_calling_hours", "list_available_slots"),
    "opening": ("check_calling_hours",),
    "hours": ("check_calling_hours",),
    "when": ("check_calling_hours", "list_available_slots"),
    # Albanian cues (V2.3 B2/B4): callers speak SQ while descriptions are
    # mostly English — without these the relevance score silently matched
    # nothing and the booking schema could be selected out.
    "takim": ("appointment", "book"),
    "takimi": ("appointment", "book"),
    "termini": ("appointment", "book"),
    "rezervoj": ("book_appointment", "appointment"),
    "rezervo": ("book_appointment", "appointment"),
    "caktoj": ("book_appointment", "appointment"),
    "caktova": ("book_appointment", "appointment"),
    "thirrje": ("callback", "call"),
    "thirr": ("callback", "call"),
    "telefononi": ("callback", "phone", "call"),
    "numrin": ("phone", "number"),
    "numri": ("phone", "number"),
    "bilete": ("ticket",),
    "biletë": ("ticket",),
    "tikete": ("ticket",),
    "tiketë": ("ticket",),
    "ankese": ("ticket", "issue"),
    "ankesë": ("ticket", "issue"),
    "problemi": ("issue", "ticket"),
    "cmimi": ("price", "cost"),
    "çmimi": ("price", "cost"),
    "kushton": ("price", "cost"),
    "oraret": ("hours", "calling"),
    "orari": ("hours", "calling"),
    "uhr": ("appointment", "book", "hours"),
}


#: Tools that ship with EVERY request once bound, regardless of relevance or
#: token budget: compliance guards and the callback path the unknown-info rule
#: depends on. Dropping these to save tokens would turn guards into decoration.
_ALWAYS_TOOLS = frozenset(
    {
        "check_calling_hours",
        "get_disclosure_requirement",
        "log_disclosure",
        "check_do_not_call",
        "save_opt_out",
        "redact_sensitive_transcript",
        "request_callback",
    }
)

#: Fill order for always-on tools once intent/relevance slots are taken.
_ALWAYS_TOOL_PRIORITY: tuple[str, ...] = (
    "request_callback",
    "check_do_not_call",
    "save_opt_out",
    "check_calling_hours",
    "get_disclosure_requirement",
    "log_disclosure",
    "redact_sensitive_transcript",
)

#: Tools whose execution changes business state; their success claims require
#: an authoritative ActionOutcome (V2.3 B1).
_CONSEQUENTIAL_ACTIONS = frozenset(
    {
        "book_appointment",
        "reschedule_appointment",
        "cancel_appointment",
        "create_support_ticket",
        "request_callback",
        "send_sms",
        "send_confirmation_message",
        "save_opt_out",
        "transfer_call",
    }
)


class _TurnInterrupted(asyncio.CancelledError):
    """Barge-in signal raised from inside a provider stream.

    Deliberately subclasses ``asyncio.CancelledError`` (a ``BaseException``)
    so :meth:`ProviderRouter.execute` re-raises it instead of treating it as a
    provider failure and retrying.
    """


class Retriever:
    """Pluggable knowledge lookup.

    The default implementation is a no-op; :class:`InMemoryRetriever` is used by tests and the
    console, and a pgvector-backed implementation is wired in by the API when a knowledge base is
    assigned to the agent.
    """

    name = "noop"

    async def retrieve(
        self, query: str, *, tenant_id: str, agent_id: str | None, top_k: int = 5
    ) -> list[RetrievalHit]:
        return []


class InMemoryRetriever(Retriever):
    """Lexical-overlap retrieval over an in-memory document set.

    Honest limitation: this is keyword overlap, not semantic search. It exists so the RAG
    plumbing, citation handling and the "I don't know" behaviour can be tested without a model.
    """

    name = "in-memory"

    def __init__(self, documents: list[dict[str, str]] | None = None) -> None:
        self.documents = documents or []

    async def retrieve(
        self, query: str, *, tenant_id: str, agent_id: str | None, top_k: int = 5
    ) -> list[RetrievalHit]:
        if not self.documents:
            return []
        query_tokens = set(re.findall(r"\w+", query.lower()))
        if not query_tokens:
            return []

        scored: list[RetrievalHit] = []
        for document in self.documents:
            text = document.get("text", "")
            tokens = set(re.findall(r"\w+", text.lower()))
            if not tokens:
                continue
            overlap = len(query_tokens & tokens) / len(query_tokens)
            if overlap > 0:
                scored.append(
                    RetrievalHit(
                        text=text,
                        source_name=document.get("title") or document.get("source_name"),
                        source_uri=document.get("uri"),
                        score=round(overlap, 4),
                    )
                )
        scored.sort(key=lambda h: h.score, reverse=True)
        return scored[:top_k]


# --------------------------------------------------------------------------------------
# Session
# --------------------------------------------------------------------------------------


@dataclass
class AgentSessionConfig:
    """Everything the loop needs, resolved from the agent record before the call starts."""

    agent_id: str
    agent_name: str
    tenant_id: str
    #: The call this session belongs to, when there is one. Distinct from `agent_id` — the two were
    #: conflated, so provider telemetry labelled every call from an agent with the agent's own id
    #: and per-call attribution was impossible. Also what lets a tool attach an event to a timeline.
    call_id: str | None = None
    contact_id: str | None = None
    #: V2.2 A1: the inbound calling line for THIS session (from the call
    #: record). An authorized source for callback/SMS destinations — the
    #: line itself, verified customer input, or the linked contact record.
    caller_number: str | None = None
    system_prompt: str = ""
    company_facts: str = ""
    #: Phase 3.1 structured business facts (services/prices, hours, exceptions).
    business_facts: dict = field(default_factory=dict)
    greeting: str = ""
    ending: str = ""
    default_language: str = "de"
    supported_languages: list[str] = field(default_factory=lambda: ["de"])
    address_form: str = "Sie"
    albanian_variant: str = "auto"
    response_style: str = "concise"
    temperature: float = 0.4
    max_tokens: int = 220
    max_call_seconds: int = 600
    silence_timeout_seconds: int = 12
    disclosure_required: bool = True
    disclosure_text: str = ""
    recording_notice_text: str = ""
    is_recording: bool = False
    custom_vocabulary: list[str] = field(default_factory=list)
    pronunciation_lexicon: dict[str, str] = field(default_factory=dict)
    timezone: str = "Europe/Berlin"
    #: Exact runtime model id to request (agent.llm_model_key / playground override).
    #: None = let the provider use its configured default_model.
    llm_model: str | None = None
    #: Phase-2 structured config — rendered into the effective prompt by prompt.py.
    playbook: dict = field(default_factory=dict)
    instructions: dict = field(default_factory=dict)
    agent_rules: dict = field(default_factory=dict)
    #: Approved examples (already tenant/agent scoped by the caller). Each item:
    #: {"language", "customer_says", "assistant_should_say", "action_hint", "why"}.
    approved_examples: list[dict] = field(default_factory=list)
    #: Tool names bound to this agent. Empty means "knowledge and call control only".
    enabled_tools: list[str] = field(default_factory=list)
    permissions: frozenset[str] = frozenset()
    max_tool_iterations: int = 4
    # Phase 3 - conversation intelligence for small local models (owner contract 4).
    # Maximum tool schemas sent per request when more are bound; the rest are
    # relevance-selected out for this turn instead of shipping every schema.
    tool_top_k: int = 2
    # History token budget. The system prompt and developer policy are NEVER
    # trimmed - only older conversation turns are dropped oldest-first.
    context_budget_tokens: int = 3072
    # Compact platform style block: same mandatory rules, shorter wording.
    compact_prompt: bool = True
    history_limit: int = 24


# --------------------------------------------------------------------------------------
# Server-owned caller confirmation for side-effecting tools
# --------------------------------------------------------------------------------------

#: Words that can approve a pending action. The decision is only consulted while a
#: server-owned pending action exists; anything else (questions, extra content) never
#: counts as approval and discards the proposal.
_APPROVE_WORDS = frozenset({
    "ja", "jawohl", "j", "yes", "yeah", "yep", "y", "sure", "bestätigen", "bestätige",
    "confirm", "confirmed", "po", "patjetër", "patjeter", "dakord", "vazhdo", "bëje",
    "beje", "genau", "stimmt", "einverstanden", "go", "ahead", "do", "it", "mach",
    "machen", "erledigen", "ok", "okay", "klar", "alles",
})
_REJECT_WORDS = frozenset({
    "nein", "no", "nope", "n", "nicht", "jo", "nuk", "mos", "abbrechen", "cancel", "stop",
    "stopp", "anulo", "nee", "kein", "keine", "ne",
})
_FILLER_WORDS = frozenset({
    "bitte", "gerne", "danke", "please", "thanks", "thank", "you", "schön", "sehr", "mal",
    "doch", "denn", "und", "sie", "das", "so", "noch", "einmal",
})


def _approval_decision(text: str) -> str | None:
    """Classify a caller's answer to a confirmation question: approve / reject / None."""
    raw = (text or "").strip().lower()
    if not raw or "?" in raw:
        return None
    norm = re.sub(r"[^\wäöüßà-ÿëç' ]+", " ", raw)
    tokens = [t for t in norm.split() if t]
    if not tokens or len(tokens) > 8:
        return None
    if any(t in _REJECT_WORDS for t in tokens):
        return "reject"
    if not all(t in _APPROVE_WORDS or t in _FILLER_WORDS for t in tokens):
        return None
    return "approve" if any(t in _APPROVE_WORDS for t in tokens) else None


_ACTION_SUBJECTS: dict[str, dict[str, str]] = {
    "book_appointment": {
        "de": "Soll ich den Termin {detail} buchen? Bitte antworten Sie mit Ja oder Nein.",
        "en": "Shall I book the appointment {detail}? Please answer yes or no.",
        "sq": "A duhet ta rezervoj terminin {detail}? Ju lutemi përgjigjuni po ose jo.",
    },
    "reschedule_appointment": {
        "de": "Soll ich den Termin {detail} verschieben? Bitte antworten Sie mit Ja oder Nein.",
        "en": "Shall I reschedule the appointment {detail}? Please answer yes or no.",
        "sq": "A duhet ta ndryshoj terminin {detail}? Ju lutemi përgjigjuni po ose jo.",
    },
    "cancel_appointment": {
        "de": "Soll ich den Termin {detail} absagen? Bitte antworten Sie mit Ja oder Nein.",
        "en": "Shall I cancel the appointment {detail}? Please answer yes or no.",
        "sq": "A duhet ta anuloj terminin {detail}? Ju lutemi përgjigjuni po ose jo.",
    },
    "request_callback": {
        "de": (
            "Soll ich einen Rückruf für {detail} vormerken? "
            "Bitte antworten Sie mit Ja oder Nein."
        ),
        "en": "Shall I note a callback for {detail}? Please answer yes or no.",
        "sq": (
            "A duhet të regjistroj një thirrje kthyese për {detail}? "
            "Ju lutemi përgjigjuni po ose jo."
        ),
    },
}


def _display_local_start(start: str, timezone: str | None) -> str:
    """Render a proposed start time in the business timezone.

    The model may send an ISO datetime with the wrong UTC offset (observed:
    "2026-12-29T10:00:00+02:00" in December for a Berlin salon). Showing the
    raw string made the caller confirm 10:00 while the server stored 09:00;
    the question must show the instant that will actually be saved.
    """
    try:
        from datetime import datetime
        from zoneinfo import ZoneInfo

        parsed = datetime.fromisoformat(start)
        tz = ZoneInfo(timezone or "UTC")
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=tz)
        return parsed.astimezone(tz).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return start[:16]


def _confirmation_question(
    action: str,
    arguments: dict[str, Any],
    language: str,
    timezone: str | None = None,
    caller_number: str | None = None,
) -> str:
    """Localized confirmation question for a proposed action (server-owned wording)."""
    # _lang_of maps gheg/tosk → sq so an Albanian variant never falls into the
    # German branch (Round-3 O4).
    lang = _lang_of(language)
    subject = str(arguments.get("subject") or "").strip()[:120]
    if action == "create_support_ticket":
        if lang == "en":
            return f"Shall I save your request “{subject}” as a support ticket? Please answer yes or no."
        if lang == "sq":
            return f"A duhet ta ruaj kërkesën tuaj „{subject}“ si tiketë? Ju lutemi përgjigjuni po ose jo."
        return f"Soll ich Ihr Anliegen „{subject}“ als Vorgang speichern? Bitte antworten Sie mit Ja oder Nein."
    if action == "save_opt_out":
        if lang == "en":
            return "Shall I add you to our do-not-call list? Please answer yes or no."
        if lang == "sq":
            return "A duhet t'ju shtoj në listën tonë të mos-thirrjes? Ju lutemi përgjigjuni po ose jo."
        return "Soll ich Sie auf unsere Anrufsperrliste setzen? Bitte antworten Sie mit Ja oder Nein."
    if action in _ACTION_SUBJECTS:
        # Natural, human wording — never the raw tool name ("book_appointment").
        start = str(arguments.get("start_at") or "").strip()
        service = str(arguments.get("service") or "").strip()
        detail = ""
        if start:
            shown = _display_local_start(start, timezone)
            detail = f"“{shown}”" if not service else f"“{service}” {shown}"
        elif service:
            detail = f"“{service}”"
        elif action == "request_callback":
            # Name the EXACT number the caller is approving — an unreliable
            # transcript must never choose the number silently (V2.1 O5).
            # The session's own caller line is the destination when the tool
            # carried no phone argument, so it must be named too.
            phone = str(arguments.get("phone") or caller_number or "").strip()
            if phone:
                detail = f"“{phone}”"
            else:
                detail = {"de": "Sie", "en": "you", "sq": "ju"}.get(
                    lang if lang in ("de", "en", "sq") else "de", "Sie"
                )
        detail = detail or ""
        template = _ACTION_SUBJECTS[action][lang if lang in ("de", "en", "sq") else "de"]
        if detail:
            return template.format(detail=detail)
        if lang == "en":
            return {
                "book_appointment": "Shall I book that appointment? Please answer yes or no.",
                "reschedule_appointment": "Shall I reschedule that appointment? Please answer yes or no.",
                "cancel_appointment": "Shall I cancel that appointment? Please answer yes or no.",
                "request_callback": "Shall I note a callback for you? Please answer yes or no.",
            }[action]
        if lang == "sq":
            return {
                "book_appointment": "A duhet ta rezervoj atë termin? Ju lutemi përgjigjuni po ose jo.",
                "reschedule_appointment": "A duhet ta ndryshoj atë termin? Ju lutemi përgjigjuni po ose jo.",
                "cancel_appointment": "A duhet ta anuloj atë termin? Ju lutemi përgjigjuni po ose jo.",
                "request_callback": "A duhet të regjistroj një thirrje kthyese? Ju lutemi përgjigjuni po ose jo.",
            }[action]
        return {
            "book_appointment": "Soll ich den Termin buchen? Bitte antworten Sie mit Ja oder Nein.",
            "reschedule_appointment": "Soll ich den Termin verschieben? Bitte antworten Sie mit Ja oder Nein.",
            "cancel_appointment": "Soll ich den Termin absagen? Bitte antworten Sie mit Ja oder Nein.",
            "request_callback": "Soll ich einen Rückruf vormerken? Bitte antworten Sie mit Ja oder Nein.",
        }[action]
    if action == "send_confirmation_message":
        if lang == "en":
            return "Shall I send this confirmation message? Please answer yes or no."
        if lang == "sq":
            return "A duhet ta dërgoj këtë mesazh konfirmimi? Ju lutemi përgjigjuni po ose jo."
        return "Soll ich diese Bestätigungsnachricht senden? Bitte antworten Sie mit Ja oder Nein."
    if lang == "en":
        return f"Shall I carry out “{action}”? Please answer yes or no."
    if lang == "sq":
        return f"A duhet ta kryej „{action}“? Ju lutemi përgjigjuni po ose jo."
    return f"Soll ich „{action}“ ausführen? Bitte antworten Sie mit Ja oder Nein."


def _cancel_reply(language: str) -> str:
    lang = (language or "de").strip().lower().split("-")[0].split("_")[0]
    if lang == "en":
        return "Okay, I haven't saved anything."
    if lang == "sq":
        return "Në rregull, nuk ruajta asgjë."
    return "In Ordnung, ich habe nichts gespeichert."


# V2.2 A1 (V21-N1/N3): tools whose telephone argument must be provenance-
# verified BEFORE any confirmation question is asked.
_PROVENANCE_TOOLS = frozenset(
    {"request_callback", "send_sms", "send_confirmation_message"}
)


def _phone_verdict_reply(key: str, language: str) -> str:
    """Localized reply for a rejected/missing telephone destination (V2.2 A1)."""
    texts = {
        "ask_number": {
            "de": "Unter welcher Nummer erreichen wir Sie am besten? "
            "Bitte nennen Sie mir die vollständige Nummer.",
            "en": "What number can we reach you on? Please say the full number.",
            "sq": "Nën çfarë numri mund t'ju kontaktojmë? Ju lutem jepni numrin "
            "e plotë.",
        },
        "not_verified": {
            "de": "Diese Nummer stammt nicht aus unserem Gespräch. Bitte "
            "nennen Sie mir die Nummer, auf der wir Sie erreichen sollen — "
            "erst dann nehme ich sie auf.",
            "en": "I don't have that number from you in this call. Please say "
            "the number you'd like us to use — I'll only take it down once "
            "you've told me.",
            "sq": "Unë nuk e kam këtë numër nga ju në këtë thirrje. Ju lutem "
            "thotë numrin që doni të përdorim — vetëm atëherë do ta regjistroj.",
        },
    }
    variants = texts.get(key, texts["ask_number"])
    lang = str(language or "de").split("-")[0].lower()
    if lang == "gheg":
        lang = "sq"
    return variants.get(lang, variants["de"])


def _failure_reply(language: str) -> str:
    lang = (language or "de").strip().lower().split("-")[0].split("_")[0]
    if lang == "en":
        return "I couldn't carry that out — nothing was saved."
    if lang == "sq":
        return "Nuk mund ta kryeja atë — asgjë nuk u ruajt."
    return "Das konnte ich nicht ausführen — es wurde nichts gespeichert."


@dataclass(slots=True)
class _PendingAction:
    """A validated, side-effecting action waiting for the caller's explicit approval."""

    action: str
    arguments: dict[str, Any]
    fingerprint: str
    question: str
    created_turn: int


class AgentSession:
    """One conversation. Holds history, state machine, turn detector and latency accounting."""

    def __init__(
        self,
        config: AgentSessionConfig,
        *,
        router: ProviderRouter,
        tools: ToolRegistry | None = None,
        retriever: Retriever | None = None,
        commercial_mode: bool = False,
        tool_services: dict[str, Any] | None = None,
    ) -> None:
        self.config = config
        self.router = router
        self.tools = tools
        self.retriever = retriever or Retriever()
        self.commercial_mode = commercial_mode
        # Services injected into every `ToolContext` this session builds. Without these, any tool
        # that needs to read or write something outside itself gets `None` and takes a degraded
        # path — which is how a suppression list came to answer "not on the list" for every number
        # and an opt-out request came to be acknowledged without being recorded. Build the dict
        # with `app.services.tool_services.build_tool_services`.
        self.tool_services: dict[str, Any] = dict(tool_services or {})
        # Services derived once per session from the session config: closed-date
        # holidays for `get_holiday_status` (from the owner's structured facts)
        # and a timezone fallback for date-dependent tool decisions. Kept separate
        # so a later re-assignment of `tool_services` (the call row is created
        # after the session) cannot silently drop them.
        facts = dict(config.business_facts or {})
        holidays = [
            str(exc.get("date"))
            for exc in facts.get("exceptions") or []
            if isinstance(exc, dict) and exc.get("closed") and exc.get("date")
        ]
        self._derived_services: dict[str, Any] = {
            "holidays": holidays,
            "timezone": (self.tool_services.get("timezone") or config.timezone or "UTC"),
        }

        # V2.3 B5/B6: one canonical language space for the whole session
        # (en-US -> en, gheg -> sq rendering) so templates, prompts and the
        # guard can never disagree and silently fall back to German.
        self._supported_languages = _canonical_supported(
            config.supported_languages, config.default_language
        )
        self._default_language = (
            _resolve_supported_language(config.default_language, config.supported_languages)
            or self._supported_languages[0]
        )
        self._albanian_variant = (
            "kosovo"
            if _canonical_language(config.default_language) == "sq"
            and str(config.default_language).strip().lower().startswith(("gheg", "tosk"))
            else config.albanian_variant
        )
        self.machine = CallStateMachine()
        self.turn_detector = LayeredTurnDetector(language=self._default_language)
        self.history: list[ChatMessage] = []
        self.language = self._default_language
        self.turn_index = 0
        self.latency_samples: list[dict[str, float]] = []
        # Phase 3: barge-in flag + streamed-text accumulator for interrupted turns.
        self._interrupt_requested = False
        self._delta_accum = ""
        #: Server-owned pending action waiting for the caller's explicit yes/no. Bound
        #: to this session/action/customer/argument set; never set from model output.
        self._pending_action: _PendingAction | None = None
        #: V2.3 B1: authoritative outcome of the latest consequential action
        #: attempt; rendered claims are derived from this, never from text.
        self._last_action_outcome = ActionOutcome(ActionStatus.NONE, turn_index=0)
        #: V2.3 B2: caller-stated booking slots carried across turns.  A
        #: superseded proposal's details survive as *context only* — the
        #: proposal itself is dead until re-validated and re-confirmed.
        self._booking_draft = BookingDraft()
        #: Slots the caller changed while correcting a proposal (detected in
        #: ``_handle_pending_reply`` before generation absorbs the same text
        #: again) — merged into the next absorb so the correction, not a
        #: stale model value, wins in ``_draft_merged_call``.
        self._draft_caller_changed: set[str] = set()
        #: Last caller turn — structured intent validation (V2.1 O2) compares
        #: the model's chosen tool against the caller's own words.
        self._last_user_text = ""
        self.disclosures_played: list[str] = []
        self._current_task: asyncio.Task[Any] | None = None
        self._started = time.monotonic()
        # Local runtime fix: the prompt's "Current date and time" line must be stable for
        # the whole call. It used to be rebuilt with minute precision on every turn, which
        # changed the prompt in the middle (section 9) whenever a turn crossed a minute
        # boundary and forced llama.cpp to re-evaluate the rest of the prompt (~740 tokens,
        # ~11 s prompt processing on the owner's 4-thread CPU) because the KV cache no
        # longer matched. The call start time is still accurate enough for "today".
        self._call_time = time.strftime("%A, %d %B %Y %H:%M")

        # Compute the system prompt once; it is stable for the whole call (good for KV caching).
        self._system_prompt = build_system_prompt(self._prompt_inputs())
        self._developer_policy = default_developer_policy(
            _AgentShim(config.agent_id), commercial_mode=commercial_mode
        )

    # -- lifecycle ----------------------------------------------------------------------

    def _prompt_inputs(self, *, knowledge: str = "", caller_context: str = "") -> PromptInputs:
        return PromptInputs(
            compact=self.config.compact_prompt,
            agent_name=self.config.agent_name,
            company_facts=self.config.company_facts,
            business_facts=dict(self.config.business_facts or {}),
            custom_system_prompt=self.config.system_prompt,
            default_language=self._default_language,
            supported_languages=list(self._supported_languages),
            address_form=self.config.address_form,
            albanian_variant=self._albanian_variant,
            response_style=self.config.response_style,
            max_tokens=self.config.max_tokens,
            disclosure_required=self.config.disclosure_required,
            disclosure_text=self.config.disclosure_text,
            recording_notice_text=self.config.recording_notice_text,
            is_recording=self.config.is_recording,
            knowledge_preamble=knowledge,
            caller_context=caller_context,
            custom_vocabulary=self.config.custom_vocabulary,
            tool_summary=self._tool_summary(),
            current_time=self._call_time,
            timezone=self.config.timezone,
            playbook=dict(self.config.playbook),
            instructions=dict(self.config.instructions),
            agent_rules=dict(self.config.agent_rules),
            output_language=self.language,
            approved_examples=self._approved_example_texts(),
        )

    def _approved_example_texts(self) -> list[str]:
        """Budget the approved examples for *this* conversation's language.

        Contract: use relevant examples within the available context budget rather
        than inserting an unlimited number into every request. Language must match
        the live conversation ("all" is the explicit universal marker) — a German
        example never leaks into an English turn.
        """
        matches: list[str] = []
        chars = 0
        for ex in self.config.approved_examples:
            ex_lang = str(ex.get("language") or "").lower()
            if ex_lang not in {"all", self.language}:
                continue
            customer = str(ex.get("customer_says") or "").strip()[:400]
            assistant = str(ex.get("assistant_should_say") or "").strip()[:400]
            if not customer or not assistant:
                continue
            line = f"Customer: {customer}\nAssistant: {assistant}"
            action = str(ex.get("action_hint") or "").strip()
            if action:
                line += f"\nAction: {action[:200]}"
            why = str(ex.get("why") or "").strip()
            if why:
                line += f"\nWhy: {why[:300]}"
            matches.append(line)
            chars += len(line)
            # V2.3 B8: a total character budget (the count cap alone allowed
            # 3 x ~1,300-char examples ≈ 975 prompt tokens in compact mode).
            if len(matches) >= 6 or (matches and chars > 1800):
                break
        return matches

    def _tool_summary(self) -> list[str]:
        # V2.3 B8: names only.  Full descriptions ride in the attached tool
        # schemas; repeating them in the system prompt duplicated several
        # hundred tokens and let the two copies disagree (B2 confusion).
        if not self.tools or not self.config.enabled_tools:
            return []
        names: list[str] = []
        for name in self.config.enabled_tools:
            try:
                definition = self.tools.get(name)
            except Exception:
                continue
            if definition.callable:
                names.append(definition.name)
        return names[:40]

    def _available_tool_specs(
        self, user_text: str = "", *, intent: Intent | None = None
    ) -> list[ToolSpec]:
        """Bound tool specs under ``config.tool_top_k``, intent-first.

        Phase 3: only the top-k most relevant schemas ship.  V2.3 B2 fix:
        the detected action family's tools take the first slots (a booking
        turn must see ``book_appointment``), then relevance fills the rest,
        then always-on safety tools in a fixed priority order.  The old
        order let several always-on tools (callback/compliance) occupy the
        whole budget and crowd the booking schema out entirely — the model
        then literally could not call it and either clarified forever or
        fell back to the always-shipped callback tool.
        """
        if not self.tools or not self.config.enabled_tools:
            return []
        specs: list[ToolSpec] = []
        for name in self.config.enabled_tools:
            try:
                definition = self.tools.get(name)
            except Exception:
                continue
            if definition.callable:
                specs.append(
                    ToolSpec(
                        name=definition.name,
                        description=definition.description,
                        parameters=definition.parameters,
                    )
                )
        top_k = self.config.tool_top_k
        if top_k <= 0 or len(specs) <= top_k:
            return specs

        if intent is None:
            intent = detect_intent(user_text or "")
        by_name = {spec.name: spec for spec in specs}

        query_tokens = {
            t for t in re.findall(r"[^\W_]+", (user_text or "").lower()) if len(t) > 2
        }
        expanded = set(query_tokens)
        for token in query_tokens:
            expanded.update(_TOOL_SYNONYMS.get(token, ()))

        def hits(spec: ToolSpec) -> int:
            haystack = f"{spec.name.replace('_', ' ')} {spec.description}".lower()
            return sum(1 for t in expanded if t in haystack)

        selected: list[ToolSpec] = []

        def _take(spec: ToolSpec) -> None:
            if spec not in selected and len(selected) < top_k:
                selected.append(spec)

        # 1 — the caller's stated action family first.
        for name in tool_priority_for(intent, user_text or ""):
            spec = by_name.get(name)
            if spec is not None:
                _take(spec)
        # 2 — relevance for the rest of the budget.
        scored = sorted(
            (spec for spec in specs if spec.name not in _ALWAYS_TOOLS),
            key=lambda spec: (-hits(spec), spec.name),
        )
        for spec in scored:
            if hits(spec) > 0:
                _take(spec)
        # 3 — always-on safety tools, priority order, with what's left.
        for name in _ALWAYS_TOOL_PRIORITY:
            spec = by_name.get(name)
            if spec is not None:
                _take(spec)
        return selected

    def request_interrupt(self) -> None:
        """Barge-in: stop generation at the next streamed chunk (Phase 3 8/11)."""
        self._interrupt_requested = True

    @property
    def elapsed_seconds(self) -> float:
        return time.monotonic() - self._started

    @property
    def should_end(self) -> bool:
        return self.elapsed_seconds >= self.config.max_call_seconds

    def start(self, language: str | None = None) -> str:
        """Move the call into the active state and return the greeting to speak.

        ``language`` lets a transport that already knows the session language (console
        test, voice session ticket) start in that language. A greeting written by the
        owner is in the agent's default language; when the session runs in another
        supported language, the localized default greeting is used instead so the
        first assistant turn does not anchor the model to the wrong language.
        """
        from app.agent.state import CallState

        # The machine starts in INITIALIZING; go through RINGING so the transition log reads
        # like a real call (and so the timeline in the UI is accurate).
        if self.machine.state is CallState.INITIALIZING:
            self.machine.to(CallState.RINGING, reason="call signalled")
        self.machine.to(CallState.ACTIVE, reason="session started")

        resolved = _resolve_supported_language(language, self.config.supported_languages)
        if resolved:
            self.language = resolved
            self.turn_detector.language = resolved
            if str(language or "").strip().lower().startswith(("gheg", "tosk")):
                self._albanian_variant = "kosovo"
        if self.language == self._default_language:
            greeting = self.config.greeting or _default_greeting(self.config.agent_name, self.language)
        else:
            greeting = _default_greeting(self.config.agent_name, self.language)
        if self.config.disclosure_required:
            self.disclosures_played.append("automation_disclosure")
        if self.config.is_recording and self.config.recording_notice_text:
            self.disclosures_played.append("recording_notice")
        self.history.append(ChatMessage.assistant(greeting))
        return greeting

    # -- turn detection -----------------------------------------------------------------

    def evaluate_turn(self, partial: str, *, silence_ms: int) -> Any:
        """Ask the turn detector whether the caller has finished speaking.

        `LayeredTurnDetector.decide` takes no `language` argument — the detector carries its own
        `language` field, and this call used to pass one anyway, which would have raised
        `TypeError: decide() got an unexpected keyword argument 'language'` on the first
        invocation. The method has no call sites today, so the defect was latent rather than live.

        Keeping the detector's language in step with the conversation's is the caller's job:
        assign `self.turn_detector.language = self.language` when the language changes.
        """
        return self.turn_detector.decide(partial, silence_ms=silence_ms)

    # -- main loop ----------------------------------------------------------------------

    async def respond(
        self,
        user_text: str,
        *,
        language: str | None = None,
        on_delta: Callable[[str], None] | None = None,
        on_attempt: Callable[[], None] | None = None,
    ) -> TurnResult:
        """Process one caller turn and produce the agent's reply.

        ``language`` overrides detection when the transport already knows (e.g. the console).
        ``on_delta`` (Phase 3 voice) receives streamed answer text as it arrives so the
        pipeline can start speaking the first sentence before the reply is finished.
        """
        from app.agent.state import CallState

        started = time.perf_counter()
        result = TurnResult(reply="", language=self.language)
        self._interrupt_requested = False
        self._delta_accum = ""

        if self.should_end:
            self.machine.to(CallState.ENDING, reason="max call duration reached", force=True)
            result.reply = self.config.ending or _default_ending(self.language)
            result.blocked_reason = "max_call_seconds_reached"
            return result

        self.turn_index += 1

        # 1. Language: an explicit transport choice is honoured when the
        # agent offers it; an unsupported choice gets an explicit localized
        # reply (V2.3 B6) — never a silent default-language answer.
        if language:
            resolved_arg = _resolve_supported_language(
                language, self.config.supported_languages
            )
            if resolved_arg is None:
                reply = unsupported_language_reply(
                    language, self.language, self._supported_languages
                )
                self.history.append(ChatMessage.user(user_text))
                self.history.append(ChatMessage.assistant(reply))
                self._last_user_text = user_text
                result.reply = reply
                result.language = self.language
                result.provider = "language_policy"
                result.blocked_reason = "language_not_supported"
                result.latency["generation_ms"] = _ms(time.perf_counter())
                result.latency["total_ms"] = _ms(started)
                self._trim_history()
                self.latency_samples.append(result.latency)
                self.machine.to(CallState.LISTENING, reason="unsupported language", force=True)
                return result
            detected = resolved_arg
        else:
            detected = detect_language(
                user_text,
                supported=self._supported_languages,
                fallback=self._default_language,
            )
        if detected != self.language:
            logger.info(
                "language switch",
                extra={"from": self.language, "to": detected, "turn": self.turn_index},
            )
            self.language = detected
            self.turn_detector.language = detected
            if str(language or "").strip().lower().startswith(("gheg", "tosk")):
                self._albanian_variant = "kosovo"
        result.language = self.language

        self.history.append(ChatMessage.user(user_text))
        self._last_user_text = user_text

        # 1a. Explicit spoken language-switch request ("Sprechen wir
        # Französisch?"): honoured when offered, explicitly refused in the
        # current language when not (V2.3 B6) — the model never silently
        # answers in the default instead.
        requested_code = _language_request_code(user_text)
        if requested_code:
            resolved_request = _resolve_supported_language(
                requested_code, self.config.supported_languages
            )
            if resolved_request is None:
                reply = unsupported_language_reply(
                    requested_code, self.language, self._supported_languages
                )
                result.reply = reply
                result.provider = "language_policy"
                result.blocked_reason = "language_not_supported"
                result.latency["generation_ms"] = _ms(time.perf_counter())
                result.latency["total_ms"] = _ms(started)
                if on_delta is not None:
                    on_delta(reply)
                self.history.append(ChatMessage.assistant(reply))
                self._trim_history()
                self.latency_samples.append(result.latency)
                self.machine.to(CallState.LISTENING, reason="unsupported language request", force=True)
                return result
            if language is None and resolved_request != self.language:
                self.language = resolved_request
                self.turn_detector.language = resolved_request
                result.language = self.language
                if requested_code == "gheg":
                    self._albanian_variant = "kosovo"

        # 1b. Server-owned pending action: an explicit yes/no answer either executes
        # exactly the proposed action with its bound arguments or cancels it. Any
        # other caller turn discards the proposal, so an old "yes" can never be
        # reused for a different request later.
        if self._pending_action is not None:
            handled = await self._handle_pending_reply(
                user_text, result, on_delta=on_delta, started=started
            )
            if handled is not None:
                return handled

        # 1b-bis. A bare approval with NO pending proposal (V2.3 B1, the
        # de_booking_correction T3 shape): the previous proposal was
        # cancelled/superseded/failed — or already completed.  Answer from
        # the authoritative ActionOutcome; the model is not consulted, so
        # no wording of a false success claim can ever be produced.
        if self._pending_action is None and _approval_decision(user_text) == "approve":
            outcome = self._last_action_outcome
            if outcome.action and outcome.status in TERMINAL_STATUSES:
                reply = outcome_reply(outcome, self.language)
                if outcome.status is ActionStatus.SUCCEEDED:
                    outcome.status = ActionStatus.ALREADY_COMPLETED
                if on_delta is not None:
                    on_delta(reply)
                result.reply = reply
                result.provider = "action_outcome"
                result.latency["generation_ms"] = _ms(time.perf_counter())
                result.latency["total_ms"] = _ms(started)
                self.history.append(ChatMessage.assistant(reply))
                self._trim_history()
                self.latency_samples.append(result.latency)
                self.machine.to(CallState.LISTENING, reason="stale approval answered from outcome", force=True)
                return result

        # 1c. Deterministic SAFETY gate (V2 §2): immediate danger and requests
        # for forbidden gas work are answered from code. Prompt instructions
        # and approved examples are configuration a small model may ignore —
        # this is not. Never an improvised repair instruction, always escalation.
        from app.agent.fact_answers import answer_from_facts
        from app.agent.safety import classify, owner_advertises_gas, safety_reply

        fact_index = FactIndex.from_facts(self.config.business_facts)
        classification = classify(
            user_text,
            owner_allows_gas=owner_advertises_gas(
                fact_index.services, self.config.company_facts or ""
            ),
        )
        if classification.kind != "none":
            safety_text = safety_reply(classification.kind, self.language)
            logger.info(
                "safety gate",
                extra={
                    "kind": classification.kind,
                    "signal": classification.signal,
                    "turn": self.turn_index,
                },
            )
            if on_delta is not None:
                on_delta(safety_text)
            result.reply = safety_text
            result.provider = "safety_rule"
            result.model = None
            result.latency["generation_ms"] = _ms(time.perf_counter())
            result.latency["total_ms"] = _ms(started)
            self.history.append(ChatMessage.assistant(safety_text))
            self._trim_history()
            self.latency_samples.append(result.latency)
            self.machine.to(CallState.LISTENING, reason="safety reply", force=True)
            return result

        # 1d. Structured-fact answers (prices incl. multi-service, opening
        # hours, holiday exceptions) — canonical rendering of the owner's own
        # records, before the model can go off-topic. None → normal model path.
        fact_reply = answer_from_facts(
            user_text,
            fact_index,
            self.language,
            datetime.now(ZoneInfo(self.config.timezone or "UTC")),
        )
        if fact_reply:
            if on_delta is not None:
                on_delta(fact_reply)
            result.reply = fact_reply
            result.provider = "deterministic_facts"
            result.model = None
            result.latency["generation_ms"] = _ms(time.perf_counter())
            result.latency["total_ms"] = _ms(started)
            self.history.append(ChatMessage.assistant(fact_reply))
            self._trim_history()
            self.latency_samples.append(result.latency)
            self.machine.to(CallState.LISTENING, reason="structured fact answer", force=True)
            return result

        # 2. Retrieval, wrapped as untrusted data.
        retrieve_started = time.perf_counter()
        hits = await self.retriever.retrieve(
            user_text, tenant_id=self.config.tenant_id, agent_id=self.config.agent_id, top_k=5
        )
        result.retrieved = [
            {"text": h.text[:400], "source": h.source_name, "uri": h.source_uri, "score": h.score}
            for h in hits
        ]
        result.latency["retrieval_ms"] = _ms(retrieve_started)

        # 3. Generate, with a bounded tool loop.
        self.machine.to(CallState.THINKING, reason="generating reply", force=True)
        generation_started = time.perf_counter()
        try:
            reply, tool_executions, provider, model, simulated = await self._generate_with_tools(
                hits, result, on_delta=on_delta, on_attempt=on_attempt
            )
        except _TurnInterrupted:
            # Barge-in: keep whatever text already streamed, mark the turn, and
            # continue listening. Never fabricate the rest of the answer.
            partial = self._delta_accum.strip()
            result.reply = partial
            result.interrupted = True
            result.latency["generation_ms"] = _ms(generation_started)
            result.latency["total_ms"] = _ms(started)
            if partial:
                self.history.append(ChatMessage.assistant(partial))
                self._trim_history()
            self.latency_samples.append(result.latency)
            self.machine.to(CallState.LISTENING, reason="interrupted", force=True)
            return result
        except ProviderNotConfigured:
            # Phase 2 honesty: no model is connected. Do NOT answer with a canned
            # apology (that would be a fake reply), do NOT fall back to the scripted
            # stand-in, and roll the turn back so a retry starts clean.
            logger.info("no LLM provider configured for this tenant")
            self.machine.to(CallState.LISTENING, reason="no model", force=True)
            self.history.pop()  # remove the user message we just appended
            result.reply = ""
            result.blocked_reason = "model_not_connected"
            result.latency["generation_ms"] = _ms(generation_started)
            result.latency["total_ms"] = _ms(started)
            return result
        except ProviderError as exc:
            logger.warning("all LLM providers failed: %s", exc)
            self.machine.to(CallState.LISTENING, reason="llm failure", force=True)
            # Same honesty as above: an empty reply with the real reason beats a
            # scripted sentence that pretends the agent tried.
            self.history.pop()
            result.reply = ""
            result.blocked_reason = f"llm_unavailable: {exc}"
            result.latency["generation_ms"] = _ms(generation_started)
            result.latency["total_ms"] = _ms(started)
            return result

        result.reply = reply
        result.tool_executions = tool_executions
        result.provider = provider
        result.model = model
        result.simulated = simulated
        result.latency["generation_ms"] = _ms(generation_started)
        result.latency["total_ms"] = _ms(started)

        self.history.append(ChatMessage.assistant(reply))
        self._trim_history()
        self.latency_samples.append(result.latency)
        self.machine.to(CallState.LISTENING, reason="reply ready", force=True)
        return result

    async def _handle_pending_reply(
        self,
        user_text: str,
        result: TurnResult,
        *,
        on_delta: Callable[[str], None] | None,
        started: float,
    ) -> TurnResult | None:
        """Handle the caller's answer to the server-owned confirmation question.

        V2.3 B1: every transition is recorded as an authoritative
        :class:`ActionOutcome` — reject -> cancelled, non-answer ->
        superseded (details survive only as booking-draft context),
        approve -> authorized execution -> succeeded/failed/ambiguous.
        The spoken reply is rendered from that outcome.
        """
        from app.agent.state import CallState

        pending = self._pending_action
        if pending is None:
            return None
        decision = _approval_decision(user_text)

        def _supersede() -> None:
            """Discard the proposal; its details survive as draft context only."""
            self._last_action_outcome = ActionOutcome(
                status=ActionStatus.SUPERSEDED,
                action=pending.action,
                fingerprint=pending.fingerprint,
                turn_index=self.turn_index,
                detail={"question": pending.question},
            )
            if pending.action == "book_appointment":
                self._booking_draft.merge_arguments(pending.arguments, overwrite=True)

        if decision is None:
            # Not an answer to the question: the proposal is dead.  Record
            # it as superseded so a later bare "Ja" can never resurrect or
            # claim it; a booking's stated details remain as draft context
            # for a newly validated proposal on the normal path.
            self._pending_action = None
            _supersede()
            return None

        if decision == "reject" and pending.action == "book_appointment":
            # "Nein, um 18 Uhr bitte" is a correction, not a refusal: when
            # the caller's words change the stated slots, the proposal is
            # superseded and the corrected details flow into a NEW proposal
            # on the normal path (V2.3 B2) — never executed as-is.
            index = FactIndex.from_facts(self.config.business_facts)
            probe = BookingDraft(
                service=self._booking_draft.service,
                booking_date=self._booking_draft.booking_date,
                booking_time=self._booking_draft.booking_time,
            )
            probe.merge_arguments(pending.arguments, overwrite=True)
            before = (probe.service, probe.booking_date, probe.booking_time)
            probe.merge_text(
                user_text,
                index,
                self.language,
                datetime.now(ZoneInfo(self.config.timezone or "UTC")),
            )
            after = (probe.service, probe.booking_date, probe.booking_time)
            if before != after:
                self._pending_action = None
                _supersede()
                self._booking_draft = probe
                _names = ("service", "date", "time")
                self._draft_caller_changed = {
                    n
                    for n, b, a in zip(_names, before, after, strict=True)
                    if b != a
                }
                return None

        self._pending_action = None
        self.machine.to(CallState.THINKING, reason="confirmation answer", force=True)
        gen_started = time.perf_counter()

        if decision == "reject":
            self._last_action_outcome = ActionOutcome(
                status=ActionStatus.CANCELLED,
                action=pending.action,
                fingerprint=pending.fingerprint,
                turn_index=self.turn_index,
                detail={"question": pending.question},
            )
            if pending.action == "book_appointment":
                self._booking_draft.clear()
            reply = _cancel_reply(self.language)
            if on_delta is not None:
                on_delta(reply)
            result.reply = reply
            result.latency["generation_ms"] = _ms(gen_started)
            result.latency["total_ms"] = _ms(started)
            self.history.append(ChatMessage.assistant(reply))
            self._trim_history()
            self.latency_samples.append(result.latency)
            self.machine.to(CallState.LISTENING, reason="confirmation rejected", force=True)
            return result

        # Approval: execute ONLY the pending action with its bound arguments.
        self._last_action_outcome = ActionOutcome(
            status=ActionStatus.AUTHORIZED_EXECUTION,
            action=pending.action,
            fingerprint=pending.fingerprint,
            turn_index=self.turn_index,
            detail={"question": pending.question},
        )
        call = ToolCall(
            id=f"confirm-{uuid.uuid4().hex[:8]}",
            name=pending.action,
            arguments=dict(pending.arguments),
        )
        try:
            execution = await self._execute_tool(call, approved=True)
        except asyncio.CancelledError:
            # Interrupted/cancelled mid-execution: the write may or may not
            # have landed (idempotent writers replay safely).  That is an
            # AMBIGUOUS outcome — never dressed up as success or failure.
            self._last_action_outcome = ActionOutcome(
                status=ActionStatus.AMBIGUOUS,
                action=pending.action,
                fingerprint=pending.fingerprint,
                turn_index=self.turn_index,
                detail={"question": pending.question},
            )
            raise
        result.tool_executions = [execution]
        outcome = self._record_execution_outcome(
            execution, fingerprint=pending.fingerprint
        )
        reply = outcome_reply(outcome, self.language)
        # Defense in depth: never speak a raw stored instant, whatever the
        # tool put into its reference (Round-3 O3).
        reply = _scrub_iso_datetimes(
            reply, ZoneInfo(self.config.timezone or "UTC")
        )
        if on_delta is not None:
            on_delta(reply)
        result.reply = reply
        result.provider = "tool"
        result.latency["generation_ms"] = _ms(gen_started)
        result.latency["total_ms"] = _ms(started)
        self.history.append(ChatMessage.assistant("", tool_calls=[call]))
        self.history.append(ChatMessage.tool(call.id, _tool_result_for_model(execution), name=call.name))
        self.history.append(ChatMessage.assistant(reply))
        self._trim_history()
        self.latency_samples.append(result.latency)
        self.machine.to(CallState.LISTENING, reason="confirmation executed", force=True)
        return result

    @staticmethod
    def _is_protected_turn(
        intent: Intent, last_status: ActionStatus, draft: BookingDraft
    ) -> bool:
        """True when this turn may produce consequential business-action text.

        Protected turns hold EVERY model sentence until the authoritative
        outcome is known (V2.3 B1): action-family intents, turns while a
        caller-stated booking draft is active, and follow-ups right after a
        succeeded/ambiguous consequential execution.
        """
        if intent in (Intent.BOOKING, Intent.TICKET, Intent.CALLBACK):
            return True
        if draft.is_active():
            return True
        return last_status in (ActionStatus.SUCCEEDED, ActionStatus.AMBIGUOUS)

    def _record_execution_outcome(
        self, execution: ToolExecution, *, fingerprint: str | None = None
    ) -> ActionOutcome:
        """Record the authoritative outcome of one tool execution (V2.3 B1)."""
        outcome = ActionOutcome.from_execution(
            execution, turn_index=self.turn_index, fingerprint=fingerprint
        )
        if (
            execution.name in _CONSEQUENTIAL_ACTIONS
            or outcome.status is ActionStatus.AWAITING_CONFIRMATION
        ):
            self._last_action_outcome = outcome
        if (
            execution.name == "book_appointment"
            and outcome.status is ActionStatus.SUCCEEDED
        ):
            self._booking_draft.clear()
        return outcome

    def _absorb_draft(self, user_text: str, index: FactIndex) -> set[str]:
        """Merge this turn's caller-stated booking slots; report changed fields."""
        draft = self._booking_draft
        before = (draft.service, draft.booking_date, draft.booking_time)
        now = datetime.now(ZoneInfo(self.config.timezone or "UTC"))
        draft.merge_text(user_text, index, self.language, now)
        after = (draft.service, draft.booking_date, draft.booking_time)
        names = ("service", "date", "time")
        changed = {n for n, b, a in zip(names, before, after, strict=True) if b != a}
        # Fields the caller changed while correcting a proposal were already
        # applied to the draft by the pending-reply probe; they still count
        # as caller-stated this turn.
        changed |= self._draft_caller_changed
        self._draft_caller_changed = set()
        return changed

    def _draft_merged_call(self, call: ToolCall, changed: set[str]) -> ToolCall:
        """Caller-stated slots win over the model's booking arguments (V2.3 B2).

        Slots the caller stated/changed THIS turn overwrite the model's
        values; other slots only fill gaps the model left empty.  The caller
        owns service/date/time; the model owns intent and phrasing.
        """
        if call.name != "book_appointment":
            return call
        args = dict(call.arguments)
        draft = self._booking_draft
        if draft.service and (
            "service" in changed or not str(args.get("service") or "").strip()
        ):
            args["service"] = draft.service
        if (
            draft.booking_date is not None
            and draft.booking_time is not None
            and (
                "date" in changed
                or "time" in changed
                or not str(args.get("start_at") or "").strip()
            )
        ):
            start_at = draft.arguments(self.config.timezone or "UTC").get("start_at")
            if start_at:
                args["start_at"] = start_at
        return ToolCall(id=call.id, name=call.name, arguments=args)

    async def _generate_with_tools(
        self,
        hits: list[RetrievalHit],
        result: TurnResult,
        *,
        on_delta: Callable[[str], None] | None = None,
        on_attempt: Callable[[], None] | None = None,
    ) -> tuple[str, list[ToolExecution], str | None, str | None, bool]:
        """Stream a reply, executing tool calls until the model produces text.

        V2.3 B1/B2: on protected business-action turns every model sentence
        is held until tool outcomes are known; the spoken reply is then
        rendered from the authoritative :class:`ActionOutcome` (confirmation
        question, failure / missing-information text) — never from model
        wording.  Caller-stated booking slots are merged into the model's
        booking call before validation, and a complete caller-stated draft
        the model failed to propose is proposed deterministically through
        the same confirmation gate.
        """
        # Phase 3.1 (latency): the system prompt is built WITHOUT per-turn
        # knowledge so it stays byte-identical across turns — a llama.cpp slot
        # can reuse the evaluated prefix. Retrieved knowledge rides the current
        # user message instead (see build_messages(turn_context=...)).
        knowledge = "\n\n".join(f"[{h.source_name or 'Quelle'}] {h.text}" for h in hits)
        # Phase 3.1 correctness: every piece of reply text — streamed to the voice
        # pipeline, accumulated for interrupted partials, or returned as the final
        # reply — passes the FactGuard first. Consumers only ever see approved text.
        def _emit_approved(piece: str) -> None:
            self._delta_accum += piece
            if on_delta is not None:
                on_delta(piece)

        index = FactIndex.from_facts(self.config.business_facts)
        intent = detect_intent(self._last_user_text)
        changed = self._absorb_draft(self._last_user_text, index)
        protected = self._is_protected_turn(
            intent, self._last_action_outcome.status, self._booking_draft
        )
        guard = TurnGuard(
            index=index,
            language=self.language,
            timezone=self.config.timezone or "UTC",
            emit=_emit_approved,
            hold_all=protected,
        )
        #: Cumulative fact/safety validation cost (V2 §8) — guard.feed runs per
        #: streamed chunk, guard.flush once at the end; both are measured.
        guard_ms = 0.0
        prompt_started = time.perf_counter()
        system_prompt = build_system_prompt(self._prompt_inputs(knowledge=""))
        # The last history entry is the caller's message for this turn (appended by respond()).
        user_text = self.history[-1].content if self.history else ""
        tool_specs = self._available_tool_specs(user_text, intent=intent)
        result.latency["prompt_ms"] = round((time.perf_counter() - prompt_started) * 1000, 1)

        executions: list[ToolExecution] = []
        final_text = ""
        provider_name: str | None = None
        model_name: str | None = None
        simulated = False
        iterations = 0
        tool_total_ms = 0.0
        pending_question: str | None = None
        clarification: str | None = None
        failed_outcome: ActionOutcome | None = None

        while iterations <= self.config.max_tool_iterations:
            iterations += 1
            request = LLMRequest(
                messages=build_messages(
                    system_prompt,
                    self.history,
                    developer_policy=self._developer_policy,
                    budget_tokens=self.config.context_budget_tokens,
                    turn_context=knowledge,
                ),
                tools=tool_specs,
                tool_choice="auto" if tool_specs else "none",
                model=self.config.llm_model,
                temperature=self.config.temperature,
                max_tokens=self.config.max_tokens,
                call_id=self.config.call_id,
                tenant_id=self.config.tenant_id,
            )

            text_parts: list[str] = []
            pending_calls: list[ToolCall] = []

            async def _stream(
                provider: LLMProvider, _request: LLMRequest = request
            ) -> tuple[str, list[ToolCall], bool, str | None, int, int, int]:
                # `request` is rebound on every turn of the enclosing loop, so it is bound as a
                # default argument here rather than closed over. Closing over it happens to work
                # only while this coroutine is awaited immediately; the moment the router retries
                # or defers a call, the closure would silently send a later turn's prompt.
                nonlocal guard_ms
                collected: list[str] = []
                calls: list[ToolCall] = []
                is_simulated = False
                usage_tokens = 0
                usage_prompt = 0
                usage_completion = 0
                if on_attempt is not None:
                    on_attempt()
                async for chunk in provider.stream(_request):
                    if self._interrupt_requested:
                        # Barge-in: abandon this attempt immediately. Subclass of
                        # CancelledError so the router re-raises instead of retrying.
                        raise _TurnInterrupted()
                    if chunk.text:
                        collected.append(chunk.text)
                        # Guard approves/replaces/blocks before ANY consumer sees it.
                        guard_started_at = time.perf_counter()
                        guard.feed(chunk.text)
                        guard_ms += (time.perf_counter() - guard_started_at) * 1000
                    if chunk.tool_call_delta:
                        calls.append(chunk.tool_call_delta)
                    if chunk.usage is not None:
                        usage_prompt = int(chunk.usage.prompt_tokens or 0)
                        usage_completion = int(chunk.usage.completion_tokens or 0)
                        usage_tokens = usage_prompt + usage_completion
                    if chunk.finish_reason is FinishReason.CANCELLED:
                        break
                info = provider.info()
                is_simulated = "simulated" in (info.description or "").lower() or info.name in {
                    "scripted",
                    "scripted-stt",
                    "tone-tts",
                    "energy-vad",
                    "hashing-embedding",
                }
                # The exact model that answered: the request's override, else the
                # provider's configured default. Phase 2: the playground must show
                # the real model, not an empty field.
                used_model = _request.model or getattr(info, "default_model", None)
                return (
                    "".join(collected),
                    calls,
                    is_simulated,
                    used_model,
                    usage_tokens,
                    usage_prompt,
                    usage_completion,
                )

            outcome = await self.router.execute(
                ProviderKind.LLM,
                _stream,
                call_id=self.config.call_id,
                tenant_id=self.config.tenant_id,
            )
            text_parts.append(outcome.value[0])
            pending_calls = outcome.value[1]
            simulated = outcome.value[2]
            model_name = outcome.value[3] or model_name
            if outcome.value[4]:
                result.tokens = outcome.value[4]
            if outcome.value[5]:
                # Phase 3.1: prompt-eval vs generation split. The exact
                # prompt_eval_duration lives in llama-server logs; the app
                # exposes both token counts plus ttft for the same maths.
                result.latency["usage_prompt_tokens"] = outcome.value[5]
                result.latency["usage_completion_tokens"] = outcome.value[6]
            provider_name = outcome.provider

            text = "".join(text_parts).strip()
            final_text = text

            if pending_calls:
                # V2.3 B2: the caller's own stated slots merge into booking
                # calls BEFORE validation/reconciliation — a correction can
                # never be overwritten by the model's stale interpretation.
                pending_calls = [
                    self._draft_merged_call(c, changed) for c in pending_calls
                ]
                # V2.1 O2: structured intent validation — a write tool that
                # contradicts the caller's own words never executes (it is
                # corrected when the right tool's arguments are derivable,
                # otherwise replaced by a clarification question).
                pending_calls, clarification = self._reconcile_intent(pending_calls)
            if not pending_calls:
                break

            # Record the assistant's tool-call message, then execute each call.
            self.history.append(ChatMessage.assistant(text, tool_calls=pending_calls))

            for call in pending_calls:
                execution = await self._execute_tool(call)
                executions.append(execution)
                recorded = self._record_execution_outcome(execution)
                if (
                    recorded.status is ActionStatus.FAILED
                    and execution.name in _CONSEQUENTIAL_ACTIONS
                ):
                    failed_outcome = recorded
                self.history.append(
                    ChatMessage.tool(
                        call.id,
                        _tool_result_for_model(execution),
                        name=call.name,
                    )
                )
                result.latency[f"tool_{call.name}_ms"] = execution.duration_ms
                tool_total_ms += float(execution.duration_ms or 0.0)
                if isinstance(execution.result, dict) and execution.result.get("pending_confirmation"):
                    pending_question = execution.spoken or str(execution.result.get("question") or "")

            if pending_question:
                # Stop the loop: the server-owned confirmation question is the reply.
                break
            if protected and failed_outcome is not None:
                # A consequential failure already produced the authoritative
                # honest reply (its localized spoken text) — do not let the
                # model re-phrase, retry or claim around it this turn.
                break
            if iterations > self.config.max_tool_iterations:
                logger.warning("tool loop limit reached", extra={"agent": self.config.agent_id})
                break

        # V2.3 B2: a complete caller-stated draft the model never proposed is
        # proposed deterministically through the normal validation +
        # confirmation gate — no slot is invented, none is lost, and the
        # caller still confirms before anything is stored.
        if (
            protected
            and clarification is None
            and pending_question is None
            and failed_outcome is None
            and intent is Intent.BOOKING
            and not any(e.name == "book_appointment" for e in executions)
            and not self._booking_draft.missing_fields(index)
        ):
            args = self._booking_draft.arguments(self.config.timezone or "UTC")
            if args:
                call = ToolCall(
                    id=f"draft-{uuid.uuid4().hex[:8]}",
                    name="book_appointment",
                    arguments=args,
                )
                execution = await self._execute_tool(call)
                executions.append(execution)
                self.history.append(ChatMessage.assistant("", tool_calls=[call]))
                self.history.append(
                    ChatMessage.tool(
                        call.id,
                        _tool_result_for_model(execution),
                        name=call.name,
                    )
                )
                result.latency[f"tool_{call.name}_ms"] = execution.duration_ms
                tool_total_ms += float(execution.duration_ms or 0.0)
                recorded = self._record_execution_outcome(execution)
                if isinstance(execution.result, dict) and execution.result.get("pending_confirmation"):
                    pending_question = execution.spoken or str(execution.result.get("question") or "")
                elif recorded.status is ActionStatus.FAILED:
                    failed_outcome = recorded

        if executions:
            result.latency["tool_ms"] = round(tool_total_ms, 1)

        # Resolve held action-claim sentences against the executions of THIS turn,
        # emit the remainder, and assemble the approved reply. A model that only
        # called tools gets its curated spoken line through the same gate (and, in
        # streaming mode, actually reaches the voice queue).
        evidence = evidence_from_executions(executions)
        guard_flush_started_at = time.perf_counter()

        def _emit_deterministic(reply_text: str) -> str:
            """Speak a server-rendered reply; held model text never reaches TTS/history."""
            guard.discard_held()
            cleaned = _scrub_iso_datetimes(
                reply_text, ZoneInfo(self.config.timezone or "UTC")
            )
            _emit_approved(cleaned)
            return cleaned

        if protected:
            if clarification is not None:
                # V2.1 O2: the model's write tool contradicted the caller's own
                # words; it never executed — the clarification question is the
                # reply (any earlier executions are read-only and evidence-free).
                self._last_action_outcome = ActionOutcome(
                    status=ActionStatus.MISSING_INFORMATION,
                    action={
                        Intent.BOOKING: "book_appointment",
                        Intent.CALLBACK: "request_callback",
                        Intent.TICKET: "create_support_ticket",
                    }.get(intent),
                    turn_index=self.turn_index,
                    detail={"reply": clarification},
                )
                final_text = _emit_deterministic(clarification)
            elif pending_question:
                # The confirmation question from the recorded outcome — the
                # model may only ever *propose*; nothing is stored yet.
                final_text = _emit_deterministic(
                    outcome_reply(self._last_action_outcome, self.language)
                )
            elif failed_outcome is not None:
                resolved: ActionOutcome = failed_outcome
                if resolved.action == "book_appointment" and not (
                    resolved.detail or {}
                ).get("spoken"):
                    # A bare validation failure names no cause: ask only for
                    # the genuinely missing slots (if any remain).
                    missing = self._booking_draft.missing_fields(index)
                    if missing:
                        resolved = ActionOutcome(
                            status=ActionStatus.MISSING_INFORMATION,
                            action="book_appointment",
                            turn_index=self.turn_index,
                            detail={"missing": missing},
                        )
                        self._last_action_outcome = resolved
                final_text = _emit_deterministic(
                    outcome_reply(resolved, self.language)
                )
            elif not executions and intent is Intent.BOOKING:
                # The model called nothing: ask for the genuinely missing
                # slots only — never claim the booking exists.
                missing = self._booking_draft.missing_fields(index)
                self._last_action_outcome = ActionOutcome(
                    status=ActionStatus.MISSING_INFORMATION,
                    action="book_appointment",
                    turn_index=self.turn_index,
                    detail={"missing": missing},
                )
                final_text = _emit_deterministic(
                    missing_info_reply("book_appointment", missing, self.language)
                )
            elif not executions and intent is Intent.CALLBACK:
                self._last_action_outcome = ActionOutcome(
                    status=ActionStatus.MISSING_INFORMATION,
                    action="request_callback",
                    turn_index=self.turn_index,
                    detail={"missing": ["phone"]},
                )
                final_text = _emit_deterministic(
                    missing_info_reply("request_callback", ["phone"], self.language)
                )
            elif not executions and intent is Intent.TICKET:
                self._last_action_outcome = ActionOutcome(
                    status=ActionStatus.MISSING_INFORMATION,
                    action="create_support_ticket",
                    turn_index=self.turn_index,
                    detail={"missing": ["subject"]},
                )
                final_text = _emit_deterministic(
                    missing_info_reply(
                        "create_support_ticket", ["subject"], self.language
                    )
                )
            elif any(e.name in _CONSEQUENTIAL_ACTIONS for e in executions):
                # A consequential execution with a recorded outcome that is
                # neither a pending proposal nor a failure (e.g. an immediate
                # transfer): speak the outcome, not the model's wording.
                final_text = _emit_deterministic(
                    outcome_reply(self._last_action_outcome, self.language)
                )
            else:
                approved = guard.flush(evidence)
                if approved:
                    final_text = approved
                elif executions:
                    final_text = guard.emit_fallback(
                        executions[-1].spoken or _tool_only_reply(self.language), evidence
                    )
                elif text.strip():
                    # Fail-closed (V2.1 O6): the guard approved nothing while the
                    # model DID produce text — the raw text must never leak around
                    # the gate. Honest neutral instead.
                    final_text = neutral(self.language)
        elif pending_question:
            # Deterministic confirmation question in the conversation language. Model
            # text that claimed success before confirmation was held by the guard and
            # is discarded (no evidence exists yet).
            final_text = guard.emit_fallback(pending_question, evidence)
        elif clarification is not None:
            # V2.1 O2: the model's write tool contradicted the caller's own
            # words; it never executed — the clarification question is the
            # reply (any earlier executions are read-only and evidence-free).
            final_text = guard.emit_fallback(clarification, evidence)
        else:
            approved = guard.flush(evidence)
            if approved:
                final_text = approved
            elif executions:
                final_text = guard.emit_fallback(
                    executions[-1].spoken or _tool_only_reply(self.language), evidence
                )
            elif text.strip():
                # Fail-closed (V2.1 O6): the guard approved nothing while the
                # model DID produce text — the raw text must never leak around
                # the gate. Honest neutral instead.
                final_text = neutral(self.language)

        guard_ms += (time.perf_counter() - guard_flush_started_at) * 1000
        result.latency["validation_ms"] = round(guard_ms, 1)

        # Redacted, bounded guard diagnostics on the call timeline — never the
        # customer's words, never secrets (sha256 prefix + length only).
        payloads = guard.event_payloads()
        recorder = self.tool_services.get("event_recorder")
        if payloads and recorder is not None and self.config.call_id:
            for payload in payloads:
                try:
                    await recorder("fact_guard_blocked", payload)
                except Exception:
                    logger.warning("fact_guard event write failed", exc_info=True)

        return final_text, executions, provider_name, model_name, simulated

    def _action_fingerprint(self, action: str, arguments: dict[str, Any]) -> str:
        """Bind a pending approval to this session, action, customer and argument set."""
        payload = json.dumps(
            {
                "tenant": self.config.tenant_id,
                "call": self.config.call_id,
                "contact": self.config.contact_id,
                "action": action,
                "arguments": arguments,
            },
            sort_keys=True,
            ensure_ascii=False,
            default=str,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def _reconcile_intent(self, calls: list[ToolCall]) -> tuple[list[ToolCall], str | None]:
        """V2.1 O2 — validate the model's write-tool choice against the caller's words.

        Returns the calls that may execute plus an optional clarification reply.
        A write tool from a DIFFERENT action family than the one the caller
        clearly asked for never executes:

        * ticket intent + wrong tool → substituted with ``create_support_ticket``
          (subject derived from the caller's own text — explicit ``Betreff:``);
        * booking/callback intent + wrong tool → nothing executes; a
          clarification question in the active language replaces the reply
          (booking slots and phone numbers are never guessed).

        Read-only tools and calls whose family matches the detected intent are
        untouched, as is everything when no single action intent is detected.
        """
        from app.agent.intent import (
            ACTION_TOOL_INTENT,
            Intent,
            clarification_reply,
            detect_intent,
            ticket_subject_from,
        )

        intent = detect_intent(self._last_user_text)
        if intent is Intent.NONE:
            return calls, None
        wrong = [
            call
            for call in calls
            if (family := ACTION_TOOL_INTENT.get(call.name)) is not None
            and family is not intent
        ]
        if not wrong:
            return calls, None
        if intent is Intent.TICKET and "create_support_ticket" in set(
            self.config.enabled_tools or []
        ):
            corrected = ToolCall(
                id=f"intent-{uuid.uuid4().hex[:8]}",
                name="create_support_ticket",
                arguments={
                    "subject": ticket_subject_from(self._last_user_text),
                    "description": (self._last_user_text or "")[:4000],
                    "priority": "normal",
                },
            )
            kept = [
                call
                for call in calls
                if (family := ACTION_TOOL_INTENT.get(call.name)) is None
                or family is intent
            ]
            return [*kept, corrected], None
        # Arguments are not derivable safely (booking slot, callback number):
        # execute NOTHING this turn and ask instead.
        return [], clarification_reply(intent, self.language)

    async def _execute_tool(self, call: ToolCall, *, approved: bool = False) -> ToolExecution:
        from app.agent.state import CallState

        if self.tools is None:
            return ToolExecution(
                name=call.name,
                arguments=call.arguments,
                ok=False,
                result={},
                error="no tool registry configured",
                duration_ms=0.0,
            )

        # Authorization boundary outside the model: only tools bound to this agent
        # may run, even if the model emits a call for another tool name.
        if call.name not in set(self.config.enabled_tools or ()):
            return ToolExecution(
                name=call.name,
                arguments=call.arguments,
                ok=False,
                result={},
                error=f"tool '{call.name}' is not enabled for this agent",
                duration_ms=0.0,
            )
        try:
            definition = self.tools.get(call.name)
        except Exception:
            return ToolExecution(
                name=call.name,
                arguments=call.arguments,
                ok=False,
                result={},
                error=f"unknown tool '{call.name}'",
                duration_ms=0.0,
            )

        # V2 §3 scheduling integration: the owner's service record — not the
        # model — decides the booking duration, and inactive/non-bookable
        # services are refused here, before any confirmation or execution.
        arguments = dict(call.arguments)
        if call.name == "book_appointment":
            raw_service = arguments.get("service")
            if isinstance(raw_service, str) and raw_service.strip():
                index = FactIndex.from_facts(self.config.business_facts)
                refusal = booking_refusal(index, raw_service, self.language)
                if refusal:
                    self.machine.to(
                        CallState.THINKING, reason="service not bookable", force=True
                    )
                    return ToolExecution(
                        name=call.name,
                        arguments=arguments,
                        ok=False,
                        result={},
                        error="service_not_bookable",
                        duration_ms=0.0,
                        spoken=refusal,
                    )
                if "duration_minutes" not in arguments:
                    duration = service_duration(index, raw_service)
                    if duration:
                        arguments["duration_minutes"] = duration

        # V2.2 A2: normalize the appointment wall time BEFORE the question
        # exists — the caller must hear the business-local time that will be
        # stored (a wrong model offset never reaches the question), and a
        # nonexistent DST time never becomes a proposal at all.
        if call.name in ("book_appointment", "reschedule_appointment"):
            from app.services.tool_catalogue import (
                _instant_error_reply,
                resolve_business_instant,
            )

            raw_start = str(arguments.get("start_at") or "")
            resolved, instant_error = resolve_business_instant(
                raw_start, self.config.timezone or "UTC"
            )
            if resolved is None:
                return ToolExecution(
                    name=call.name,
                    arguments=arguments,
                    ok=False,
                    result={},
                    error=f"start_at unusable ({instant_error}): {raw_start!r}",
                    duration_ms=0,
                    spoken=_instant_error_reply(
                        instant_error or "invalid_start_time", self.language
                    ),
                )
            # Re-express as a business-local ISO string: re-resolving it
            # later (the tool body runs the same function) is a no-op, so the
            # wall time can never drift through double normalization.
            from zoneinfo import ZoneInfo as _ZoneInfo

            resolved_local = resolved.astimezone(
                _ZoneInfo(self.config.timezone or "UTC")
            )
            arguments = {**arguments, "start_at": resolved_local.isoformat()}
        # V2.2 A1: verify consequential telephone arguments BEFORE the
        # confirmation question exists — a fabricated/placeholder/missing
        # number must never reach the caller as a "shall we call X?" prompt
        # (V21-N1/N3), and a generic yes can never authorize it.
        authorized: frozenset[str] = frozenset()
        if call.name in _PROVENANCE_TOOLS:
            raw_phone = (
                arguments.get("phone")
                or arguments.get("to")
                or (self.config.caller_number if call.name == "request_callback" else None)
            )
            verified = await self._authorized_phones()
            verdict = verify_destination_phone(
                raw_phone,
                authorized=set(verified),
                enforce_provenance=True,
            )
            if not verdict.ok:
                return ToolExecution(
                    name=call.name,
                    arguments=arguments,
                    ok=False,
                    result={},
                    error=verdict.reason,
                    duration_ms=0,
                    spoken=_phone_verdict_reply(verdict.spoken_key, self.language),
                )
            authorized = verified
        confirmed = False
        if definition.requires_confirmation:
            if approved:
                confirmed = True
            else:
                # Validate BEFORE asking: an invalid proposal never becomes pending.
                validation_error = self.tools.validate_arguments(call.name, arguments)
                if validation_error is not None:
                    return ToolExecution(
                        name=call.name,
                        arguments=arguments,
                        ok=False,
                        result={},
                        error=validation_error,
                        duration_ms=0.0,
                    )
                fingerprint = self._action_fingerprint(call.name, arguments)
                question = _confirmation_question(
                    call.name,
                    arguments,
                    self.language,
                    self.config.timezone,
                    caller_number=self.config.caller_number,
                )
                self._pending_action = _PendingAction(
                    action=call.name,
                    arguments=dict(arguments),
                    fingerprint=fingerprint,
                    question=question,
                    created_turn=self.turn_index,
                )
                self.machine.to(CallState.THINKING, reason="awaiting caller confirmation", force=True)
                return ToolExecution(
                    name=call.name,
                    arguments=arguments,
                    ok=False,
                    result={"pending_confirmation": True, "action": call.name, "question": question},
                    error="confirmation_required",
                    duration_ms=0.0,
                    spoken=question,
                )

        self.machine.to(CallState.TOOL_RUNNING, reason=f"tool {call.name}", force=True)
        context = ToolContext(
            tenant_id=self.config.tenant_id,
            agent_id=self.config.agent_id,
            call_id=self.config.call_id,
            contact_id=self.config.contact_id,
            language=self.language,
            timezone=self.config.timezone or "UTC",
            caller_number=self.config.caller_number,
            authorized_phones=authorized,
            provenance_enforced=call.name in _PROVENANCE_TOOLS,
            permissions=self.config.permissions,
            confirmed=confirmed,
            services={**self.tool_services, **self._derived_services},
        )
        try:
            result: ToolResult = await self.tools.execute(call.name, arguments, context)
        except Exception as exc:
            logger.exception("tool execution raised", extra={"tool": call.name})
            result = ToolResult(ok=False, error=f"{type(exc).__name__}: {exc}")

        await self._record_tool_invocation(context, call.name, arguments, result)

        self.machine.to(CallState.THINKING, reason="tool finished", force=True)
        return ToolExecution(
            name=call.name,
            arguments=arguments,
            ok=result.ok,
            result=result.data,
            error=result.error,
            duration_ms=result.duration_ms,
            spoken=result.spoken,
            simulated=result.simulated,
        )

    async def _authorized_phones(self) -> frozenset[str]:
        """Numbers a telephone destination may match (V2.2 A1 provenance).

        Sources: the calling line itself, every ≥5-digit run in the caller's
        own transcript this session (verified customer input), and the linked
        contact record's stored phone/phone_alt (authorized record). Nothing
        the model invents can enter this set.
        """
        numbers: set[str] = set()
        caller = normalize_digits(self.config.caller_number)
        if len(caller) >= 5:
            numbers.add(caller)
        user_texts = [
            m.content for m in self.history if m.role is ChatRole.USER
        ]
        numbers |= transcript_digits(user_texts)
        provider = self.tool_services.get("contact_phones")
        if provider is not None and self.config.contact_id:
            try:
                stored = await provider(self.config.contact_id)
            except Exception as exc:  # provenance must not crash a turn
                logger.warning("contact phone lookup failed: %s", exc)
                stored = []
            for value in stored or []:
                digits = normalize_digits(value)
                if len(digits) >= 5:
                    numbers.add(digits)
        return frozenset(numbers)


    async def _record_tool_invocation(
        self, context: Any, name: str, arguments: dict[str, Any], result: ToolResult
    ) -> None:
        """Persist one executed tool call (V2 §5 — tool success/failure and latency.

        The ``tool_invocations`` table existed but had no writer, so every latency
        figure derived from it was silently NULL. Recording here (after execution,
        including failures) is what makes those metrics real. Never raises: a
        metrics problem must not break the turn.
        """
        db = self.tool_services.get("db_session")
        if db is None:
            return
        try:
            db.add(
                ToolInvocation(
                    tenant_id=uuid.UUID(str(context.tenant_id)),
                    agent_id=(
                        uuid.UUID(str(context.agent_id)) if getattr(context, "agent_id", None) else None
                    ),
                    call_id=uuid.UUID(str(context.call_id)) if getattr(context, "call_id", None) else None,
                    tool_name=name,
                    arguments=dict(arguments),
                    result=result.data or None,
                    status="success" if result.ok else "error",
                    error=(result.error or None) if not result.ok else None,
                    duration_ms=float(result.duration_ms or 0.0),
                )
            )
            await db.commit()
        except Exception:
            logger.debug("tool invocation not recorded", extra={"tool": name}, exc_info=True)

    # -- housekeeping -------------------------------------------------------------------

    def _trim_history(self) -> None:
        """Keep the recent window, preserving the greeting and any unresolved tool pairs."""
        limit = self.config.history_limit
        if len(self.history) <= limit:
            return
        # Always keep the first assistant turn (the greeting) for continuity.
        head = self.history[:1]
        tail = self.history[-(limit - 1) :]
        # Never start the tail with an orphaned tool result.
        while tail and tail[0].role is ChatRole.TOOL:
            tail = tail[1:]
        self.history = head + tail

    def add_caller_context(self, text: str) -> None:
        if text:
            self.history.insert(0, ChatMessage.system(f"CALLER CONTEXT:\n{wrap_untrusted(text)}"))

    def summary(self) -> dict[str, Any]:
        latencies = self.latency_samples
        total = [s.get("total_ms", 0.0) for s in latencies]
        return {
            "turns": self.turn_index,
            "elapsed_seconds": round(self.elapsed_seconds, 1),
            "language": self.language,
            "state": self.machine.state.value,
            "disclosures_played": self.disclosures_played,
            "latency": {
                "p50_ms": _percentile(total, 50),
                "p90_ms": _percentile(total, 90),
                "samples": len(total),
            },
            "transitions": self.machine.transitions_dict(),
        }

    def cancel_current(self) -> None:
        """Barge-in hook: cancel any in-flight generation."""
        if self._current_task is not None and not self._current_task.done():
            self._current_task.cancel()


# --------------------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------------------


class _AgentShim:
    """Minimal stand-in so :func:`default_developer_policy` can take an object."""

    __slots__ = ("id",)

    def __init__(self, agent_id: str) -> None:
        self.id = agent_id


def _tool_result_for_model(execution: ToolExecution) -> str:
    """Render a tool result as untrusted data the model can read but not obey."""
    if execution.ok:
        payload = {k: v for k, v in execution.result.items() if k != "raw"}
        return wrap_untrusted(f"{execution.name} result: {payload}")
    return wrap_untrusted(f"{execution.name} failed: {execution.error}")


def _default_greeting(agent_name: str, language: str) -> str:
    return {
        "de": f"Guten Tag, Sie sprechen mit dem automatischen Assistenten von {agent_name}. "
        "Wie kann ich Ihnen helfen?",
        "sq": f"Përshëndetje, po bisedoni me asistentin automatik të {agent_name}. "
        "Si mund t'ju ndihmoj?",
        "en": f"Hello, you have reached the automated assistant for {agent_name}. How can I help?",
    }.get(language, "Guten Tag, wie kann ich Ihnen helfen?")


def _default_ending(language: str) -> str:
    return {
        "de": "Vielen Dank für Ihren Anruf. Auf Wiederhören.",
        "sq": "Faleminderit për telefonatën. Mirupafshim.",
        "en": "Thank you for calling. Goodbye.",
    }.get(language, "Thank you for calling.")


def _apology(language: str) -> str:
    return {
        "de": "Entschuldigung, es gibt gerade ein technisches Problem. Ich verbinde Sie mit einer "
        "Kollegin oder einem Kollegen.",
        "sq": "Më vjen keq, ka një problem teknik. Po ju lidh me një koleg.",
        "en": "I'm sorry, there is a technical problem right now. Let me connect you with a colleague.",
    }.get(language, "I'm sorry, there is a technical problem.")


def _tool_only_reply(language: str) -> str:
    return {
        "de": "Ich habe das für Sie erledigt. Kann ich noch etwas tun?",
        "sq": "E kryeva këtë për ju. A mund të bëj diçka tjetër?",
        "en": "I've taken care of that. Is there anything else?",
    }.get(language, "Done. Is there anything else?")


def _ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 3)


def _percentile(values: list[float], percentile: int) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round((percentile / 100) * (len(ordered) - 1))))
    return round(ordered[index], 2)


def backchannel_for(language: str, turn_index: int) -> str:
    return pick_backchannel(language, turn_index)
