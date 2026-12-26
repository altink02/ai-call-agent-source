"""Call history, live calls, transcripts, latency reporting, outbound dialling and the simulator.

The outbound endpoint is the most security-sensitive route in the application: it is the point at
which an automated system can place a real telephone call to a real person. Every dial therefore
passes through the compliance engine *before* a ``Call`` row is created, and a refusal is recorded
in the audit log with the reason (spec §2, §35, §36, §53).
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Request, status
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from app.api.deps import DbSession, PaginationParams, TenantPrincipal
from app.core.errors import Conflict, Forbidden, NotFound
from app.core.logging import get_logger
from app.db.types import utcnow
from app.models.agent import Agent, AgentStatus
from app.models.audit import AuditAction
from app.models.call import (
    Call,
    CallDirection,
    CallEvent,
    CallMetric,
    CallOutcomeEnum,
    CallQualityScore,
    CallState,
    ToolInvocation,
    Transcript,
)
from app.schemas.call import (
    CallDetail,
    CallEventPublic,
    CallMetricPublic,
    CallPublic,
    CallQualityPublic,
    CallSummaryPublic,
    LatencyPercentiles,
    LatencyReport,
    LiveCallInfo,
    OutboundCallRequest,
    OutboundCallResponse,
    ToolInvocationPublic,
    TranscriptPublic,
    WebRtcTokenRequest,
    WebRtcTokenResponse,
)
from app.schemas.common import Message, Page
from app.services import audit, call_service, webrtc
from app.services.phone import normalize as normalize_phone

router = APIRouter(prefix="/calls", tags=["calls"])
logger = get_logger(__name__)


async def _load_call(db: DbSession, tenant_id: uuid.UUID, call_id: uuid.UUID) -> Call:
    call = (
        await db.execute(select(Call).where(Call.id == call_id, Call.tenant_id == tenant_id))
    ).scalar_one_or_none()
    if call is None:
        raise NotFound("call not found")
    return call


# --------------------------------------------------------------------------------------
# History
# --------------------------------------------------------------------------------------


@router.get("", response_model=Page[CallPublic])
async def list_calls(
    principal: TenantPrincipal,
    db: DbSession,
    pagination: PaginationParams,
    state: CallState | None = Query(default=None),
    direction: CallDirection | None = Query(default=None),
    outcome: CallOutcomeEnum | None = Query(default=None),
    agent_id: uuid.UUID | None = Query(default=None),
    campaign_id: uuid.UUID | None = Query(default=None),
    language: str | None = Query(default=None, max_length=8),
    search: str | None = Query(default=None, max_length=60),
) -> Page[CallPublic]:
    if not principal.can("call:read"):
        raise Forbidden("missing permission call:read")

    conditions = [Call.tenant_id == principal.tenant_id]
    if state is not None:
        conditions.append(Call.state == state)
    if direction is not None:
        conditions.append(Call.direction == direction)
    if outcome is not None:
        conditions.append(Call.outcome == outcome)
    if agent_id is not None:
        conditions.append(Call.agent_id == agent_id)
    if campaign_id is not None:
        conditions.append(Call.campaign_id == campaign_id)
    if language:
        conditions.append(Call.language == language)
    if search:
        conditions.append(Call.to_number.ilike(f"%{search}%"))

    total = (
        await db.execute(select(func.count()).select_from(Call).where(*conditions))
    ).scalar_one()
    rows = (
        (
            await db.execute(
                select(Call)
                .where(*conditions)
                .order_by(Call.created_at.desc())
                .limit(pagination.limit)
                .offset(pagination.offset)
            )
        )
        .scalars()
        .all()
    )

    return Page[CallPublic](
        items=[CallPublic.model_validate(row) for row in rows],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.get("/live", response_model=list[LiveCallInfo])
async def list_live_calls(principal: TenantPrincipal, db: DbSession) -> list[LiveCallInfo]:
    """Calls currently in progress — powers the wallboard."""
    if not principal.can("call:read"):
        raise Forbidden("missing permission call:read")

    rows = (
        (
            await db.execute(
                select(Call)
                .where(
                    Call.tenant_id == principal.tenant_id,
                    Call.state.in_([CallState.ACTIVE, CallState.RINGING, CallState.INITIALIZING]),
                )
                .order_by(Call.started_at.desc())
            )
        )
        .scalars()
        .all()
    )

    now = utcnow()
    result: list[LiveCallInfo] = []
    for call in rows:
        started = call.started_at or call.created_at
        result.append(
            LiveCallInfo(
                call_id=call.id,
                state=call.state.value,
                direction=call.direction.value,
                from_number=call.from_number,
                to_number=call.to_number,
                language=call.language,
                started_at=started,
                duration_seconds=int((now - started).total_seconds()) if started else 0,
                livekit_room=call.livekit_room,
                last_turn_index=int((call.metadata_json or {}).get("turn_index", 0)),
            )
        )
    return result


@router.get("/webrtc-status")
async def webrtc_status(principal: TenantPrincipal) -> dict:
    """Whether the browser test console can actually connect."""
    status = await webrtc.probe_transport()
    return {
        "livekit_configured": status.livekit_configured,
        "livekit_reachable": status.livekit_reachable,
        "livekit_detail": status.livekit_detail,
        "sip_configured": status.sip_configured,
        "can_connect": status.can_do_webrtc,
        "degraded_reasons": status.reasons,
    }


@router.get("/{call_id}", response_model=CallDetail)
async def get_call(call_id: uuid.UUID, principal: TenantPrincipal, db: DbSession) -> CallDetail:
    if not principal.can("call:read"):
        raise Forbidden("missing permission call:read")

    call = (
        await db.execute(
            select(Call)
            .where(Call.id == call_id, Call.tenant_id == principal.tenant_id)
            .options(
                selectinload(Call.transcript).selectinload(Transcript.segments),
                selectinload(Call.summary),
                selectinload(Call.metrics),
            )
        )
    ).scalar_one_or_none()
    if call is None:
        raise NotFound("call not found")

    detail = CallDetail.model_validate(call)
    if call.transcript is not None:
        detail.transcript = TranscriptPublic.model_validate(call.transcript)
    if call.summary is not None:
        detail.summary = CallSummaryPublic.model_validate(call.summary)
    detail.metrics = [CallMetricPublic.model_validate(m) for m in call.metrics]

    quality = (
        await db.execute(select(CallQualityScore).where(CallQualityScore.call_id == call_id))
    ).scalar_one_or_none()
    if quality is not None:
        detail.quality = CallQualityPublic.model_validate(quality)

    invocations = (
        (
            await db.execute(
                select(ToolInvocation)
                .where(ToolInvocation.call_id == call_id)
                .order_by(ToolInvocation.created_at)
            )
        )
        .scalars()
        .all()
    )
    detail.tool_invocations = [ToolInvocationPublic.model_validate(i) for i in invocations]
    return detail


@router.get("/{call_id}/events", response_model=list[CallEventPublic])
async def get_call_events(
    call_id: uuid.UUID, principal: TenantPrincipal, db: DbSession
) -> list[CallEventPublic]:
    """The call's event timeline — useful for diagnosing a bad conversation."""
    if not principal.can("call:read"):
        raise Forbidden("missing permission call:read")
    await _load_call(db, principal.tenant_id, call_id)

    rows = (
        (
            await db.execute(
                select(CallEvent)
                .where(CallEvent.call_id == call_id)
                .order_by(CallEvent.offset_ms, CallEvent.created_at)
            )
        )
        .scalars()
        .all()
    )
    return [CallEventPublic.model_validate(row) for row in rows]


