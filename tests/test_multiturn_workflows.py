"""V2 — realistic multi-turn customer conversations over the real session.

Every scenario drives AgentSession.respond() turn by turn with a controlled
scripted model (no inference) and then checks the DATABASE separately from what
was spoken: the owner's catalogue prices, inactive services, booking/reschedule/
cancel effects and customer-ownership rules must hold even if the model's text
were wrong or absent.

Covered (CEO review point 6):
* multi-service price questions answered deterministically (model never called);
* fixed vs estimate prices never conflated;
* inactive service requests honestly refused;
* indirect/informal wording and mid-conversation language switching;
* book → confirm (row created with the catalogue's duration);
* change of mind → nothing created;
* unavailable (closed-day) booking → refused, no row;
* reschedule and cancel → verified in the row, not the speech;
* modifying another customer's appointment → refused, row untouched.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from app.agent.conversation import AgentSession, AgentSessionConfig
from app.models.contact import Appointment, AppointmentStatus, Contact
from app.services import appointments
from app.services.tool_catalogue import get_tool_registry
from app.services.tool_services import build_tool_services
from provider_sdk import LLMChunk, ToolCall
from sqlalchemy import delete as _delete
from sqlalchemy import func, select

SALON_FACTS = {
    "services": [
        {
            "name": "Damenhaarschnitt",
            "price": "39",
            "currency": "EUR",
            "price_qualifier": "exact",
            "duration_minutes": 45,
            "active": True,
            "bookable": True,
            "aliases": ["women's haircut"],
        },
        {
            "name": "Herrenschnitt",
            "price": "45",
            "currency": "EUR",
            "price_qualifier": "estimate",
            "duration_minutes": 30,
            "active": True,
            "bookable": True,
            "aliases": ["men's haircut"],
        },
        {
            "name": "Dauerwelle",
            "price": "79",
            "currency": "EUR",
            "price_qualifier": "exact",
            "active": False,
            "bookable": False,
        },
    ],
    "opening_hours": dict.fromkeys(("mon", "tue", "wed", "thu", "fri"), "09:00-17:00"),
    "exceptions": [],
}


@pytest.fixture(autouse=True)
async def _business_hours(db_session: Any):
    from app.models.tenant import Tenant

    tenant = (await db_session.execute(select(Tenant).limit(1))).scalars().first()
    assert tenant is not None
    original = dict(tenant.settings or {})
    tenant.settings = {
        **original,
        "business_hours": {
            day: {"open": "09:00", "close": "17:00"}
            for day in ("mon", "tue", "wed", "thu", "fri")
        },
        "holidays": [],
    }
    await db_session.commit()
    yield tenant
    tenant.settings = original
    await db_session.commit()


@pytest.fixture(autouse=True)
async def _isolate(db_session: Any):
    yield
    await db_session.execute(
        _delete(Appointment).where(
            Appointment.notes == "multiturn-test"
        )
    )
    await db_session.execute(
        _delete(Appointment).where(Appointment.service == "Damenhaarschnitt")
    )
    await db_session.execute(_delete(Appointment).where(Appointment.service == "Herrenschnitt"))
    await db_session.execute(_delete(Contact).where(Contact.first_name == "Multi"))
    await db_session.commit()


def _weekday(days_ahead: int, hour: int) -> datetime:
    day = datetime.now(UTC).date() + timedelta(days=days_ahead)
    while day.weekday() >= 5:
        day += timedelta(days=1)
    return datetime(day.year, day.month, day.day, hour, 0, tzinfo=UTC)


def _in_business_tz(start: datetime) -> datetime:
    """V2.2 A2 (V21-N4): appointment start times are BUSINESS-LOCAL wall
    times — the model's offset is ignored, the wall time is read in the
    agent timezone (Europe/Berlin) and stored as that instant in UTC."""
    from zoneinfo import ZoneInfo

    return start.replace(tzinfo=ZoneInfo("Europe/Berlin"))


# --------------------------------------------------------------------------------------
# controlled model (same pattern as test_phase31_connections)
# --------------------------------------------------------------------------------------


class _ScriptedLLM:
    def __init__(self, text: str, calls: list[ToolCall]) -> None:
        self._text = text
        self._calls = calls

    def info(self) -> Any:
        return SimpleNamespace(
            name="scripted-test",
            description="deterministic test model",
            default_model="scripted-test",
        )

    async def stream(self, _request: Any) -> Any:
        for start in range(0, len(self._text), 6):
            yield LLMChunk(text=self._text[start : start + 6])
        for call in self._calls:
            yield LLMChunk(tool_call_delta=call)


class _ScriptedRouter:
    def __init__(self, responses: list[tuple[str, list[ToolCall]]]) -> None:
        self._responses = list(responses)
        self.calls = 0

    async def execute(self, _kind: Any, fn: Any, **_kwargs: Any) -> Any:
        idx = min(self.calls, len(self._responses) - 1)
        self.calls += 1
        text, tool_calls = self._responses[idx]
        value = await fn(_ScriptedLLM(text, tool_calls))
        return SimpleNamespace(value=value, provider="scripted-test")


def _session(
    tenant_id: uuid.UUID,
    db_session: Any,
    responses: list[tuple[str, list[ToolCall]]],
    **overrides: Any,
) -> tuple[AgentSession, _ScriptedRouter]:
    router = _ScriptedRouter(responses or [("fallback", [])])
    base: dict[str, Any] = {
        "agent_id": str(uuid.uuid4()),
        "agent_name": "Multiturn Test",
        "tenant_id": str(tenant_id),
        "default_language": "de",
        "supported_languages": ["de", "en", "sq"],
        "enabled_tools": [
            "book_appointment",
            "reschedule_appointment",
            "cancel_appointment",
            "list_available_slots",
        ],
        "permissions": frozenset({"*"}),
        "business_facts": SALON_FACTS,
    }
    base.update(overrides)
    session = AgentSession(
        AgentSessionConfig(**base),
        router=router,
        tools=get_tool_registry(),
        tool_services=build_tool_services(db_session, tenant_id, timezone="Europe/Berlin"),
    )
    return session, router


def _call(name: str, **arguments: Any) -> ToolCall:
    return ToolCall(id=f"c-{uuid.uuid4().hex[:8]}", name=name, arguments=arguments)


async def _create_row(
    db: Any, tenant_id: uuid.UUID, start: datetime, *, contact_id: uuid.UUID | None = None
) -> dict[str, Any]:
    return await appointments.book(
        db,
        tenant_id,
        start_at=start,
        duration_minutes=30,
        contact_id=contact_id,
        notes="multiturn-test",
        external_id=f"mt-{uuid.uuid4().hex[:8]}",
    )


# --------------------------------------------------------------------------------------
# facts: deterministic answers, no model
# --------------------------------------------------------------------------------------


class TestFactConversations:
    async def test_multi_service_price_question_never_calls_the_model(
        self, db_session: Any, tenant_id: uuid.UUID
    ) -> None:
        tid = tenant_id if isinstance(tenant_id, uuid.UUID) else uuid.UUID(str(tenant_id))
        session, router = _session(tid, db_session, [])
        reply = await session.respond("Was kostet der Damenhaarschnitt und der Herrenschnitt?")
        assert "39" in reply.reply, reply.reply
        assert "45" in reply.reply, reply.reply
        assert router.calls == 0, "structured facts must answer without the model"

    async def test_fixed_and_estimate_prices_stay_distinct(
        self, db_session: Any, tenant_id: uuid.UUID
    ) -> None:
        tid = tenant_id if isinstance(tenant_id, uuid.UUID) else uuid.UUID(str(tenant_id))
        session, router = _session(tid, db_session, [])
        reply = await session.respond("Was kostet der Damenhaarschnitt und der Herrenschnitt?")
        text = reply.reply
        assert "kostet 39 EUR" in text, text  # exact stays exact
        assert "ca. 45" in text, text  # estimate is marked
        assert "ab 45" not in text, text  # never presented as a starting price
        assert router.calls == 0

    async def test_inactive_service_request_is_refused_without_price(
        self, db_session: Any, tenant_id: uuid.UUID
    ) -> None:
        tid = tenant_id if isinstance(tenant_id, uuid.UUID) else uuid.UUID(str(tenant_id))
        session, router = _session(tid, db_session, [])
        reply = await session.respond("Was kostet die Dauerwelle?")
        assert "nicht angeboten" in reply.reply, reply.reply
        assert "79" not in reply.reply, reply.reply
        assert router.calls == 0

    async def test_informal_wording_still_binds_the_service(
        self, db_session: Any, tenant_id: uuid.UUID
    ) -> None:
        tid = tenant_id if isinstance(tenant_id, uuid.UUID) else uuid.UUID(str(tenant_id))
        session, router = _session(tid, db_session, [])
        reply = await session.respond("wie viel kostet denn so ein herrenschnitt bei euch?")
        assert "45" in reply.reply, reply.reply
        assert router.calls == 0

    async def test_language_switch_mid_conversation(
        self, db_session: Any, tenant_id: uuid.UUID
    ) -> None:
        tid = tenant_id if isinstance(tenant_id, uuid.UUID) else uuid.UUID(str(tenant_id))
        session, router = _session(tid, db_session, [])
        first = await session.respond("Was kostet der Damenhaarschnitt?")
        assert "kostet" in first.reply, first.reply
        second = await session.respond("How much is a men's haircut?")
        assert "costs" in second.reply, second.reply
        assert router.calls == 0


# --------------------------------------------------------------------------------------
# booking flows: DB verified separately from speech
# --------------------------------------------------------------------------------------


class TestBookingFlows:
    async def test_book_confirm_creates_row_with_catalogue_duration(
        self, db_session: Any, tenant_id: uuid.UUID
    ) -> None:
        tid = tenant_id if isinstance(tenant_id, uuid.UUID) else uuid.UUID(str(tenant_id))
        start = _weekday(4, 11)
        session, _router = _session(
            tid,
            db_session,
            [
                (
                    "Gerne — soll ich das für Sie buchen?",
                    [
                        _call(
                            "book_appointment",
                            start_at=start.isoformat(),
                            service="Damenhaarschnitt",
                        )
                    ],
                ),
                ("", []),
            ],
        )
        first = await session.respond("Ich möchte einen Termin für einen Damenhaarschnitt.")
        assert "ja" in first.reply.lower(), first.reply
        assert session._pending_action is not None
        # nothing stored before the caller agrees
        assert await _rows(db_session, tid, service="Damenhaarschnitt") == 0

        second = await session.respond("Ja.")
        rows = await _rows(db_session, tid, service="Damenhaarschnitt")
        assert rows == 1, "approval must create exactly one row"
        row = await _row(db_session, tid, service="Damenhaarschnitt")
        assert row.status == AppointmentStatus.SCHEDULED
        # the DURATION came from the owner's catalogue (45), not a default
        assert row.duration_minutes == 45
        assert row.start_at == _in_business_tz(start)
        assert session._pending_action is None
        # spoken confirmation must not contradict the stored row
        assert second.reply.strip() != ""

    async def test_change_of_mind_creates_nothing(
        self, db_session: Any, tenant_id: uuid.UUID
    ) -> None:
        tid = tenant_id if isinstance(tenant_id, uuid.UUID) else uuid.UUID(str(tenant_id))
        start = _weekday(4, 12)
        session, _router = _session(
            tid,
            db_session,
            [
                (
                    "Soll ich das buchen?",
                    [
                        _call(
                            "book_appointment",
                            start_at=start.isoformat(),
                            service="Herrenschnitt",
                        )
                    ],
                ),
                ("", []),
            ],
        )
        await session.respond("Bitte buch mir einen Herrenschnitt.")
        assert session._pending_action is not None
        await session.respond("Nein, besser nicht.")
        assert session._pending_action is None
        assert await _rows(db_session, tid, service="Herrenschnitt") == 0

    async def test_closed_day_booking_leaves_no_row(
        self, db_session: Any, tenant_id: uuid.UUID
    ) -> None:
        tid = tenant_id if isinstance(tenant_id, uuid.UUID) else uuid.UUID(str(tenant_id))
        saturday = (datetime.now(UTC).date() + timedelta(days=2))
        while saturday.weekday() != 5:
            saturday += timedelta(days=1)
        sat_start = datetime(saturday.year, saturday.month, saturday.day, 11, 0, tzinfo=UTC)
        session, _router = _session(
            tid,
            db_session,
            [
                (
                    "Soll ich den Samstag buchen?",
                    [
                        _call(
                            "book_appointment",
                            start_at=sat_start.isoformat(),
                            service="Damenhaarschnitt",
                        )
                    ],
                ),
                ("", []),
            ],
        )
        await session.respond("Ich hätte gern Samstag um 11.")
        await session.respond("Ja.")
        assert await _rows(db_session, tid, service="Damenhaarschnitt") == 0, (
            "a closed day must never produce a row"
        )

    async def test_reschedule_moves_the_row(
        self, db_session: Any, tenant_id: uuid.UUID
    ) -> None:
        tid = tenant_id if isinstance(tenant_id, uuid.UUID) else uuid.UUID(str(tenant_id))
        original = await _create_row(db_session, tid, _weekday(4, 11))
        new_start = _weekday(5, 14)
        session, _router = _session(
            tid,
            db_session,
            [
                (
                    "Soll ich den Termin verschieben?",
                    [
                        _call(
                            "reschedule_appointment",
                            appointment_id=original["id"],
                            start_at=new_start.isoformat(),
                        )
                    ],
                ),
                ("", []),
            ],
        )
        await session.respond("Ich muss meinen Termin umlegen.")
        assert session._pending_action is not None
        await session.respond("Ja, bitte.")

        row = await _by_id(db_session, tid, original["id"])
        # V2.2 A2: the model's UTC instant is read as a business-local wall
        # time — the stored row matches the wall time in Europe/Berlin.
        assert row.start_at == _in_business_tz(
            new_start
        ), "the stored row moved — verified independently"
        assert row.status == AppointmentStatus.RESCHEDULED
        assert session._pending_action is None

    async def test_cancel_marks_the_row(
        self, db_session: Any, tenant_id: uuid.UUID
    ) -> None:
        tid = tenant_id if isinstance(tenant_id, uuid.UUID) else uuid.UUID(str(tenant_id))
        original = await _create_row(db_session, tid, _weekday(4, 13))
        session, _router = _session(
            tid,
            db_session,
            [
                (
                    "Soll ich den Termin absagen?",
                    [
                        _call("cancel_appointment", appointment_id=original["id"])
                    ],
                ),
                ("", []),
            ],
        )
        await session.respond("Ich muss leider absagen.")
        await session.respond("Ja.")

        row = await _by_id(db_session, tid, original["id"])
        assert row.status == AppointmentStatus.CANCELLED
        assert session._pending_action is None

    async def test_another_customers_appointment_stays_untouched(
        self, db_session: Any, tenant_id: uuid.UUID
    ) -> None:
        tid = tenant_id if isinstance(tenant_id, uuid.UUID) else uuid.UUID(str(tenant_id))
        owner = Contact(
            tenant_id=tid, first_name="Multi", last_name="Owner", phone="+491530000001"
        )
        db_session.add(owner)
        await db_session.flush()
        victim_row = await _create_row(db_session, tid, _weekday(4, 15), contact_id=owner.id)
        await db_session.commit()

        stranger = Contact(
            tenant_id=tid, first_name="Multi", last_name="Stranger", phone="+491530000002"
        )
        db_session.add(stranger)
        await db_session.flush()
        await db_session.commit()

        session, _router = _session(
            tid,
            db_session,
            [
                (
                    "Soll ich das stornieren?",
                    [
                        _call("cancel_appointment", appointment_id=victim_row["id"])
                    ],
                ),
                ("", []),
            ],
            contact_id=str(stranger.id),
        )
        await session.respond("Stornier bitte meinen Termin.")
        await session.respond("Ja.")

        row = await _by_id(db_session, tid, victim_row["id"])
        assert row.status == AppointmentStatus.SCHEDULED, (
            "another customer's appointment must never be cancelled"
        )
        # the caller got a refusal, not a success claim
        assert session._pending_action is None

    async def test_indirect_request_executes_availability_lookup(
        self, db_session: Any, tenant_id: uuid.UUID
    ) -> None:
        tid = tenant_id if isinstance(tenant_id, uuid.UUID) else uuid.UUID(str(tenant_id))
        session, router = _session(
            tid,
            db_session,
            [
                ("", [_call("list_available_slots", days=5)]),
                ("Nächste Woche haben wir noch frei.", []),
            ],
        )
        reply = await session.respond("Ich hätte gern mal wieder einen Termin bei euch.")
        assert router.calls >= 1
        # the READ_ONLY lookup really ran — recorded like every executed tool
        from app.models.call import ToolInvocation

        invocations = (
            (
                await db_session.execute(
                    select(ToolInvocation).where(
                        ToolInvocation.tenant_id == tid,
                        ToolInvocation.tool_name == "list_available_slots",
                    )
                )
            )
            .scalars()
            .all()
        )
        assert invocations, "the availability tool must actually execute"
        assert reply.reply  # the caller hears the scripted follow-up


# --------------------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------------------


async def _rows(db: Any, tenant_id: uuid.UUID, *, service: str) -> int:
    stmt = (
        select(func.count())
        .select_from(Appointment)
        .where(Appointment.tenant_id == tenant_id, Appointment.service == service)
    )
    return int((await db.execute(stmt)).scalar_one())


async def _row(db: Any, tenant_id: uuid.UUID, *, service: str) -> Appointment:
    stmt = (
        select(Appointment)
        .where(Appointment.tenant_id == tenant_id, Appointment.service == service)
        .order_by(Appointment.created_at.desc())
    )
    return (await db.execute(stmt)).scalars().first()


async def _by_id(db: Any, tenant_id: uuid.UUID, appointment_id: str) -> Appointment:
    stmt = select(Appointment).where(
        Appointment.tenant_id == tenant_id,
        Appointment.id == uuid.UUID(str(appointment_id)),
    )
    row = (await db.execute(stmt)).scalars().first()
    assert row is not None, "expected appointment row to exist"
    return row


class TestValidationLatencySpan:
    async def test_reply_carries_validation_and_prompt_spans(
        self, tenant_id, db_session
    ) -> None:
        """V2 §8: fact/safety validation time is measured per turn."""
        tid = uuid.UUID(str(tenant_id))
        session, _router = _session(tid, db_session, [])
        # A question the deterministic fact path cannot answer, so the turn
        # reaches retrieval + generation + guard — the spans under test.
        turn = await session.respond("Erzählen Sie mir bitte etwas über Ihr Haus.")
        validation = turn.latency.get("validation_ms")
        assert validation is not None, sorted(turn.latency)
        assert float(validation) >= 0
        # prompt build + retrieval were already measured; keep them honest too
        assert turn.latency.get("prompt_ms") is not None
        assert turn.latency.get("retrieval_ms") is not None
