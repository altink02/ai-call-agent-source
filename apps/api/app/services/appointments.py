"""Appointment availability and booking — one implementation for both paths.

Two callers share this module so the owner's Calendar actions and the agent's
authorised booking tool cannot disagree about what "booked" means:

* ``POST /calendar/appointments`` (+ reschedule/cancel) — owner intent;
* the ``list_available_slots`` / ``book_appointment`` tools — customer intent
  under the server-owned confirmation flow.

Invariants enforced here, not by callers:

* **Anti-double-book** — a booking whose interval overlaps an existing
  non-terminal appointment of the same tenant is refused with an honest
  error; nothing is written.
* **Idempotency** — ``external_id`` (owner idempotency key, or the tool's
  derived key) replays return the SAME stored appointment instead of a
  duplicate.
* **Timezone honesty** — business hours are read from the tenant's stored
  settings (``business_hours``/``holidays``) and evaluated in the tenant's
  timezone. When hours are not configured, availability is reported as an
  unconfigured capability — never as a guess of opening times.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BadRequest, Conflict, NotFound
from app.models.contact import Appointment, AppointmentStatus
from app.models.tenant import Tenant

#: Statuses that still occupy a slot (terminal/cancelled ones do not).
BLOCKING_STATUSES = (
    AppointmentStatus.SCHEDULED,
    AppointmentStatus.CONFIRMED,
    AppointmentStatus.RESCHEDULED,
)

#: Weekday key inside ``business_hours`` (0 = Monday … 6 = Sunday), matching
#: ``datetime.date.weekday()``.
_WEEKDAY_KEYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


class AvailabilityNotConfigured(Exception):
    """Business hours/holidays have never been set for this organisation."""


async def _tenant(db: AsyncSession, tenant_id: uuid.UUID) -> Tenant:
    row = (
        await db.execute(select(Tenant).where(Tenant.id == tenant_id))
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("tenant not found")
    return row


def business_hours_of(tenant: Tenant) -> dict[str, Any]:
    settings = dict(tenant.settings or {})
    hours = settings.get("business_hours")
    holidays = settings.get("holidays")
    return {
        "timezone": tenant.timezone or "UTC",
        "hours": hours if isinstance(hours, dict) else {},
        "holidays": [str(h) for h in holidays] if isinstance(holidays, list) else [],
    }


def _parse_hhmm(value: Any) -> time | None:
    if not isinstance(value, str) or ":" not in value:
        return None
    try:
        hh, mm = value.split(":", 1)
        return time(int(hh), int(mm))
    except ValueError:
        return None


def slots_between(
    *,
    tz: str,
    hours: dict[str, Any],
    holidays: list[str],
    day_from: date,
    days: int,
    duration_minutes: int,
    existing: list[tuple[datetime, datetime]],
) -> list[datetime]:
    """Working-hours slots for ``days`` days, minus holidays and overlaps."""
    zone = ZoneInfo(tz)
    holiday_set = set(holidays)
    out: list[datetime] = []
    for offset in range(max(days, 0)):
        day = day_from + timedelta(days=offset)
        if day.isoformat() in holiday_set:
            continue
        window = hours.get(_WEEKDAY_KEYS[day.weekday()])
        if not isinstance(window, dict):
            continue
        open_t = _parse_hhmm(window.get("open"))
        close_t = _parse_hhmm(window.get("close"))
        if open_t is None or close_t is None or close_t <= open_t:
            continue
        cursor = datetime.combine(day, open_t, tzinfo=zone)
        end_of_day = datetime.combine(day, close_t, tzinfo=zone)
        step = timedelta(minutes=duration_minutes)
        while cursor + step <= end_of_day:
            slot_end = cursor + step
            if not any(cursor < ex_end and slot_end > ex_start for ex_start, ex_end in existing):
                out.append(cursor)
            cursor += step
    return out


async def _existing_intervals(
    db: AsyncSession, tenant_id: uuid.UUID, *, horizon_from: datetime, horizon_to: datetime
) -> list[tuple[datetime, datetime]]:
    rows = (
        (
            await db.execute(
                select(Appointment.start_at, Appointment.end_at).where(
                    Appointment.tenant_id == tenant_id,
                    Appointment.deleted_at.is_(None),
                    Appointment.status.in_(BLOCKING_STATUSES),
                    Appointment.start_at < horizon_to,
                    Appointment.end_at > horizon_from,
                )
            )
        )
        .all()
    )
    return [(r[0], r[1]) for r in rows]


async def list_slots(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    *,
    day_from: date | None = None,
    days: int = 7,
    duration_minutes: int = 30,
) -> list[datetime]:
    """Bookable slots. Raises AvailabilityNotConfigured when hours are absent."""
    tenant = await _tenant(db, tenant_id)
    config = business_hours_of(tenant)
    if not config["hours"]:
        raise AvailabilityNotConfigured(
            "business hours are not configured — set them under Settings → "
            "Business & Timezone before offering slots"
        )
    start_day = day_from or datetime.now(ZoneInfo(config["timezone"])).date()
    horizon_from = datetime(start_day.year, start_day.month, start_day.day, tzinfo=ZoneInfo(config["timezone"]))
    horizon_to = horizon_from + timedelta(days=max(days, 1))
    existing = await _existing_intervals(
        db, tenant_id, horizon_from=horizon_from, horizon_to=horizon_to
    )
    slots = slots_between(
        tz=config["timezone"],
        hours=config["hours"],
        holidays=config["holidays"],
        day_from=start_day,
        days=days,
        duration_minutes=duration_minutes,
        existing=existing,
    )
    # Today's already-elapsed times must never be offered as bookable slots.
    now = datetime.now(ZoneInfo(config["timezone"]))
    return [slot for slot in slots if slot > now]


def assert_within_hours(config: dict[str, Any], start_at: datetime, end_at: datetime) -> None:
    """Refuse out-of-hours, holiday, closed-day and past bookings.

    Shared by ``book`` and ``reschedule`` so an agent cannot move an
    appointment onto a holiday or outside opening hours — the same rule the
    owner's Calendar API applies. No-op when hours have never been configured.
    """
    if not config["hours"]:
        return
    zone = ZoneInfo(config["timezone"])
    local_start = start_at.astimezone(zone)
    local_end = end_at.astimezone(zone)
    if local_start.date().isoformat() in set(config["holidays"]):
        raise Conflict("that date is a configured holiday — pick another day")
    window = config["hours"].get(_WEEKDAY_KEYS[local_start.weekday()])
    if not isinstance(window, dict):
        raise Conflict("the business is closed on that weekday — pick another day")
    open_t = _parse_hhmm(window.get("open"))
    close_t = _parse_hhmm(window.get("close"))
    if (
        open_t is None
        or close_t is None
        or local_start.time() < open_t
        or local_end.date() != local_start.date()
        or local_end.time() > close_t
    ):
        raise Conflict(
            f"that time is outside business hours ({window.get('open')}–{window.get('close')})"
        )
    if start_at <= datetime.now(zone):
        raise Conflict("that time is in the past — pick a future slot")


async def book(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    *,
    start_at: datetime,
    duration_minutes: int = 30,
    service: str | None = None,
    notes: str = "",
    contact_id: uuid.UUID | None = None,
    call_id: uuid.UUID | None = None,
    external_id: str | None = None,
) -> dict[str, Any]:
    """Create (or idempotently replay) one appointment. Overlaps are refused."""
    if duration_minutes < 5 or duration_minutes > 600:
        raise BadRequest("duration_minutes must be between 5 and 600")
    if start_at.tzinfo is None:
        raise BadRequest("start_at must include a timezone offset")

    # Idempotent replay first: the same key returns the stored row.
    if external_id:
        existing = (
            (
                await db.execute(
                    select(Appointment).where(
                        Appointment.tenant_id == tenant_id,
                        Appointment.external_id == external_id,
                        Appointment.deleted_at.is_(None),
                    )
                )
            )
            .scalars()
            .first()
        )
        if existing is not None:
            return _public(existing, replayed=True)

    end_at = start_at + timedelta(minutes=duration_minutes)

    # Opening hours / holidays / past-time guard. When business hours are
    # configured they are authoritative for agent and owner bookings alike:
    # a holiday or out-of-hours request must never become a stored appointment
    # just because the slot does not overlap another booking.
    tenant = await _tenant(db, tenant_id)
    config = business_hours_of(tenant)
    assert_within_hours(config, start_at, end_at)

    overlap = (
        (
            await db.execute(
                select(Appointment).where(
                    Appointment.tenant_id == tenant_id,
                    Appointment.deleted_at.is_(None),
                    Appointment.status.in_(BLOCKING_STATUSES),
                    Appointment.start_at < end_at,
                    Appointment.end_at > start_at,
                )
            )
        )
        .scalars()
        .first()
    )
    if overlap is not None:
        raise Conflict(
            "that time overlaps an existing appointment "
            f"({overlap.start_at.isoformat()}–{overlap.end_at.isoformat()}) — "
            "pick another slot"
        )

    row = Appointment(
        tenant_id=tenant_id,
        contact_id=contact_id,
        call_id=call_id,
        service=service,
        status=AppointmentStatus.SCHEDULED,
        start_at=start_at,
        end_at=end_at,
        duration_minutes=duration_minutes,
        external_id=external_id,
        notes=notes,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return _public(row, replayed=False)


async def reschedule(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    appointment_id: uuid.UUID,
    *,
    start_at: datetime,
    duration_minutes: int | None = None,
) -> dict[str, Any]:
    row = await _get_owned(db, tenant_id, appointment_id)
    if row.status in (AppointmentStatus.CANCELLED, AppointmentStatus.COMPLETED):
        raise Conflict(f"appointment is {row.status.value} and cannot be rescheduled")
    minutes = duration_minutes or row.duration_minutes
    if start_at.tzinfo is None:
        raise BadRequest("start_at must include a timezone offset")
    end_at = start_at + timedelta(minutes=minutes)

    # Same rules as booking: a reschedule may never land on a holiday, outside
    # opening hours, on a closed day, or in the past.
    tenant = await _tenant(db, tenant_id)
    assert_within_hours(business_hours_of(tenant), start_at, end_at)

    overlap = (
        (
            await db.execute(
                select(Appointment).where(
                    Appointment.tenant_id == tenant_id,
                    Appointment.id != row.id,
                    Appointment.deleted_at.is_(None),
                    Appointment.status.in_(BLOCKING_STATUSES),
                    Appointment.start_at < end_at,
                    Appointment.end_at > start_at,
                )
            )
        )
        .scalars()
        .first()
    )
    if overlap is not None:
        raise Conflict(
            "the new time overlaps an existing appointment "
            f"({overlap.start_at.isoformat()}–{overlap.end_at.isoformat()})"
        )

    row.start_at = start_at
    row.end_at = end_at
    row.duration_minutes = minutes
    row.status = AppointmentStatus.RESCHEDULED
    await db.commit()
    await db.refresh(row)
    return _public(row, replayed=False)


async def cancel(
    db: AsyncSession, tenant_id: uuid.UUID, appointment_id: uuid.UUID
) -> dict[str, Any]:
    row = await _get_owned(db, tenant_id, appointment_id)
    if row.status == AppointmentStatus.CANCELLED:
        return _public(row, replayed=True)
    if row.status == AppointmentStatus.COMPLETED:
        raise Conflict("a completed appointment cannot be cancelled")
    row.status = AppointmentStatus.CANCELLED
    await db.commit()
    await db.refresh(row)
    return _public(row, replayed=False)


async def _get_owned(
    db: AsyncSession, tenant_id: uuid.UUID, appointment_id: uuid.UUID
) -> Appointment:
    row = (
        (
            await db.execute(
                select(Appointment).where(
                    Appointment.id == appointment_id,
                    Appointment.tenant_id == tenant_id,
                    Appointment.deleted_at.is_(None),
                )
            )
        )
        .scalars()
        .first()
    )
    if row is None:
        raise NotFound("appointment not found")
    return row


def _public(row: Appointment, *, replayed: bool) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "status": row.status.value,
        "start_at": row.start_at.isoformat(),
        "end_at": row.end_at.isoformat(),
        "duration_minutes": row.duration_minutes,
        "service": row.service,
        "notes": row.notes,
        "external_id": row.external_id,
        "contact_id": str(row.contact_id) if row.contact_id else None,
        "replayed": replayed,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


__all__ = [
    "BLOCKING_STATUSES",
    "AvailabilityNotConfigured",
    "assert_within_hours",
    "book",
    "business_hours_of",
    "cancel",
    "list_slots",
    "reschedule",
    "slots_between",
]