@router.get("/{call_id}/transcript", response_model=TranscriptPublic)
async def get_transcript(
    call_id: uuid.UUID, principal: TenantPrincipal, db: DbSession
) -> TranscriptPublic:
    if not principal.can("call:read"):
        raise Forbidden("missing permission call:read")
    await _load_call(db, principal.tenant_id, call_id)

    transcript = (
        await db.execute(
            select(Transcript)
            .where(Transcript.call_id == call_id)
            .options(selectinload(Transcript.segments))
        )
    ).scalar_one_or_none()
    if transcript is None:
        raise NotFound("this call has no transcript")
    return TranscriptPublic.model_validate(transcript)


@router.delete("/{call_id}/audio", response_model=Message)
async def delete_call_audio(
    call_id: uuid.UUID, principal: TenantPrincipal, db: DbSession, request: Request
) -> Message:
    """Erase stored audio while keeping the transcript — the usual DSAR response (spec §37)."""
    if not principal.can("call:write"):
        raise Forbidden("missing permission call:write")
    call = await _load_call(db, principal.tenant_id, call_id)

    from app.models.call import CallAudio

    recordings = (
        (await db.execute(select(CallAudio).where(CallAudio.call_id == call_id))).scalars().all()
    )

    deleted = 0
    storage_key = None
    if recordings:
        from provider_sdk import ProviderKind

        from app.services.provider_manager import build_router_for_tenant

        built = await build_router_for_tenant(db, principal.tenant_id)
        chain = built.router.chain(ProviderKind.STORAGE)
        store = chain[0] if chain else None

        for audio in recordings:
            if store is not None:
                try:
                    await store.delete(audio.storage_key)
                except Exception as exc:
                    logger.warning(
                        "audio delete failed",
                        extra={
                            "call_id": str(call_id),
                            "key": audio.storage_key,
                            "error": str(exc),
                        },
                    )
                    continue
            audio.deleted_at = utcnow()
            deleted += 1
            storage_key = audio.storage_key

    await audit.record(
        db,
        action=AuditAction.DELETE,
        resource_type="call_audio",
        resource_id=call.id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        description=f"deleted {deleted} audio object(s) for call {call_id}",
        changes={"deleted": deleted, "last_key": storage_key},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return Message(message=f"deleted {deleted} recording(s); transcript retained")


# --------------------------------------------------------------------------------------
# Latency
# --------------------------------------------------------------------------------------


def _percentiles(values: list[float]) -> dict[str, float]:
    if not values:
        return {"p50": 0.0, "p90": 0.0, "p95": 0.0, "p99": 0.0, "mean": 0.0, "max": 0.0}
    ordered = sorted(values)

    def pick(p: float) -> float:
        # Nearest-rank: with a handful of samples an interpolated percentile would be a fiction.
        index = max(0, min(len(ordered) - 1, round(p / 100 * len(ordered) + 0.5) - 1))
        return ordered[index]

    return {
        "p50": round(pick(50), 2),
        "p90": round(pick(90), 2),
        "p95": round(pick(95), 2),
        "p99": round(pick(99), 2),
        "mean": round(sum(ordered) / len(ordered), 2),
        "max": round(ordered[-1], 2),
    }


@router.get("/metrics/latency", response_model=LatencyReport)
async def latency_report(
    principal: TenantPrincipal,
    db: DbSession,
    call_id: uuid.UUID | None = Query(default=None),
    window_hours: Annotated[int, Query(ge=1, le=720)] = 24,
) -> LatencyReport:
    """Stage-by-stage latency with p50/p90/p95/p99 as required by spec §14.

    When no metric rows exist the report says so in ``notes`` rather than returning zeroes that
    could be mistaken for excellent performance.
    """
    if not principal.can("analytics:read"):
        raise Forbidden("missing permission analytics:read")

    from datetime import timedelta

    since = utcnow() - timedelta(hours=window_hours)
    conditions = [CallMetric.tenant_id == principal.tenant_id, CallMetric.created_at >= since]
    if call_id is not None:
        conditions.append(CallMetric.call_id == call_id)

    rows = (await db.execute(select(CallMetric).where(*conditions))).scalars().all()

    by_stage: dict[str, list[float]] = {}
    for row in rows:
        by_stage.setdefault(row.stage, []).append(float(row.duration_ms))

    stages = [
        LatencyPercentiles(stage=stage, samples=len(values), **_percentiles(values))
        for stage, values in sorted(by_stage.items())
    ]

    turn_values = by_stage.get("turn", [])
    e2e = (
        LatencyPercentiles(
            stage="end_to_end_turn", samples=len(turn_values), **_percentiles(turn_values)
        )
        if turn_values
        else None
    )

    notes: list[str] = []
    if not rows:
        notes.append(
            "No metric rows in this window. Latency figures appear once calls (or call "
            "simulations) have run — this is an absence of data, not a measurement of zero."
        )
    if e2e is not None:
        if e2e.p95 > 1500:
            notes.append(
                f"p95 end-to-end turn latency is {e2e.p95:.0f} ms, above the 1500 ms conversational "
                "comfort threshold. Check whether an external LLM provider is in the path."
            )
        else:
            notes.append(
                f"p95 end-to-end turn latency is {e2e.p95:.0f} ms, within the conversational budget."
            )

    return LatencyReport(
        call_id=call_id,
        window_hours=window_hours,
        samples=len(rows),
        stages=stages,
        end_to_end=e2e,
        notes=notes,
    )


# --------------------------------------------------------------------------------------
# Outbound dialling
# --------------------------------------------------------------------------------------


@router.post("/outbound", response_model=OutboundCallResponse, status_code=status.HTTP_202_ACCEPTED)
async def start_outbound_call(
    payload: OutboundCallRequest,
    principal: TenantPrincipal,
    db: DbSession,
    request: Request,
) -> OutboundCallResponse:
    """Place a real outbound call.

    Order of operations, and it matters:

    1. Resolve the agent (must be published — a draft agent must never dial).
    2. Normalise the number and run every compliance check.
    3. Check that a transport actually exists.
    4. Only then create the call.
    """
    if not principal.can("call:write"):
        raise Forbidden("missing permission call:write")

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
    if agent.status is not AgentStatus.PUBLISHED:
        raise Conflict(f"agent '{agent.name}' is {agent.status.value}; publish it before dialling")

    evaluation = await call_service.evaluate_outbound(
        db,
        tenant=principal.tenant,
        agent=agent,
        raw_phone=payload.to_number,
        contact_id=payload.contact_id,
        is_marketing=False,
    )

    if not evaluation.allowed:
        await audit.record(
            db,
            action=AuditAction.UPDATE,
            resource_type="call",
            resource_id=None,
            tenant_id=principal.tenant_id,
            actor_user_id=principal.user_id,
            description=f"outbound call refused: {evaluation.decision.detail}",
            changes={"to_number": payload.to_number, "reason": evaluation.decision.reason.value},
            success=False,
            ip_address=request.client.host if request.client else None,
        )
        await db.commit()
        return OutboundCallResponse(
            accepted=False,
            state="refused",
            detail=evaluation.decision.detail,
            blocked_reason=evaluation.decision.reason.value,
            compliance=evaluation.context,
        )

    ready, transport_detail = await call_service.transport_ready()
    if not ready:
        await audit.record(
            db,
            action=AuditAction.UPDATE,
            resource_type="call",
            resource_id=None,
            tenant_id=principal.tenant_id,
            actor_user_id=principal.user_id,
            description=f"outbound call not placed: {transport_detail}",
            changes={"to_number": evaluation.e164, "transport": "unavailable"},
            success=False,
            ip_address=request.client.host if request.client else None,
        )
        await db.commit()
        return OutboundCallResponse(
            accepted=False,
            state="no_transport",
            detail=transport_detail,
            blocked_reason="transport_unavailable",
            compliance=evaluation.context,
            simulated=False,
        )

    # WhatsApp's platform permission (Meta 138006) is verified per contact right
    # before dialling — a manual dial cannot bypass it any more than a campaign.
    perm_ok, perm_detail = await call_service.wa_permission_gate(
        db, principal.tenant_id, payload.contact_id
    )
    if not perm_ok:
        await audit.record(
            db,
            action=AuditAction.UPDATE,
            resource_type="call",
            resource_id=None,
            tenant_id=principal.tenant_id,
            actor_user_id=principal.user_id,
            description=f"outbound call not placed: {perm_detail}",
            changes={"to_number": evaluation.e164, "blocked_reason": "wa_call_permission"},
            success=False,
            ip_address=request.client.host if request.client else None,
        )
        await db.commit()
        return OutboundCallResponse(
            accepted=False,
            state="no_permission",
            detail=perm_detail,
            blocked_reason="wa_call_permission",
            compliance=evaluation.context,
            simulated=False,
        )

    from app.models.telephony import PhoneNumber

    from_number = None
    if payload.phone_number_id is not None:
        number_row = (
            await db.execute(
                select(PhoneNumber).where(
                    PhoneNumber.id == payload.phone_number_id,
                    PhoneNumber.tenant_id == principal.tenant_id,
                )
            )
        ).scalar_one_or_none()
        if number_row is None:
            raise NotFound("phone number not found")
        from_number = number_row.number

    call = await call_service.reserve_outbound_call(
        db,
        tenant=principal.tenant,
        agent=agent,
        to_number=payload.to_number,
        evaluation=evaluation,
        from_number=from_number,
        phone_number_id=payload.phone_number_id,
        trunk_id=payload.trunk_id,
        contact_id=payload.contact_id,
        language=payload.language,
        variables=payload.variables,
    )
    if call is None:
        # The ceiling check inside the reservation is authoritative: the compliance engine's
        # earlier count was a snapshot, and between it and here another placement may have
        # taken the last slot. Refuse honestly rather than overshoot.
        detail = (
            f"the tenant is already at its concurrent-call ceiling "
            f"({principal.tenant.max_concurrent_calls} active)"
        )
        await audit.record(
            db,
            action=AuditAction.UPDATE,
            resource_type="call",
            resource_id=None,
            tenant_id=principal.tenant_id,
            actor_user_id=principal.user_id,
            description=f"outbound call refused: {detail}",
            changes={"to_number": evaluation.e164, "blocked_reason": "concurrency_limit"},
            success=False,
            ip_address=request.client.host if request.client else None,
        )
        await db.commit()
        return OutboundCallResponse(
            accepted=False,
            state="at_capacity",
            detail=detail,
            blocked_reason="concurrency_limit",
            compliance=evaluation.context,
            simulated=False,
        )

    # On the WhatsApp main channel the call is placed *now*: media offer →
    # Graph connect → wait for the SDP answer. Anything else queues for the
    # voice worker as before.
    if await call_service.active_transport_kind() == "whatsapp":
        from app.services import wa_calling

        try:
            await call_service.place_whatsapp_call(db, call)
        except wa_calling.WaCallError as exc:
            await audit.record(
                db,
                action=AuditAction.UPDATE,
                resource_type="call",
                resource_id=call.id,
                tenant_id=principal.tenant_id,
                actor_user_id=principal.user_id,
                description=f"whatsapp placement failed: {exc}",
                changes={"to_number": evaluation.e164, "reason": str(exc)},
                success=False,
                ip_address=request.client.host if request.client else None,
            )
            await db.commit()
            return OutboundCallResponse(
                call_id=call.id,
                accepted=False,
                state="placement_failed",
                detail=str(exc),
                blocked_reason=(f"meta_{exc.code}" if exc.code else "placement_failed"),
                compliance=evaluation.context,
                simulated=False,
            )
        await audit.record(
            db,
            action=AuditAction.CREATE,
            resource_type="call",
            resource_id=call.id,
            tenant_id=principal.tenant_id,
            actor_user_id=principal.user_id,
            description=(
                f"whatsapp call placed to {call.to_number} using agent '{agent.name}' "
                f"(wacid {call.wa_call_id})"
            ),
            changes={"compliance": evaluation.context},
            ip_address=request.client.host if request.client else None,
        )
        await db.commit()
        return OutboundCallResponse(
            call_id=call.id,
            accepted=True,
            state=call.state.value,
            detail=(
                "WhatsApp call placed: Graph accepted the offer and the media handshake "
                "completed. Status webhooks (RINGING/ACCEPTED/terminate) drive the rest."
            ),
            compliance=evaluation.context,
            simulated=False,
        )

    await audit.record(
        db,
        action=AuditAction.CREATE,
        resource_type="call",
        resource_id=call.id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        description=f"outbound call queued to {call.to_number} using agent '{agent.name}'",
        changes={"compliance": evaluation.context},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()

    return OutboundCallResponse(
        call_id=call.id,
        accepted=True,
        state=call.state.value,
        detail=(
            "Call queued. The voice worker will pick it up; without a running worker the call "
            " will remain queued and eventually be marked failed."
        ),
        compliance=evaluation.context,
        simulated=False,
    )


@router.post("/simulate", response_model=dict)
async def simulate_call(
    principal: TenantPrincipal,
    db: DbSession,
    agent_id: uuid.UUID = Query(...),
    script: Annotated[list[str] | None, Query()] = None,
    language: str | None = Query(default=None, max_length=8),
) -> dict:
    """Run a full agent conversation with no audio and persist it as a call record.

    This exists because a machine with no GPU, no LiveKit and no SIP trunk must still be able to
    prove that the agent loop, tool execution, transcript persistence, compliance and analytics all
    work. Everything except the audio transport is the real implementation, and every row written
    is stamped ``simulated: true``.
    """
    if not principal.can("call:write"):
        raise Forbidden("missing permission call:write")

    agent = (
        await db.execute(
            select(Agent).where(
                Agent.id == agent_id,
                Agent.tenant_id == principal.tenant_id,
                Agent.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if agent is None:
        raise NotFound("agent not found")

    result = await call_service.run_text_simulation(
        db,
        tenant=principal.tenant,
        agent=agent,
        script=list(script) if script else None,
        language=language,
    )
    await audit.record(
        db,
        action=AuditAction.CREATE,
        resource_type="call",
        resource_id=result.call_id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        description=f"ran text-mode call simulation with agent '{agent.name}'",
        changes={"turns": result.turns, "outcome": result.outcome},
    )
    await db.commit()

    return {
        "call_id": str(result.call_id),
        "turns": result.turns,
        "outcome": result.outcome,
        "transcript": result.transcript_text,
        "tool_calls": result.tool_calls,
        "latency": result.latency,
        "simulated": True,
        "detail": result.detail,
    }


# --------------------------------------------------------------------------------------
# Browser test calls
# --------------------------------------------------------------------------------------


@router.post("/webrtc-token", response_model=WebRtcTokenResponse)
async def webrtc_token(
    payload: WebRtcTokenRequest, principal: TenantPrincipal, db: DbSession
) -> WebRtcTokenResponse:
    """Mint a LiveKit join token for the in-dashboard test console (spec §68).

    The token is always structurally valid so the browser flow can be built and debugged, but when
    LiveKit is not configured the response is flagged ``simulated`` with an explanation — it will
    not connect, and the UI must say so rather than showing a spinner forever.
    """
    if not principal.can("call:read"):
        raise Forbidden("missing permission call:read")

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

    call_id = uuid.uuid4()
    room = payload.room_name or webrtc.room_name_for_call(call_id, prefix=f"agent-{agent.id}")
    identity = f"{payload.participant_name}-{uuid.uuid4().hex[:6]}"

    bundle = webrtc.mint_token(
        room_name=room,
        identity=identity,
        name=payload.participant_name,
        metadata={
            "agent_id": str(agent.id),
            "tenant_id": str(principal.tenant_id),
            "language": payload.language or agent.default_language,
        },
    )
    return WebRtcTokenResponse(
        url=bundle.url,
        token=bundle.token,
        room_name=bundle.room_name,
        identity=bundle.identity,
        expires_in=bundle.expires_in,
        simulated=bundle.simulated,
        detail=bundle.detail,
    )


# --------------------------------------------------------------------------------------
# Phone helpers exposed to the UI
# --------------------------------------------------------------------------------------


@router.get("/phone/normalize")
async def normalize_endpoint(
    principal: TenantPrincipal,
    phone: Annotated[str, Query(min_length=3, max_length=40)],
    region: Annotated[str, Query(min_length=2, max_length=2)] = "DE",
) -> dict:
    """Normalise a number so the UI can show the E.164 form before a call is attempted."""
    result = normalize_phone(phone, default_region=region.upper())
    return {
        "input": result.input,
        "e164": result.e164,
        "valid": result.valid,
        "region": result.region,
        "national": result.national,
        "detail": result.detail,
        "precision": result.precision,
    }
