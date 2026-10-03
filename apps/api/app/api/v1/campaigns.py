"""Outbound campaigns (spec §27, §40, §43).

A campaign is the highest-risk object in the system: it is a machine that dials many people. The
design reflects that.

* Starting a campaign runs the compliance engine over every pending contact *first* and reports the
  result. Contacts that cannot legally be dialled are marked ``suppressed`` with a reason, not
  silently skipped.
* Starting requires an explicit confirmation flag, because it is an externally visible action.
* When no transport exists, starting is refused outright — a campaign that quietly does nothing is
  worse than one that refuses.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Query, Request, status
from sqlalchemy import func, select

from app.api.deps import DbSession, PaginationParams, TenantPrincipal
from app.core.errors import Conflict, Forbidden, NotFound
from app.core.logging import get_logger
from app.db.types import utcnow
from app.models.agent import Agent, AgentStatus
from app.models.audit import AuditAction
from app.models.campaign import Campaign, CampaignContact, CampaignStatus, ContactState
from app.models.contact import Contact
from app.schemas.campaign import (
    CampaignActionResponse,
    CampaignContactPublic,
    CampaignContactsAdd,
    CampaignContactsAddResult,
    CampaignCreate,
    CampaignPublic,
    CampaignUpdate,
)
from app.schemas.common import Page
from app.services import audit, call_service

router = APIRouter(prefix="/campaigns", tags=["campaigns"])
logger = get_logger(__name__)


async def _load_campaign(db: DbSession, tenant_id: uuid.UUID, campaign_id: uuid.UUID) -> Campaign:
    row = (
        await db.execute(
            select(Campaign).where(
                Campaign.id == campaign_id,
                Campaign.tenant_id == tenant_id,
                Campaign.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("campaign not found")
    return row


@router.get("", response_model=Page[CampaignPublic])
async def list_campaigns(
    principal: TenantPrincipal,
    db: DbSession,
    pagination: PaginationParams,
    campaign_status: CampaignStatus | None = Query(default=None, alias="status"),
) -> Page[CampaignPublic]:
    if not principal.can("campaign:read"):
        raise Forbidden("missing permission campaign:read")

    conditions = [Campaign.tenant_id == principal.tenant_id, Campaign.deleted_at.is_(None)]
    if campaign_status is not None:
        conditions.append(Campaign.status == campaign_status)

    total = (
        await db.execute(select(func.count()).select_from(Campaign).where(*conditions))
    ).scalar_one()
    rows = (
        (
            await db.execute(
                select(Campaign)
                .where(*conditions)
                .order_by(Campaign.created_at.desc())
                .limit(pagination.limit)
                .offset(pagination.offset)
            )
        )
        .scalars()
        .all()
    )
    return Page[CampaignPublic](
        items=[CampaignPublic.model_validate(row) for row in rows],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.post("", response_model=CampaignPublic, status_code=status.HTTP_201_CREATED)
async def create_campaign(
    payload: CampaignCreate, principal: TenantPrincipal, db: DbSession, request: Request
) -> CampaignPublic:
    if not principal.can("campaign:write"):
        raise Forbidden("missing permission campaign:write")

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
        raise Conflict(f"agent '{agent.name}' is {agent.status.value}; publish it first")

    if payload.max_concurrency > (principal.tenant.max_concurrent_calls or 1):
        raise Conflict(
            f"max_concurrency {payload.max_concurrency} exceeds the tenant limit of "
            f"{principal.tenant.max_concurrent_calls}"
        )

    for weekday in payload.allowed_weekdays:
        if weekday < 0 or weekday > 6:
            raise Conflict(f"allowed_weekdays must be 0-6 (Monday=0); got {weekday}")

    campaign = Campaign(
        tenant_id=principal.tenant_id,
        status=CampaignStatus.DRAFT,
        **payload.model_dump(),
    )
    db.add(campaign)
    await db.flush()

    await audit.record(
        db,
        action=AuditAction.CREATE,
        resource_type="campaign",
        resource_id=campaign.id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        description=f"created campaign '{campaign.name}'",
        changes={
            "agent_id": str(agent.id),
            "window": campaign.calling_window,
            "require_consent": campaign.require_consent,
        },
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return CampaignPublic.model_validate(campaign)


@router.get("/{campaign_id}", response_model=CampaignPublic)
async def get_campaign(
    campaign_id: uuid.UUID, principal: TenantPrincipal, db: DbSession
) -> CampaignPublic:
    if not principal.can("campaign:read"):
        raise Forbidden("missing permission campaign:read")
    return CampaignPublic.model_validate(await _load_campaign(db, principal.tenant_id, campaign_id))


@router.patch("/{campaign_id}", response_model=CampaignPublic)
async def update_campaign(
    campaign_id: uuid.UUID,
    payload: CampaignUpdate,
    principal: TenantPrincipal,
    db: DbSession,
) -> CampaignPublic:
    if not principal.can("campaign:write"):
        raise Forbidden("missing permission campaign:write")
    campaign = await _load_campaign(db, principal.tenant_id, campaign_id)

    if campaign.status is CampaignStatus.RUNNING:
        raise Conflict("pause the campaign before editing it")

    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(campaign, key, value)
    await db.commit()
    return CampaignPublic.model_validate(campaign)


@router.delete("/{campaign_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_campaign(
    campaign_id: uuid.UUID, principal: TenantPrincipal, db: DbSession
) -> None:
    if not principal.can("campaign:write"):
        raise Forbidden("missing permission campaign:write")
    campaign = await _load_campaign(db, principal.tenant_id, campaign_id)
    if campaign.status is CampaignStatus.RUNNING:
        raise Conflict("pause the campaign before deleting it")
    campaign.soft_delete()
    await audit.record(
        db,
        action=AuditAction.DELETE,
        resource_type="campaign",
        resource_id=campaign.id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        description=f"deleted campaign '{campaign.name}'",
    )


# --------------------------------------------------------------------------------------
# Contacts in a campaign
# --------------------------------------------------------------------------------------


@router.get("/{campaign_id}/contacts", response_model=Page[CampaignContactPublic])
async def list_campaign_contacts(
    campaign_id: uuid.UUID,
    principal: TenantPrincipal,
    db: DbSession,
    pagination: PaginationParams,
    contact_state: ContactState | None = Query(default=None, alias="state"),
) -> Page[CampaignContactPublic]:
    if not principal.can("campaign:read"):
        raise Forbidden("missing permission campaign:read")
    await _load_campaign(db, principal.tenant_id, campaign_id)

    conditions = [CampaignContact.campaign_id == campaign_id]
    if contact_state is not None:
        conditions.append(CampaignContact.state == contact_state)

    total = (
        await db.execute(select(func.count()).select_from(CampaignContact).where(*conditions))
    ).scalar_one()
    rows = (
        (
            await db.execute(
                select(CampaignContact)
                .where(*conditions)
                .order_by(CampaignContact.created_at)
                .limit(pagination.limit)
                .offset(pagination.offset)
            )
        )
        .scalars()
        .all()
    )
    return Page[CampaignContactPublic](
        items=[CampaignContactPublic.model_validate(row) for row in rows],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.post("/{campaign_id}/contacts", response_model=CampaignContactsAddResult)
async def add_campaign_contacts(
    campaign_id: uuid.UUID,
    payload: CampaignContactsAdd,
    principal: TenantPrincipal,
    db: DbSession,
) -> CampaignContactsAddResult:
    """Add contacts to a campaign, running the compliance filters as we go.

    Every skipped number carries a reason. "3 contacts were skipped" is not actionable;
    "3 contacts are on the do-not-call list" is.
    """
    if not principal.can("campaign:write"):
        raise Forbidden("missing permission campaign:write")
    campaign = await _load_campaign(db, principal.tenant_id, campaign_id)

    requested = 0
    added = 0
    skipped_detail: list[dict[str, Any]] = []

    def region() -> str:
        return (principal.tenant.country_code if principal.tenant else "DE") or "DE"

    for contact_id in payload.contact_ids:
        requested += 1
        contact = (
            await db.execute(
                select(Contact).where(
                    Contact.id == contact_id,
                    Contact.tenant_id == principal.tenant_id,
                    Contact.deleted_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        if contact is None:
            skipped_detail.append({"contact_id": str(contact_id), "reason": "contact not found"})
            continue

        evaluation = await call_service.evaluate_outbound(
            db,
            tenant=principal.tenant,
            agent=None,
            raw_phone=contact.phone,
            contact_id=contact.id,
            is_marketing=campaign.require_consent,
        )
        if not evaluation.allowed:
            skipped_detail.append(
                {
                    "contact_id": str(contact_id),
                    "phone": contact.phone,
                    "reason": evaluation.decision.detail,
                    "block": evaluation.decision.reason.value,
                }
            )
            continue

        if not payload.dry_run:
            db.add(
                CampaignContact(
                    tenant_id=principal.tenant_id,
                    campaign_id=campaign.id,
                    contact_id=contact.id,
                    phone=evaluation.e164 or contact.phone,
                    timezone=contact.timezone or payload.default_timezone,
                    state=ContactState.PENDING,
                    variables={**payload.variables, **(contact.custom_fields or {})},
                )
            )
        added += 1

    for raw in payload.phones:
        requested += 1
        evaluation = await call_service.evaluate_outbound(
            db,
            tenant=principal.tenant,
            agent=None,
            raw_phone=raw,
            is_marketing=campaign.require_consent,
        )
        if not evaluation.allowed:
            skipped_detail.append(
                {
                    "phone": raw,
                    "reason": evaluation.decision.detail,
                    "block": evaluation.decision.reason.value,
                }
            )
            continue
        if not payload.dry_run:
            db.add(
                CampaignContact(
                    tenant_id=principal.tenant_id,
                    campaign_id=campaign.id,
                    contact_id=None,
                    phone=evaluation.e164 or raw,
                    timezone=payload.default_timezone,
                    state=ContactState.PENDING,
                    variables=dict(payload.variables),
                )
            )
        added += 1

    if not payload.dry_run and added:
        campaign.total_contacts = (
            await db.execute(
                select(func.count())
                .select_from(CampaignContact)
                .where(CampaignContact.campaign_id == campaign.id)
            )
        ).scalar_one()
        await db.commit()

    return CampaignContactsAddResult(
        requested=requested,
        added=added,
        skipped=len(skipped_detail),
        skipped_detail=skipped_detail[:100],
        dry_run=payload.dry_run,
    )


# --------------------------------------------------------------------------------------
# Lifecycle
# --------------------------------------------------------------------------------------


@router.post("/{campaign_id}/start", response_model=CampaignActionResponse)
async def start_campaign(
    campaign_id: uuid.UUID,
    principal: TenantPrincipal,
    db: DbSession,
    request: Request,
    confirm: bool = Query(default=False),
    dry_run: bool = Query(default=True),
) -> CampaignActionResponse:
    """Run the pre-flight checks and, if everything passes, arm the campaign.

    ``dry_run=True`` by default. The caller must pass ``confirm=true`` to actually change state,
    because starting a campaign is an externally visible act.
    """
    if not principal.can("campaign:write"):
        raise Forbidden("missing permission campaign:write")

    campaign = await _load_campaign(db, principal.tenant_id, campaign_id)

    if campaign.status is CampaignStatus.RUNNING:
        return CampaignActionResponse(
            campaign_id=campaign.id,
            status=campaign.status.value,
            detail="campaign is already running",
        )
    if campaign.status is CampaignStatus.CANCELLED:
        raise Conflict("a cancelled campaign cannot be restarted; clone it instead")

    pending = (
        (
            await db.execute(
                select(CampaignContact).where(
                    CampaignContact.campaign_id == campaign.id,
                    CampaignContact.state == ContactState.PENDING,
                )
            )
        )
        .scalars()
        .all()
    )

    if not pending:
        raise Conflict("the campaign has no pending contacts to dial")

    # Re-check compliance for every pending contact. A number may have been added to the DNC list
    # between import and start, and that is exactly when it matters.
    blocked: list[dict[str, Any]] = []
    ready: list[CampaignContact] = []
    for row in pending:
        evaluation = await call_service.evaluate_outbound(
            db,
            tenant=principal.tenant,
            agent=None,
            raw_phone=row.phone,
            contact_id=row.contact_id,
            is_marketing=campaign.require_consent,
        )
        if evaluation.allowed:
            ready.append(row)
        else:
            blocked.append(
                {
                    "campaign_contact_id": str(row.id),
                    "phone": row.phone,
                    "reason": evaluation.decision.detail,
                    "block": evaluation.decision.reason.value,
                }
            )

    if dry_run or not confirm:
        return CampaignActionResponse(
            campaign_id=campaign.id,
            status=campaign.status.value,
            detail=(
                f"pre-flight complete: {len(ready)} contact(s) dialable, "
                f"{len(blocked)} blocked. Nothing was changed — pass confirm=true to start."
            ),
            compliance_checked=True,
        )

    ready_transport, transport_detail = await call_service.transport_ready()
    if not ready_transport:
        await audit.record(
            db,
            action=AuditAction.UPDATE,
            resource_type="campaign",
            resource_id=campaign.id,
            tenant_id=principal.tenant_id,
            actor_user_id=principal.user_id,
            description=f"campaign start refused: {transport_detail}",
            success=False,
            ip_address=request.client.host if request.client else None,
        )
        await db.commit()
        return CampaignActionResponse(
            campaign_id=campaign.id,
            status=campaign.status.value,
            detail=transport_detail,
            blocked_reason="transport_unavailable",
            compliance_checked=True,
            simulated=False,
        )

    # Named `blocked_row` rather than `row`: `row` is already bound to a `CampaignContact` by the
    # loop over `ready` below, and reusing the name made the two shapes indistinguishable.
    for blocked_row in blocked:
        target = next((r for r in pending if str(r.id) == blocked_row["campaign_contact_id"]), None)
        if target is not None:
            target.state = ContactState.SUPPRESSED
            target.skip_reason = blocked_row["reason"]

    for row in ready:
        row.state = ContactState.QUEUED
        row.next_attempt_at = utcnow()

    campaign.status = CampaignStatus.RUNNING
    campaign.start_at = campaign.start_at or utcnow()

    await audit.record(
        db,
        action=AuditAction.UPDATE,
        resource_type="campaign",
        resource_id=campaign.id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        description=f"started campaign '{campaign.name}' with {len(ready)} queued contact(s)",
        changes={"queued": len(ready), "suppressed": len(blocked)},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()

    return CampaignActionResponse(
        campaign_id=campaign.id,
        status=campaign.status.value,
        detail=(
            f"{len(ready)} contact(s) queued, {len(blocked)} suppressed. "
            "A voice worker must be running to place the calls."
        ),
        compliance_checked=True,
        simulated=False,
    )


@router.post("/{campaign_id}/pause", response_model=CampaignActionResponse)
async def pause_campaign(
    campaign_id: uuid.UUID, principal: TenantPrincipal, db: DbSession, request: Request
) -> CampaignActionResponse:
    if not principal.can("campaign:write"):
        raise Forbidden("missing permission campaign:write")
    campaign = await _load_campaign(db, principal.tenant_id, campaign_id)

    if campaign.status is not CampaignStatus.RUNNING:
        raise Conflict(f"campaign is {campaign.status.value}, not running")

    campaign.status = CampaignStatus.PAUSED
    await audit.record(
        db,
        action=AuditAction.UPDATE,
        resource_type="campaign",
        resource_id=campaign.id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        description=f"paused campaign '{campaign.name}'",
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return CampaignActionResponse(
        campaign_id=campaign.id, status=campaign.status.value, detail="paused"
    )


@router.post("/{campaign_id}/cancel", response_model=CampaignActionResponse)
async def cancel_campaign(
    campaign_id: uuid.UUID, principal: TenantPrincipal, db: DbSession, request: Request
) -> CampaignActionResponse:
    if not principal.can("campaign:write"):
        raise Forbidden("missing permission campaign:write")
    campaign = await _load_campaign(db, principal.tenant_id, campaign_id)

    campaign.status = CampaignStatus.CANCELLED
    campaign.end_at = utcnow()

    pending = (
        (
            await db.execute(
                select(CampaignContact).where(
                    CampaignContact.campaign_id == campaign.id,
                    CampaignContact.state.in_([ContactState.PENDING, ContactState.QUEUED]),
                )
            )
        )
        .scalars()
        .all()
    )
    for row in pending:
        row.state = ContactState.SKIPPED
        row.skip_reason = "campaign cancelled"

    await audit.record(
        db,
        action=AuditAction.UPDATE,
        resource_type="campaign",
        resource_id=campaign.id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        description=f"cancelled campaign '{campaign.name}'; {len(pending)} contact(s) released",
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return CampaignActionResponse(
        campaign_id=campaign.id,
        status=campaign.status.value,
        detail=f"cancelled; {len(pending)} contact(s) released",
    )


@router.get("/{campaign_id}/preflight")
async def campaign_preflight(
    campaign_id: uuid.UUID, principal: TenantPrincipal, db: DbSession
) -> dict[str, Any]:
    """What would happen if this campaign started right now."""
    if not principal.can("campaign:read"):
        raise Forbidden("missing permission campaign:read")
    campaign = await _load_campaign(db, principal.tenant_id, campaign_id)

    rows = (
        (
            await db.execute(
                select(CampaignContact).where(CampaignContact.campaign_id == campaign.id)
            )
        )
        .scalars()
        .all()
    )

    by_state: dict[str, int] = {}
    for row in rows:
        by_state[row.state.value] = by_state.get(row.state.value, 0) + 1

    transport_ok, transport_detail = await call_service.transport_ready()

    from app.compliance.engine import ComplianceEngine
    from app.services.call_service import build_policy

    engine = ComplianceEngine(build_policy(principal.tenant))
    hours = engine.check_calling_hours()

    return {
        "campaign_id": str(campaign.id),
        "status": campaign.status.value,
        "contacts_by_state": by_state,
        "total_contacts": len(rows),
        "calling_hours": {
            "allowed_now": hours.allowed,
            "detail": hours.detail,
            "next_allowed_at": hours.next_allowed_at.isoformat() if hours.next_allowed_at else None,
        },
        "transport": {"ready": transport_ok, "detail": transport_detail},
        "can_start": bool(
            by_state.get(ContactState.PENDING.value, 0) and transport_ok and hours.allowed
        ),
        "note": "preview only; nothing was dialled",
    }
