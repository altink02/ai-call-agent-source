"""Calendar API: the owner-facing appointment list (V2 §3/§10).

Read-only by design — bookings are created through the agent's authorised
booking tool, never through this endpoint, so the Calendar view cannot bypass
the server-owned confirmation flow.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from app.models.contact import Appointment, AppointmentStatus
from app.models.tenant import Tenant
from sqlalchemy import select


async def test_appointments_require_authentication(client: Any) -> None:
    response = client.get("/api/v1/calendar/appointments")
    assert response.status_code in (401, 403), response.text


async def test_appointments_list_returns_the_standard_envelope(
    client: Any, admin_session: dict[str, str]
) -> None:
    response = client.get("/api/v1/calendar/appointments", headers=admin_session)
    assert response.status_code == 200, response.text
    data = response.json()
    assert set(data) >= {"items", "total", "limit", "offset"}
    assert isinstance(data["items"], list)


async def test_appointments_in_the_window_are_returned(
    client: Any, admin_session: dict[str, str], db_session: Any
) -> None:
    tenant = (
        (await db_session.execute(select(Tenant).limit(1))).scalars().first()
    )
    assert tenant is not None
    start = datetime.now(UTC) + timedelta(days=3)
    row = Appointment(
        id=uuid.uuid4(),
        tenant_id=tenant.id,
        status=AppointmentStatus.CONFIRMED,
        start_at=start,
        end_at=start + timedelta(minutes=45),
        duration_minutes=45,
        service="Test service",
        notes="",
    )
    db_session.add(row)
    await db_session.commit()
    try:
        response = client.get("/api/v1/calendar/appointments", headers=admin_session)
        assert response.status_code == 200, response.text
        data = response.json()
        matched = [item for item in data["items"] if item["id"] == str(row.id)]
        assert matched, "a confirmed appointment inside the window must be listed"
        assert matched[0]["service"] == "Test service"
        assert matched[0]["status"] == "confirmed"
        assert matched[0]["duration_minutes"] == 45
    finally:
        await db_session.delete(row)
        await db_session.commit()


async def test_out_of_window_appointments_are_not_returned(
    client: Any, admin_session: dict[str, str], db_session: Any
) -> None:
    tenant = (
        (await db_session.execute(select(Tenant).limit(1))).scalars().first()
    )
    assert tenant is not None
    start = datetime.now(UTC) + timedelta(days=120)
    row = Appointment(
        id=uuid.uuid4(),
        tenant_id=tenant.id,
        status=AppointmentStatus.SCHEDULED,
        start_at=start,
        end_at=start + timedelta(minutes=30),
        duration_minutes=30,
        service="Far future",
        notes="",
    )
    db_session.add(row)
    await db_session.commit()
    try:
        response = client.get("/api/v1/calendar/appointments", headers=admin_session)
        assert response.status_code == 200, response.text
        data = response.json()
        assert all(item["id"] != str(row.id) for item in data["items"])
        # …but an explicit wider window shows it (the window is a default, not a limit)
        from urllib.parse import quote

        far = quote((start + timedelta(days=1)).isoformat())
        response = client.get(
            f"/api/v1/calendar/appointments?to={far}", headers=admin_session
        )
        assert response.status_code == 200, response.text
        assert any(item["id"] == str(row.id) for item in response.json()["items"])
    finally:
        await db_session.delete(row)
        await db_session.commit()
