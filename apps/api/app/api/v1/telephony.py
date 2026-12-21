"""SIP trunks, phone numbers, routing rules, business hours and the telephony status report.

The status endpoint is the important one. It answers, without spin, whether this instance can
place or receive a real telephone call, and if not, exactly what is missing. Every other endpoint
here configures something that only takes effect once that answer is "yes" (spec §28, §29, §49).
"""

from __future__ import annotations

import ipaddress
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request, status
from sqlalchemy import func, select

from app.api.deps import DbSession, PaginationParams, TenantPrincipal
from app.core.config import settings
from app.core.crypto import encrypt_secret
from app.core.errors import Conflict, Forbidden, NotFound
from app.core.logging import get_logger
from app.core.security import mask_secret
from app.models.audit import AuditAction
from app.models.telephony import (
    BusinessHours,
    PhoneNumber,
    RoutingRule,
    RoutingRuleType,
    SipTrunk,
)
from app.schemas.common import Page
from app.schemas.telephony import (
    BusinessHoursPublic,
    BusinessHoursUpsert,
    PhoneNumberCreate,
    PhoneNumberPublic,
    PhoneNumberUpdate,
    RoutingRuleCreate,
    RoutingRulePublic,
    RoutingRuleUpdate,
    SipTrunkCreate,
    SipTrunkPublic,
    SipTrunkUpdate,
    TelephonyStatusResponse,
    TrunkTestRequest,
    TrunkTestResponse,
)
from app.services import audit, webrtc

router = APIRouter(prefix="/telephony", tags=["telephony"])
logger = get_logger(__name__)


# --------------------------------------------------------------------------------------
# Static paths first
# --------------------------------------------------------------------------------------


