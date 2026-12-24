"""System, health, capability, dashboard, audit, tenant and user administration (spec §14, §22, §44, §75).

Every endpoint here answers a question the dashboard must ask before it renders: *can this
instance actually do the thing I am about to offer the user?* Where the answer is no, the
response says so explicitly rather than failing later inside a call.
"""

from __future__ import annotations

import dataclasses
import os
import uuid
from datetime import timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request, status
from provider_sdk import ProviderKind
from sqlalchemy import func, select

from app.api.deps import (
    CurrentUser,
    DbSession,
    PaginationParams,
    SuperadminPrincipal,
    TenantPrincipal,
)
from app.core.config import settings
from app.core.errors import Conflict, Forbidden, NotFound
from app.core.hardware import detect_hardware, summary_line
from app.core.licensing import as_str_list, audit_report
from app.core.logging import get_logger
from app.core.security import hash_token, random_token
from app.db.session import check_database, verify_schema
from app.db.types import utcnow
from app.models.agent import Agent, AgentStatus
from app.models.audit import AuditAction, AuditLog, SystemEvent, SystemEventLevel
from app.models.call import Call, CallDirection, CallOutcomeEnum, CallState, ToolInvocation
from app.models.tenant import (
    ROLE_PERMISSIONS,
    FeatureFlag,
    Plan,
    Role,
    Tenant,
    TenantMembership,
    TenantStatus,
)
from app.models.user import InviteStatus, TenantInvite, User
from app.schemas.common import HealthComponent, HealthResponse, Message, Page
from app.schemas.system import (
    AnalyticsResponse,
    AuditLogPublic,
    CapabilitiesResponse,
    ChannelReadiness,
    DashboardSummary,
    HardwareResponse,
    TenantCreatedResponse,
    TenantCreateRequest,
    TenantPublic,
    TimeseriesPoint,
)
from app.services import audit
from app.services.provider_manager import build_router_for_tenant, license_summary

router = APIRouter(prefix="/system", tags=["system"])
logger = get_logger(__name__)

VERSION = "0.1.0"


# --------------------------------------------------------------------------------------
# Health and capability — deliberately unauthenticated so monitoring can reach them
# --------------------------------------------------------------------------------------


@router.get("/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    """Liveness plus honest component status.

    Returns ``degraded`` rather than ``down`` when optional subsystems are missing: a machine
    with no GPU and no LiveKit is still a working platform, just a limited one (ADR-011).
    """
    components: list[HealthComponent] = []
    degraded: list[str] = []

    db_ok, db_detail = await check_database()
    components.append(HealthComponent(name="database", ok=db_ok, detail=db_detail))
    if not db_ok:
        degraded.append(f"database: {db_detail}")

    # Schema drift is the failure mode that hurts most and shows up latest: the dev-lite profile
    # builds its schema with create_all, so a missing migration is invisible locally and only
    # bites on a migrated production database. Surface it here instead.
    schema_ok, schema_detail = await verify_schema()
    components.append(HealthComponent(name="schema", ok=schema_ok, detail=schema_detail))
    if not schema_ok:
        degraded.append(f"schema: {schema_detail}")

    registry_ok = True
    registry_detail = ""
    try:
        from app.services.tool_catalogue import get_tool_registry

        stats = get_tool_registry().stats()
        registry_detail = f"{stats['total']} tools declared, {stats['implemented']} implemented"
    except Exception as exc:
        registry_ok = False
        registry_detail = str(exc)
    components.append(HealthComponent(name="tool_registry", ok=registry_ok, detail=registry_detail))
    if not registry_ok:
        degraded.append(f"tool_registry: {registry_detail}")

    components.append(
        HealthComponent(
            name="livekit",
            ok=settings.livekit_enabled,
            detail="configured"
            if settings.livekit_enabled
            else "not configured (WebRTC/SIP disabled)",
        )
    )
    if not settings.livekit_enabled:
        degraded.append("livekit: not configured — real-time voice transport is unavailable")

    components.append(
        HealthComponent(
            name="sip",
            ok=settings.sip_enabled,
            detail="configured" if settings.sip_enabled else "not configured (PSTN disabled)",
        )
    )
    if not settings.sip_enabled:
        degraded.append("sip: not configured — inbound/outbound PSTN calls are unavailable")

    if settings.commercial_mode and not settings.development_mode:
        licence = audit_report(commercial_mode=True)
        # `audit_report` returns `dict[str, object]`, so narrow before use rather than assuming
        # the shape. This previously read a key that did not exist, which made the component
        # report `ok=True, detail="clean"` unconditionally.
        warnings = as_str_list(licence.get("warnings"))
        components.append(
            HealthComponent(
                name="licence_gate",
                ok=not warnings,
                detail=f"{len(warnings)} warning(s)" if warnings else "clean",
            )
        )
        degraded.extend(warnings)

    overall = "ok" if not degraded else "degraded"
    return HealthResponse(
        status=overall,
        version=VERSION,
        environment=settings.environment,
        profile=settings.deploy_profile,
        components=components,
        degraded_reasons=degraded,
    )


@router.get("/hardware", response_model=HardwareResponse)
async def hardware(principal: CurrentUser) -> HardwareResponse:
    """Full hardware picture and what it implies for model choice (spec §4).

    Authenticated. An unauthenticated caller could otherwise read the CPU model, RAM, disk
    free space and GPU of the host — useful reconnaissance for anybody choosing what to attack,
    and of no use to a load balancer. ``/health`` and ``/version`` remain public because those are
    the endpoints monitoring actually polls.
    """
    report = detect_hardware()
    return HardwareResponse(
        os_name=report.os_name,
        os_version=report.os_version,
        arch=report.arch,
        cpu_name=report.cpu_name,
        cpu_cores=report.cpu_cores,
        cpu_threads=report.cpu_threads,
        cpu_cores_exact=report.cpu_cores_exact,
        ram_total_gb=report.ram_total_gb,
        ram_available_gb=report.ram_available_gb,
        disk_free_gb=report.disk_free_gb,
        disk_total_gb=report.disk_total_gb,
        profile=report.profile.value,
        warnings=report.warnings,
        recommended_concurrent_calls=report.recommended_concurrent_calls,
        # GpuInfo is a slots dataclass, so it has no __dict__; asdict is the correct accessor.
        gpus=[dataclasses.asdict(g) for g in report.gpus],
        summary=summary_line(),
        degraded_reasons=report.warnings,
    )


def _whatsapp_readiness() -> ChannelReadiness:
    from app.services import wa_calling

    ok, detail = wa_calling.account_readiness()
    return ChannelReadiness(
        ready=ok,
        detail=(
            "WhatsApp Business Calling account prerequisites configured" if ok else detail
        ),
    )


@router.get("/capabilities", response_model=CapabilitiesResponse)
async def capabilities(principal: TenantPrincipal, db: DbSession) -> CapabilitiesResponse:
    """What is switched on right now, so the UI can disable what cannot work."""
    report = detect_hardware()
    built = await build_router_for_tenant(db, principal.tenant_id)

    providers: dict[str, list[str]] = {}
    for provider in built.router.all_providers():
        info = provider.info()
        providers.setdefault(info.kind.value, []).append(info.name)

    external_kinds = {ProviderKind.LLM, ProviderKind.STT, ProviderKind.TTS}
    external_configured = any(
        provider.info().kind in external_kinds and not provider.info().is_local
        for provider in built.router.all_providers()
    )

    installed = [
        provider.info().name
        for provider in built.router.all_providers()
        if provider.info().is_local and not provider.info().simulated
    ]

    features = {
        "text_agent_console": True,
        "knowledge_search": True,
        "outbound_pstn_calls": settings.sip_enabled,
        "inbound_pstn_calls": settings.sip_enabled,
        "webrtc_browser_calls": settings.livekit_enabled,
        "call_recording": settings.default_recording_enabled,
        "voice_cloning": False,  # requires an explicit consent record and a cloned-voice provider
        "local_llm_inference": report.profile.value != "cpu-only",
        "gpu_acceleration": any(g.usable_for_inference for g in report.gpus),
        "campaigns": True,
        "webhooks": True,
        "evaluations": True,
    }

    reasons = list(report.warnings)
    if not settings.livekit_enabled:
        reasons.append("LiveKit is not configured: browser and SIP audio are unavailable")
    if not settings.sip_enabled:
        reasons.append("SIP is not configured: PSTN calling is unavailable")
    if built.failures:
        reasons.extend(f"provider config: {failure}" for failure in built.failures)

    # Per-channel readiness. The global `degraded` verdict above stays as it is — the
    # machine really is missing its voice transports — but each channel now answers for
    # itself, so a consumer can tell "text works, voice does not" apart from "nothing
    # works". This is what decouples readiness from LiveKit/SIP: turning audio off must
    # not paint the text console, knowledge search, campaigns and evaluations as broken.
    channels = {
        "text": ChannelReadiness(
            ready=True,
            detail=(
                "text console, knowledge search, campaigns, compliance and evaluations "
                "run without an audio transport"
            ),
        ),
        "browser_voice": ChannelReadiness(
            ready=settings.livekit_enabled,
            detail=(
                "WebRTC audio ready"
                if settings.livekit_enabled
                else "LiveKit is not configured: set LIVEKIT_ENABLED=true with API keys"
            ),
        ),
        "pstn_voice": ChannelReadiness(
            ready=settings.sip_enabled,
            detail=(
                "SIP trunk ready"
                if settings.sip_enabled
                else "SIP is not configured: set SIP_ENABLED=true and add a trunk"
            ),
        ),
        # Main channel: readiness mirrors the exact outbound-calling prerequisites
        # (docs/WHATSAPP_OUTBOUND.md) so the dashboard never claims a capability
        # the account does not have.
        "whatsapp": _whatsapp_readiness(),
    }

    return CapabilitiesResponse(
        profile=settings.deploy_profile,
        degraded=bool(reasons),
        degraded_reasons=reasons,
        features=features,
        providers=providers,
        external_ai_configured=external_configured,
        livekit_enabled=settings.livekit_enabled,
        sip_enabled=settings.sip_enabled,
        local_models_installed=installed,
        channels=channels,
    )


@router.get("/version")
async def version() -> dict[str, str]:
    return {
        "version": VERSION,
        # Git SHA baked in at image build (`--build-arg BUILD_REVISION=…`). Empty on a
        # plain `uvicorn` dev run. Phase 1: lets diagnose.sh compare the *running image*
        # against the checked-out source instead of assuming a restart was a rebuild.
        "build_revision": os.getenv("BUILD_REVISION", ""),
        "environment": settings.environment,
        "profile": settings.deploy_profile,
        "commercial_mode": str(settings.commercial_mode),
        "development_mode": str(settings.development_mode),
    }


# --------------------------------------------------------------------------------------
# Dashboard
# --------------------------------------------------------------------------------------


@router.get("/dashboard", response_model=DashboardSummary)
async def dashboard(principal: TenantPrincipal, db: DbSession) -> DashboardSummary:
    """Headline numbers for the landing page. Every figure is computed from real rows."""
    if not principal.can("analytics:read"):
        raise Forbidden("missing permission analytics:read")

    tenant_id = principal.tenant_id
    now = utcnow()
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    yesterday_start = today_start - timedelta(days=1)

    async def _count(*conditions: Any) -> int:
        return (
            await db.execute(select(func.count()).select_from(Call).where(*conditions))
        ).scalar_one()

    base = (Call.tenant_id == tenant_id,)

    calls_today = await _count(*base, Call.created_at >= today_start)
    calls_yesterday = await _count(
        *base, Call.created_at >= yesterday_start, Call.created_at < today_start
    )
    inbound_today = await _count(
        *base, Call.created_at >= today_start, Call.direction == CallDirection.INBOUND
    )
    outbound_today = await _count(
        *base, Call.created_at >= today_start, Call.direction == CallDirection.OUTBOUND
    )

    answered = await _count(*base, Call.created_at >= today_start, Call.answered_at.is_not(None))
    answer_rate = (answered / calls_today) if calls_today else None

    avg_duration = (
        await db.execute(
            select(func.avg(Call.duration_seconds)).where(
                *base, Call.created_at >= today_start, Call.duration_seconds > 0
            )
        )
    ).scalar_one()

    successful = await _count(*base, Call.created_at >= today_start, Call.success.is_(True))
    transfers = (
        await db.execute(
            select(func.coalesce(func.sum(Call.transfer_count), 0)).where(
                *base, Call.created_at >= today_start
            )
        )
    ).scalar_one()
    failures = await _count(*base, Call.created_at >= today_start, Call.success.is_(False))

    latency = (
        await db.execute(
            select(func.avg(ToolInvocation.duration_ms)).where(
                ToolInvocation.tenant_id == tenant_id
            )
        )
    ).scalar_one()

    cost = (
        await db.execute(
            select(func.coalesce(func.sum(Call.external_cost_cents), 0)).where(
                *base, Call.created_at >= today_start
            )
        )
    ).scalar_one()
    local_seconds = (
        await db.execute(
            select(func.coalesce(func.sum(Call.local_compute_seconds), 0)).where(
                *base, Call.created_at >= today_start
            )
        )
    ).scalar_one()

    language_rows = (
        await db.execute(
            select(Call.language, func.count())
            .where(*base, Call.created_at >= today_start, Call.language.is_not(None))
            .group_by(Call.language)
        )
    ).all()
    outcome_rows = (
        await db.execute(
            select(Call.outcome, func.count())
            .where(*base, Call.created_at >= today_start, Call.outcome.is_not(None))
            .group_by(Call.outcome)
        )
    ).all()

    live_calls = await _count(*base, Call.state == CallState.ACTIVE)
    active_agents = (
        await db.execute(
            select(func.count())
            .select_from(Agent)
            .where(
                Agent.tenant_id == tenant_id,
                Agent.deleted_at.is_(None),
                Agent.status == AgentStatus.PUBLISHED,
            )
        )
    ).scalar_one()

    return DashboardSummary(
        calls_today=calls_today,
        calls_yesterday=calls_yesterday,
        inbound_today=inbound_today,
        outbound_today=outbound_today,
        answer_rate=round(answer_rate, 4) if answer_rate is not None else None,
        average_duration_seconds=round(float(avg_duration), 1) if avg_duration else None,
        successful_outcomes=successful,
        conversions=successful,
        transfers=int(transfers),
        failures=failures,
        average_latency_ms=round(float(latency), 1) if latency else None,
        external_cost_cents=int(cost),
        local_compute_seconds=int(local_seconds),
        # Both queries filter NULLs out with ``.is_not(None)``; the ``or``/``isinstance`` guards
        # below are the type-level proof of that, not a behaviour change.
        language_distribution={row[0] or "unknown": row[1] for row in language_rows},
        outcome_distribution={
            (
                row[0].value if isinstance(row[0], CallOutcomeEnum) else str(row[0] or "unknown")
            ): row[1]
            for row in outcome_rows
        },
        live_calls=live_calls,
        active_agents=active_agents,
        data_available=True,
    )


@router.get("/analytics", response_model=AnalyticsResponse)
async def analytics(
    principal: TenantPrincipal,
    db: DbSession,
    metric: Annotated[
        str, Query(pattern="^(calls|minutes|cost_cents|success_rate|latency_ms)$")
    ] = "calls",
    granularity: Annotated[str, Query(pattern="^(hour|day|week)$")] = "day",
    days: Annotated[int, Query(ge=1, le=365)] = 30,
) -> AnalyticsResponse:
    """Time series for the analytics page. Buckets are computed in Python so the same code
    runs on SQLite and PostgreSQL without dialect-specific date functions (D-002)."""
    if not principal.can("analytics:read"):
        raise Forbidden("missing permission analytics:read")

    since = utcnow() - timedelta(days=days)
    rows = (
        (
            await db.execute(
                select(Call).where(Call.tenant_id == principal.tenant_id, Call.created_at >= since)
            )
        )
        .scalars()
        .all()
    )

    buckets: dict[str, list[Call]] = {}
    for call in rows:
        created = call.created_at
        if granularity == "hour":
            key = created.strftime("%Y-%m-%dT%H:00")
        elif granularity == "week":
            key = (created - timedelta(days=created.weekday())).strftime("%Y-%m-%d")
        else:
            key = created.strftime("%Y-%m-%d")
        buckets.setdefault(key, []).append(call)

    points: list[TimeseriesPoint] = []
    for key in sorted(buckets):
        group = buckets[key]
        if metric == "calls":
            value = float(len(group))
        elif metric == "minutes":
            value = sum(c.duration_seconds for c in group) / 60.0
        elif metric == "cost_cents":
            value = float(sum(c.external_cost_cents for c in group))
        elif metric == "success_rate":
            decided = [c for c in group if c.success is not None]
            value = (sum(1 for c in decided if c.success) / len(decided) * 100) if decided else 0.0
        else:  # latency_ms
            durations = [c.duration_seconds for c in group if c.duration_seconds > 0]
            value = (sum(durations) / len(durations) * 1000) if durations else 0.0
        points.append(TimeseriesPoint(bucket=key, value=round(value, 2)))

    return AnalyticsResponse(
        metric=metric,
        granularity=granularity,
        points=points,
        total=round(sum(p.value for p in points), 2),
    )


# --------------------------------------------------------------------------------------
# Audit log
# --------------------------------------------------------------------------------------


@router.get("/audit", response_model=Page[AuditLogPublic])
async def list_audit(
    principal: TenantPrincipal,
    db: DbSession,
    pagination: PaginationParams,
    action: str | None = Query(default=None, max_length=40),
    resource_type: str | None = Query(default=None, max_length=60),
) -> Page[AuditLogPublic]:
    if not principal.can("audit:read"):
        raise Forbidden("missing permission audit:read")

    conditions = [AuditLog.tenant_id == principal.tenant_id]
    if action:
        conditions.append(AuditLog.action == action)
    if resource_type:
        conditions.append(AuditLog.resource_type == resource_type)

    total = (
        await db.execute(select(func.count()).select_from(AuditLog).where(*conditions))
    ).scalar_one()
    rows = (
        (
            await db.execute(
                select(AuditLog)
                .where(*conditions)
                .order_by(AuditLog.created_at.desc())
                .limit(pagination.limit)
                .offset(pagination.offset)
            )
        )
        .scalars()
        .all()
    )

    return Page[AuditLogPublic](
        items=[AuditLogPublic.model_validate(row) for row in rows],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


# --------------------------------------------------------------------------------------
# Tenant settings
# --------------------------------------------------------------------------------------


@router.get("/tenant", response_model=TenantPublic)
async def get_tenant(principal: TenantPrincipal) -> TenantPublic:
    if not principal.can("tenant:read"):
        raise Forbidden("missing permission tenant:read")
    return TenantPublic.model_validate(principal.tenant)


@router.patch("/tenant", response_model=TenantPublic)
async def update_tenant(
    payload: dict[str, Any], principal: TenantPrincipal, db: DbSession, request: Request
) -> TenantPublic:
    """Update branding, compliance defaults and quotas.

    Quota fields are owner-only: a manager must not be able to raise their own limits.
    """
    if not principal.can("tenant:write"):
        raise Forbidden("missing permission tenant:write")

    tenant = principal.tenant
    quota_fields = {
        "max_agents",
        "max_concurrent_calls",
        "monthly_minutes_quota",
        "storage_quota_mb",
        "api_access_enabled",
    }
    compliance_fields = {
        "recording_enabled",
        "recording_retention_days",
        "transcript_retention_days",
        "disclosure_required",
        "pii_redaction_enabled",
        "country_code",
        "jurisdiction",
    }
    cosmetic_fields = {"name", "default_locale", "timezone", "branding", "settings"}

    allowed = quota_fields | compliance_fields | cosmetic_fields
    unknown = set(payload) - allowed
    if unknown:
        raise Conflict(f"unknown or immutable fields: {sorted(unknown)}")

    if set(payload) & quota_fields and principal.role is not Role.OWNER:
        raise Forbidden("only the tenant owner may change quotas")

    before = {key: getattr(tenant, key) for key in payload if hasattr(tenant, key)}
    for key, value in payload.items():
        setattr(tenant, key, value)
    after = {key: getattr(tenant, key) for key in payload if hasattr(tenant, key)}

    await audit.record(
        db,
        action=AuditAction.UPDATE,
        resource_type="tenant",
        resource_id=tenant.id,
        tenant_id=tenant.id,
        actor_user_id=principal.user_id,
        description="updated tenant settings",
        changes=audit.diff(before, after),
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return TenantPublic.model_validate(tenant)


@router.get("/roles")
async def list_roles(principal: CurrentUser) -> list[dict[str, Any]]:
    """The capability matrix, so the admin UI never hard-codes permissions.

    Authenticated: publishing the complete role/permission matrix to anonymous callers hands an
    attacker a map of exactly which privileges are worth going after.
    """
    return [
        {"role": role.value, "permissions": sorted(perms), "is_wildcard": "*" in perms}
        for role, perms in ROLE_PERMISSIONS.items()
    ]


@router.get("/plans")
async def list_plans(db: DbSession) -> list[dict[str, Any]]:
    rows = (await db.execute(select(Plan).order_by(Plan.price_cents))).scalars().all()
    return [
        {
            "key": plan.key,
            "name": plan.name,
            "description": plan.description,
            "price_cents": plan.price_cents,
            "currency": plan.currency,
            "billing_period": plan.billing_period,
            "max_agents": plan.max_agents,
            "max_concurrent_calls": plan.max_concurrent_calls,
            "monthly_minutes": plan.monthly_minutes,
            "storage_mb": plan.storage_mb,
            "features": plan.features,
        }
        for plan in rows
    ]


# --------------------------------------------------------------------------------------
# Users and memberships
# --------------------------------------------------------------------------------------


@router.get("/users", response_model=Page[dict])
async def list_users(
    principal: TenantPrincipal, db: DbSession, pagination: PaginationParams
) -> Page[dict]:
    if not principal.can("user:read"):
        raise Forbidden("missing permission user:read")

    total = (
        await db.execute(
            select(func.count())
            .select_from(TenantMembership)
            .where(TenantMembership.tenant_id == principal.tenant_id)
        )
    ).scalar_one()

    rows = (
        await db.execute(
            select(TenantMembership, User)
            .join(User, User.id == TenantMembership.user_id)
            .where(TenantMembership.tenant_id == principal.tenant_id)
            .order_by(TenantMembership.created_at)
            .limit(pagination.limit)
            .offset(pagination.offset)
        )
    ).all()

    items = [
        {
            "user_id": str(user.id),
            "email": user.email,
            "full_name": user.full_name,
            "role": membership.role.value,
            "is_active": user.is_active,
            "is_default_tenant": membership.is_default,
            "last_login_at": user.last_login_at.isoformat() if user.last_login_at else None,
            "created_at": membership.created_at.isoformat(),
        }
        for membership, user in rows
    ]
    return Page[dict](items=items, total=total, limit=pagination.limit, offset=pagination.offset)


@router.patch("/users/{user_id}/role", response_model=Message)
async def change_member_role(
    user_id: uuid.UUID,
    role: Role,
    principal: TenantPrincipal,
    db: DbSession,
    request: Request,
) -> Message:
    if not principal.can("user:write"):
        raise Forbidden("missing permission user:write")
    if principal.role is not Role.OWNER and role is Role.OWNER:
        raise Forbidden("only an owner may grant the owner role")

    membership = (
        await db.execute(
            select(TenantMembership).where(
                TenantMembership.user_id == user_id,
                TenantMembership.tenant_id == principal.tenant_id,
            )
        )
    ).scalar_one_or_none()
    if membership is None:
        raise NotFound("membership not found")

    previous = membership.role.value
    membership.role = role

    await audit.record(
        db,
        action=AuditAction.UPDATE,
        resource_type="membership",
        resource_id=membership.id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        description=f"changed role for user {user_id} from {previous} to {role.value}",
        changes={"role": {"before": previous, "after": role.value}},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return Message(message=f"role updated to {role.value}")


@router.delete("/users/{user_id}", response_model=Message)
async def remove_member(
    user_id: uuid.UUID, principal: TenantPrincipal, db: DbSession, request: Request
) -> Message:
    if not principal.can("user:write"):
        raise Forbidden("missing permission user:write")
    if user_id == principal.user_id:
        raise Conflict("you cannot remove your own membership")

    membership = (
        await db.execute(
            select(TenantMembership).where(
                TenantMembership.user_id == user_id,
                TenantMembership.tenant_id == principal.tenant_id,
            )
        )
    ).scalar_one_or_none()
    if membership is None:
        raise NotFound("membership not found")

    await db.delete(membership)
    await audit.record(
        db,
        action=AuditAction.DELETE,
        resource_type="membership",
        resource_id=membership.id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        description=f"removed user {user_id} from the tenant",
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return Message(message="member removed")


# --------------------------------------------------------------------------------------
# Feature flags
# --------------------------------------------------------------------------------------


@router.get("/feature-flags")
async def list_feature_flags(principal: TenantPrincipal, db: DbSession) -> list[dict[str, Any]]:
    rows = (
        (
            await db.execute(
                select(FeatureFlag).where(
                    (FeatureFlag.tenant_id == principal.tenant_id)
                    | (FeatureFlag.tenant_id.is_(None))
                )
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            "key": flag.key,
            "enabled": flag.enabled,
            "scope": "tenant" if flag.tenant_id else "global",
            "description": flag.description,
            "rollout_percentage": flag.rollout_percentage,
        }
        for flag in rows
    ]


# --------------------------------------------------------------------------------------
# Superadmin
# --------------------------------------------------------------------------------------


@router.get("/model-manifest")
async def model_manifest(
    principal: SuperadminPrincipal, db: DbSession, checksums: bool = False
) -> dict[str, Any]:
    """Owner-facing model & runtime manifest (V2.2 Phase E).

    Answers configured-vs-available for every model-bearing route, with
    upstream/licence provenance, a plain-language data-flow disclosure and
    the configured-vs-effective runtime profile (docs/MODEL_RUNTIME_PROFILES.md).

    Probes attach no credentials, nothing is downloaded, and no conversation
    data is involved. ``checksums=true`` adds sha256 digests for file-backed
    models up to 512 MB (larger files report size identity and say so).
    """
    from app.services.model_manifest import build_model_manifest

    tenant_id = principal.tenant.id if principal.tenant is not None else None
    if tenant_id is None:
        tenant = (await db.execute(select(Tenant).limit(1))).scalars().first()
        if tenant is None:
            raise NotFound("no tenant exists yet")
        tenant_id = tenant.id
    return await build_model_manifest(db, tenant_id, include_checksums=checksums)


@router.get("/superadmin/tenants", response_model=Page[TenantPublic])
async def list_all_tenants(
    principal: SuperadminPrincipal, db: DbSession, pagination: PaginationParams
) -> Page[TenantPublic]:
    total = (
        await db.execute(
            select(func.count()).select_from(Tenant).where(Tenant.deleted_at.is_(None))
        )
    ).scalar_one()
    rows = (
        (
            await db.execute(
                select(Tenant)
                .where(Tenant.deleted_at.is_(None))
                .order_by(Tenant.created_at.desc())
                .limit(pagination.limit)
                .offset(pagination.offset)
            )
        )
        .scalars()
        .all()
    )
    return Page[TenantPublic](
        items=[TenantPublic.model_validate(row) for row in rows],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.post(
    "/superadmin/tenants",
    response_model=TenantCreatedResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_tenant(
    payload: TenantCreateRequest,
    principal: SuperadminPrincipal,
    db: DbSession,
    request: Request,
) -> TenantCreatedResponse:
    """Onboard a new organisation and invite its owner (spec §24, §50).

    Without this there is no way to host a second customer, which makes the multi-tenancy claim
    untestable and the SaaS goal unreachable. ``/auth/setup`` deliberately runs only once, so
    platform-operator onboarding is the supported path from the second tenant onwards.

    No password is accepted or generated here. The owner receives an invite token and chooses
    their own credential, which keeps the platform operator entirely out of the customer's
    credential path and reuses the already-audited invite flow.

    An e-mail that already has an account is **not** an error: users are global and membership is
    per-tenant, so the invite simply grants an additional membership.
    """
    import re as _re
    import secrets as _secrets

    slug = payload.slug or _re.sub(
        r"-+", "-", _re.sub(r"[^a-z0-9]+", "-", payload.name.lower())
    ).strip("-")
    slug = slug[:80] or f"org-{_secrets.token_hex(4)}"
    if (await db.execute(select(Tenant).where(Tenant.slug == slug))).scalar_one_or_none():
        raise Conflict(f"an organisation with slug '{slug}' already exists")

    email = str(payload.owner_email).lower()

    # NOTE: an existing User account is deliberately *not* a conflict. User records are global
    # while membership is per-tenant, so inviting somebody who already belongs to another
    # organisation is the normal multi-organisation case, not an error. Accepting the invite adds a
    # membership rather than creating a second account (see accept_invite in api/v1/auth.py).
    if (await db.execute(select(User).where(User.email == email))).scalar_one_or_none():
        logger.info(
            "onboarding invited an existing user into an additional organisation",
            extra={"email": email, "slug": slug},
        )

    plan = (await db.execute(select(Plan).where(Plan.key == payload.plan_key))).scalar_one_or_none()

    hardware = detect_hardware()
    # Quotas come from the plan when one is named, else from what this machine can really do.
    max_concurrent = payload.max_concurrent_calls or (
        plan.max_concurrent_calls if plan else hardware.recommended_concurrent_calls
    )
    max_agents = payload.max_agents or (plan.max_agents if plan else 10)
    monthly_minutes = payload.monthly_minutes_quota or (plan.monthly_minutes if plan else 100_000)

    tenant = Tenant(
        name=payload.name,
        slug=slug,
        status=TenantStatus.ACTIVE,
        country_code=payload.country_code.upper(),
        timezone=payload.timezone,
        default_locale=payload.default_locale,
        max_agents=max_agents,
        max_concurrent_calls=max_concurrent,
        monthly_minutes_quota=monthly_minutes,
        disclosure_required=settings.default_disclosure_required,
        recording_enabled=settings.default_recording_enabled,
        recording_retention_days=settings.default_retention_days,
        pii_redaction_enabled=settings.pii_redaction_enabled,
    )
    db.add(tenant)
    await db.flush()

    raw_token = random_token(32)
    invite = TenantInvite(
        tenant_id=tenant.id,
        email=email,
        role=Role.OWNER.value,
        token_hash=hash_token(raw_token),
        status=InviteStatus.PENDING,
        invited_by_id=principal.user_id,
        expires_at=utcnow() + timedelta(days=7),
    )
    db.add(invite)
    await db.flush()

    await audit.record(
        db,
        action=AuditAction.CREATE,
        resource_type="tenant",
        resource_id=tenant.id,
        tenant_id=tenant.id,
        actor_user_id=principal.user_id,
        description=(
            f"onboarded organisation '{tenant.name}' (plan={payload.plan_key}) "
            f"and invited owner {email}"
        ),
        ip_address=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
    )
    await db.commit()
    await db.refresh(tenant)

    return TenantCreatedResponse(
        tenant=TenantPublic.model_validate(tenant),
        owner_email=email,
        invite_id=str(invite.id),
        accept_url=f"/accept-invite?token={raw_token}",
        expires_at=invite.expires_at,
        note=(
            "The accept link is shown once and never stored in plaintext. "
            "In production it would be e-mailed to the owner."
        ),
    )


@router.get("/superadmin/overview")
async def superadmin_overview(principal: SuperadminPrincipal, db: DbSession) -> dict[str, Any]:
    tenants = (await db.execute(select(func.count()).select_from(Tenant))).scalar_one()
    users = (await db.execute(select(func.count()).select_from(User))).scalar_one()
    calls = (await db.execute(select(func.count()).select_from(Call))).scalar_one()
    agents = (await db.execute(select(func.count()).select_from(Agent))).scalar_one()
    minutes = (
        await db.execute(select(func.coalesce(func.sum(Call.duration_seconds), 0)))
    ).scalar_one()
    cost = (
        await db.execute(select(func.coalesce(func.sum(Call.external_cost_cents), 0)))
    ).scalar_one()

    return {
        "tenants": tenants,
        "users": users,
        "agents": agents,
        "calls": calls,
        "call_minutes": int(minutes) // 60,
        "external_cost_cents": int(cost),
        "hardware": summary_line(),
        "profile": settings.deploy_profile,
        "licence": audit_report(commercial_mode=settings.commercial_mode),
    }


@router.get("/superadmin/licence", response_model=dict)
async def superadmin_licence(principal: SuperadminPrincipal, db: DbSession) -> dict[str, Any]:
    """The licence audit as the running process sees it, plus every live provider."""
    built = await build_router_for_tenant(db, None)
    report = audit_report(commercial_mode=settings.commercial_mode)
    return {
        **report,
        "providers": license_summary(built.router),
        "provider_config_failures": built.failures,
    }


@router.get("/superadmin/events", response_model=Page[dict])
async def list_system_events(
    principal: SuperadminPrincipal,
    db: DbSession,
    pagination: PaginationParams,
    level: SystemEventLevel | None = Query(default=None),
) -> Page[dict]:
    conditions = []
    if level is not None:
        conditions.append(SystemEvent.level == level)
    total = (
        await db.execute(select(func.count()).select_from(SystemEvent).where(*conditions))
    ).scalar_one()
    rows = (
        (
            await db.execute(
                select(SystemEvent)
                .where(*conditions)
                .order_by(SystemEvent.created_at.desc())
                .limit(pagination.limit)
                .offset(pagination.offset)
            )
        )
        .scalars()
        .all()
    )
    return Page[dict](
        items=[
            {
                "id": str(event.id),
                "level": event.level.value,
                "source": event.source,
                "event_type": event.event_type,
                "message": event.message,
                "tenant_id": str(event.tenant_id) if event.tenant_id else None,
                "call_id": str(event.call_id) if event.call_id else None,
                "detail": event.detail,
                "resolved_at": event.resolved_at.isoformat() if event.resolved_at else None,
                "created_at": event.created_at.isoformat(),
            }
            for event in rows
        ],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


# --------------------------------------------------------------------------------------
# Self-service profile
# --------------------------------------------------------------------------------------


@router.get("/me")
async def me(user: CurrentUser) -> dict[str, Any]:
    """The caller's own profile — the only user record anyone can always read."""
    return {
        "id": str(user.id),
        "email": user.email,
        "full_name": user.full_name,
        "is_superadmin": user.is_superadmin,
        "is_active": user.is_active,
        "locale": user.locale,
        "timezone": user.timezone,
        "totp_enabled": user.totp_enabled,
        "preferences": user.preferences,
        "last_login_at": user.last_login_at.isoformat() if user.last_login_at else None,
    }


@router.patch("/me")
async def update_me(payload: dict[str, Any], user: CurrentUser, db: DbSession) -> dict[str, Any]:
    allowed = {"full_name", "locale", "timezone", "preferences"}
    unknown = set(payload) - allowed
    if unknown:
        raise Conflict(f"unknown or immutable fields: {sorted(unknown)}")
    for key, value in payload.items():
        setattr(user, key, value)
    await db.commit()
    return {"updated": sorted(payload)}
