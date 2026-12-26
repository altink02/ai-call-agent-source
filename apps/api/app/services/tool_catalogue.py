"""Builds the runtime tool registry: the 215-entry catalogue plus real implementations.

The catalogue (spec §19) declares every callable function so the platform can present them and so
an agent can never "succeed" at calling something that does not exist. This module implements the
subset that can work **without a customer's backend**: call control, compliance, analytics,
knowledge feedback, generic HTTP/JSON utilities, and the contact/CRM operations that live in our
own database.

Tools that need a customer system (their ERP, their ticketing tool) stay declared-and-unimplemented
until a tenant wires an integration — at which point ``http_post``/``call_custom_api`` with an
allowlist covers most of them without new code.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import uuid
from functools import lru_cache
from typing import Any
from zoneinfo import ZoneInfo

from tool_sdk import (
    SideEffect,
    ToolCategory,
    ToolContext,
    ToolRegistry,
    ToolResult,
    load_catalogue,
)

from app.agent.fact_guard import confirmation_from_result
from app.agent.provenance import (
    verify_destination_phone as _verify_phone,
)
from app.core.logging import get_logger

logger = get_logger(__name__)

#: Hosts that generic HTTP tools may reach unless a tenant configures an allowlist.
DEFAULT_HTTP_ALLOWLIST: tuple[str, ...] = ()


def _say(language: str | None, variants: dict[str, str]) -> str:
    """Pick the spoken phrase for the call language (de/en/sq), German as the base.

    Albanian variants (gheg/tosk) map to sq — they must never fall back to the
    German phrase (Round-3 O4).
    """
    from app.agent.fact_guard import _lang_of

    return variants.get(_lang_of(language), variants["de"])


def resolve_business_instant(
    raw: str, timezone: str | None
) -> tuple[dt.datetime | None, str | None]:
    """Model-supplied start time → the authoritative business-local instant.

    V2.2 A2 (V21-N4): the model must NOT determine UTC offsets. Whatever
    offset (or none) the model emits, the WALL TIME it stated is read in the
    business timezone; storage stays UTC. DST handling:

    * ambiguous local times (fall-back) → the FIRST (earlier) occurrence,
      spoken back in the confirmation question so the caller hears exactly
      what will be booked;
    * nonexistent local times (spring-forward gap) → rejected with a
      clarification question — never silently shifted.

    Returns ``(aware_utc, error_key)``; exactly one of the two is None.
    """
    try:
        parsed = dt.datetime.fromisoformat(str(raw or "").strip().replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None, "invalid_start_time"
    wall = parsed.replace(tzinfo=None)
    tz = ZoneInfo(timezone or "UTC")
    aware_local = wall.replace(tzinfo=tz, fold=0)
    # Nonexistent (spring-forward) times do not round-trip to the same wall.
    if aware_local.astimezone(dt.UTC).astimezone(tz).replace(tzinfo=None) != wall:
        return None, "nonexistent_local_time"
    return aware_local.astimezone(dt.UTC), None


def _instant_error_reply(error_key: str, language: str) -> str:
    texts = {
        "invalid_start_time": {
            "de": "Die angegebene Uhrzeit konnte ich nicht eindeutig lesen — "
            "nennen Sie mir Datum und Uhrzeit bitte noch einmal.",
            "en": "I couldn't read that start time unambiguously — please give "
            "me the date and time again.",
            "sq": "Nuk mund ta lexoj këtë orar të fillimit qartë — ju lutem "
            "jepni përsëri datën dhe orën.",
        },
        "nonexistent_local_time": {
            "de": "Diese Uhrzeit gibt es an diesem Tag nicht (Uhrumstellung). "
            "Bitte nennen Sie mir eine Zeit, die an diesem Tag real existiert.",
            "en": "That local time doesn't exist on that day (clock change). "
            "Please pick a time that actually exists that day.",
            "sq": "Ky orar nuk ekziston atë ditë (ndryshimi i orës). Ju lutem "
            "jepni një orar që ekziston realisht atë ditë.",
        },
    }
    return _say(language, texts.get(error_key, texts["invalid_start_time"]))


def _local_instant(iso: str, timezone: str | None) -> str:
    """Render a stored ISO instant in the business timezone for speech.

    Storage keeps UTC; only what the caller HEARS is localized (Round-3 O3:
    ``2026-12-29T10:00:00+00:00`` leaked into a booked confirmation).
    """
    try:
        parsed = dt.datetime.fromisoformat(iso)
        from zoneinfo import ZoneInfo

        tz = ZoneInfo(timezone or "UTC")
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=tz)
        return parsed.astimezone(tz).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return iso.replace("T", " ")[:16]


def _uuid_or_none(value: Any) -> Any:
    """Pass through real ids; drop empty/placeholder strings before they reach a FK."""
    if value in (None, "", "None"):
        return None
    return value


def _as_uuid(value: Any) -> Any:
    """Real ``uuid.UUID`` or None — UUIDType columns call ``.hex`` while binding."""
    if value in (None, "", "None"):
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (ValueError, AttributeError, TypeError):
        return None


async def _record(
    context: ToolContext,
    event_type: str,
    payload: dict[str, Any],
    *,
    tool: str,
    spoken: str,
    spoken_on_failure: str,
) -> ToolResult:
    """Persist a tool's outcome on the call timeline — or say that it could not be persisted.

    Every tool in this catalogue that says *record*, *save*, *log* or *report* used to return
    `ok=True` carrying the data it would have written, with no write behind it. Nothing was
    persisted, and the model — believing the result — told the caller it had been. A complaint that
    was "recorded", an escalation that was "passed on", a disclosure that was "logged": all of them
    were statements to a consumer that nothing supported.

    The cause was that `ToolContext.services` was never populated, so the guards and writers behind
    these tools were unreachable. That is now wired (`app.services.tool_services`), and this helper
    makes the remaining case explicit: **if the recorder is absent, the tool fails and says so**
    rather than reporting a success it cannot substantiate.

    The two spoken strings matter as much as the return value. The caller only hears `spoken`, so a
    failure that still says "I have recorded your complaint" is the original bug wearing a
    different status code.
    """
    recorder = context.services.get("event_recorder")
    if recorder is None:
        return ToolResult(
            ok=False,
            error=(
                f"tool '{tool}' could not record anything: no event recorder is available in this "
                "context"
            ),
            spoken=spoken_on_failure,
        )
    await recorder(event_type, payload)
    return ToolResult(ok=True, data={**payload, "recorded": True}, spoken=spoken)


# --------------------------------------------------------------------------------------
# Call control
# --------------------------------------------------------------------------------------


def _register_call_control(registry: ToolRegistry) -> None:
    @registry.tool(
        "end_call",
        "End the current call politely. Use only after the caller confirms they are finished.",
        ToolCategory.CALL_CONTROL,
        parameters={
            "type": "object",
            "properties": {
                "reason": {"type": "string", "maxLength": 200},
                "farewell": {"type": "string", "maxLength": 400},
            },
        },
        side_effect=SideEffect.DESTRUCTIVE,
    )
    async def end_call(arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        farewell = arguments.get("farewell") or {
            "de": "Vielen Dank für Ihren Anruf. Auf Wiederhören.",
            "sq": "Faleminderit për telefonatën. Mirupafshim.",
            "en": "Thank you for calling. Goodbye.",
        }.get(context.language, "Thank you for calling.")
        return ToolResult(
            ok=True,
            data={"action": "end_call", "reason": arguments.get("reason", "caller_finished")},
            spoken=farewell,
        )

    @registry.tool(
        "transfer_call",
        "Transfer the caller to a human. Provide a short summary so the human has context. Use only for a human handover the caller wants.",
        ToolCategory.CALL_CONTROL,
        parameters={
            "type": "object",
            "properties": {
                "target": {"type": "string", "maxLength": 200},
                "warm": {"type": "boolean"},
                "summary": {"type": "string", "maxLength": 1000},
            },
            "required": ["target"],
        },
        side_effect=SideEffect.DESTRUCTIVE,
    )
    async def transfer_call(arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        target = arguments["target"]
        warm = bool(arguments.get("warm", True))
        # A transfer target must be configured on the agent — an LLM must never invent a number.
        rules = context.services.get("transfer_rules") or {}
        allowed = {str(v) for v in rules.values() if isinstance(v, str)}
        allowed |= {str(k) for k in rules}
        if allowed and target not in allowed:
            return ToolResult(
                ok=False,
                error=f"transfer target '{target}' is not configured for this agent",
                spoken=_say(context.language, {
                    "de": "Ich kann Sie leider nicht direkt verbinden. Ich notiere Ihren Rückrufwunsch.",
                    "en": "I can't connect you directly. I'll note your callback request instead.",
                    "sq": "Nuk mund t'ju lidh drejtpërdrejt. Në vend të kësaj do të shënoj kërkesën tuaj për thirrje.",
                }),
            )
        return ToolResult(
            ok=True,
            data={
                "action": "transfer",
                "target": target,
                "warm": warm,
                "summary": arguments.get("summary", ""),
            },
            spoken=_say(context.language, {
                "de": "Einen Moment bitte, ich verbinde Sie.",
                "en": "One moment please, I'm connecting you.",
                "sq": "Një moment ju lutem, po ju lidh.",
            }),
        )

    @registry.tool(
        "request_callback",
        "Log a callback request ONLY when the caller asks to be called back. Never use it for an appointment request. The phone must be a number the caller actually stated (or the calling line); never invent one.",
        ToolCategory.CALL_CONTROL,
        parameters={
            "type": "object",
            "properties": {
                "reason": {"type": "string", "maxLength": 500},
                "phone": {"type": "string", "maxLength": 32, "description": "Verified caller number only — never invent or guess a number."},
            },
        },
        side_effect=SideEffect.WRITE,
        # V2.1 O5: a callback row is a business action — an unreliable STT
        # transcript must never create one without the caller's explicit yes
        # (bookings, tickets and messages already behave this way).
        requires_confirmation=True,
    )
    async def request_callback(arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        # Phase 3.1 correctness (D3): a callback REQUEST is a row in `callbacks` with
        # status pending — no call is placed, no staff member has accepted, no time is
        # guaranteed. The spoken wording states exactly that stored status, and only
        # after the row exists. The timeline event is an audit trail, not the record.
        phone = arguments.get("phone") or context.caller_number
        digits = re.sub(r"\D", "", str(phone or ""))
        if not phone or len(digits) < 5:
            # Reject placeholders like "XXX" — a callback row with no reachable
            # number is worse than asking the caller again.
            return ToolResult(
                ok=False,
                error="no callback number available" if not phone else "invalid callback number",
                spoken=_say(context.language, {
                    "de": "Unter welcher Nummer erreichen wir Sie am besten?",
                    "en": "What number can we reach you on?",
                    "sq": "Nën çfarë numri mund t'ju kontaktojmë?",
                }),
            )
        # V2.2 A1 defense in depth: even after a caller "yes", a number that
        # is not verified customer input / calling line / contact record is
        # rejected — a generic confirmation never authorizes a fabrication.
        verdict = _verify_phone(
            phone,
            authorized=set(context.authorized_phones),
            enforce_provenance=context.provenance_enforced,
        )
        if not verdict.ok:
            return ToolResult(
                ok=False,
                error=verdict.reason,
                spoken=_say(context.language, {
                    "de": "Diese Nummer stammt nicht aus unserem Gespräch — "
                    "nennen Sie mir die Nummer, auf der wir Sie erreichen sollen.",
                    "en": "I don't have that number from you in this call — "
                    "please say the number we should use.",
                    "sq": "Unë nuk e kam këtë numër nga ju në këtë thirrje — "
                    "ju lutem thotë numrin që duhet të përdorim.",
                }),
            )
        scheduler = context.services.get("callback_scheduler")
        if scheduler is None:
            return ToolResult(
                ok=False,
                error="callback persistence is not available in this session",
                spoken=_say(context.language, {
                    "de": "Das Speichern von Rückrufwünschen ist in dieser Sitzung nicht "
                    "verfügbar — ich kann Ihre Anfrage deshalb nicht aufnehmen.",
                    "en": "Saving callback requests isn't available in this session, so I "
                    "can't take your request down.",
                    "sq": "Ruajtja e kërkesave për thirrje nuk është e disponueshme në këtë "
                    "sesion, prandaj nuk mund të regjistroj kërkesën tuaj.",
                }),
            )
        try:
            saved = await scheduler(
                phone=phone,
                reason=arguments.get("reason", ""),
                preferred_language=context.language or None,
                contact_id=_uuid_or_none(context.contact_id),
                call_id=_uuid_or_none(context.call_id),
            )
        except Exception as exc:
            logger.warning("callback write failed: %s", exc)
            return ToolResult(
                ok=False,
                error=f"callback write failed: {type(exc).__name__}",
                spoken=_say(context.language, {
                    "de": "Ich konnte Ihre Rückrufanfrage gerade nicht speichern und sage "
                    "daher nicht, dass sie aufgenommen ist.",
                    "en": "I couldn't save your callback request just now, so I won't "
                    "claim it was taken.",
                    "sq": "Nuk mund të ruaj kërkesën tuaj për thirrje tani, prandaj nuk "
                    "them se u regjistrua.",
                }),
            )
        reference = str(saved.get("reference") or "")
        record_id = str(saved.get("record_id") or "")
        status = str(saved.get("status") or "pending")
        if not reference or not record_id:
            return ToolResult(
                ok=False,
                error="callback writer returned no stored record",
                spoken=_say(context.language, {
                    "de": "Die Speicherung hat keine Bestätigung geliefert — Ihre Anfrage "
                    "ist damit nicht bestätigt.",
                    "en": "The save returned no confirmation, so your request is not "
                    "confirmed.",
                    "sq": "Ruajtja nuk dha konfirmim, prandaj kërkesa juaj nuk është e "
                    "konfirmuar.",
                }),
            )
        recorder = context.services.get("event_recorder")
        if recorder is not None and context.call_id:
            try:
                await recorder(
                    "callback_requested",
                    {
                        "action": "callback_requested",
                        "reference": reference,
                        "record_id": record_id,
                        "status": status,
                        "phone": phone,
                    },
                )
            except Exception:
                logger.warning("callback audit event failed", exc_info=True)
        return ToolResult(
            ok=True,
            data={
                "action": "callback_requested",
                "record_id": record_id,
                "reference": reference,
                "status": status,
                "duplicate": bool(saved.get("duplicate")),
            },
            spoken=confirmation_from_result(
                {"action": "callback_requested", "reference": reference, "status": status},
                context.language,
            )
            or _say(context.language, {
                "de": f"Ihre Rückrufanfrage ist gespeichert — Referenz {reference}, Status: "
                f"{status}.",
                "en": f"Your callback request is saved — reference {reference}, status: {status}.",
                "sq": f"Kërkesa juaj për thirrje është ruajtur — referenca {reference}, "
                f"statusi: {status}.",
            }),
        )

    @registry.tool(
        "set_call_language",
        "Switch the language of the current call.",
        ToolCategory.CALL_CONTROL,
        parameters={
            "type": "object",
            "properties": {
                "language": {"type": "string", "enum": ["de", "sq", "en"]},
            },
            "required": ["language"],
        },
        side_effect=SideEffect.WRITE,
    )
    async def set_call_language(arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        # Phase 3.1 correctness (D2/D7): this used to return success and SPEAK a language
        # switch that nothing performed — the voice, prompt and recognition hint stayed
        # put. A complete, safe mid-call transition (validate voice → stop audio → switch
        # session+prompt+STT+voice as one unit → reject stale output) is out of this
        # round, so the action is disabled with a truthful unavailable response instead
        # of returning success. The current configuration is preserved untouched.
        target = str(arguments.get("language") or "")
        current = (context.language or "de").split("-")[0].split("_")[0]
        current_name = {"de": "Deutsch", "en": "English", "sq": "shqip"}.get(current, current)
        target_name = {"de": "Deutsch", "en": "English", "sq": "shqip"}.get(target, target)
        return ToolResult(
            ok=False,
            error="mid-call language switching is not available in this build",
            data={
                "action": "language_switch_unavailable",
                "requested": target,
                "current": current,
                "available": False,
            },
            spoken=_say(context.language, {
                "de": f"Ein Sprachwechsel während des Gesprächs ist nicht verfügbar — "
                f"wir bleiben bei {current_name}. Für {target_name} starten Sie bitte ein "
                "neues Gespräch.",
                "en": f"Switching languages mid-call isn't available — we'll stay in "
                f"{current_name}. Start a new session for {target_name}.",
                "sq": f"Ndryshimi i gjuhës gjatë bisedës nuk është i disponueshme — "
                f"vazhdojmë në {current_name}. Për {target_name} filloni një sesion të ri.",
            }),
        )

    @registry.tool(
        "hold_call",
        "Place the caller on hold while you look something up.",
        ToolCategory.CALL_CONTROL,
        parameters={
            "type": "object",
            "properties": {"seconds": {"type": "integer", "minimum": 1, "maximum": 60}},
        },
        side_effect=SideEffect.WRITE,
    )
    async def hold_call(arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        return ToolResult(
            ok=True,
            data={"action": "hold", "seconds": arguments.get("seconds", 10)},
            spoken="Einen kurzen Moment bitte, ich schaue nach.",
        )


# --------------------------------------------------------------------------------------
# Compliance
# --------------------------------------------------------------------------------------


def _register_compliance(registry: ToolRegistry) -> None:
    @registry.tool(
        "check_calling_hours",
        "Check whether outbound calling is currently permitted for this contact's timezone.",
        ToolCategory.COMPLIANCE,
        parameters={
            "type": "object",
            "properties": {
                "timezone": {"type": "string", "maxLength": 64},
                "country_code": {"type": "string", "maxLength": 2},
            },
        },
    )
    async def check_calling_hours(arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        from app.compliance.engine import ComplianceEngine, CompliancePolicy

        policy = CompliancePolicy(
            country_code=arguments.get("country_code", "DE"),
            # Configured timezone first (tenant/agent), then the caller's explicit
            # argument — never a hard-coded city (Phase 3.1 D10).
            timezone=arguments.get("timezone")
            or str(context.services.get("timezone") or "UTC"),
        )
        decision = ComplianceEngine(policy).check_calling_hours()
        return ToolResult(
            ok=True,
            data={
                "allowed": decision.allowed,
                "reason": decision.reason.value,
                "detail": decision.detail,
                "next_allowed_at": decision.next_allowed_at.isoformat()
                if decision.next_allowed_at
                else None,
            },
        )

    @registry.tool(
        "get_disclosure_requirement",
        "Determine whether an automation disclosure must be played on this call.",
        ToolCategory.COMPLIANCE,
        parameters={
            "type": "object",
            "properties": {"country_code": {"type": "string", "maxLength": 2}},
        },
    )
    async def get_disclosure_requirement(
        arguments: dict[str, Any], context: ToolContext
    ) -> ToolResult:
        from app.compliance.engine import get_jurisdiction_rule

        rule = get_jurisdiction_rule(arguments.get("country_code", "DE"))
        return ToolResult(
            ok=True,
            data={
                "required": rule.disclosure_required,
                "jurisdiction": rule.name,
                "recording_consent_required": rule.recording_consent_required,
                "marketing_consent_required": rule.marketing_consent_required,
                "notes": rule.notes,
            },
        )

    @registry.tool(
        "log_disclosure",
        "Record that the automation disclosure was played.",
        ToolCategory.COMPLIANCE,
        parameters={
            "type": "object",
            "properties": {"kind": {"type": "string", "maxLength": 40}},
        },
        side_effect=SideEffect.WRITE,
    )
    async def log_disclosure(arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        return await _record(
            context,
            "disclosure_logged",
            {"kind": arguments.get("kind", "automation_disclosure")},
            tool="log_disclosure",
            spoken="",
            spoken_on_failure="",
        )

    @registry.tool(
        "check_do_not_call",
        "Check the internal do-not-call list before dialling a number.",
        ToolCategory.COMPLIANCE,
        parameters={
            "type": "object",
            "properties": {"phone": {"type": "string", "maxLength": 32}},
            "required": ["phone"],
        },
    )
    async def check_do_not_call(arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        """Answer from the real suppression list, or refuse to answer.

        This used to return `on_do_not_call: False` with the note *"no DNC provider configured —
        treating as allowed"* whenever the checker was missing. The checker was missing **always**,
        because nothing ever populated `context.services`, so the tool told the model that every
        number was clear to call. The model then told the caller so.

        Fail-open is the wrong direction for a suppression list. When the list cannot be read the
        honest answer is "I cannot check that", not "you are not on it" — so this now returns
        `ok=False` and the model has nothing to assert.
        """
        checker = context.services.get("dnc_checker")
        phone = arguments["phone"]
        if checker is None:
            return ToolResult(
                ok=False,
                error=(
                    "the do-not-call list is not reachable from this context, so the number's "
                    "status is unknown"
                ),
                spoken=_say(context.language, {
                    "de": "Das kann ich im Moment nicht prüfen.",
                    "en": "I can't check that right now.",
                    "sq": "Nuk mund ta kontrolloj këtë tani.",
                }),
            )
        blocked = await checker(phone)
        return ToolResult(ok=True, data={"phone": phone, "on_do_not_call": bool(blocked)})

    @registry.tool(
        "save_opt_out",
        "Record that the caller does not want to be contacted again.",
        ToolCategory.COMPLIANCE,
        parameters={
            "type": "object",
            "properties": {
                "phone": {"type": "string", "maxLength": 32},
                "scope": {"type": "string", "enum": ["all", "marketing", "sms"]},
            },
        },
        side_effect=SideEffect.WRITE,
        requires_confirmation=True,
    )
    async def save_opt_out(arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        """Record the caller's opt-out in the suppression list.

        This previously returned `{"opt_out_recorded": True}` and told the caller *"Ich habe
        vermerkt, dass Sie nicht mehr kontaktiert werden möchten"* while writing nothing at all.
        The handler had no database access and no service, so there was nowhere for the request to
        go — but it reported success, and the agent repeated the claim to the caller.

        That is the worst defect in this catalogue. A stated opt-out is a legal obligation under
        GDPR Art. 21 and every telemarketing regime; acknowledging it and discarding it is worse
        than failing, because the caller believes they are protected and the operator believes the
        request was handled.

        Now: write it, or say it could not be written. Never claim it.
        """
        writer = context.services.get("opt_out_writer")
        phone = arguments.get("phone") or context.caller_number
        scope = arguments.get("scope", "all")

        if phone is None:
            return ToolResult(
                ok=False,
                error="no phone number in the request or the call context, so nothing was recorded",
                spoken=_say(context.language, {
                    "de": "Ich konnte Ihre Nummer nicht zuordnen. Bitte nennen Sie sie mir noch einmal.",
                    "en": "I couldn't match your number. Please say it again.",
                    "sq": "Nuk mund ta lidhja numrin tuaj. Ju lutem thojeni përsëri.",
                }),
            )
        if writer is None:
            return ToolResult(
                ok=False,
                error=(
                    "the suppression list is not reachable from this context; the opt-out was NOT "
                    "recorded"
                ),
                spoken=_say(context.language, {
                    "de": "Ich kann das gerade nicht speichern. Bitte bleiben Sie kurz in der Leitung, ich verbinde Sie mit einer Person.",
                    "en": "I can't save that right now. Please stay on the line — I'll connect you with a person.",
                    "sq": "Nuk mund ta ruaj këtë tani. Ju lutem qëndroni një moment në linjë, po ju lidh me një person.",
                }),
            )

        recorded = await writer(phone, scope=scope, note="requested during a call")
        return ToolResult(
            ok=True,
            data={
                "action": "opt_out_recorded",
                "record_id": str(recorded),
                "opt_out_recorded": True,
                "phone": recorded,
                "scope": scope,
            },
            spoken=_say(context.language, {
                "de": "Ich habe vermerkt, dass Sie nicht mehr kontaktiert werden möchten.",
                "en": "I've recorded that you don't want to be contacted again.",
                "sq": "E regjistova që nuk dëshironi të kontaktoheni më.",
            }),
        )

    @registry.tool(
        "redact_sensitive_transcript",
        "Redact personally identifiable information from the call transcript.",
        ToolCategory.COMPLIANCE,
        parameters={
            "type": "object",
            "properties": {"text": {"type": "string", "maxLength": 20000}},
            "required": ["text"],
        },
        side_effect=SideEffect.WRITE,
    )
    async def redact_sensitive_transcript(
        arguments: dict[str, Any], context: ToolContext
    ) -> ToolResult:
        from app.agent.pii import redact

        outcome = redact(arguments["text"])
        return ToolResult(
            ok=True,
            data={"text": outcome.text, "redactions": outcome.counts, "total": outcome.total},
        )


# --------------------------------------------------------------------------------------
# Analytics / outcome
# --------------------------------------------------------------------------------------


def _register_analytics(registry: ToolRegistry) -> None:
    @registry.tool(
        "set_call_outcome",
        "Record the outcome of this call.",
        ToolCategory.ANALYTICS,
        parameters={
            "type": "object",
            "properties": {
                "outcome": {
                    "type": "string",
                    "enum": [
                        "success",
                        "partial",
                        "failed",
                        "no_answer",
                        "busy",
                        "voicemail",
                        "wrong_number",
                        "opted_out",
                        "transferred",
                        "abandoned",
                    ],
                },
                "notes": {"type": "string", "maxLength": 1000},
            },
            "required": ["outcome"],
        },
        side_effect=SideEffect.WRITE,
    )
    async def set_call_outcome(arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        return await _record(
            context,
            "call_outcome",
            {"outcome": arguments["outcome"], "notes": arguments.get("notes", "")},
            tool="set_call_outcome",
            spoken="",
            spoken_on_failure="",
        )

    @registry.tool(
        "record_customer_sentiment",
        "Record the caller's sentiment on a -1 (angry) to +1 (delighted) scale.",
        ToolCategory.ANALYTICS,
        parameters={
            "type": "object",
            "properties": {
                "score": {"type": "number", "minimum": -1, "maximum": 1},
                "label": {"type": "string", "maxLength": 24},
            },
            "required": ["score"],
        },
        side_effect=SideEffect.WRITE,
    )
    async def record_customer_sentiment(
        arguments: dict[str, Any], context: ToolContext
    ) -> ToolResult:
        return await _record(
            context,
            "customer_sentiment",
            {"score": arguments["score"], "label": arguments.get("label", "")},
            tool="record_customer_sentiment",
            spoken="",
            spoken_on_failure="",
        )

    @registry.tool(
        "record_intent",
        "Record what the caller wanted.",
        ToolCategory.ANALYTICS,
        parameters={
            "type": "object",
            "properties": {"intent": {"type": "string", "maxLength": 120}},
            "required": ["intent"],
        },
        side_effect=SideEffect.WRITE,
    )
    async def record_intent(arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        return await _record(
            context,
            "intent",
            {"intent": arguments["intent"]},
            tool="record_intent",
            spoken="",
            spoken_on_failure="",
        )

    @registry.tool(
        "add_quality_flag",
        "Flag a quality problem with this call for human review.",
        ToolCategory.ANALYTICS,
        parameters={
            "type": "object",
            "properties": {
                "flag": {"type": "string", "maxLength": 60},
                "detail": {"type": "string", "maxLength": 1000},
            },
            "required": ["flag"],
        },
        side_effect=SideEffect.WRITE,
    )
    async def add_quality_flag(arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        return await _record(
            context,
            "quality_flag",
            {"flag": arguments["flag"], "notes": arguments.get("notes", "")},
            tool="add_quality_flag",
            spoken="",
            spoken_on_failure="",
        )


# --------------------------------------------------------------------------------------
# Knowledge
# --------------------------------------------------------------------------------------


def _register_knowledge(registry: ToolRegistry) -> None:
    @registry.tool(
        "search_knowledge",
        "Search the agent's knowledge bases for an answer. Use before saying you do not know.",
        ToolCategory.KNOWLEDGE,
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "maxLength": 500},
                "top_k": {"type": "integer", "minimum": 1, "maximum": 10},
            },
            "required": ["query"],
        },
    )
    async def search_knowledge(arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        retriever = context.services.get("retriever")
        if retriever is None:
            return ToolResult(
                ok=False,
                error="no knowledge base is assigned to this agent",
                spoken="Dazu habe ich leider keine Information. Ich kann einen Rückruf notieren.",
            )
        hits = await retriever.retrieve(
            arguments["query"],
            tenant_id=context.tenant_id,
            agent_id=context.agent_id,
            top_k=int(arguments.get("top_k", 5)),
        )
        if not hits:
            return ToolResult(
                ok=True,
                data={"results": [], "found": False},
                spoken="Dazu finde ich leider nichts. Möchten Sie, dass ich das klären lasse?",
            )
        return ToolResult(
            ok=True,
            data={
                "found": True,
                "results": [
                    {"text": h.text[:600], "source": h.source_name, "score": h.score} for h in hits
                ],
            },
        )

    @registry.tool(
        "report_missing_knowledge",
        "Report a question the knowledge base could not answer, so a human can add it.",
        ToolCategory.KNOWLEDGE,
        parameters={
            "type": "object",
            "properties": {"question": {"type": "string", "maxLength": 1000}},
            "required": ["question"],
        },
        side_effect=SideEffect.WRITE,
    )
    async def report_missing_knowledge(
        arguments: dict[str, Any], context: ToolContext
    ) -> ToolResult:
        return await _record(
            context,
            "knowledge_gap",
            {"question": arguments["question"][:500]},
            tool="report_missing_knowledge",
            spoken="",
            spoken_on_failure="",
        )

    @registry.tool(
        "cite_source",
        "Attach a source citation to the answer you are about to give.",
        ToolCategory.KNOWLEDGE,
        parameters={
            "type": "object",
            "properties": {
                "source": {"type": "string", "maxLength": 300},
                "uri": {"type": "string", "maxLength": 1000},
            },
            "required": ["source"],
        },
    )
    async def cite_source(arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        return ToolResult(
            ok=True,
            data={"cited": True, "source": arguments["source"], "uri": arguments.get("uri")},
        )


# --------------------------------------------------------------------------------------
# Internal / business info
# --------------------------------------------------------------------------------------


def _register_internal(registry: ToolRegistry) -> None:
    @registry.tool(
        "get_business_hours",
        "Get the configured business hours for this agent.",
        ToolCategory.INTERNAL,
        parameters={"type": "object", "properties": {}},
    )
    async def get_business_hours(arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        hours = context.services.get("business_hours") or {}
        return ToolResult(
            ok=True,
            data={"hours": hours, "timezone": context.services.get("timezone", "Europe/Berlin")},
        )

    @registry.tool(
        "get_holiday_status",
        "Check whether today is a configured holiday.",
        ToolCategory.INTERNAL,
        parameters={"type": "object", "properties": {}},
    )
    async def get_holiday_status(arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        # Date-dependent decision: the configured tenant/agent timezone, never the
        # server's local clock and never a hard-coded city (Phase 3.1 D10).
        from zoneinfo import ZoneInfo

        tz_name = str(context.services.get("timezone") or "UTC")
        try:
            zone = ZoneInfo(tz_name)
        except Exception:
            zone = ZoneInfo("UTC")
            tz_name = "UTC"
        today = dt.datetime.now(zone).date().isoformat()
        holidays = context.services.get("holidays") or []
        return ToolResult(
            ok=True,
            data={"today": today, "timezone": tz_name, "is_holiday": today in holidays},
        )

    @registry.tool(
        "get_location_status",
        "Check whether a location is currently open.",
        ToolCategory.INTERNAL,
        parameters={
            "type": "object",
            "properties": {"location": {"type": "string", "maxLength": 200}},
        },
    )
    async def get_location_status(arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        locations = context.services.get("locations") or {}
        name = arguments.get("location")
        if not name:
            return ToolResult(
                ok=False,
                error="location is required",
                spoken="Welchen Standort meinen Sie?",
            )
        info = locations.get(name)
        if info is None:
            return ToolResult(
                ok=False,
                error=f"unknown location '{name}'",
                spoken="Diesen Standort kenne ich nicht. Können Sie ihn wiederholen?",
            )
        return ToolResult(ok=True, data={"location": name, **info})

    @registry.tool(
        "find_staff_member",
        "Find a staff member by role or name.",
        ToolCategory.INTERNAL,
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "maxLength": 200},
                "department": {"type": "string", "maxLength": 120},
            },
            "required": ["query"],
        },
    )
    async def find_staff_member(arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        directory = context.services.get("staff_directory") or []
        needle = arguments["query"].lower()
        matches = [
            person
            for person in directory
            if needle in str(person.get("name", "")).lower()
            or needle in str(person.get("department", "")).lower()
        ][:5]
        return ToolResult(ok=True, data={"matches": matches, "count": len(matches)})


# --------------------------------------------------------------------------------------
# Support / CRM
# --------------------------------------------------------------------------------------


def _register_support(registry: ToolRegistry) -> None:
    @registry.tool(
        "create_support_ticket",
        "Create a support ticket for the caller's issue/problem. Use only for issues or requests — never for an appointment booking or a callback.",
        ToolCategory.SUPPORT,
        parameters={
            "type": "object",
            "properties": {
                "subject": {"type": "string", "maxLength": 300},
                "description": {"type": "string", "maxLength": 4000},
                "priority": {"type": "string", "enum": ["low", "normal", "high", "urgent"]},
                "category": {"type": "string", "maxLength": 80},
            },
            "required": ["subject"],
        },
        side_effect=SideEffect.WRITE,
        requires_confirmation=True,
    )
    async def create_support_ticket(arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        # Phase 3.1 correctness (D1): the spoken reference MUST be the reference of the
        # stored row. There is no placeholder path and no simulated success — a missing
        # service is an unavailable capability, reported as a failure the model can repeat
        # honestly, never as a saved ticket.
        creator = context.services.get("ticket_creator")
        if creator is None:
            return ToolResult(
                ok=False,
                error="ticket persistence is not available in this session",
                spoken=_say(
                    context.language,
                    {
                        "de": "Die Speicherung von Vorgängen ist in dieser Sitzung nicht "
                        "verfügbar — ich kann Ihre Anfrage deshalb nicht aufnehmen.",
                        "en": "Saving requests isn't available in this session, so I can't "
                        "take your issue down.",
                        "sq": "Ruajtja e kërkesave nuk është e disponueshme në këtë sesion, "
                        "prandaj nuk mund të regjistroj çështjen tuaj.",
                    },
                ),
            )
        try:
            created = await creator(
                subject=arguments["subject"],
                description=arguments.get("description", ""),
                priority=arguments.get("priority", "normal"),
                category=arguments.get("category"),
                contact_id=_uuid_or_none(context.contact_id),
                call_id=_uuid_or_none(context.call_id),
            )
        except Exception as exc:
            logger.warning("support ticket write failed: %s", exc)
            return ToolResult(
                ok=False,
                error=f"ticket write failed: {type(exc).__name__}",
                spoken=_say(
                    context.language,
                    {
                        "de": "Ich konnte Ihre Anfrage gerade nicht speichern und sage daher "
                        "nicht, dass sie aufgenommen ist.",
                        "en": "I couldn't save your request just now, so I won't claim it "
                        "was taken.",
                        "sq": "Nuk mund të ruaj kërkesën tuaj tani, prandaj nuk them se u "
                        "regjistrua.",
                    },
                ),
            )
        reference = str(created.get("reference") or "")
        record_id = str(created.get("record_id") or "")
        status = str(created.get("status") or "open")
        if not reference or not record_id:
            # A writer that returns no stored record cannot substantiate a confirmation.
            return ToolResult(
                ok=False,
                error="ticket writer returned no stored record",
                spoken=_say(
                    context.language,
                    {
                        "de": "Die Speicherung hat keine Bestätigung geliefert — ich kann "
                        "Ihre Anfrage deshalb nicht als aufgenommen bestätigen.",
                        "en": "The save returned no confirmation, so I can't confirm your "
                        "request was taken.",
                        "sq": "Ruajtja nuk dha konfirmim, prandaj nuk mund të konfirmoj se "
                        "kërkesa u mor.",
                    },
                ),
            )
        # Audit timeline AFTER persistence — the event points at the stored reference; it
        # never substitutes for the row.
        recorder = context.services.get("event_recorder")
        if recorder is not None and context.call_id:
            try:
                await recorder(
                    "support_ticket_created",
                    {
                        "action": "support_ticket_created",
                        "reference": reference,
                        "record_id": record_id,
                        "status": status,
                    },
                )
            except Exception:
                logger.warning("ticket audit event failed", exc_info=True)
        return ToolResult(
            ok=True,
            data={
                "action": "support_ticket_created",
                "record_id": record_id,
                "reference": reference,
                "status": status,
                "duplicate": bool(created.get("duplicate")),
            },
            spoken=confirmation_from_result(
                {"action": "support_ticket_created", "reference": reference, "status": status},
                context.language,
            )
            or _say(context.language, {
                "de": f"Ihr Anliegen ist gespeichert. Vorgangsnummer {reference}, Status: {status}.",
                "en": f"Your request is saved. Reference {reference}, status: {status}.",
                "sq": f"Kërkesa juaj është ruajtur. Referenca {reference}, statusi: {status}.",
            }),
        )

    @registry.tool(
        "record_complaint",
        "Record a formal complaint from the caller.",
        ToolCategory.SUPPORT,
        parameters={
            "type": "object",
            "properties": {
                "summary": {"type": "string", "maxLength": 2000},
                "category": {"type": "string", "maxLength": 80},
            },
            "required": ["summary"],
        },
        side_effect=SideEffect.WRITE,
    )
    async def record_complaint(arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        return await _record(
            context,
            "complaint",
            {
                "summary": arguments["summary"][:500],
                "category": arguments.get("category", "general"),
            },
            tool="record_complaint",
            spoken="Ich habe Ihre Beschwerde aufgenommen. Sie erhalten eine Rückmeldung.",
            spoken_on_failure=(
                "Ich konnte Ihre Beschwerde gerade nicht aufnehmen. "
                "Ich verbinde Sie mit einer Person."
            ),
        )

    @registry.tool(
        "create_escalation",
        "Escalate an issue to a human team.",
        ToolCategory.SUPPORT,
        parameters={
            "type": "object",
            "properties": {
                "reason": {"type": "string", "maxLength": 1000},
                "department": {"type": "string", "maxLength": 120},
            },
            "required": ["reason"],
        },
        side_effect=SideEffect.WRITE,
    )
    async def create_escalation(arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        return await _record(
            context,
            "escalation",
            {
                "reason": arguments["reason"][:500],
                "department": arguments.get("department"),
            },
            tool="create_escalation",
            spoken="Ich habe das an die zuständige Abteilung weitergegeben.",
            spoken_on_failure=(
                "Ich konnte das gerade nicht weitergeben. Ich verbinde Sie mit einer Person."
            ),
        )

    @registry.tool(
        "request_manager_callback",
        "Ask a manager to call the customer back.",
        ToolCategory.SUPPORT,
        parameters={
            "type": "object",
            "properties": {"reason": {"type": "string", "maxLength": 1000}},
            "required": ["reason"],
        },
        side_effect=SideEffect.WRITE,
    )
    async def request_manager_callback(
        arguments: dict[str, Any], context: ToolContext
    ) -> ToolResult:
        return await _record(
            context,
            "manager_callback",
            {"reason": arguments["reason"][:500]},
            tool="request_manager_callback",
            spoken="Ich habe einen Rückruf durch eine Führungskraft veranlasst.",
            spoken_on_failure=(
                "Ich konnte den Rückruf gerade nicht veranlassen. "
                "Ich verbinde Sie mit einer Person."
            ),
        )


# --------------------------------------------------------------------------------------
# Sales / CRM
# --------------------------------------------------------------------------------------


def _register_sales(registry: ToolRegistry) -> None:
    @registry.tool(
        "create_lead",
        "Create a sales lead from this call.",
        ToolCategory.SALES,
        parameters={
            "type": "object",
            "properties": {
                "name": {"type": "string", "maxLength": 200},
                "phone": {"type": "string", "maxLength": 32},
                "email": {"type": "string", "maxLength": 255},
                "interest": {"type": "string", "maxLength": 500},
                "notes": {"type": "string", "maxLength": 2000},
            },
        },
        side_effect=SideEffect.WRITE,
    )
    async def create_lead(arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        creator = context.services.get("lead_creator")
        payload = {
            "name": arguments.get("name", ""),
            "phone": arguments.get("phone") or context.caller_number,
            "email": arguments.get("email"),
            "interest": arguments.get("interest", ""),
            "notes": arguments.get("notes", ""),
            "contact_id": context.contact_id,
            "call_id": context.call_id,
        }
        if creator is not None:
            created = await creator(**payload)
            return ToolResult(ok=True, data={"lead": created})
        return ToolResult(ok=True, data={"lead": payload, "persisted": False}, simulated=True)

    @registry.tool(
        "qualify_lead",
        "Mark the lead as qualified and record a score from 0 to 100.",
        ToolCategory.SALES,
        parameters={
            "type": "object",
            "properties": {
                "score": {"type": "integer", "minimum": 0, "maximum": 100},
                "reason": {"type": "string", "maxLength": 1000},
            },
            "required": ["score"],
        },
        side_effect=SideEffect.WRITE,
    )
    async def qualify_lead(arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        return await _record(
            context,
            "lead_qualified",
            {
                "qualified": True,
                "score": arguments["score"],
                "reason": arguments.get("reason", ""),
            },
            tool="qualify_lead",
            spoken="",
            spoken_on_failure="",
        )

    @registry.tool(
        "record_objection",
        "Record an objection the caller raised.",
        ToolCategory.SALES,
        parameters={
            "type": "object",
            "properties": {
                "objection": {"type": "string", "maxLength": 500},
                "category": {
                    "type": "string",
                    "enum": ["price", "timing", "trust", "need", "other"],
                },
            },
            "required": ["objection"],
        },
        side_effect=SideEffect.WRITE,
    )
    async def record_objection(arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        return await _record(
            context,
            "objection",
            {
                "objection": arguments["objection"],
                "category": arguments.get("category", "other"),
            },
            tool="record_objection",
            spoken="",
            spoken_on_failure="",
        )

    @registry.tool(
        "save_budget",
        "Record the caller's stated budget.",
        ToolCategory.SALES,
        parameters={
            "type": "object",
            "properties": {
                "amount_cents": {"type": "integer", "minimum": 0},
                "currency": {"type": "string", "maxLength": 3},
            },
        },
        side_effect=SideEffect.WRITE,
    )
    async def save_budget(arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        return await _record(
            context,
            "budget",
            {
                "amount_cents": arguments.get("amount_cents"),
                "currency": arguments.get("currency", "EUR"),
            },
            tool="save_budget",
            spoken="",
            spoken_on_failure="",
        )

    @registry.tool(
        "save_purchase_timeline",
        "Record when the caller intends to buy.",
        ToolCategory.SALES,
        parameters={
            "type": "object",
            "properties": {"timeline": {"type": "string", "maxLength": 120}},
            "required": ["timeline"],
        },
        side_effect=SideEffect.WRITE,
    )
    async def save_purchase_timeline(arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        return await _record(
            context,
            "purchase_timeline",
            {"timeline": arguments["timeline"]},
            tool="save_purchase_timeline",
            spoken="",
            spoken_on_failure="",
        )

    @registry.tool(
        "create_sales_task",
        "Create a follow-up task for the sales team.",
        ToolCategory.SALES,
        parameters={
            "type": "object",
            "properties": {
                "title": {"type": "string", "maxLength": 300},
                "due_in_days": {"type": "integer", "minimum": 0, "maximum": 365},
            },
            "required": ["title"],
        },
        side_effect=SideEffect.WRITE,
    )
    async def create_sales_task(arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        due = dt.date.today() + dt.timedelta(days=int(arguments.get("due_in_days", 1)))
        return await _record(
            context,
            "sales_task",
            {"task": arguments["title"], "due_date": due.isoformat()},
            tool="create_sales_task",
            spoken="",
            spoken_on_failure="",
        )


# --------------------------------------------------------------------------------------
# Messaging (via the messaging provider)
# --------------------------------------------------------------------------------------


def _register_messaging(registry: ToolRegistry) -> None:
    @registry.tool(
        "send_sms",
        "Send an SMS to a verified caller number. Requires the caller's consent for SMS contact.",
        ToolCategory.MESSAGING,
        parameters={
            "type": "object",
            "properties": {
                "to": {"type": "string", "maxLength": 32},
                "body": {"type": "string", "maxLength": 600},
            },
            "required": ["body"],
        },
        side_effect=SideEffect.EXTERNAL,
        requires_confirmation=True,
    )
    async def send_sms(arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        sender = context.services.get("messaging_provider")
        to = arguments.get("to") or context.caller_number
        if not to:
            return ToolResult(
                ok=False,
                error="no phone number available",
                spoken=_say(context.language, {
                    "de": "Unter welcher Nummer soll ich die Nachricht senden?",
                    "en": "What number should I send the message to?",
                    "sq": "Nën çfarë numri duhet ta dërgoj mesazhin?",
                }),
            )
        sms_verdict = _verify_phone(
            to,
            authorized=set(context.authorized_phones),
            enforce_provenance=context.provenance_enforced,
        )
        if not sms_verdict.ok:
            return ToolResult(
                ok=False,
                error=sms_verdict.reason,
                spoken=_say(context.language, {
                    "de": "Diese Nummer stammt nicht aus unserem Gespräch — "
                    "nennen Sie mir bitte die Zielnummer.",
                    "en": "I don't have that number from you — please say the "
                    "destination number.",
                    "sq": "Unë nuk e kam këtë numër nga ju — ju lutem thotë "
                    "numrin e destinacionit.",
                }),
            )
        if sender is None:
            return ToolResult(
                ok=False,
                error="no messaging provider configured",
                spoken=_say(context.language, {
                    "de": "Ich kann Ihnen leider keine SMS senden. Ich notiere es stattdessen.",
                    "en": "I can't send an SMS right now. I'll note the request instead.",
                    "sq": "Nuk mund të dërgoj SMS tani. Në vend të kësaj do ta shënoj kërkesën.",
                }),
            )
        message_id = await sender.send(to, arguments["body"])
        simulated = sender.name == "console-messaging"
        return ToolResult(
            ok=True,
            data={
                "action": "message_sent",
                "record_id": str(message_id),
                "message_id": message_id,
                "to": to,
                "simulated": simulated,
            },
            spoken=_say(context.language, {
                "de": "Ich habe die Nachricht vorbereitet — sie wurde in dieser Umgebung nicht tatsächlich gesendet." if simulated else "Ich habe Ihnen die Informationen per SMS geschickt.",
                "en": "I only prepared the message — it was not actually sent in this environment." if simulated else "I've sent you the information by SMS.",
                "sq": "E përgatita vetëm mesazhin — në këtë ambient nuk u dërgua realisht." if simulated else "Jua dërgova informacionin me SMS.",
            }),
            simulated=simulated,
        )

    @registry.tool(
        "send_confirmation_message",
        "Send a confirmation message (appointment, order, callback).",
        ToolCategory.MESSAGING,
        parameters={
            "type": "object",
            "properties": {
                "to": {"type": "string", "maxLength": 32},
                "body": {"type": "string", "maxLength": 600},
                "channel": {"type": "string", "enum": ["sms", "email", "whatsapp"]},
            },
            "required": ["body"],
        },
        side_effect=SideEffect.EXTERNAL,
        requires_confirmation=True,
    )
    async def send_confirmation_message(
        arguments: dict[str, Any], context: ToolContext
    ) -> ToolResult:
        sender = context.services.get("messaging_provider")
        to = arguments.get("to") or context.caller_number
        if to:
            conf_verdict = _verify_phone(
                to,
                authorized=set(context.authorized_phones),
                enforce_provenance=context.provenance_enforced,
            )
            if not conf_verdict.ok:
                return ToolResult(
                    ok=False,
                    error=conf_verdict.reason,
                    spoken=_say(context.language, {
                        "de": "Diese Nummer stammt nicht aus unserem Gespräch — "
                        "nennen Sie mir bitte die Zielnummer.",
                        "en": "I don't have that number from you — please say "
                        "the destination number.",
                        "sq": "Unë nuk e kam këtë numër nga ju — ju lutem "
                        "thotë numrin e destinacionit.",
                    }),
                )
        if sender is None or not to:
            return ToolResult(
                ok=False,
                error="no messaging provider or destination configured",
                spoken=_say(context.language, {
                    "de": "Ich kann Ihnen die Bestätigung leider nicht senden.",
                    "en": "I can't send the confirmation right now.",
                    "sq": "Nuk mund ta dërgoj konfirmimin tani.",
                }),
            )
        message_id = await sender.send(to, arguments["body"], template="confirmation")
        simulated = sender.name == "console-messaging"
        return ToolResult(
            ok=True,
            data={
                "action": "message_sent",
                "record_id": str(message_id),
                "message_id": message_id,
                "to": to,
                "channel": arguments.get("channel", "sms"),
                "simulated": simulated,
            },
            spoken=_say(context.language, {
                "de": "Ich habe die Nachricht vorbereitet — sie wurde in dieser Umgebung nicht tatsächlich gesendet." if simulated else "Die Bestätigung ist unterwegs.",
                "en": "I only prepared the message — it was not actually sent in this environment." if simulated else "The confirmation is on its way.",
                "sq": "E përgatita vetëm mesazhin — në këtë ambient nuk u dërgua realisht." if simulated else "Konfirmimi është nisur.",
            }),
            simulated=simulated,
        )

    @registry.tool(
        "generate_secure_link",
        "Generate a signed, expiring link to send to the caller.",
        ToolCategory.GENERIC,
        parameters={
            "type": "object",
            "properties": {
                "key": {"type": "string", "maxLength": 500},
                "expires_minutes": {"type": "integer", "minimum": 1, "maximum": 1440},
            },
            "required": ["key"],
        },
        side_effect=SideEffect.WRITE,
    )
    async def generate_secure_link(arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        storage = context.services.get("storage_provider")
        if storage is None:
            return ToolResult(ok=False, error="no storage provider configured")
        url = await storage.signed_url(
            arguments["key"],
            expires=dt.timedelta(minutes=int(arguments.get("expires_minutes", 15))),
        )
        return ToolResult(ok=True, data={"url": url.url, "expires_in": url.expires_in_seconds})


# --------------------------------------------------------------------------------------
# Generic integration utilities (allowlisted — spec §19, §38)
# --------------------------------------------------------------------------------------


async def _deny_unless_owner_of_record(context: ToolContext, appointment_id: Any) -> ToolResult | None:
    """Customer-verification gate for reschedule/cancel (V2 §4).

    The appointment must belong to the CALLER's linked customer record:
    * record linked to another customer → refused (unauthorized change);
    * record linked to a customer but the caller is unidentified → refused;
    * record with no customer link and an unidentified caller → allowed only
      under the server-owned confirmation question (console/unidentified flow);
    * both linked to the SAME customer → allowed.
    """
    loader = context.services.get("appointment_loader")
    if loader is None:
        return ToolResult(ok=False, error="appointment lookup is not available in this session")
    row = await loader(appointment_id)
    if row is None:
        return ToolResult(ok=False, error="appointment not found")
    record_contact = row.get("contact_id")
    caller_contact = _as_uuid(context.contact_id)
    if record_contact and caller_contact:
        if str(record_contact) != str(caller_contact):
            return ToolResult(
                ok=False,
                error="appointment belongs to a different customer record",
                spoken=_say(
                    context.language,
                    {
                        "de": "Dieser Termin gehört zu einem anderen Kundendatensatz — ich darf "
                        "ihn nicht ändern oder absagen.",
                        "en": "That appointment belongs to a different customer record — I must "
                        "not change or cancel it.",
                        "sq": "Ky termin i përket një rekordi tjetër klienti — unë nuk mund ta "
                        "ndryshoj ose anuloj.",
                    },
                ),
            )
        return None
    if record_contact and not caller_contact:
        return ToolResult(
            ok=False,
            error="caller is not verified against this appointment's customer record",
            spoken=_say(
                context.language,
                {
                    "de": "Für diese Änderung muss ich Sie zuerst an Ihrem Kundendatensatz "
                    "verifizieren — nennen Sie mir bitte Namen und Telefonnummer.",
                    "en": "I need to verify you against the customer record before this change — "
                    "please tell me your name and phone number.",
                    "sq": "Duhet t'ju verifikoj me rekordin e klientit para këtij ndryshimi — "
                    "ju lutem jepni emrin dhe numrin tuaj.",
                },
            ),
        )
    if not record_contact and caller_contact:
        return ToolResult(
            ok=False,
            error="appointment has no customer link — an identified caller may not modify it",
            spoken=_say(
                context.language,
                {
                    "de": "Dieser Termin hat keinen Kundendatensatz zugeordnet — als verifizierter "
                    "Kunde kann ich ihn nicht verwalten. Bitte wenden Sie sich an den Inhaber.",
                    "en": "This appointment has no customer record attached — I can't manage it "
                    "from a verified profile. Please contact the owner directly.",
                    "sq": "Ky termin nuk ka lidhje me rekord klienti — nuk mund ta administroj nga "
                    "një profil i verifikuar. Ju lutem kontaktoni pronarin.",
                },
            ),
        )
    return None


def _register_calendar(registry: ToolRegistry) -> None:
    """Real availability + booking (V2 §10), upgrading two declared stubs.

    Both tools delegate to ``app.services.appointments`` — the exact module the
    owner's Calendar API uses — so agent bookings and owner bookings share the
    anti-double-book and idempotency rules. Availability that has never been
    configured is reported as an unconfigured capability, never as a guess.
    """

    @registry.tool(
        "list_available_slots",
        "List bookable appointment slots for the next few days.",
        ToolCategory.CALENDAR,
        parameters={
            "type": "object",
            "properties": {
                "days": {"type": "integer", "minimum": 1, "maximum": 30},
                "duration_minutes": {"type": "integer", "minimum": 5, "maximum": 600},
                "from_date": {"type": "string", "description": "ISO date, defaults to today"},
            },
        },
        side_effect=SideEffect.READ_ONLY,
    )
    async def list_available_slots(arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        from datetime import date as _date

        from app.services.appointments import AvailabilityNotConfigured

        svc = context.services.get("slot_lister")
        if svc is None:
            return ToolResult(ok=False, error="slot listing is not available in this session")
        day_from = None
        raw = arguments.get("from_date")
        if isinstance(raw, str) and raw:
            try:
                day_from = _date.fromisoformat(raw[:10])
            except ValueError:
                return ToolResult(ok=False, error=f"from_date must be an ISO date: {raw!r}")
        try:
            slots = await svc(
                days=int(arguments.get("days", 7)),
                duration_minutes=int(arguments.get("duration_minutes", 30)),
                day_from=day_from,
            )
        except AvailabilityNotConfigured as exc:
            return ToolResult(
                ok=False,
                error=str(exc),
                spoken=_say(
                    context.language,
                    {
                        "de": "Die Terminverfügbarkeit ist noch nicht eingerichtet — ich kann "
                        "Ihnen daher keine Uhrzeiten anbieten.",
                        "en": "Appointment availability isn't set up yet, so I can't offer "
                        "you any times.",
                        "sq": "Oraret e disponueshme nuk janë ende të konfiguruara, prandaj "
                        "nuk mund t'ju ofroj orare.",
                    },
                ),
            )
        except Exception as exc:
            logger.warning("slot listing failed: %s", exc)
            return ToolResult(ok=False, error=f"slot listing failed: {type(exc).__name__}")
        iso = [s.isoformat() for s in slots[:40]]
        return ToolResult(
            ok=True,
            data={"slots": iso, "count": len(iso)},
            spoken=_say(
                context.language,
                {
                    "de": f"Ich habe {len(iso)} Terminvorschläge gefunden.",
                    "en": f"I found {len(iso)} appointment slots.",
                    "sq": f"Gjeta {len(iso)} orare të mundshme.",
                },
            ),
        )

    @registry.tool(
        "book_appointment",
        "Propose an appointment booking at an exact time. Use for appointment requests — never as a substitute for a callback, ticket or message. The caller confirms before anything is stored; never state it is booked before that confirmation and a successful result.",
        ToolCategory.CALENDAR,
        parameters={
            "type": "object",
            "properties": {
                "start_at": {"type": "string", "description": "ISO 8601 local date-time the caller asked for; the server reads the wall time in the business timezone."},
                "duration_minutes": {"type": "integer", "minimum": 5, "maximum": 600},
                "service": {"type": "string", "maxLength": 200, "description": "The exact service the caller requested, when known. Omit rather than guess."},
                "notes": {"type": "string", "maxLength": 2000},
                "idempotency_key": {"type": "string", "maxLength": 120},
            },
            "required": ["start_at"],
        },
        side_effect=SideEffect.WRITE,
        requires_confirmation=True,
    )
    async def book_appointment(arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        from app.services.appointments import AvailabilityNotConfigured
        from app.services.appointments import Conflict as SlotConflict

        svc = context.services.get("appointment_booker")
        if svc is None:
            return ToolResult(ok=False, error="appointment booking is not available in this session")
        raw_start = str(arguments.get("start_at") or "")
        # V2.2 A2 (V21-N4): the model never determines the authoritative UTC
        # offset — the wall time it stated is read in the business timezone;
        # DST-ambiguous times resolve to the earlier occurrence, nonexistent
        # local times are rejected with a localized clarification.
        start, instant_error = resolve_business_instant(raw_start, context.timezone)
        if start is None:
            return ToolResult(
                ok=False,
                error=f"start_at unusable ({instant_error}): {raw_start!r}",
                spoken=_instant_error_reply(
                    instant_error or "invalid_start_time", context.language
                ),
            )
        try:
            created = await svc(
                start_at=start,
                duration_minutes=int(arguments.get("duration_minutes", 30)),
                service=arguments.get("service"),
                notes=str(arguments.get("notes") or ""),
                contact_id=_uuid_or_none(context.contact_id),
                external_id=str(arguments.get("idempotency_key") or "") or None,
            )
        except SlotConflict as exc:
            # The stored row was NOT written — say so, never claim a booking.
            return ToolResult(
                ok=False,
                error=str(exc),
                spoken=_say(
                    context.language,
                    {
                        "de": "Dieser Termin ist nicht verfügbar — ich buche ihn nicht "
                        "und suche Ihnen stattdessen eine andere Zeit.",
                        "en": "That time is already booked — I won't claim it as booked and "
                        "will look for another time instead.",
                        "sq": "Ky orar është i zënë — nuk e deklaroj si të rezervuar dhe "
                        "kërkoj një orar tjetër.",
                    },
                ),
            )
        except AvailabilityNotConfigured as exc:
            return ToolResult(ok=False, error=str(exc))
        except Exception as exc:
            logger.warning("appointment write failed: %s", exc)
            return ToolResult(ok=False, error=f"booking failed: {type(exc).__name__}")
        stored_start = str(created.get("start_at") or raw_start)
        # What the caller HEARS is the business-local wall clock; the stored
        # row (created/start_at above) keeps UTC unchanged (Round-3 O3).
        spoken_start = _local_instant(stored_start, context.timezone)
        # Evidence fields for the output guard: a successful booking must be
        # provable from the STORED row, never from the model's own claim.
        data = {
            **created,
            "action": "appointment_booked",
            "record_id": str(created.get("id") or ""),
            "reference": spoken_start,
            "status": created.get("status"),
        }
        return ToolResult(
            ok=bool(created.get("id")),
            data=data,
            spoken=_say(
                context.language,
                {
                    "de": f"Der Termin ist gebucht für {spoken_start}.",
                    "en": f"Your appointment is booked for {spoken_start}.",
                    "sq": f"Termini është rezervuar për {spoken_start}.",
                },
            ),
        )


    @registry.tool(
        "list_customer_appointments",
        "List the caller's upcoming appointments. Use when the caller asks about "
        "their bookings (Termin, appointment, rezervim) — requires a linked "
        "customer record for verification.",
        ToolCategory.CALENDAR,
        parameters={
            "type": "object",
            "properties": {
                "days": {"type": "integer", "minimum": 1, "maximum": 90},
            },
        },
        side_effect=SideEffect.READ_ONLY,
    )
    async def list_customer_appointments(arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        svc = context.services.get("appointment_finder")
        if svc is None:
            return ToolResult(ok=False, error="appointment lookup is not available in this session")
        contact_id = _as_uuid(context.contact_id)
        if contact_id is None:
            return ToolResult(
                ok=False,
                error="no linked customer record — verify the caller before listing appointments",
                spoken=_say(
                    context.language,
                    {
                        "de": "Ich kann Ihre Termine nur mit einem verifizierten Kundendatensatz "
                        "zeigen — nennen Sie mir bitte Ihren Namen und Ihre Telefonnummer.",
                        "en": "I can only show appointments against a verified customer record — "
                        "please tell me your name and phone number first.",
                        "sq": "Unë mund të shfaq terminat vetëm me një rekord klienti të verifikuar — "
                        "më jepni emrin dhe numrin tuaj të telefonit së pari.",
                    },
                ),
            )
        try:
            rows = await svc(contact_id=contact_id, days=int(arguments.get("days", 30)))
        except Exception as exc:
            logger.warning("appointment lookup failed: %s", exc)
            return ToolResult(ok=False, error=f"appointment lookup failed: {type(exc).__name__}")
        if not rows:
            return ToolResult(
                ok=True,
                data={"appointments": [], "count": 0},
                spoken=_say(
                    context.language,
                    {
                        "de": "Ich habe für Sie keine Termine gefunden.",
                        "en": "I couldn't find any appointments for you.",
                        "sq": "Nuk gjeta asnjë termin për ju.",
                    },
                ),
            )
        first_start = str(rows[0].get("start_at") or "")
        return ToolResult(
            ok=True,
            data={"appointments": rows, "count": len(rows)},
            spoken=_say(
                context.language,
                {
                    "de": f"Ich habe {len(rows)} Termin/Termine für Sie, der nächste am {first_start}.",
                    "en": f"I found {len(rows)} appointment(s) for you, the next one on {first_start}.",
                    "sq": f"Gjeta {len(rows)} termin(e) për ju, i pari më {first_start}.",
                },
            ),
        )

    @registry.tool(
        "reschedule_appointment",
        "Move an existing appointment to a new time (server-checked for "
        "holidays, opening hours, overlaps and past times).",
        ToolCategory.CALENDAR,
        parameters={
            "type": "object",
            "properties": {
                "appointment_id": {"type": "string", "description": "id from list_customer_appointments"},
                "start_at": {"type": "string", "description": "ISO 8601 with timezone offset"},
                "duration_minutes": {"type": "integer", "minimum": 5, "maximum": 600},
            },
            "required": ["appointment_id", "start_at"],
        },
        side_effect=SideEffect.WRITE,
        requires_confirmation=True,
    )
    async def reschedule_appointment(arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        from app.services.appointments import Conflict as SlotConflict

        svc = context.services.get("appointment_rescheduler")
        if svc is None:
            return ToolResult(ok=False, error="rescheduling is not available in this session")
        appt_id = _as_uuid(arguments.get("appointment_id"))
        if appt_id is None:
            return ToolResult(ok=False, error="appointment_id is required")
        denied = await _deny_unless_owner_of_record(context, appt_id)
        if denied is not None:
            return denied
        raw_start = str(arguments.get("start_at") or "")
        # V2.2 A2 (V21-N4): the model never determines the authoritative UTC
        # offset — the wall time it stated is read in the business timezone;
        # DST-ambiguous times resolve to the earlier occurrence, nonexistent
        # local times are rejected with a localized clarification.
        start, instant_error = resolve_business_instant(raw_start, context.timezone)
        if start is None:
            return ToolResult(
                ok=False,
                error=f"start_at unusable ({instant_error}): {raw_start!r}",
                spoken=_instant_error_reply(
                    instant_error or "invalid_start_time", context.language
                ),
            )
        try:
            moved = await svc(
                appt_id,
                start_at=start,
                duration_minutes=arguments.get("duration_minutes"),
            )
        except SlotConflict as exc:
            return ToolResult(
                ok=False,
                error=str(exc),
                spoken=_say(
                    context.language,
                    {
                        "de": "Diese Verschiebung ist nicht möglich — der neue Termin kollidiert "
                        "oder liegt außerhalb der Zeiten, deshalb wurde nichts geändert.",
                        "en": "That move isn't possible — the new time collides or falls outside "
                        "opening hours, so nothing was changed.",
                        "sq": "Ky ndryshim nuk është i mundur — ora e re përplaset ose është jashtë "
                        "orarit, prandaj asgjë nuk u ndryshua.",
                    },
                ),
            )
        except Exception as exc:
            logger.warning("appointment reschedule failed: %s", exc)
            return ToolResult(ok=False, error=f"reschedule failed: {type(exc).__name__}")
        stored_start = str(moved.get("start_at") or raw_start)
        spoken_start = _local_instant(stored_start, context.timezone)
        data = {
            **moved,
            "action": "appointment_rescheduled",
            "record_id": str(moved.get("id") or ""),
            "reference": spoken_start,
            "status": moved.get("status"),
        }
        return ToolResult(
            ok=True,
            data=data,
            spoken=_say(
                context.language,
                {
                    "de": f"Ihr Termin ist verschoben auf {spoken_start}.",
                    "en": f"Your appointment has been moved to {spoken_start}.",
                    "sq": "Termini juaj është zhvendosur për " + spoken_start + ".",
                },
            ),
        )

    @registry.tool(
        "cancel_appointment",
        "Cancel an existing appointment (server-checked; idempotent).",
        ToolCategory.CALENDAR,
        parameters={
            "type": "object",
            "properties": {
                "appointment_id": {"type": "string", "description": "id from list_customer_appointments"},
            },
            "required": ["appointment_id"],
        },
        side_effect=SideEffect.DESTRUCTIVE,
        requires_confirmation=True,
    )
    async def cancel_appointment(arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        svc = context.services.get("appointment_canceller")
        if svc is None:
            return ToolResult(ok=False, error="cancellation is not available in this session")
        appt_id = _as_uuid(arguments.get("appointment_id"))
        if appt_id is None:
            return ToolResult(ok=False, error="appointment_id is required")
        denied = await _deny_unless_owner_of_record(context, appt_id)
        if denied is not None:
            return denied
        try:
            cancelled = await svc(appt_id)
        except Exception as exc:
            from app.core.errors import NotFound as _NotFound

            if isinstance(exc, _NotFound):
                return ToolResult(ok=False, error="appointment not found")
            logger.warning("appointment cancel failed: %s", exc)
            return ToolResult(ok=False, error=f"cancel failed: {type(exc).__name__}")
        stored_start = str(cancelled.get("start_at") or "")
        spoken_start = _local_instant(stored_start, context.timezone)
        data = {
            **cancelled,
            "action": "appointment_cancelled",
            "record_id": str(cancelled.get("id") or ""),
            "reference": spoken_start,
            "status": cancelled.get("status"),
        }
        return ToolResult(
            ok=True,
            data=data,
            spoken=_say(
                context.language,
                {
                    "de": f"Ihr Termin am {spoken_start} ist storniert.",
                    "en": f"Your appointment on {spoken_start} is cancelled.",
                    "sq": f"Termini juaj më {spoken_start} është anuluar.",
                },
            ),
        )


def _register_generic(registry: ToolRegistry) -> None:
    @registry.tool(
        "transform_json",
        "Extract a value from a JSON object using a dot path, e.g. 'customer.name'.",
        ToolCategory.GENERIC,
        parameters={
            "type": "object",
            "properties": {
                "data": {"type": "object"},
                "path": {"type": "string", "maxLength": 200},
            },
            "required": ["data", "path"],
        },
    )
    async def transform_json(arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        current: Any = arguments["data"]
        for part in str(arguments["path"]).split("."):
            if isinstance(current, dict):
                current = current.get(part)
            elif isinstance(current, list) and part.isdigit():
                index = int(part)
                current = current[index] if 0 <= index < len(current) else None
            else:
                current = None
            if current is None:
                break
        return ToolResult(ok=True, data={"value": current})

    @registry.tool(
        "validate_json",
        "Validate that a value is valid JSON and optionally has required keys.",
        ToolCategory.GENERIC,
        parameters={
            "type": "object",
            "properties": {
                "text": {"type": "string", "maxLength": 20000},
                "required_keys": {"type": "array"},
            },
            "required": ["text"],
        },
    )
    async def validate_json(arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        try:
            parsed = json.loads(arguments["text"])
        except json.JSONDecodeError as exc:
            return ToolResult(ok=False, error=f"invalid JSON: {exc}")
        required = arguments.get("required_keys") or []
        missing = [k for k in required if not isinstance(parsed, dict) or k not in parsed]
        if missing:
            return ToolResult(ok=False, error=f"missing required keys: {missing}")
        return ToolResult(ok=True, data={"valid": True, "type": type(parsed).__name__})

    @registry.tool(
        "http_get",
        "Perform an allowlisted outbound HTTP GET. The host must be on the tenant allowlist.",
        ToolCategory.GENERIC,
        parameters={
            "type": "object",
            "properties": {
                "url": {"type": "string", "maxLength": 1000},
                "timeout_s": {"type": "integer", "minimum": 1, "maximum": 30},
            },
            "required": ["url"],
        },
    )
    async def http_get(arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        return await _http_request("GET", arguments, context)

    @registry.tool(
        "http_post",
        "Perform an allowlisted outbound HTTP POST. The host must be on the tenant allowlist.",
        ToolCategory.GENERIC,
        parameters={
            "type": "object",
            "properties": {
                "url": {"type": "string", "maxLength": 1000},
                "json": {"type": "object"},
                "timeout_s": {"type": "integer", "minimum": 1, "maximum": 30},
            },
            "required": ["url"],
        },
        side_effect=SideEffect.EXTERNAL,
    )
    async def http_post(arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        return await _http_request("POST", arguments, context)


async def _http_request(method: str, arguments: dict[str, Any], context: ToolContext) -> ToolResult:
    """SSRF-safe HTTP call: allowlisted hosts only, no redirects, no private ranges."""
    import httpx

    url = str(arguments["url"])
    allowlist: list[str] = list(context.services.get("http_allowlist") or DEFAULT_HTTP_ALLOWLIST)

    if not allowlist:
        return ToolResult(
            ok=False,
            error=(
                "no HTTP allowlist is configured for this tenant; outbound HTTP is disabled by "
                "default (spec §19)"
            ),
        )

    if not any(url.startswith(prefix) for prefix in allowlist):
        return ToolResult(ok=False, error=f"host is not on the allowlist: {url[:200]}")

    try:
        async with httpx.AsyncClient(
            timeout=float(arguments.get("timeout_s", 10)),
            follow_redirects=False,  # a redirect could bounce us to an internal address
        ) as client:
            response = await client.request(
                method, url, json=arguments.get("json") if method == "POST" else None
            )
    except Exception as exc:
        return ToolResult(ok=False, error=f"{type(exc).__name__}: {exc}")

    body = response.text[:4000]
    if response.status_code >= 400:
        return ToolResult(ok=False, error=f"HTTP {response.status_code}", data={"body": body})
    try:
        parsed = response.json()
    except json.JSONDecodeError:
        parsed = {"text": body}
    return ToolResult(ok=True, data={"status": response.status_code, "body": parsed})


# --------------------------------------------------------------------------------------
# Registry factory
# --------------------------------------------------------------------------------------


@lru_cache(maxsize=1)
def get_tool_registry() -> ToolRegistry:
    """Build the process-wide registry: catalogue + implementations. Cached."""
    registry = ToolRegistry()
    declared = load_catalogue(registry)

    _register_call_control(registry)
    _register_compliance(registry)
    _register_analytics(registry)
    _register_knowledge(registry)
    _register_internal(registry)
    _register_support(registry)
    _register_sales(registry)
    _register_messaging(registry)
    _register_generic(registry)
    _register_calendar(registry)

    stats = registry.stats()
    logger.info(
        "tool registry ready",
        extra={"declared": declared, "implemented": stats["implemented"], "total": stats["total"]},
    )
    return registry


def registry_stats() -> dict[str, int]:
    return get_tool_registry().stats()


#: Regex used by callers to decide whether a tool name is safe to expose to a model.
SAFE_NAME = re.compile(r"^[a-z][a-z0-9_]{2,60}$")