@router.get("/status", response_model=TelephonyStatusResponse)
async def telephony_status(principal: TenantPrincipal, db: DbSession) -> TelephonyStatusResponse:
    """Can this instance make or receive a phone call? Answered honestly."""
    transport = await webrtc.probe_transport()

    trunks = (
        (
            await db.execute(
                select(SipTrunk).where(
                    SipTrunk.tenant_id == principal.tenant_id,
                    SipTrunk.deleted_at.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )
    enabled_trunks = [t for t in trunks if t.enabled]

    numbers = (
        await db.execute(
            select(func.count())
            .select_from(PhoneNumber)
            .where(
                PhoneNumber.tenant_id == principal.tenant_id,
                PhoneNumber.deleted_at.is_(None),
            )
        )
    ).scalar_one()

    reasons = list(transport.reasons)
    if not enabled_trunks:
        reasons.append("no enabled SIP trunk is configured for this tenant")

    can_pstn = (
        settings.sip_enabled and bool(enabled_trunks) and transport.livekit_reachable is not False
    )

    return TelephonyStatusResponse(
        livekit_configured=transport.livekit_configured,
        livekit_reachable=transport.livekit_reachable,
        sip_configured=settings.sip_enabled,
        sip_reachable=None,
        coturn_configured=bool(getattr(settings, "turn_url", "")),
        trunks=len(trunks),
        enabled_trunks=len(enabled_trunks),
        phone_numbers=numbers,
        can_place_calls=can_pstn,
        can_receive_calls=can_pstn,
        # The browser test console needs only LiveKit, not SIP.
        webrtc_test_calls_available=transport.can_do_webrtc,
        degraded_reasons=reasons,
    )


@router.get("/business-hours", response_model=list[BusinessHoursPublic])
async def list_business_hours(
    principal: TenantPrincipal, db: DbSession
) -> list[BusinessHoursPublic]:
    if not principal.can("telephony:read"):
        raise Forbidden("missing permission telephony:read")
    rows = (
        (
            await db.execute(
                select(BusinessHours)
                .where(BusinessHours.tenant_id == principal.tenant_id)
                .order_by(BusinessHours.name)
            )
        )
        .scalars()
        .all()
    )
    return [BusinessHoursPublic.model_validate(row) for row in rows]


@router.put("/business-hours", response_model=BusinessHoursPublic)
async def upsert_business_hours(
    payload: BusinessHoursUpsert, principal: TenantPrincipal, db: DbSession
) -> BusinessHoursPublic:
    """Create or replace the named schedule. Idempotent by ``name``."""
    if not principal.can("telephony:write"):
        raise Forbidden("missing permission telephony:write")

    row = (
        await db.execute(
            select(BusinessHours).where(
                BusinessHours.tenant_id == principal.tenant_id,
                BusinessHours.name == payload.name,
            )
        )
    ).scalar_one_or_none()

    if row is None:
        row = BusinessHours(tenant_id=principal.tenant_id, name=payload.name)
        db.add(row)

    row.timezone = payload.timezone
    row.weekly = payload.weekly
    row.holidays = payload.holidays
    row.after_hours_action = payload.after_hours_action
    await db.commit()
    return BusinessHoursPublic.model_validate(row)


# --------------------------------------------------------------------------------------
# Trunks
# --------------------------------------------------------------------------------------


def _trunk_public(row: SipTrunk) -> SipTrunkPublic:
    public = SipTrunkPublic.model_validate(row)
    public.has_credential = bool(row.auth_password_encrypted)
    return public


@router.get("/trunks", response_model=Page[SipTrunkPublic])
async def list_trunks(
    principal: TenantPrincipal, db: DbSession, pagination: PaginationParams
) -> Page[SipTrunkPublic]:
    if not principal.can("telephony:read"):
        raise Forbidden("missing permission telephony:read")

    conditions = [SipTrunk.tenant_id == principal.tenant_id, SipTrunk.deleted_at.is_(None)]
    total = (
        await db.execute(select(func.count()).select_from(SipTrunk).where(*conditions))
    ).scalar_one()
    rows = (
        (
            await db.execute(
                select(SipTrunk)
                .where(*conditions)
                .order_by(SipTrunk.name)
                .limit(pagination.limit)
                .offset(pagination.offset)
            )
        )
        .scalars()
        .all()
    )
    return Page[SipTrunkPublic](
        items=[_trunk_public(row) for row in rows],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.post("/trunks", response_model=SipTrunkPublic, status_code=status.HTTP_201_CREATED)
async def create_trunk(
    payload: SipTrunkCreate, principal: TenantPrincipal, db: DbSession, request: Request
) -> SipTrunkPublic:
    if not principal.can("telephony:write"):
        raise Forbidden("missing permission telephony:write")

    if payload.transport not in ("udp", "tcp", "tls"):
        raise Conflict(f"unsupported transport '{payload.transport}'; use udp, tcp or tls")

    # Reject obviously unsafe allowlist entries now rather than at call time.
    for entry in payload.allowed_ips:
        try:
            ipaddress.ip_network(entry, strict=False)
        except ValueError as exc:
            raise Conflict(f"invalid allowed_ips entry '{entry}': {exc}") from exc

    data = payload.model_dump(exclude={"auth_password"})
    trunk = SipTrunk(
        tenant_id=principal.tenant_id,
        **data,
        auth_password_encrypted=(
            encrypt_secret(payload.auth_password) if payload.auth_password else None
        ),
    )
    db.add(trunk)
    await db.flush()

    await audit.record(
        db,
        action=AuditAction.CREATE,
        resource_type="sip_trunk",
        resource_id=trunk.id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        description=f"created SIP trunk '{trunk.name}' ({trunk.host}:{trunk.port})",
        changes={
            "host": trunk.host,
            "port": trunk.port,
            "direction": trunk.direction.value,
            "auth_password": mask_secret(payload.auth_password) if payload.auth_password else None,
        },
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return _trunk_public(trunk)


async def _load_trunk(db: DbSession, tenant_id: uuid.UUID, trunk_id: uuid.UUID) -> SipTrunk:
    trunk = (
        await db.execute(
            select(SipTrunk).where(
                SipTrunk.id == trunk_id,
                SipTrunk.tenant_id == tenant_id,
                SipTrunk.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if trunk is None:
        raise NotFound("SIP trunk not found")
    return trunk


@router.patch("/trunks/{trunk_id}", response_model=SipTrunkPublic)
async def update_trunk(
    trunk_id: uuid.UUID,
    payload: SipTrunkUpdate,
    principal: TenantPrincipal,
    db: DbSession,
    request: Request,
) -> SipTrunkPublic:
    if not principal.can("telephony:write"):
        raise Forbidden("missing permission telephony:write")

    trunk = await _load_trunk(db, principal.tenant_id, trunk_id)
    updates = payload.model_dump(exclude_unset=True)

    if "auth_password" in updates:
        password = updates.pop("auth_password")
        trunk.auth_password_encrypted = encrypt_secret(password) if password else None
        if password:
            trunk.last_test_ok = None
            trunk.last_test_detail = "credentials changed; re-run the trunk test"

    for entry in updates.get("allowed_ips", []) or []:
        try:
            ipaddress.ip_network(entry, strict=False)
        except ValueError as exc:
            raise Conflict(f"invalid allowed_ips entry '{entry}': {exc}") from exc

    for key, value in updates.items():
        setattr(trunk, key, value)

    await audit.record(
        db,
        action=AuditAction.UPDATE,
        resource_type="sip_trunk",
        resource_id=trunk.id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        description=f"updated SIP trunk '{trunk.name}'",
        changes=audit.scrub(updates),
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return _trunk_public(trunk)


@router.delete("/trunks/{trunk_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_trunk(trunk_id: uuid.UUID, principal: TenantPrincipal, db: DbSession) -> None:
    if not principal.can("telephony:write"):
        raise Forbidden("missing permission telephony:write")
    trunk = await _load_trunk(db, principal.tenant_id, trunk_id)
    trunk.soft_delete()
    await audit.record(
        db,
        action=AuditAction.DELETE,
        resource_type="sip_trunk",
        resource_id=trunk.id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        description=f"deleted SIP trunk '{trunk.name}'",
    )


@router.post("/trunks/{trunk_id}/test", response_model=TrunkTestResponse)
async def test_trunk(
    trunk_id: uuid.UUID,
    payload: TrunkTestRequest,
    principal: TenantPrincipal,
    db: DbSession,
) -> TrunkTestResponse:
    """Probe the trunk endpoint.

    This performs a TCP reachability check on the signalling port. It does **not** register with
    the carrier — that requires a SIP stack, and claiming otherwise would be a lie. The checks list
    reports each step separately so the operator sees exactly how far it got.
    """
    if not principal.can("telephony:read"):
        raise Forbidden("missing permission telephony:read")

    trunk = await _load_trunk(db, principal.tenant_id, trunk_id)
    checks: list[dict[str, Any]] = []
    reachable = False
    latency_ms: float | None = None

    checks.append(
        {
            "check": "sip_stack_available",
            "ok": settings.sip_enabled,
            "detail": (
                "SIP_ENABLED=true"
                if settings.sip_enabled
                else "SIP_ENABLED=false — no SIP stack is running, so registration cannot be tested"
            ),
        }
    )

    try:
        import asyncio
        import socket
        import time

        started = time.perf_counter()

        def _probe() -> None:
            with socket.create_connection((trunk.host, trunk.port), timeout=5.0):
                pass

        await asyncio.wait_for(asyncio.to_thread(_probe), timeout=6.0)
        latency_ms = (time.perf_counter() - started) * 1000
        reachable = True
        checks.append(
            {
                "check": "tcp_reachable",
                "ok": True,
                "detail": f"connected to {trunk.host}:{trunk.port} in {latency_ms:.0f} ms",
            }
        )
    except Exception as exc:
        checks.append(
            {
                "check": "tcp_reachable",
                "ok": False,
                "detail": f"{type(exc).__name__}: {exc}",
            }
        )

    registered = False
    checks.append(
        {
            "check": "sip_registration",
            "ok": False,
            "detail": "not attempted: requires a running SIP stack (spec §29 SIPp suite covers this)",
        }
    )

    trunk.last_test_ok = reachable and settings.sip_enabled
    trunk.last_test_detail = "; ".join(
        f"{c['check']}={'ok' if c['ok'] else 'fail'}" for c in checks
    )
    await db.commit()

    return TrunkTestResponse(
        ok=bool(trunk.last_test_ok),
        reachable=reachable,
        registered=registered,
        latency_ms=round(latency_ms, 2) if latency_ms else None,
        detail=(
            "endpoint reachable and SIP enabled"
            if trunk.last_test_ok
            else "endpoint reachability and SIP configuration are both required"
        ),
        simulated=not settings.sip_enabled,
        checks=checks,
    )


# --------------------------------------------------------------------------------------
# Phone numbers
# --------------------------------------------------------------------------------------


@router.get("/numbers", response_model=Page[PhoneNumberPublic])
async def list_numbers(
    principal: TenantPrincipal, db: DbSession, pagination: PaginationParams
) -> Page[PhoneNumberPublic]:
    if not principal.can("telephony:read"):
        raise Forbidden("missing permission telephony:read")

    conditions = [PhoneNumber.tenant_id == principal.tenant_id, PhoneNumber.deleted_at.is_(None)]
    total = (
        await db.execute(select(func.count()).select_from(PhoneNumber).where(*conditions))
    ).scalar_one()
    rows = (
        (
            await db.execute(
                select(PhoneNumber)
                .where(*conditions)
                .order_by(PhoneNumber.number)
                .limit(pagination.limit)
                .offset(pagination.offset)
            )
        )
        .scalars()
        .all()
    )
    return Page[PhoneNumberPublic](
        items=[PhoneNumberPublic.model_validate(row) for row in rows],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.post("/numbers", response_model=PhoneNumberPublic, status_code=status.HTTP_201_CREATED)
async def create_number(
    payload: PhoneNumberCreate, principal: TenantPrincipal, db: DbSession
) -> PhoneNumberPublic:
    if not principal.can("telephony:write"):
        raise Forbidden("missing permission telephony:write")

    from app.services.phone import normalize

    normalized = normalize(payload.number, default_region=principal.tenant.country_code or "DE")
    if not normalized.valid or not normalized.e164:
        raise Conflict(f"invalid phone number: {normalized.detail}")

    if payload.trunk_id is not None:
        await _load_trunk(db, principal.tenant_id, payload.trunk_id)

    existing = (
        await db.execute(
            select(PhoneNumber).where(
                PhoneNumber.tenant_id == principal.tenant_id,
                PhoneNumber.number == normalized.e164,
                PhoneNumber.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise Conflict("that number is already registered for this tenant")

    row = PhoneNumber(
        tenant_id=principal.tenant_id,
        **payload.model_dump(exclude={"number", "country_code"}),
        number=normalized.e164,
        country_code=payload.country_code or normalized.region,
    )
    db.add(row)
    await db.commit()
    return PhoneNumberPublic.model_validate(row)


@router.patch("/numbers/{number_id}", response_model=PhoneNumberPublic)
async def update_number(
    number_id: uuid.UUID,
    payload: PhoneNumberUpdate,
    principal: TenantPrincipal,
    db: DbSession,
) -> PhoneNumberPublic:
    if not principal.can("telephony:write"):
        raise Forbidden("missing permission telephony:write")

    row = (
        await db.execute(
            select(PhoneNumber).where(
                PhoneNumber.id == number_id,
                PhoneNumber.tenant_id == principal.tenant_id,
                PhoneNumber.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("phone number not found")

    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(row, key, value)
    await db.commit()
    return PhoneNumberPublic.model_validate(row)


@router.delete("/numbers/{number_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_number(number_id: uuid.UUID, principal: TenantPrincipal, db: DbSession) -> None:
    if not principal.can("telephony:write"):
        raise Forbidden("missing permission telephony:write")
    row = (
        await db.execute(
            select(PhoneNumber).where(
                PhoneNumber.id == number_id, PhoneNumber.tenant_id == principal.tenant_id
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("phone number not found")
    row.soft_delete()
    await audit.record(
        db,
        action=AuditAction.DELETE,
        resource_type="phone_number",
        resource_id=row.id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        description=f"released number {row.number}",
    )


# --------------------------------------------------------------------------------------
# Routing rules
# --------------------------------------------------------------------------------------


@router.get("/routing", response_model=Page[RoutingRulePublic])
async def list_routing_rules(
    principal: TenantPrincipal,
    db: DbSession,
    pagination: PaginationParams,
    rule_type: RoutingRuleType | None = Query(default=None),
) -> Page[RoutingRulePublic]:
    if not principal.can("telephony:read"):
        raise Forbidden("missing permission telephony:read")

    conditions = [
        RoutingRule.tenant_id == principal.tenant_id,
        RoutingRule.deleted_at.is_(None),
    ]
    if rule_type is not None:
        conditions.append(RoutingRule.rule_type == rule_type)

    total = (
        await db.execute(select(func.count()).select_from(RoutingRule).where(*conditions))
    ).scalar_one()
    rows = (
        (
            await db.execute(
                select(RoutingRule)
                .where(*conditions)
                .order_by(RoutingRule.priority)
                .limit(pagination.limit)
                .offset(pagination.offset)
            )
        )
        .scalars()
        .all()
    )
    return Page[RoutingRulePublic](
        items=[RoutingRulePublic.model_validate(row) for row in rows],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.post("/routing", response_model=RoutingRulePublic, status_code=status.HTTP_201_CREATED)
async def create_routing_rule(
    payload: RoutingRuleCreate, principal: TenantPrincipal, db: DbSession
) -> RoutingRulePublic:
    if not principal.can("telephony:write"):
        raise Forbidden("missing permission telephony:write")
    if not payload.action:
        raise Conflict("a routing rule must define an action")

    row = RoutingRule(tenant_id=principal.tenant_id, **payload.model_dump())
    db.add(row)
    await db.commit()
    return RoutingRulePublic.model_validate(row)


@router.patch("/routing/{rule_id}", response_model=RoutingRulePublic)
async def update_routing_rule(
    rule_id: uuid.UUID,
    payload: RoutingRuleUpdate,
    principal: TenantPrincipal,
    db: DbSession,
) -> RoutingRulePublic:
    if not principal.can("telephony:write"):
        raise Forbidden("missing permission telephony:write")
    row = (
        await db.execute(
            select(RoutingRule).where(
                RoutingRule.id == rule_id, RoutingRule.tenant_id == principal.tenant_id
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("routing rule not found")
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(row, key, value)
    await db.commit()
    return RoutingRulePublic.model_validate(row)


@router.delete("/routing/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_routing_rule(
    rule_id: uuid.UUID, principal: TenantPrincipal, db: DbSession
) -> None:
    if not principal.can("telephony:write"):
        raise Forbidden("missing permission telephony:write")
    row = (
        await db.execute(
            select(RoutingRule).where(
                RoutingRule.id == rule_id, RoutingRule.tenant_id == principal.tenant_id
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("routing rule not found")
    row.soft_delete()
    await audit.record(
        db,
        action=AuditAction.DELETE,
        resource_type="routing_rule",
        resource_id=row.id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        description=f"deleted routing rule '{row.name}'",
    )


# --------------------------------------------------------------------------------------
# Dial plan preview
# --------------------------------------------------------------------------------------


@router.post("/dial-plan/preview")
async def dial_plan_preview(
    principal: TenantPrincipal,
    db: DbSession,
    phone: Annotated[str, Query(min_length=3, max_length=40)],
) -> dict[str, Any]:
    """Show which trunk, number and agent an inbound call *would* resolve to.

    Evaluating the rule set without placing a call is the only sane way to configure routing, and
    it is also what makes a misconfiguration visible before a customer hits it.
    """
    if not principal.can("telephony:read"):
        raise Forbidden("missing permission telephony:read")

    from app.services.phone import normalize

    normalized = normalize(phone, default_region=principal.tenant.country_code or "DE")

    numbers = (
        (
            await db.execute(
                select(PhoneNumber).where(
                    PhoneNumber.tenant_id == principal.tenant_id,
                    PhoneNumber.deleted_at.is_(None),
                    PhoneNumber.enabled.is_(True),
                )
            )
        )
        .scalars()
        .all()
    )

    matched_number = next((n for n in numbers if n.number == normalized.e164), None)

    rules = (
        (
            await db.execute(
                select(RoutingRule)
                .where(
                    RoutingRule.tenant_id == principal.tenant_id,
                    RoutingRule.deleted_at.is_(None),
                    RoutingRule.enabled.is_(True),
                )
                .order_by(RoutingRule.priority)
            )
        )
        .scalars()
        .all()
    )

    matched_rule = None
    for rule in rules:
        conditions = rule.conditions or {}
        wanted = conditions.get("number") or conditions.get("to_number")
        if wanted and wanted == normalized.e164:
            matched_rule = rule
            break

    from app.compliance.engine import ComplianceEngine
    from app.services.call_service import build_policy

    policy = build_policy(principal.tenant)
    engine = ComplianceEngine(policy)
    decision = engine.check_inbound()

    return {
        "input": phone,
        "e164": normalized.e164,
        "valid": normalized.valid,
        "normalization": normalized.detail,
        "matched_number": {
            "id": str(matched_number.id),
            "number": matched_number.number,
            "label": matched_number.label,
            "default_agent_id": str(matched_number.default_agent_id)
            if matched_number.default_agent_id
            else None,
            "default_language": matched_number.default_language,
        }
        if matched_number
        else None,
        "matched_rule": {
            "id": str(matched_rule.id),
            "name": matched_rule.name,
            "type": matched_rule.rule_type.value,
            "priority": matched_rule.priority,
            "action": matched_rule.action,
        }
        if matched_rule
        else None,
        "rules_evaluated": len(rules),
        "compliance": {
            "allowed": decision.allowed,
            "detail": decision.detail,
            "required_disclosures": decision.required_disclosures,
            "requires_recording_consent": decision.requires_recording_consent,
        },
        "sip_enabled": settings.sip_enabled,
        "note": ("This is a routing preview only. No call was placed and no SIP message was sent."),
    }
