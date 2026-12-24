"""V2 §4 — agent appointment tools: find / reschedule / cancel.

All three delegate to ``app.services.appointments`` — the SAME implementation
the owner's Calendar API uses — so agent and owner paths share anti-double-book,
holiday/opening-hours, past-time, tenant-scope and idempotency rules.

Pinned behaviour:
* find requires a linked customer record (verification anchor) and returns the
  STORED rows — verified independently of anything spoken;
* reschedule/cancel require the server-owned confirmation flag (registry gate)
  and are refused when the appointment belongs to a different customer record,
  when the caller is unidentified, or when the record has no customer link;
* reschedule honours holidays, closed weekdays, opening hours and past times;
* cancel is idempotent and never resurrects a terminal row;
* FactGuard binds "cancelled/rescheduled" claims to this turn's tool evidence.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from app.agent.fact_guard import Evidence, FactIndex, TurnGuard
from app.models.contact import Appointment, AppointmentStatus, Contact
from app.services import appointments
from app.services.tool_catalogue import get_tool_registry
from app.services.tool_services import build_tool_services
from sqlalchemy import delete as _delete
from sqlalchemy import select
from tool_sdk import ToolContext


@pytest.fixture(autouse=True)
async def _isolate(db_session: Any):
    yield
    await db_session.execute(_delete(Appointment).where(Appointment.notes == "agent-tools-test"))
    await db_session.execute(
        _delete(Contact).where(Contact.first_name == "Test", Contact.last_name == "Caller")
    )
    await db_session.commit()


@pytest.fixture(autouse=True)
async def _business_hours(db_session: Any):
    from app.models.tenant import Tenant

    tenant = (await db_session.execute(select(Tenant).limit(1))).scalars().first()
    assert tenant is not None
    original = dict(tenant.settings or {})
    hours = {day: {"open": "09:00", "close": "17:00"} for day in ("mon", "tue", "wed", "thu", "fri")}
    tenant.settings = {**original, "business_hours": hours, "holidays": []}
    await db_session.commit()
    yield tenant
    tenant.settings = original
    await db_session.commit()


def _weekday(days_ahead: int, hour: int) -> datetime:
    day = datetime.now(UTC).date() + timedelta(days=days_ahead)
    while day.weekday() >= 5:
        day += timedelta(days=1)
    return datetime(day.year, day.month, day.day, hour, 0, tzinfo=UTC)


def _T(value: Any) -> uuid.UUID:
    """The conftest tenant fixture yields a string id; models need uuid.UUID."""
    return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))


async def _contact(db: Any, tenant_id: Any, _phone: str = "") -> Contact:
    # unique per call: contacts.phone is unique per tenant and parametrized tests
    # run this fixture body more than once against the same database.
    phone = f"+4915{uuid.uuid4().int % 10**9:09d}"
    row = Contact(tenant_id=_T(tenant_id), first_name="Test", last_name="Caller", phone=phone)
    db.add(row)
    await db.flush()
    await db.refresh(row)
    return row


def _ctx(services: dict[str, Any], tenant_id: Any, *, contact_id: Any = None, language: str = "de") -> ToolContext:
    return ToolContext(
        tenant_id=str(tenant_id),
        contact_id=str(contact_id) if contact_id else None,
        language=language,
        permissions=frozenset({"*"}),
        confirmed=True,
        services=services,
    )


async def _book(db: Any, tenant_id: Any, start: datetime, *, contact_id: uuid.UUID | None) -> dict[str, Any]:
    return await appointments.book(
        db,
        _T(tenant_id),
        start_at=start,
        duration_minutes=30,
        contact_id=contact_id,
        notes="agent-tools-test",
        external_id=f"agt-{uuid.uuid4().hex[:8]}",
    )


# --------------------------------------------------------------------------------------
# find
# --------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_find_requires_linked_customer_record(db_session: Any, tenant_id: uuid.UUID) -> None:
    services = build_tool_services(db_session, _T(tenant_id), timezone="Europe/Berlin")
    result = await get_tool_registry().execute(
        "list_customer_appointments", {}, _ctx(services, tenant_id)
    )
    assert result.ok is False
    assert "verifiziert" in (result.spoken or "") or "verify" in (result.error or "").lower()


@pytest.mark.asyncio
async def test_find_returns_stored_rows_verified_independently(
    db_session: Any, tenant_id: uuid.UUID
) -> None:
    contact = await _contact(db_session, tenant_id, "+491511000001")
    stored = await _book(db_session, tenant_id, _weekday(4, 11), contact_id=contact.id)
    services = build_tool_services(db_session, _T(tenant_id), timezone="Europe/Berlin"
    )
    result = await get_tool_registry().execute(
        "list_customer_appointments", {"days": 14}, _ctx(services, tenant_id, contact_id=contact.id)
    )
    assert result.ok, result.error
    # independent of speech: the returned ids are real rows in the database
    ids = [a["id"] for a in result.data["appointments"]]
    assert stored["id"] in ids
    row = (
        (await db_session.execute(select(Appointment).where(Appointment.id == uuid.UUID(stored["id"]))))
        .scalars()
        .one()
    )
    assert row.contact_id == contact.id


# --------------------------------------------------------------------------------------
# reschedule
# --------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_reschedule_moves_the_stored_row(db_session: Any, tenant_id: uuid.UUID) -> None:
    contact = await _contact(db_session, tenant_id, "+49151000002")
    stored = await _book(db_session, tenant_id, _weekday(4, 11), contact_id=contact.id)
    services = build_tool_services(db_session, _T(tenant_id), timezone="Europe/Berlin"
    )
    new_start = _weekday(5, 14)
    result = await get_tool_registry().execute(
        "reschedule_appointment",
        {"appointment_id": stored["id"], "start_at": new_start.isoformat()},
        _ctx(services, tenant_id, contact_id=contact.id),
    )
    assert result.ok, result.error
    row = (
        (await db_session.execute(select(Appointment).where(Appointment.id == uuid.UUID(stored["id"]))))
        .scalars()
        .one()
    )
    # the DB row moved — independent of the spoken sentence
    assert row.start_at == new_start
    assert row.status == AppointmentStatus.RESCHEDULED
    assert result.data["action"] == "appointment_rescheduled"
    # V2.1 O3: what the caller hears is the business-local wall clock; the
    # stored row keeps the full UTC instant, and the raw ISO never speaks.
    assert result.data["reference"] == row.start_at.strftime("%Y-%m-%d %H:%M")
    assert new_start.isoformat() not in (result.spoken or "")
    assert new_start.strftime("%Y-%m-%d %H:%M") in (result.spoken or "")


@pytest.mark.asyncio
async def test_reschedule_requires_server_confirmation(db_session: Any, tenant_id: uuid.UUID) -> None:
    contact = await _contact(db_session, tenant_id, "+49151000003")
    stored = await _book(db_session, tenant_id, _weekday(4, 11), contact_id=contact.id)
    services = build_tool_services(db_session, _T(tenant_id), timezone="Europe/Berlin"
    )
    ctx = _ctx(services, tenant_id, contact_id=contact.id)
    ctx.confirmed = False
    result = await get_tool_registry().execute(
        "reschedule_appointment",
        {"appointment_id": stored["id"], "start_at": _weekday(5, 14).isoformat()},
        ctx,
    )
    assert result.ok is False
    assert result.error_code == "confirmation_required"
    row = (
        (await db_session.execute(select(Appointment).where(Appointment.id == uuid.UUID(stored["id"]))))
        .scalars()
        .one()
    )
    assert row.start_at.isoformat() == stored["start_at"], "unconfirmed call must not move anything"


@pytest.mark.asyncio
@pytest.mark.parametrize("caller_contact", [True, False])
async def test_reschedule_refuses_unauthorized_customers(
    db_session: Any, tenant_id: uuid.UUID, caller_contact: bool
) -> None:
    owner = await _contact(db_session, tenant_id, "+49151000004")
    other = await _contact(db_session, tenant_id, "+49151000005")
    stored = await _book(db_session, tenant_id, _weekday(4, 11), contact_id=owner.id)
    caller = other.id if caller_contact else None
    services = build_tool_services(db_session, _T(tenant_id), timezone="Europe/Berlin"
    )
    result = await get_tool_registry().execute(
        "reschedule_appointment",
        {"appointment_id": stored["id"], "start_at": _weekday(5, 14).isoformat()},
        _ctx(services, tenant_id, contact_id=caller),
    )
    assert result.ok is False
    assert "anderen" in (result.spoken or "") or "verify" in (result.spoken or "").lower() or "verifizieren" in (result.spoken or "")
    row = (
        (await db_session.execute(select(Appointment).where(Appointment.id == uuid.UUID(stored["id"]))))
        .scalars()
        .one()
    )
    assert row.start_at.isoformat() == stored["start_at"], "an unauthorized call must not move it"


@pytest.mark.asyncio
async def test_reschedule_refuses_unlinked_record_for_identified_caller(
    db_session: Any, tenant_id: uuid.UUID
) -> None:
    identified = await _contact(db_session, tenant_id, "+49151000006")
    stored = await _book(db_session, tenant_id, _weekday(4, 11), contact_id=None)
    services = build_tool_services(db_session, _T(tenant_id), timezone="Europe/Berlin"
    )
    result = await get_tool_registry().execute(
        "reschedule_appointment",
        {"appointment_id": stored["id"], "start_at": _weekday(5, 14).isoformat()},
        _ctx(services, tenant_id, contact_id=identified.id),
    )
    assert result.ok is False
    row = (
        (await db_session.execute(select(Appointment).where(Appointment.id == uuid.UUID(stored["id"]))))
        .scalars()
        .one()
    )
    assert row.start_at.isoformat() == stored["start_at"]


@pytest.mark.asyncio
async def test_reschedule_refuses_closed_day_holiday_and_past(
    db_session: Any, tenant_id: uuid.UUID, _business_hours: Any
) -> None:
    contact = await _contact(db_session, tenant_id, "+49151000007")
    stored = await _book(db_session, tenant_id, _weekday(4, 11), contact_id=contact.id)
    services = build_tool_services(db_session, _T(tenant_id), timezone="Europe/Berlin"
    )

    # closed day: next Saturday
    saturday = datetime.now(UTC).date() + timedelta(days=1)
    while saturday.weekday() != 5:
        saturday += timedelta(days=1)
    sat_start = datetime(saturday.year, saturday.month, saturday.day, 11, 0, tzinfo=UTC)
    result = await get_tool_registry().execute(
        "reschedule_appointment",
        {"appointment_id": stored["id"], "start_at": sat_start.isoformat()},
        _ctx(services, tenant_id, contact_id=contact.id),
    )
    assert result.ok is False, "Saturday is not in the configured hours"

    # holiday: configure one and aim at it
    holiday = (_weekday(6, 11)).date().isoformat()
    _business_hours.settings = {**_business_hours.settings, "holidays": [holiday]}
    await db_session.commit()
    holiday_start = _weekday(6, 11)
    result = await get_tool_registry().execute(
        "reschedule_appointment",
        {"appointment_id": stored["id"], "start_at": holiday_start.isoformat()},
        _ctx(services, tenant_id, contact_id=contact.id),
    )
    assert result.ok is False, "a configured holiday must be refused"

    # past time
    past = datetime.now(UTC) - timedelta(days=1)
    result = await get_tool_registry().execute(
        "reschedule_appointment",
        {"appointment_id": stored["id"], "start_at": past.isoformat()},
        _ctx(services, tenant_id, contact_id=contact.id),
    )
    assert result.ok is False

    row = (
        (await db_session.execute(select(Appointment).where(Appointment.id == uuid.UUID(stored["id"]))))
        .scalars()
        .one()
    )
    assert row.start_at.isoformat() == stored["start_at"], "no refused attempt may change the row"


# --------------------------------------------------------------------------------------
# cancel
# --------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cancel_is_idempotent_and_evidence_backed(db_session: Any, tenant_id: uuid.UUID) -> None:
    contact = await _contact(db_session, tenant_id, "+49151000008")
    stored = await _book(db_session, tenant_id, _weekday(4, 12), contact_id=contact.id)
    services = build_tool_services(db_session, _T(tenant_id), timezone="Europe/Berlin"
    )
    ctx = _ctx(services, tenant_id, contact_id=contact.id)

    first = await get_tool_registry().execute(
        "cancel_appointment", {"appointment_id": stored["id"]}, ctx
    )
    assert first.ok, first.error
    assert first.data["action"] == "appointment_cancelled"
    assert first.data["reference"]
    row = (
        (await db_session.execute(select(Appointment).where(Appointment.id == uuid.UUID(stored["id"]))))
        .scalars()
        .one()
    )
    assert row.status == AppointmentStatus.CANCELLED  # verified in the DB

    second = await get_tool_registry().execute(
        "cancel_appointment", {"appointment_id": stored["id"]}, ctx
    )
    assert second.ok, "cancel must be idempotent"
    assert second.data.get("replayed") is True
    assert row.status == AppointmentStatus.CANCELLED


@pytest.mark.asyncio
async def test_cancel_refuses_cross_customer(db_session: Any, tenant_id: uuid.UUID) -> None:
    owner = await _contact(db_session, tenant_id, "+49151000009")
    stranger = await _contact(db_session, tenant_id, "+49151000010")
    stored = await _book(db_session, tenant_id, _weekday(4, 13), contact_id=owner.id)
    services = build_tool_services(db_session, _T(tenant_id), timezone="Europe/Berlin"
    )
    result = await get_tool_registry().execute(
        "cancel_appointment", {"appointment_id": stored["id"]},
        _ctx(services, tenant_id, contact_id=stranger.id),
    )
    assert result.ok is False
    row = (
        (await db_session.execute(select(Appointment).where(Appointment.id == uuid.UUID(stored["id"]))))
        .scalars()
        .one()
    )
    assert row.status == AppointmentStatus.SCHEDULED


def test_confirmation_flags_are_set() -> None:
    registry = get_tool_registry()
    assert registry.get("reschedule_appointment").requires_confirmation is True
    assert registry.get("cancel_appointment").requires_confirmation is True
    assert registry.get("list_customer_appointments").requires_confirmation is False
    assert registry.get("cancel_appointment").callable is True


# --------------------------------------------------------------------------------------
# guard: cancel/reschedule claims bind to this turn's evidence
# --------------------------------------------------------------------------------------


def _guard(language: str = "de") -> TurnGuard:
    return TurnGuard(index=FactIndex.from_facts({}), language=language, timezone="Europe/Berlin")


def test_cancel_claim_without_evidence_is_neutral() -> None:
    out = _guard().approve("Ich habe Ihren Termin storniert.", evidence=[])
    assert "storniert" not in out.lower()
    assert out


def test_cancel_claim_with_evidence_is_canonical() -> None:
    evidence = [
        Evidence(
            action="appointment_cancelled",
            record_id="x",
            reference="2026-12-28T11:00:00+00:00",
            status="cancelled",
        )
    ]
    out = _guard().approve("Der Termin wurde storniert.", evidence=evidence)
    # V2.1 O3: the stored UTC instant is spoken in the business timezone
    # (Europe/Berlin in this guard — 11:00Z becomes 12:00 local), never as ISO.
    assert out == "Ihr Termin am 2026-12-28 12:00 ist storniert."
    assert "T11:00" not in out


def test_reschedule_claim_with_evidence_is_canonical() -> None:
    evidence = [
        Evidence(
            action="appointment_rescheduled",
            record_id="x",
            reference="2026-12-29T14:00:00+00:00",
            status="rescheduled",
        )
    ]
    out = _guard().approve("Ich habe den Termin verschoben.", evidence=evidence)
    # V2.1 O3: business timezone (Europe/Berlin) — 14:00Z is 15:00 local.
    assert out == "Ihr Termin wurde verschoben auf 2026-12-29 15:00."
    assert "T14:00" not in out


def test_cancel_claim_for_other_action_stays_neutral() -> None:
    evidence = [
        Evidence(
            action="appointment_booked",
            record_id="x",
            reference="2026-12-28T11:00:00+00:00",
            status="scheduled",
        )
    ]
    out = _guard().approve("Ich habe Ihren Termin storniert.", evidence=evidence)
    assert "storniert" not in out.lower(), "a booking result never authorises a cancel claim"
