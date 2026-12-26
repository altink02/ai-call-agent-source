"""V2 10 - operational calendar: availability, booking, reschedule, cancel.

Pinned behaviour:
* slots come ONLY from configured business hours (unconfigured = explicit
  capability gap, never invented opening times);
* booking is idempotent (idempotency_key replay returns the same row) and
  refuses overlaps (anti-double-book) without writing;
* reschedule/cancel are tenant-scoped and refuse terminal states;
* the agent's booking tool shares this exact implementation (covered by the
  services-level assertions below).
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from app.core.errors import BadRequest, Conflict
from app.services import appointments


@pytest.fixture(autouse=True)
async def _cleanup_bookings(db_session: Any):
    """Remove every appointment this module created (session DB is shared)."""
    from app.models.contact import Appointment
    from sqlalchemy import delete as _delete

    yield
    await db_session.execute(
        _delete(Appointment).where(Appointment.notes == "cal-book-test")
    )
    await db_session.commit()


@pytest.fixture(autouse=True)
async def _business_hours(db_session: Any):
    """Configure Mon-Fri 09:00-17:00 in the tenant timezone, then restore."""
    from app.models.tenant import Tenant
    from sqlalchemy import select

    tenant = (await db_session.execute(select(Tenant).limit(1))).scalars().first()
    assert tenant is not None
    original = dict(tenant.settings or {})
    hours = {
        "mon": {"open": "09:00", "close": "17:00"},
        "tue": {"open": "09:00", "close": "17:00"},
        "wed": {"open": "09:00", "close": "17:00"},
        "thu": {"open": "09:00", "close": "17:00"},
        "fri": {"open": "09:00", "close": "17:00"},
    }
    tenant.settings = {**original, "business_hours": hours, "holidays": []}
    await db_session.commit()
    yield tenant
    tenant.settings = original
    await db_session.commit()


def _weekday_slot(days_ahead: int = 3, hour: int = 12) -> datetime:
    """A tz-aware slot on a weekday, ``days_ahead`` days out at ``hour``.

    Each test in this module uses a distinct hour so bookings from different
    tests (and from the shared session database) can never collide.
    """
    day = datetime.now(UTC).date() + timedelta(days=days_ahead)
    while day.weekday() >= 5:
        day += timedelta(days=1)
    # The API refuses naive datetimes, so the offset is always explicit.
    return datetime(day.year, day.month, day.day, hour, 0, tzinfo=UTC)


async def test_settings_expose_and_validate_business_hours(
    client: Any, admin_session: dict[str, str]
) -> None:
    get = client.get("/api/v1/settings/business", headers=admin_session)
    assert get.status_code == 200, get.text
    assert get.json()["business_hours"], "the fixture must have stored hours"

    bad = client.patch(
        "/api/v1/settings/business",
        json={"business_hours": {"mon": {"open": "17:00", "close": "09:00"}}},
        headers=admin_session,
    )
    assert bad.status_code == 400, bad.text

    bad_key = client.patch(
        "/api/v1/settings/business",
        json={"business_hours": {"funday": {"open": "09:00", "close": "17:00"}}},
        headers=admin_session,
    )
    assert bad_key.status_code == 400, bad_key.text

    bad_holiday = client.patch(
        "/api/v1/settings/business",
        json={"holidays": ["not-a-date"]},
        headers=admin_session,
    )
    assert bad_holiday.status_code == 400, bad_holiday.text


async def test_slots_come_from_configured_hours(
    client: Any, admin_session: dict[str, str]
) -> None:
    response = client.get(
        "/api/v1/calendar/slots", params={"days": 14}, headers=admin_session
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["configured"] is True, body["detail"]
    assert body["slots"], "weekdays inside configured hours must yield slots"
    assert body["timezone"]
    now = datetime.now(UTC)
    for raw in body["slots"]:
        assert datetime.fromisoformat(raw) > now, raw


async def test_slots_report_missing_configuration_honestly(
    client: Any, admin_session: dict[str, str], db_session: Any
) -> None:
    from app.models.tenant import Tenant
    from sqlalchemy import select

    tenant = (await db_session.execute(select(Tenant).limit(1))).scalars().first()
    original = dict(tenant.settings or {})
    tenant.settings = {k: v for k, v in original.items() if k != "business_hours"}
    tenant.settings["business_hours"] = {}
    await db_session.commit()
    try:
        response = client.get(
            "/api/v1/calendar/slots", params={"days": 7}, headers=admin_session
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["configured"] is False
        assert body["slots"] == []
        assert "not configured" in body["detail"]
    finally:
        tenant.settings = original
        await db_session.commit()


async def test_book_replay_and_overlap_refusal(
    client: Any, admin_session: dict[str, str]
) -> None:
    start = _weekday_slot(3, 12)
    payload = {
        "start_at": start.isoformat(),
        "duration_minutes": 30,
        "service": "Consultation",
        "notes": "cal-book-test",
        "idempotency_key": "owner-key-1",
    }
    booked = client.post(
        "/api/v1/calendar/appointments", json=payload, headers=admin_session
    )
    assert booked.status_code == 201, booked.text
    first = booked.json()
    assert first["replayed"] is False
    assert first["status"] == "scheduled"

    # Idempotent replay: same key, same row, no duplicate.
    replay = client.post(
        "/api/v1/calendar/appointments", json=payload, headers=admin_session
    )
    assert replay.status_code == 201, replay.text
    assert replay.json()["id"] == first["id"]
    assert replay.json()["replayed"] is True

    # Overlap: different key, same time -> refused, nothing written.
    overlap = client.post(
        "/api/v1/calendar/appointments",
        json={**payload, "idempotency_key": "owner-key-2"},
        headers=admin_session,
    )
    assert overlap.status_code == 409, overlap.text
    assert "overlaps" in overlap.json()["error"]["message"]

    # The booked slot disappears from availability.
    slots = client.get(
        "/api/v1/calendar/slots", params={"days": 14}, headers=admin_session
    ).json()["slots"]
    assert start.isoformat() not in slots and start.isoformat().replace("+00:00", "+00:00") not in slots

    # Naive datetimes are refused (timezone honesty).
    naive = client.post(
        "/api/v1/calendar/appointments",
        json={"start_at": "2027-01-04T12:00:00"},
        headers=admin_session,
    )
    assert naive.status_code == 400, naive.text


def _advance_open_day(day: date) -> date:
    """Next open business day on/after *day* (weekends are closed).

    Regression fix (2026-12-26): the reschedule test derived its slots by
    raw ``+1``/``+2`` day arithmetic from a weekday — whenever the base
    slot landed Thu/Fri, ``+2`` (or ``+1``) fell on the closed weekend and
    the booking was refused 409. Derived days now advance over weekends
    exactly like ``_weekday_slot``.
    """
    while day.weekday() >= 5:
        day += timedelta(days=1)
    return day


async def test_reschedule_and_cancel_are_scoped_and_terminal_safe(
    client: Any, admin_session: dict[str, str]
) -> None:
    start = _weekday_slot(5, 14)
    booked = client.post(
        "/api/v1/calendar/appointments",
        json={
            "start_at": start.isoformat(),
            "duration_minutes": 45,
            "notes": "cal-book-test",
        },
        headers=admin_session,
    )
    assert booked.status_code == 201, booked.text
    appt_id = booked.json()["id"]

    new_start = datetime.combine(
        _advance_open_day(start.date() + timedelta(days=1)), start.timetz()
    )
    moved = client.patch(
        f"/api/v1/calendar/appointments/{appt_id}",
        json={"start_at": new_start.isoformat()},
        headers=admin_session,
    )
    assert moved.status_code == 200, moved.text
    assert moved.json()["status"] == "rescheduled"
    assert moved.json()["start_at"] == new_start.isoformat()

    # Rescheduling onto an occupied time is refused. The "other" booking
    # sits on a LATER open day than new_start (weekends skipped).
    other_day = _advance_open_day(start.date() + timedelta(days=2))
    while other_day <= new_start.date():
        other_day = _advance_open_day(other_day + timedelta(days=1))
    other_start = datetime.combine(other_day, start.timetz())
    other = client.post(
        "/api/v1/calendar/appointments",
        json={
            "start_at": other_start.isoformat(),
            "notes": "cal-book-test",
        },
        headers=admin_session,
    )
    assert other.status_code == 201, other.text
    clash = client.patch(
        f"/api/v1/calendar/appointments/{other.json()['id']}",
        json={"start_at": new_start.isoformat()},
        headers=admin_session,
    )
    assert clash.status_code == 409, clash.text

    cancelled = client.post(
        f"/api/v1/calendar/appointments/{appt_id}/cancel", headers=admin_session
    )
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"

    # Cancelled rows free the slot: the other appointment can move there.
    moved_again = client.patch(
        f"/api/v1/calendar/appointments/{other.json()['id']}",
        json={"start_at": new_start.isoformat()},
        headers=admin_session,
    )
    assert moved_again.status_code == 200, moved_again.text

    # Cancel again = idempotent replay, not an error.
    again = client.post(
        f"/api/v1/calendar/appointments/{appt_id}/cancel", headers=admin_session
    )
    assert again.status_code == 200, again.text
    assert again.json()["replayed"] is True

    # Unknown id is a 404, never a silent success.
    missing = client.post(
        "/api/v1/calendar/appointments/00000000-0000-0000-0000-000000000001/cancel",
        headers=admin_session,
    )
    assert missing.status_code == 404, missing.text


async def test_services_level_invariants(db_session: Any) -> None:
    """Direct checks of the shared implementation (tool + API both use it)."""
    from app.models.tenant import Tenant
    from sqlalchemy import select

    tenant = (await db_session.execute(select(Tenant).limit(1))).scalars().first()
    assert tenant is not None

    # slots_between honours holidays and existing bookings.
    day = datetime.now(UTC).date() + timedelta(days=7)
    while day.weekday() >= 5:
        day += timedelta(days=1)
    holiday = day.isoformat()
    slots = appointments.slots_between(
        tz="UTC",
        hours={k: {"open": "09:00", "close": "12:00"} for k in ("mon", "tue", "wed", "thu", "fri")},
        holidays=[holiday],
        day_from=day,
        days=1,
        duration_minutes=60,
        existing=[],
    )
    assert slots == [], "a holiday must yield zero slots"

    taken_start = datetime(day.year, day.month, day.day, 10, 0, tzinfo=UTC)
    slots = appointments.slots_between(
        tz="UTC",
        hours={"mon": {"open": "09:00", "close": "12:00"}, "tue": {"open": "09:00", "close": "12:00"},
               "wed": {"open": "09:00", "close": "12:00"}, "thu": {"open": "09:00", "close": "12:00"},
               "fri": {"open": "09:00", "close": "12:00"}},
        holidays=[],
        day_from=day,
        days=1,
        duration_minutes=60,
        existing=[(taken_start, taken_start + timedelta(hours=1))],
    )
    assert all(s != taken_start for s in slots), "an occupied hour must not be offered"

    # Overlap detection refuses double-booking at the service level.
    start = datetime(day.year, day.month, day.day, 14, 0, tzinfo=UTC)
    created = await appointments.book(
        db_session,
        tenant.id,
        start_at=start,
        duration_minutes=30,
        notes="cal-book-test",
        external_id="svc-test-1",
    )
    assert created["replayed"] is False
    with pytest.raises(Conflict):
        await appointments.book(
            db_session, tenant.id, start_at=start + timedelta(minutes=10), duration_minutes=30
        )
    # Idempotent replay at service level.
    replayed = await appointments.book(
        db_session, tenant.id, start_at=start, duration_minutes=30, external_id="svc-test-1"
    )
    assert replayed["id"] == created["id"]
    assert replayed["replayed"] is True

    # Naive datetimes are refused, not silently localised.
    with pytest.raises(BadRequest):
        await appointments.book(
            db_session, tenant.id, start_at=datetime(2027, 3, 1, 14, 0), duration_minutes=30
        )

    # Cleanup: cancel the row this test created.
    import uuid as _uuid

    await appointments.cancel(db_session, tenant.id, _uuid.UUID(created["id"]))


async def test_booking_refuses_holidays_outside_hours_and_past(
    client: Any, admin_session: dict[str, str], db_session: Any, _business_hours: Any
) -> None:
    """Holidays, closed weekdays, outside-hours and past times never book."""
    tenant = _business_hours
    holiday_day = datetime.now(UTC).date() + timedelta(days=5)
    while holiday_day.weekday() >= 5:
        holiday_day += timedelta(days=1)
    original = dict(tenant.settings or {})
    tenant.settings = {**original, "holidays": [holiday_day.isoformat()]}
    await db_session.commit()
    try:
        holiday_dt = datetime(
            holiday_day.year, holiday_day.month, holiday_day.day, 10, 0, tzinfo=UTC
        )
        r = client.post(
            "/api/v1/calendar/appointments",
            headers=admin_session,
            json={"start_at": holiday_dt.isoformat(), "service": "cal-book-test"},
        )
        assert r.status_code == 409, r.text

        outside = datetime.now(UTC).date() + timedelta(days=4)
        while outside.weekday() >= 5:
            outside += timedelta(days=1)
        # 20:00 UTC = 21:00 Berlin, outside 09:00-17:00
        out_dt = datetime(outside.year, outside.month, outside.day, 20, 0, tzinfo=UTC)
        r2 = client.post(
            "/api/v1/calendar/appointments",
            headers=admin_session,
            json={"start_at": out_dt.isoformat(), "service": "cal-book-test"},
        )
        assert r2.status_code == 409, r2.text

        past = datetime.now(UTC) - timedelta(days=1)
        r3 = client.post(
            "/api/v1/calendar/appointments",
            headers=admin_session,
            json={"start_at": past.isoformat(), "service": "cal-book-test"},
        )
        assert r3.status_code == 409, r3.text
    finally:
        tenant.settings = original
        await db_session.commit()


async def test_booking_tool_returns_guard_evidence(
    db_session: Any, tenant_id: str, _business_hours: Any
) -> None:
    """A stored booking produces Evidence(action, record_id, reference, status)
    so the output guard can speak the canonical confirmation (never a false
    'nothing saved' or an unverified claim)."""
    import uuid as _uuid
    from types import SimpleNamespace

    from app.agent.fact_guard import FactIndex, TurnGuard, evidence_from_executions
    from app.services.tool_catalogue import get_tool_registry
    from app.services.tool_services import build_tool_services
    from tool_sdk import ToolContext

    tenant = _uuid.UUID(tenant_id)
    day = datetime.now(UTC).date() + timedelta(days=6)
    while day.weekday() >= 5:
        day += timedelta(days=1)
    start = datetime(day.year, day.month, day.day, 11, 0, tzinfo=UTC)
    ctx = ToolContext(
        tenant_id=tenant_id,
        language="de",
        permissions=frozenset({"*"}),
        confirmed=True,
        services=build_tool_services(db_session, tenant),
    )
    result = await get_tool_registry().execute(
        "book_appointment",
        {"start_at": start.isoformat(), "service": "cal-book-test"},
        ctx,
    )
    assert result.ok, result.error
    assert result.data["action"] == "appointment_booked"
    assert result.data["record_id"]
    # V2.1 O3: reference is the spoken business-local wall clock; start_at
    # keeps the full stored UTC instant.
    assert result.data["reference"] == result.data["start_at"].replace("T", " ")[:16]
    assert "T" not in result.data["reference"]
    assert result.data["status"] == "scheduled"
    execution = SimpleNamespace(
        ok=True, simulated=False, name="book_appointment", result=result.data
    )
    evidence = evidence_from_executions([execution])
    assert any(e.action == "appointment_booked" and e.reference for e in evidence)
    guard = TurnGuard(
        index=FactIndex.from_facts({"services": [], "opening_hours": {}, "exceptions": []}),
        language="de",
        timezone="Europe/Berlin",
    )
    out = guard.approve("Der Termin ist gebucht.", evidence)
    assert "gebucht" in out and result.data["reference"] in out
    # cleanup the stored row
    await appointments.cancel(db_session, tenant, _uuid.UUID(result.data["id"]))
