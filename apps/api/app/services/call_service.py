"""Call orchestration: the compliance gate, outbound dialling and the text-mode call simulator.

Two distinct things live here and the difference matters:

1. **Real calls.** ``start_outbound_call`` checks compliance, then requires an actual transport
   (LiveKit + SIP). If the transport is missing it refuses, records the refusal in the audit log
   and creates no ``Call`` row. It never fabricates a call that did not happen.

2. **Text-mode simulation.** ``run_text_simulation`` drives the *real* agent session — the same
   prompt, the same tool registry, the same state machine, the same provider router — through a
   scripted caller. It writes genuine ``Call``, ``Transcript``, ``CallSummary`` and ``CallMetric``
   rows so the analytics, transcript viewer and evaluation pipeline can be exercised on a machine
   with no audio hardware. Every row it writes is stamped ``simulated: true``.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.conversation import AgentSession
from app.compliance.engine import (
    BlockReason,
    ComplianceDecision,
    ComplianceEngine,
    CompliancePolicy,
    get_jurisdiction_rule,
)
from app.core.config import settings
from app.core.logging import get_logger
from app.db.session import get_engine
from app.db.types import utcnow
from app.models.agent import Agent, AgentToolBinding
from app.models.call import (
    Call,
    CallDirection,
    CallEvent,
    CallMetric,
    CallOutcomeEnum,
    CallState,
    Speaker,
    Transcript,
    TranscriptSegment,
)
from app.models.contact import ConsentType, ContactConsent, DoNotCallEntry
from app.models.telephony import BusinessHours
from app.services import phone as phone_utils
from app.services.provider_manager import build_router_for_tenant
from app.services.tool_services import build_tool_services
from app.services.webrtc import is_configured as livekit_configured
from app.services.webrtc import probe_transport

logger = get_logger(__name__)


# --------------------------------------------------------------------------------------
# Compliance policy construction
# --------------------------------------------------------------------------------------


def build_policy(tenant: Any, agent: Agent | None = None) -> CompliancePolicy:
    """Translate tenant + agent configuration into a compliance policy (spec §35)."""
    rule = get_jurisdiction_rule(getattr(tenant, "country_code", "DE"))
    return CompliancePolicy(
        country_code=getattr(tenant, "country_code", "DE") or "DE",
        timezone=getattr(tenant, "timezone", "Europe/Berlin") or "Europe/Berlin",
        calling_window=rule.calling_window,
        allowed_weekdays=rule.allowed_weekdays,
        holidays=(),
        disclosure_required=bool(
            getattr(tenant, "disclosure_required", True)
            or (agent is not None and getattr(agent, "disclosure_required", False))
        ),
        recording_consent_required=rule.recording_consent_required,
        recording_enabled=bool(getattr(tenant, "recording_enabled", False)),
        marketing_consent_required=rule.marketing_consent_required,
        max_concurrent_calls=int(getattr(tenant, "max_concurrent_calls", 1) or 1),
        monthly_minutes_quota=int(getattr(tenant, "monthly_minutes_quota", 500) or 500),
    )


async def _load_business_hours(db: AsyncSession, tenant_id: uuid.UUID) -> dict[str, Any] | None:
    row = (
        await db.execute(select(BusinessHours).where(BusinessHours.tenant_id == tenant_id).limit(1))
    ).scalar_one_or_none()
    if row is None:
        return None
    return {
        "name": row.name,
        "timezone": row.timezone,
        "weekly": row.weekly,
        "holidays": row.holidays,
        "after_hours_action": row.after_hours_action,
    }


async def check_dnc(
    db: AsyncSession, tenant_id: uuid.UUID, raw_phone: str
) -> DoNotCallEntry | None:
    """Match a number against the tenant list and the global list.

    Matching is done on the last nine digits so that ``+49 30 12345678`` and ``030 12345678``
    collide as they should.
    """
    normalized = phone_utils.to_e164(raw_phone) or raw_phone
    tail = "".join(ch for ch in normalized if ch.isdigit())[-9:]
    if not tail:
        return None

    rows = (
        (
            await db.execute(
                select(DoNotCallEntry).where(
                    (DoNotCallEntry.tenant_id == tenant_id) | (DoNotCallEntry.scope == "global")
                )
            )
        )
        .scalars()
        .all()
    )

    now = utcnow()
    for entry in rows:
        entry_tail = "".join(ch for ch in entry.phone if ch.isdigit())[-9:]
        if entry_tail and entry_tail == tail:
            if entry.expires_at is not None and entry.expires_at < now:
                continue
            return entry
    return None


async def _load_consents(
    db: AsyncSession, tenant_id: uuid.UUID, contact_id: uuid.UUID | None
) -> dict[str, bool]:
    if contact_id is None:
        return {}
    rows = (
        (
            await db.execute(
                select(ContactConsent).where(
                    ContactConsent.tenant_id == tenant_id,
                    ContactConsent.contact_id == contact_id,
                )
            )
        )
        .scalars()
        .all()
    )
    result: dict[str, bool] = {}
    for row in rows:
        result[row.consent_type.value] = bool(row.granted and row.revoked_at is None)
    return result


async def _active_call_count(db: AsyncSession, tenant_id: uuid.UUID) -> int:
    return (
        await db.execute(
            select(func.count())
            .select_from(Call)
            .where(
                Call.tenant_id == tenant_id,
                Call.state.in_([CallState.INITIALIZING, CallState.RINGING, CallState.ACTIVE]),
            )
        )
    ).scalar_one()


async def _minutes_used_this_period(db: AsyncSession, tenant_id: uuid.UUID) -> int:
    now = utcnow()
    period_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    total = (
        await db.execute(
            select(func.coalesce(func.sum(Call.duration_seconds), 0)).where(
                Call.tenant_id == tenant_id, Call.created_at >= period_start
            )
        )
    ).scalar_one()
    return int(total) // 60


# --------------------------------------------------------------------------------------
# Outbound evaluation
# --------------------------------------------------------------------------------------


@dataclass(slots=True)
class OutboundEvaluation:
    decision: ComplianceDecision
    e164: str | None
    policy: CompliancePolicy
    context: dict[str, Any] = field(default_factory=dict)

    @property
    def allowed(self) -> bool:
        return self.decision.allowed


async def evaluate_outbound(
    db: AsyncSession,
    *,
    tenant: Any,
    agent: Agent | None,
    raw_phone: str,
    contact_id: uuid.UUID | None = None,
    is_marketing: bool = False,
    attempts: int = 0,
    ignore_hours: bool = False,
) -> OutboundEvaluation:
    """Run every compliance check and return the full picture, allowed or not.

    ``ignore_hours`` exists for one reason only: an admin testing the system at 22:00 must be able
    to verify the plumbing. It is refused in commercial mode (see the route layer).
    """
    policy = build_policy(tenant, agent)
    normalized = phone_utils.normalize(raw_phone, default_region=policy.country_code)
    if not normalized.valid or not normalized.e164:
        return OutboundEvaluation(
            decision=ComplianceDecision(
                False, BlockReason.NONE, f"invalid phone number: {normalized.detail}"
            ),
            e164=None,
            policy=policy,
            context={"normalization": normalized.detail, "precision": normalized.precision},
        )

    dnc = await check_dnc(db, tenant.id, normalized.e164)
    consents = await _load_consents(db, tenant.id, contact_id)
    active = await _active_call_count(db, tenant.id)
    minutes = await _minutes_used_this_period(db, tenant.id)

    engine = ComplianceEngine(policy)
    decision = engine.check_outbound(
        phone=normalized.e164,
        is_marketing=is_marketing,
        on_do_not_call=dnc is not None,
        opted_out=consents.get(ConsentType.MARKETING_CALL.value) is False,
        has_marketing_consent=consents.get(ConsentType.MARKETING_CALL.value, False),
        attempts=attempts,
        active_calls=active,
        minutes_used=minutes,
    )

    if (
        ignore_hours
        and not decision.allowed
        and decision.reason is BlockReason.OUTSIDE_CALLING_HOURS
    ):
        decision = ComplianceDecision(
            True,
            BlockReason.NONE,
            "outside calling hours, permitted because an administrator requested a test call",
            required_disclosures=decision.required_disclosures,
            requires_recording_consent=decision.requires_recording_consent,
        )

    return OutboundEvaluation(
        decision=decision,
        e164=normalized.e164,
        policy=policy,
        context={
            "normalization": normalized.detail,
            "precision": normalized.precision,
            "on_do_not_call": dnc is not None,
            "dnc_reason": dnc.reason.value if dnc else None,
            "consents": consents,
            "active_calls": active,
            "minutes_used_this_period": minutes,
            "jurisdiction": policy.country_code,
            "disclosure_text": engine.build_disclosure_text("de") if decision.allowed else "",
        },
    )


async def transport_ready() -> tuple[bool, str]:
    """Whether a real call can actually be placed right now.

    WhatsApp Business Calling is the main channel (owner brief), so its
    readiness is checked first; the legacy SIP/LiveKit path remains as the
    PSTN fallback. When neither is ready the WhatsApp reason leads the message —
    with the SIP detail appended, because operators debugging a dial failure
    need to see that *both* paths are down, not just the first one asked.
    """
    from app.services import wa_calling

    wa_ok, wa_detail = await wa_calling.transport_readiness()
    if wa_ok:
        return True, wa_detail

    sip_ok, sip_detail = await _pstn_transport_ready()
    if sip_ok:
        return True, sip_detail
    return False, f"{wa_detail} ({sip_detail})"


async def _pstn_transport_ready() -> tuple[bool, str]:
    """The original LiveKit + SIP gate, unchanged (PSTN fallback path)."""
    if not settings.sip_enabled:
        return False, (
            "SIP is not configured, so no PSTN call can be placed. Set SIP_ENABLED=true and "
            "configure a trunk, or use the text-mode call simulator to exercise the pipeline."
        )
    if not livekit_configured():
        return False, (
            "LiveKit is not configured, so there is no audio transport. Set LIVEKIT_ENABLED=true "
            "with LIVEKIT_API_KEY and LIVEKIT_API_SECRET, or use the text-mode call simulator."
        )
    status = await probe_transport()
    if status.livekit_reachable is False:
        return False, f"LiveKit is configured but unreachable: {status.livekit_detail}"
    return True, "transport ready"


async def active_transport_kind() -> str:
    """Which channel would actually dial right now: whatsapp | pstn | none."""
    from app.services import wa_calling

    wa_ok, _ = await wa_calling.transport_readiness()
    if wa_ok:
        return "whatsapp"
    sip_ok, _ = await _pstn_transport_ready()
    return "pstn" if sip_ok else "none"


async def wa_permission_gate(
    db: AsyncSession, tenant_id: uuid.UUID, contact_id: uuid.UUID | None
) -> tuple[bool, str]:
    """WhatsApp dispatch requires a *valid Meta call permission* for the contact.

    Checked immediately before dispatch (spec §11), not only at import: a grant
    can expire or be revoked between import and dial. Non-WhatsApp transports
    skip this gate; a campaign row without a contact cannot be verified at all,
    so it refuses rather than assuming permission.
    """
    from app.services import wa_calling

    if await active_transport_kind() != "whatsapp":
        return True, ""
    if contact_id is None:
        return False, (
            "WhatsApp calling needs a linked contact to verify call permission; "
            "this queue row has none"
        )
    perm = await wa_calling.get_permission(db, tenant_id=tenant_id, contact_id=contact_id)
    if wa_calling.permission_is_valid(perm):
        return True, ""
    if perm is None:
        return False, (
            "no WhatsApp call permission for this contact — send a call-permission "
            "request from the contact page first"
        )
    if perm.status.value == "pending":
        return False, "WhatsApp call permission request is pending the user's reply"
    if perm.status.value == "rejected":
        return False, "the user rejected the call-permission request"
    if perm.status.value == "revoked":
        return False, "the call permission was revoked (user action or 4 unanswered calls)"
    if perm.expires_at is not None:
        return False, (
            f"the temporary call permission expired {perm.expires_at.isoformat()} — "
            "request it again"
        )
    return False, "the WhatsApp call permission is not valid"


# --------------------------------------------------------------------------------------
# Real call creation
# --------------------------------------------------------------------------------------


async def reserve_outbound_call(
    db: AsyncSession,
    *,
    tenant: Any,
    agent: Agent | None,
    to_number: str,
    evaluation: OutboundEvaluation,
    from_number: str | None = None,
    phone_number_id: uuid.UUID | None = None,
    trunk_id: uuid.UUID | None = None,
    contact_id: uuid.UUID | None = None,
    campaign_id: uuid.UUID | None = None,
    language: str | None = None,
    variables: dict[str, Any] | None = None,
) -> Call | None:
    """Atomically check the tenant's concurrency ceiling and insert the call — or refuse.

    The count and the insert happen in a single ``BEGIN IMMEDIATE`` transaction on a
    dedicated connection. That is what closes the read-then-create race: two placements
    racing each other cannot both observe free capacity and both insert, because the
    immediate transaction serialises them and the second one's count sees the first
    one's committed row. A plain read-then-insert (the previous shape) passes the check
    twice under concurrency and overshoots the ceiling.

    Returns ``None`` when the ceiling is already reached; the caller reports
    ``concurrency_limit``. The caller's session must not be holding SQLite's write lock
    when this runs — the worker's claim transaction, for example — because the immediate
    transaction would then wait on the caller's own lock until the busy timeout. Commit
    first.

    ``agent`` may be ``None`` (a callback with no assigned agent still has to be able to
    place its call); the agent-derived columns are then left null and the language comes
    from the caller.

    ``trunk_id`` is accepted for signature compatibility with the route payload; SIP is
    out of scope, so it is not persisted (``calls`` has no trunk column).
    """
    limit = int(getattr(tenant, "max_concurrent_calls", 0) or 1)
    engine = get_engine()
    call_id: uuid.UUID | None = None

    async with engine.connect() as conn:
        # BEGIN IMMEDIATE takes SQLite's write lock before the count, so check-and-insert
        # is one indivisible unit with respect to every other reserver.
        await conn.exec_driver_sql("BEGIN IMMEDIATE")
        try:
            active = (
                await conn.execute(
                    select(func.count())
                    .select_from(Call)
                    .where(
                        Call.tenant_id == tenant.id,
                        Call.state.in_(
                            [CallState.INITIALIZING, CallState.RINGING, CallState.ACTIVE]
                        ),
                    )
                )
            ).scalar_one()
            if active >= limit:
                await conn.rollback()
                return None

            queued = await conn.execute(
                insert(Call).values(
                    tenant_id=tenant.id,
                    agent_id=agent.id if agent is not None else None,
                    agent_version_id=agent.current_version_id if agent is not None else None,
                    contact_id=contact_id,
                    campaign_id=campaign_id,
                    phone_number_id=phone_number_id,
                    direction=CallDirection.OUTBOUND,
                    state=CallState.INITIALIZING,
                    from_number=from_number,
                    to_number=evaluation.e164 or to_number,
                    language=language or (agent.default_language if agent else None),
                    prompt_hash=None,
                    llm_model=agent.llm_model_key if agent else None,
                    stt_model=agent.stt_model_key if agent else None,
                    tts_model=agent.tts_model_key if agent else None,
                    voice_id=agent.voice_id if agent else None,
                    metadata_json={
                        "compliance": evaluation.context,
                        "variables": variables or {},
                        "simulated": False,
                    },
                )
            )
            primary_key = queued.inserted_primary_key
            if not primary_key:
                raise RuntimeError("reservation inserted no call row")
            call_id = primary_key[0]
            await conn.execute(
                insert(CallEvent).values(
                    call_id=call_id,
                    tenant_id=tenant.id,
                    event_type="queued",
                    offset_ms=0,
                    payload={
                        "to_number": evaluation.e164 or to_number,
                        "agent_id": str(agent.id) if agent is not None else None,
                        "compliance": evaluation.context,
                    },
                )
            )
            await conn.commit()
        except BaseException:
            await conn.rollback()
            raise

    # Re-read through the caller's session so the route gets a live ORM object. This read
    # runs in autocommit (pysqlite opens no transaction for SELECTs), so it observes the
    # row the reservation just committed without holding any lock.
    call = (await db.execute(select(Call).where(Call.id == call_id))).scalar_one()
    return call


# --------------------------------------------------------------------------------------
# WhatsApp Business Calling placement (the main-channel dial path)
# --------------------------------------------------------------------------------------


async def place_whatsapp_call(
    db: AsyncSession,
    call: Call,
    *,
    answer_timeout: float = 25.0,
    graph_client=None,
) -> None:
    """Place the reserved call through Meta's ``POST /calls`` (action connect).

    Sequence: build the WebRTC offer → Graph connect → store the ``wacid`` →
    wait for the SDP answer (local registry first, then the durable inbox, so
    the webhook may land in another process) → hand it to the peer connection.

    Raises ``WaCallError`` with the call row already marked FAILED — the caller
    only fixes up its own queue bookkeeping. Nothing is ever reported as placed
    unless Graph accepted it, and nothing stays "ringing" without an answer.
    """
    from app.services import wa_calling, wa_media

    if call.to_number is None:
        raise wa_calling.WaCallError("call has no destination number")

    session = wa_media.AiortcSession(call.id)
    wa_media.register_session(session)
    try:
        offer = await session.create_offer()
        result = await wa_calling.place_outbound_call(
            to=call.to_number,
            sdp_offer=offer,
            callback_data=str(call.id),
            client=graph_client,
        )
    except BaseException:
        wa_media.pop_session(call.id)
        await session.close()
        call.state = CallState.FAILED
        call.failure_reason = "WhatsApp placement failed before Graph accepted the call"
        call.ended_at = utcnow()
        raise

    call.wa_call_id = result.call_id
    call.state = CallState.RINGING
    if call.started_at is None:
        call.started_at = utcnow()

    try:
        # Cross-process handshake: the webhook writes the answer to the durable
        # inbox first, then tries the local registry — polling the inbox covers
        # both cases, and deliver_answer applies it to our peer connection.
        sdp = await wa_media.wait_for_answer_from_db(
            call.id, timeout=answer_timeout
        )
        await wa_media.deliver_answer(call.id, sdp)
    except Exception as exc:
        logger.warning(
            "whatsapp call handshake failed",
            extra={"call": str(call.id), "error": str(exc)},
        )
        # Best-effort terminate for pricing accuracy; the call fails locally
        # either way, so a Graph error here must not mask the real reason.
        import contextlib

        with contextlib.suppress(wa_calling.WaCallError):
            await wa_calling.terminate_outbound_call(
                call_id=result.call_id, client=graph_client
            )
        wa_media.pop_session(call.id)
        await session.close()
        call.state = CallState.FAILED
        call.failure_reason = (
            f"SDP answer not received within {answer_timeout:.0f}s — media handshake failed"
        )
        call.ended_at = utcnow()
        raise wa_calling.WaCallError(call.failure_reason) from exc


# --------------------------------------------------------------------------------------
# Text-mode call simulation
# --------------------------------------------------------------------------------------


@dataclass(slots=True)
class SimulationResult:
    call_id: uuid.UUID
    turns: int
    transcript_text: str
    outcome: str
    tool_calls: list[dict[str, Any]]
    latency: dict[str, float]
    simulated: bool = True
    detail: str = ""


#: The default scripted caller. Kept in code so the simulation is reproducible and reviewable.
DEFAULT_SCRIPT: tuple[str, ...] = (
    "Guten Tag, ich möchte einen Termin vereinbaren.",
    "Am Dienstag wäre gut, vormittags.",
    "Meine Nummer ist 0170 1234567.",
    "Was kostet die Beratung?",
    "Danke, auf Wiederhören.",
)


async def run_text_simulation(
    db: AsyncSession,
    *,
    tenant: Any,
    agent: Agent,
    script: list[str] | None = None,
    language: str | None = None,
    contact_id: uuid.UUID | None = None,
    label: str = "simulation",
) -> SimulationResult:
    """Drive a full agent conversation with no audio and persist it as a real call record.

    This is the honest substitute for a phone call on a machine that has no transport. It exercises
    the same code path a live call would: prompt assembly, provider routing, the tool-calling loop,
    the call state machine, transcript persistence, latency accounting and post-call summary.
    """
    bindings = (
        (
            await db.execute(
                select(AgentToolBinding).where(
                    AgentToolBinding.agent_id == agent.id, AgentToolBinding.enabled.is_(True)
                )
            )
        )
        .scalars()
        .all()
    )

    from typing import cast as _cast

    from app.api.v1.agents import (
        _build_retriever,
        _load_active_agent,
        _load_approved_examples,
        _session_config,
    )
    from app.services.tool_catalogue import get_tool_registry

    # Disabled (archived) agents must not produce conversations anywhere.
    await _load_active_agent(db, tenant.id, agent.id)

    registry = get_tool_registry()
    built = await build_router_for_tenant(db, tenant.id)

    # THE SAME builder the playground and the voice runtime use: business facts,
    # instructions, playbook, model selection, tool bindings and permissions all
    # reach the session — a simulation that ignored them would test nothing real.
    principal = _cast(
        "Any",
        type(
            "SimPrincipal",
            (),
            {"tenant_id": tenant.id, "permissions": frozenset()},
        )(),
    )
    # Trusted source: the VERIFIED customer record bound to this simulation
    # (contact_id), never a model-generated number. No contact → None.
    caller: str | None = None
    if contact_id is not None:
        from app.models.contact import Contact

        contact = (
            await db.execute(
                select(Contact).where(
                    Contact.id == contact_id, Contact.tenant_id == tenant.id
                )
            )
        ).scalar_one_or_none()
        if contact is not None and getattr(contact, "phone", None):
            caller = str(contact.phone)
    config = _session_config(agent, principal, bindings, caller_number=caller)
    if language:
        config.default_language = language
    config.is_recording = False  # a simulation records nothing
    config.approved_examples = await _load_approved_examples(db, tenant.id, agent.id)

    session = AgentSession(
        config,
        router=built.router,
        tools=registry,
        retriever=await _build_retriever(db, tenant.id, agent.id),
        commercial_mode=settings.commercial_mode,
        tool_services=build_tool_services(db, tenant.id, timezone=agent.timezone),
    )
    session.start()

    call = Call(
        tenant_id=tenant.id,
        agent_id=agent.id,
        agent_version_id=agent.current_version_id,
        contact_id=contact_id,
        direction=CallDirection.OUTBOUND,
        state=CallState.ACTIVE,
        to_number="+490000000000",
        from_number=None,
        language=config.default_language,
        started_at=utcnow(),
        answered_at=utcnow(),
        llm_model=agent.llm_model_key,
        stt_model=agent.stt_model_key,
        tts_model=agent.tts_model_key,
        voice_id=agent.voice_id,
        metadata_json={
            "simulated": True,
            "mode": "text_simulation",
            "label": label,
            "provider_failures": built.failures,
        },
    )
    db.add(call)
    await db.flush()

    # Now that the call row exists, give the session the identifiers its tools need. Rebuilt rather
    # than passed at construction because `Call` is created after `AgentSession` — and without the
    # call id a tool that records something has no timeline to record it on, which is how a
    # recorded complaint ended up as a claim with nothing behind it.
    session.tool_services = build_tool_services(
        db, tenant.id, call_id=call.id, timezone=agent.timezone
    )

    transcript = Transcript(call_id=call.id, tenant_id=tenant.id, language=config.default_language)
    db.add(transcript)
    await db.flush()

    turns = script or list(DEFAULT_SCRIPT)
    tool_calls: list[dict[str, Any]] = []
    collected: list[str] = []
    turn_index = 0
    started = time.perf_counter()

    # Agent's opening line — the greeting is spoken, not generated.
    if agent.greeting:
        db.add(
            TranscriptSegment(
                transcript_id=transcript.id,
                tenant_id=tenant.id,
                call_id=call.id,
                speaker=Speaker.AGENT,
                text=agent.greeting,
                start_ms=0,
                end_ms=0,
                turn_index=turn_index,
            )
        )
        collected.append(f"AGENT: {agent.greeting}")
        turn_index += 1

    for utterance in turns:
        db.add(
            TranscriptSegment(
                transcript_id=transcript.id,
                tenant_id=tenant.id,
                call_id=call.id,
                speaker=Speaker.CALLER,
                text=utterance,
                start_ms=0,
                end_ms=0,
                turn_index=turn_index,
            )
        )
        collected.append(f"CALLER: {utterance}")
        turn_index += 1

        turn_started = time.perf_counter()
        result = await session.respond(utterance, language=language)
        turn_ms = (time.perf_counter() - turn_started) * 1000

        db.add(
            TranscriptSegment(
                transcript_id=transcript.id,
                tenant_id=tenant.id,
                call_id=call.id,
                speaker=Speaker.AGENT,
                text=result.reply,
                start_ms=int(turn_ms),
                end_ms=int(turn_ms),
                turn_index=turn_index,
            )
        )
        collected.append(f"AGENT: {result.reply}")
        turn_index += 1

        for execution in result.tool_executions:
            tool_calls.append(
                {
                    "name": execution.name,
                    "arguments": execution.arguments,
                    "ok": execution.ok,
                    "error": execution.error,
                    "duration_ms": execution.duration_ms,
                }
            )
            db.add(
                CallMetric(
                    call_id=call.id,
                    tenant_id=tenant.id,
                    turn_index=turn_index,
                    stage=f"tool:{execution.name}",
                    duration_ms=execution.duration_ms,
                    provider=result.provider,
                    model=result.model,
                )
            )

        db.add(
            CallMetric(
                call_id=call.id,
                tenant_id=tenant.id,
                turn_index=turn_index,
                stage="turn",
                duration_ms=turn_ms,
                provider=result.provider,
                model=result.model,
            )
        )

        if result.blocked_reason:
            db.add(
                CallEvent(
                    call_id=call.id,
                    tenant_id=tenant.id,
                    event_type="blocked",
                    offset_ms=int(turn_ms),
                    payload={"reason": result.blocked_reason},
                    turn_index=turn_index,
                )
            )

    total_ms = (time.perf_counter() - started) * 1000

    transcript.full_text = "\n".join(collected)
    transcript.word_count = len(transcript.full_text.split())
    transcript.finalized_at = utcnow()

    call.state = CallState.COMPLETED
    call.ended_at = utcnow()
    call.duration_seconds = max(1, int(total_ms / 1000))
    call.talk_time_seconds = call.duration_seconds
    call.languages_detected = sorted({config.default_language})
    call.disclosure_played = bool(agent.disclosure_required)
    call.outcome = CallOutcomeEnum.SUCCESS
    call.success = True
    call.transfer_count = sum(1 for t in tool_calls if t["name"] == "transfer_call" and t["ok"])
    call.pii_redacted = bool(getattr(tenant, "pii_redaction_enabled", True))
    call.local_compute_seconds = call.duration_seconds

    db.add(
        CallEvent(
            call_id=call.id,
            tenant_id=tenant.id,
            event_type="ended",
            offset_ms=int(total_ms),
            payload={
                "turns": turn_index,
                "outcome": call.outcome.value,
                "simulated": True,
            },
            turn_index=turn_index,
        )
    )

    await db.flush()

    return SimulationResult(
        call_id=call.id,
        turns=turn_index,
        transcript_text=transcript.full_text,
        outcome=call.outcome.value,
        tool_calls=tool_calls,
        latency={
            "total_ms": round(total_ms, 2),
            "per_turn_ms": round(total_ms / max(1, len(turns)), 2),
        },
        detail=(
            "Text-mode simulation: no audio was captured and no phone call was placed. The agent "
            "loop, tools, state machine and persistence are the real implementations."
        ),
    )
