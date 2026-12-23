"""Calendar: the owner-facing appointment list (ARENA MASTER PROMPT V2 §3, §10).

Read-only listing for the Calendar destination. Bookings are created through the
agent's authorised booking tool (server-owned confirmation, idempotent
reference) — this endpoint never creates or mutates an appointment, so the
owner's calendar view cannot bypass the confirmation flow.

Availability configuration (services, weekly hours, holidays) does not exist in
the product yet; the frontend says so honestly instead of implying that opening
hours are bookable slots.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Query
from sqlalchemy import select

from app.api.deps import DbSession, PaginationParams, TenantPrincipal
from app.core.errors import Forbidden
from app.models.contact import Appointment, AppointmentStatus
from app.schemas.common import Page
from app.schemas.contact import AppointmentPublic

router = APIRouter(prefix="/calendar", tags=["calendar"])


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
