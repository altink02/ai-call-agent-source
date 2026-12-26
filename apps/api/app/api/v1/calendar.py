"""Calendar: owner-facing appointment list, booking and maintenance (V2 §3, §10).

Owner actions (book / reschedule / cancel) are explicit owner intent — they do
not impersonate a customer claim, so they do not bypass FactGuard, and they
share ONE implementation with the agent's booking tool
(``app.services.appointments``): anti-double-book overlap checks, idempotent
replay via ``idempotency_key``, and honest refusal when the slot is taken.
Nothing here can mark a customer's booking as confirmed — that remains the
server-owned confirmation flow.

Availability comes from the tenant's configured business hours
(Settings → Business & Timezone). When they are unconfigured, slot requests
report the missing capability instead of inventing opening times.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.deps import DbSession, PaginationParams, TenantPrincipal
from app.core.errors import BadRequest, Forbidden, NotFound
from app.models.contact import Appointment, AppointmentStatus
from app.models.tenant import Tenant
from app.schemas.common import Page
from app.schemas.contact import AppointmentPublic
from app.services import appointments as appointment_service

router = APIRouter(prefix="/calendar", tags=["calendar"])


class BookAppointmentRequest(BaseModel):
    start_at: datetime
    duration_minutes: int = Field(default=30, ge=5, le=600)
    service: str | None = Field(default=None, max_length=200)
    notes: str = Field(default="", max_length=2000)
    contact_id: uuid.UUID | None = None
    idempotency_key: str | None = Field(default=None, max_length=120)


class RescheduleRequest(BaseModel):
    start_at: datetime
    duration_minutes: int | None = Field(default=None, ge=5, le=600)


class SlotsResponse(BaseModel):
    slots: list[datetime]
    timezone: str
    configured: bool = True
    detail: str = ""


@router.get("/slots", response_model=SlotsResponse)
async def available_slots(
    principal: TenantPrincipal,
    db: DbSession,
    days: int = Query(default=7, ge=1, le=30),
    duration_minutes: int = Query(default=30, ge=5, le=600),
    date_from: datetime | None = Query(default=None, alias="from"),
) -> SlotsResponse:
    """Bookable slots from the tenant's configured business hours."""
    if not principal.can("contact:read"):
        raise Forbidden("missing permission contact:read")
    day_from = date_from.date() if date_from else None
    tenant = (
        (await db.execute(select(Tenant).where(Tenant.id == principal.tenant_id)))
        .scalars()
        .first()
    )
    tz = str(tenant.timezone if tenant else "UTC") or "UTC"
    try:
        slots = await appointment_service.list_slots(
            db,
            principal.tenant_id,
            day_from=day_from,
            days=days,
            duration_minutes=duration_minutes,
        )
    except appointment_service.AvailabilityNotConfigured as exc:
        return SlotsResponse(slots=[], timezone=tz, configured=False, detail=str(exc))
    return SlotsResponse(slots=slots, timezone=tz, configured=True)


@router.post("/appointments", status_code=201)
async def book_appointment(
    payload: BookAppointmentRequest,
    principal: TenantPrincipal,
    db: DbSession,
) -> dict[str, Any]:
    """Owner booking: explicit intent, idempotent, refuses overlaps."""
    if not principal.can("contact:write"):
        raise Forbidden("missing permission contact:write")
    if payload.start_at.tzinfo is None:
        raise BadRequest("start_at must include a timezone offset (e.g. 2026-12-22T10:00+01:00)")
    if payload.contact_id is not None:
        from app.models.contact import Contact

        owned = (
            (
                await db.execute(
                    select(Contact).where(
                        Contact.id == payload.contact_id,
                        Contact.tenant_id == principal.tenant_id,
                        Contact.deleted_at.is_(None),
                    )
                )
            )
            .scalars()
            .first()
        )
        if owned is None:
            raise BadRequest("contact not found in this organisation")
    return await appointment_service.book(
        db,
        principal.tenant_id,
        start_at=payload.start_at,
        duration_minutes=payload.duration_minutes,
        service=payload.service,
        notes=payload.notes,
        contact_id=payload.contact_id,
        external_id=payload.idempotency_key,
    )


@router.patch("/appointments/{appointment_id}")
async def reschedule_appointment(
    appointment_id: uuid.UUID,
    payload: RescheduleRequest,
    principal: TenantPrincipal,
    db: DbSession,
) -> dict[str, Any]:
    if not principal.can("contact:write"):
        raise Forbidden("missing permission contact:write")
    if payload.start_at.tzinfo is None:
        raise BadRequest("start_at must include a timezone offset")
    try:
        return await appointment_service.reschedule(
            db,
            principal.tenant_id,
            appointment_id,
            start_at=payload.start_at,
            duration_minutes=payload.duration_minutes,
        )
    except NotFound as exc:
        raise NotFound(str(exc)) from exc


@router.post("/appointments/{appointment_id}/cancel")
async def cancel_appointment(
    appointment_id: uuid.UUID,
    principal: TenantPrincipal,
    db: DbSession,
) -> dict[str, Any]:
    if not principal.can("contact:write"):
        raise Forbidden("missing permission contact:write")
    return await appointment_service.cancel(db, principal.tenant_id, appointment_id)


@router.get("/appointments", response_model=Page[AppointmentPublic])
async def list_appointments(
    principal: TenantPrincipal,
    db: DbSession,
    pagination: PaginationParams,
    date_from: datetime | None = Query(default=None, alias="from"),
    date_to: datetime | None = Query(default=None, alias="to"),
    status_filter: AppointmentStatus | None = Query(default=None, alias="status"),
) -> Page[AppointmentPublic]:
    """List this tenant's appointments, newest window first.

    Defaults to a ±30-day window around now so the Calendar opens on real
    upcoming work instead of the whole table.
    """
    if not principal.can("contact:read"):
        raise Forbidden("missing permission contact:read")

    now = datetime.now(UTC)
    window_from = date_from or (now - timedelta(days=30))
    window_to = date_to or (now + timedelta(days=30))

    conditions = [
        Appointment.tenant_id == principal.tenant_id,
        Appointment.deleted_at.is_(None),
        Appointment.start_at >= window_from,
        Appointment.start_at <= window_to,
    ]
    if status_filter is not None:
        conditions.append(Appointment.status == status_filter)

    stmt = select(Appointment).where(*conditions).order_by(Appointment.start_at.asc())
    total = len((await db.execute(select(Appointment.id).where(*conditions))).scalars().all())
    rows = (
        await db.execute(stmt.offset(pagination.offset).limit(pagination.limit))
    ).scalars().all()

    return Page[AppointmentPublic](
        items=[AppointmentPublic.model_validate(row) for row in rows],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )
