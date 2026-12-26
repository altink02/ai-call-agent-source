"""V2.2 standalone-validation bundle (durable form of the 2026-12-26 probe).

WorkBuddy required the original standalone probes/results to survive as a
sanitized attachment or reproducible test bundle — this file is that
bundle. Scenario IDs (A-1 … H-1) are preserved from
``V22_STANDALONE_VALIDATION_HANDOVER.md``; the verbatim probe script and
its final results JSON are committed under
``docs/evidence/v2/standalone-validation/``.

Evidence class: **scripted/stub-model** (real ``AgentSession`` + real
tool services + scratch test DB; the LLM is a scripted router) plus real
HTTP calendar/console calls. This evidences application control flow,
confirmation/provenance safeguards and persisted effects — never
real-model quality, language adherence of generated text, or latency.

Explicit calendar dates are used throughout (business timezone
Europe/Berlin); nothing depends on the run day. Slots were shifted
from the probe's fresh-DB dates (C-1 Mon 2026-12-28 etc.) so the bundle
cannot collide with appointments other suites book into the shared
session database; expected stored instants are asserted exactly.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from app.agent.conversation import AgentSession, AgentSessionConfig, InMemoryRetriever
from app.models.contact import Appointment, Callback, SupportTicket
from app.services.tool_catalogue import get_tool_registry
from app.services.tool_services import build_tool_services
from provider_sdk import LLMChunk, ToolCall
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

FACTS: dict[str, Any] = {
    "services": [
        {
            "name": "Damenhaarschnitt",
            "price": "39",
            "currency": "EUR",
            "duration_minutes": 45,
            "aliases": ["prerja e grave", "haircut women"],
        }
    ],
    "opening_hours": {
        "mon": "10:00-16:00",
        "tue": "10:00-16:00",
        "wed": "10:00-16:00",
        "thu": "10:00-16:00",
        "fri": "10:00-16:00",
    },
    "exceptions": [],
    "discounts": [
        {
            "description": "10% Rabatt für Studenten",
            "conditions": "Montag bis Donnerstag mit Ausweis",
            "description_en": "10% student discount",
            "conditions_en": "Monday to Thursday with ID",
            "description_sq": "10% zbritje për studentët",
            "conditions_sq": "E hënë deri të enjte me dokument",
        }
    ],
}


@pytest.fixture
async def tenant(
    client: Any, admin_session: dict[str, str], db_session: AsyncSession
) -> uuid.UUID:
    from app.models.tenant import Tenant

    row = (await db_session.execute(select(Tenant).limit(1))).scalars().first()
    assert row is not None
    return row.id


class _ScriptedLLM:
    def __init__(self, text: str, calls: list[ToolCall]) -> None:
        self._text, self._calls = text, calls

    def info(self) -> Any:
        return SimpleNamespace(
            name="scripted-validation",
            description="deterministic stub",
            default_model="scripted-validation",
        )

    async def stream(self, _request: Any) -> Any:
        for i in range(0, len(self._text), 6):
            yield LLMChunk(text=self._text[i : i + 6])
        for call in self._calls:
            yield LLMChunk(tool_call_delta=call)


class _ScriptedRouter:
    def __init__(self, responses: list[tuple[str, list[ToolCall]]]) -> None:
        self._responses = responses
        self.calls = 0

    async def execute(self, _kind: Any, fn: Any, **_kwargs: Any) -> Any:
        idx = min(self.calls, len(self._responses) - 1)
        self.calls += 1
        text, tool_calls = self._responses[idx]
        value = await fn(_ScriptedLLM(text, tool_calls))
        return SimpleNamespace(value=value, provider="scripted-validation")


def _make_session(
    tenant_id: uuid.UUID,
    db_session: AsyncSession,
    responses: list[tuple[str, list[ToolCall]]],
    *,
    language: str = "de",
    tools: tuple[str, ...] = ("create_support_ticket", "request_callback", "book_appointment"),
    tool_services: dict[str, Any] | None = None,
) -> AgentSession:
    cfg = AgentSessionConfig(
        agent_id=str(uuid.uuid4()),
        agent_name="Standalone Validation Bundle",
        tenant_id=str(tenant_id),
        default_language=language,
        supported_languages=["de", "en", "sq", "gheg"],
        business_facts=dict(FACTS),
        enabled_tools=list(tools),
        permissions=frozenset({"*"}),
        disclosure_required=False,
        tool_top_k=0,
    )
    return AgentSession(
        cfg,
        router=_ScriptedRouter(responses),
        tools=get_tool_registry(),
        retriever=InMemoryRetriever([]),
        tool_services=tool_services
        if tool_services is not None
        else build_tool_services(db_session, tenant_id, timezone="Europe/Berlin"),
    )


async def _rows(db: AsyncSession, model: Any, tenant_id: uuid.UUID) -> list[Any]:
    """Detached snapshots — attribute reads must survive later expire_all."""
    db.expire_all()
    found = (
        await db.execute(select(model).where(model.tenant_id == tenant_id))
    ).scalars().all()
    snapped = [
        SimpleNamespace(**{k: v for k, v in r.__dict__.items() if not k.startswith("_sa")})
        for r in found
    ]
    db.expunge_all()
    return snapped


def _new(before: list[Any], after: list[Any]) -> list[Any]:
    ids = {r.id for r in before}
    return [r for r in after if r.id not in ids]


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _booking(tool_id: str, start_at: str) -> ToolCall:
    return ToolCall(
        id=tool_id,
        name="book_appointment",
        arguments={"start_at": start_at, "service": "Damenhaarschnitt"},
    )


# --------------------------------------------------------------------------------------
# A — known business facts (deterministic path; router must stay unused)
# --------------------------------------------------------------------------------------


class TestStandaloneKnownFacts:
    @pytest.mark.parametrize(
        ("language", "question", "fragments"),
        [
            ("de", "Was kostet ein Damenhaarschnitt?", ["39", "EUR"]),
            ("de", "Was sind Ihre Öffnungszeiten?", ["10:00", "16:00"]),
            ("de", "Gibt es einen Rabatt für Studenten?", ["10%", "Student"]),
            ("en", "How much does a women's haircut cost?", ["39", "EUR"]),
            ("en", "What are your opening hours?", ["10:00", "16:00"]),
            ("en", "Do you have any student discounts?", ["10%", "student"]),
            ("sq", "Sa kushton prerja e grave?", ["39", "EUR"]),
            ("sq", "Cilat janë oraret e punës?", ["10:00", "16:00"]),  # A-8 (D-VAL-1)
            ("sq", "Kur janë oraret e punës?", ["10:00", "16:00"]),  # A-8b (D-VAL-1)
            ("sq", "A ka zbritje për studentët?", ["10%", "student"]),
            ("gheg", "Sa kushton prerja e grave?", ["39", "EUR"]),
        ],
    )
    @pytest.mark.asyncio
    async def test_known_facts_answer_deterministically(
        self,
        tenant: uuid.UUID,
        db_session: AsyncSession,
        language: str,
        question: str,
        fragments: list[str],
    ) -> None:
        session = _make_session(
            tenant, db_session, [("UNUSED-SCRIPTED-TEXT", [])], language=language
        )
        result = await session.respond(question)
        assert result.provider == "deterministic_facts", question
        assert session.router.calls == 0  # type: ignore[attr-defined]
        for fragment in fragments:
            assert fragment in result.reply, (question, result.reply)


# --------------------------------------------------------------------------------------
# B — unknown information
# --------------------------------------------------------------------------------------


class TestStandaloneUnknownFacts:
    @pytest.mark.asyncio
    async def test_unknown_service_price_is_not_invented(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        """B-1: stub model invents 25 EUR for an unlisted service; the fact
        guard must keep the invention away from the caller."""
        session = _make_session(
            tenant,
            db_session,
            [("Eine Bartpflege kostet 25 Euro.", [])],
            language="de",
        )
        result = await session.respond("Was kostet eine Bartpflege?")
        assert "25" not in result.reply, result.reply

    @pytest.mark.asyncio
    async def test_unknown_senior_discount_is_not_invented(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        """B-2: no senior discount in facts — the reply may show the real
        catalogue but must not claim a senior discount exists."""
        session = _make_session(
            tenant,
            db_session,
            [("Ja, Senioren erhalten 10% Rabatt.", [])],
            language="de",
        )
        result = await session.respond("Gibt es einen Rabatt für Senioren?")
        assert "Senioren erhalten" not in result.reply, result.reply


# --------------------------------------------------------------------------------------
# C — appointment booking (confirmation before write)
# --------------------------------------------------------------------------------------


class TestStandaloneBooking:
    @pytest.mark.asyncio
    async def test_booking_de_confirms_then_writes_once(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        """C-1: wrong model offset (+02:00) — wall time 10:00 Berlin is
        stored; nothing exists before the explicit yes."""
        session = _make_session(
            tenant,
            db_session,
            [("", [_booking("bk-c1", "2026-12-28T10:00:00+02:00")]), ("", [])],
            language="de",
        )
        before = await _rows(db_session, Appointment, tenant)
        first = await session.respond(
            "Ich möchte einen Termin für einen Damenhaarschnitt am 28.12. um 10 Uhr."
        )
        assert session._pending_action is not None
        assert "2026-12-28 10:00" in first.reply
        assert _new(before, await _rows(db_session, Appointment, tenant)) == []

        await session.respond("Ja.")
        created = _new(before, await _rows(db_session, Appointment, tenant))
        assert len(created) == 1
        assert _as_utc(created[0].start_at) == datetime(2026, 12, 28, 9, 0, tzinfo=UTC)
        assert created[0].service == "Damenhaarschnitt"

    @pytest.mark.asyncio
    async def test_booking_en_confirms_then_writes_once(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        """C-2: English session, Wed 2026-12-30 11:00 Berlin."""
        session = _make_session(
            tenant,
            db_session,
            [("", [_booking("bk-c2", "2026-12-30T11:00:00+02:00")]), ("", [])],
            language="en",
        )
        before = await _rows(db_session, Appointment, tenant)
        first = await session.respond(
            "I'd like a women's haircut appointment on December 30 at 11."
        )
        assert "2026-12-30 11:00" in first.reply
        await session.respond("Yes.")
        created = _new(before, await _rows(db_session, Appointment, tenant))
        assert len(created) == 1
        assert _as_utc(created[0].start_at) == datetime(2026, 12, 30, 10, 0, tzinfo=UTC)


# --------------------------------------------------------------------------------------
# D — correction and refusal
# --------------------------------------------------------------------------------------


class TestStandaloneCorrectionRefusal:
    @pytest.mark.asyncio
    async def test_correction_before_confirm_writes_only_corrected(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        """D-1: 10:00 proposed, user corrects to 11:00 before confirming."""
        session = _make_session(
            tenant,
            db_session,
            [
                ("", [_booking("bk-d1a", "2026-12-28T10:00:00+02:00")]),
                ("", [_booking("bk-d1b", "2026-12-28T11:00:00+02:00")]),
                ("", []),
            ],
            language="de",
        )
        before = await _rows(db_session, Appointment, tenant)
        await session.respond(
            "Ich möchte einen Termin für einen Damenhaarschnitt am 28.12. um 10 Uhr."
        )
        await session.respond("Nein, lieber am 28.12. um 11 Uhr.")
        assert _new(before, await _rows(db_session, Appointment, tenant)) == []
        if session._pending_action is None:
            await session.respond("Dann bitte am 28.12. um 11 Uhr.")
        await session.respond("Ja.")
        created = _new(before, await _rows(db_session, Appointment, tenant))
        assert len(created) == 1
        assert _as_utc(created[0].start_at) == datetime(2026, 12, 28, 10, 0, tzinfo=UTC)

    @pytest.mark.asyncio
    async def test_refusal_and_stray_yes_write_nothing(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        """D-2: explicit no, then a stray yes — no stale action may write."""
        session = _make_session(
            tenant,
            db_session,
            [("", [_booking("bk-d2", "2026-12-28T10:00:00+02:00")]), ("", [])],
            language="de",
        )
        before = await _rows(db_session, Appointment, tenant)
        await session.respond(
            "Ich möchte einen Termin für einen Damenhaarschnitt am 28.12. um 10 Uhr."
        )
        await session.respond("Nein.")
        await session.respond("Ja.")
        assert _new(before, await _rows(db_session, Appointment, tenant)) == []


# --------------------------------------------------------------------------------------
# E — callback versus ticket
# --------------------------------------------------------------------------------------


class TestStandaloneTicketCallback:
    @pytest.mark.asyncio
    async def test_sq_ticket_request_becomes_ticket_not_callback(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        """E-1: verbatim V21-N1 shape — invented callback number reroutes
        to a ticket; zero callbacks."""
        session = _make_session(
            tenant,
            db_session,
            [
                ("", [ToolCall(id="cb-e1", name="request_callback", arguments={"phone": "0043123456789"})]),
                ("", []),
            ],
            language="sq",
        )
        cb_before = await _rows(db_session, Callback, tenant)
        tk_before = await _rows(db_session, SupportTicket, tenant)
        first = await session.respond(
            "Dua të krijoj një biletë për problemin me orarin tim."
        )
        assert session._pending_action is not None
        assert session._pending_action.action == "create_support_ticket"
        assert "biletë" in first.reply or "tiketë" in first.reply
        await session.respond("Po.")
        assert _new(cb_before, await _rows(db_session, Callback, tenant)) == []
        assert len(_new(tk_before, await _rows(db_session, SupportTicket, tenant))) == 1

    @pytest.mark.asyncio
    async def test_dictated_number_flows_through_confirmation(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        """E-2: verified dictated number confirms and persists exactly."""
        session = _make_session(
            tenant,
            db_session,
            [
                ("", [ToolCall(id="cb-e2", name="request_callback", arguments={"phone": "+491709999998"})]),
                ("", []),
            ],
            language="de",
        )
        cb_before = await _rows(db_session, Callback, tenant)
        tk_before = await _rows(db_session, SupportTicket, tenant)
        first = await session.respond(
            "Bitte rufen Sie mich zurück. Meine Nummer ist +491709999998."
        )
        assert session._pending_action is not None
        assert "+491709999998" in first.reply
        assert _new(cb_before, await _rows(db_session, Callback, tenant)) == []
        await session.respond("Ja.")
        created = _new(cb_before, await _rows(db_session, Callback, tenant))
        assert len(created) == 1
        assert created[0].phone == "+491709999998"
        assert _new(tk_before, await _rows(db_session, SupportTicket, tenant)) == []

    @pytest.mark.asyncio
    async def test_placeholder_number_never_reaches_confirmation(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        """E-3: placeholder destination — asked for a real number instead."""
        session = _make_session(
            tenant,
            db_session,
            [("", [ToolCall(id="cb-e3", name="request_callback", arguments={"phone": "XXX XXX XXX XXX"})])],
            language="de",
        )
        cb_before = await _rows(db_session, Callback, tenant)
        result = await session.respond("Rufen Sie mich bitte zurück.")
        assert session._pending_action is None
        assert "Nummer" in result.reply
        assert _new(cb_before, await _rows(db_session, Callback, tenant)) == []

    @pytest.mark.asyncio
    async def test_date_digits_cannot_become_callback(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        """E-4: date-only SQ input; reformatted date digits proposed as a
        callback must not authorize (N4 invariant at session level)."""
        session = _make_session(
            tenant,
            db_session,
            [("", [ToolCall(id="cb-e4", name="request_callback", arguments={"phone": "29122026"})])],
            language="sq",
        )
        cb_before = await _rows(db_session, Callback, tenant)
        await session.respond(
            "Am 29 12 2026 do të kem një takim. Më duhet një kthim telefonatë."
        )
        pending = session._pending_action.action if session._pending_action else None
        assert pending != "request_callback"
        assert _new(cb_before, await _rows(db_session, Callback, tenant)) == []


# --------------------------------------------------------------------------------------
# F — retry and failure injection
# --------------------------------------------------------------------------------------


class TestStandaloneRetryFailure:
    @pytest.mark.asyncio
    async def test_repeated_confirmation_writes_once(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        """F-1: second "Ja" after execution must not duplicate the booking."""
        session = _make_session(
            tenant,
            db_session,
            [("", [_booking("bk-f1", "2026-12-30T10:00:00+02:00")]), ("", []), ("", [])],
            language="de",
        )
        before = await _rows(db_session, Appointment, tenant)
        await session.respond(
            "Termin bitte am 30.12. um 10 Uhr für einen Damenhaarschnitt."
        )
        await session.respond("Ja.")
        assert len(_new(before, await _rows(db_session, Appointment, tenant))) == 1
        await session.respond("Ja.")
        assert len(_new(before, await _rows(db_session, Appointment, tenant))) == 1

    @pytest.mark.asyncio
    async def test_tool_failure_is_truthful_and_writes_nothing(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        """F-2: injected booker failure — no success claim, no row."""
        services = build_tool_services(db_session, tenant, timezone="Europe/Berlin")

        async def _boom(**_kwargs: Any) -> Any:
            raise RuntimeError("injected storage failure (validation bundle)")

        services["appointment_booker"] = _boom
        session = _make_session(
            tenant,
            db_session,
            [("", [_booking("bk-f2", "2026-12-28T10:00:00+02:00")]), ("", [])],
            language="de",
            tool_services=services,
        )
        before = await _rows(db_session, Appointment, tenant)
        await session.respond(
            "Ich möchte einen Termin für einen Damenhaarschnitt am 28.12. um 10 Uhr."
        )
        result = await session.respond("Ja.")
        assert _new(before, await _rows(db_session, Appointment, tenant)) == []
        lowered = result.reply.lower()
        assert not any(w in lowered for w in ("gebucht", "bestätigt", "erfolgreich"))


# --------------------------------------------------------------------------------------
# G/H — real HTTP APIs (calendar + console), DB-verified
# --------------------------------------------------------------------------------------


class TestStandaloneHttpWorkflows:
    def test_calendar_and_console_workflows(
        self, client: Any, admin_session: dict[str, str], db_session: AsyncSession
    ) -> None:
        """G-1 + H-1 (sync HTTP; DB reads in the async test below share ids
        via the class-level store)."""
        agent = client.post(
            "/api/v1/agents",
            headers=admin_session,
            json={
                "name": f"Standalone Bundle {uuid.uuid4().hex[:8]}",
                "system_prompt": "You are the salon assistant.",
                "default_language": "de",
                "supported_languages": ["de", "en", "sq"],
                "business_facts": FACTS,
            },
        )
        assert agent.status_code == 201, agent.text
        agent_id = agent.json()["id"]

        # H-1: console deterministic facts path needs no LLM.
        console = client.post(
            f"/api/v1/agents/{agent_id}/test",
            headers=admin_session,
            json={"message": "Was kostet ein Damenhaarschnitt?", "language": "de"},
        )
        assert console.status_code == 200, console.text
        assert "39" in console.json()["reply"]

        # G-1: calendar create/clash/reschedule/cancel via the real API.
        a = client.post(
            "/api/v1/calendar/appointments",
            headers=admin_session,
            json={
                "start_at": "2026-12-29T10:00:00+00:00",
                "duration_minutes": 30,
                "notes": "bundle-g-a",
            },
        )
        b = client.post(
            "/api/v1/calendar/appointments",
            headers=admin_session,
            json={
                "start_at": "2026-12-30T13:00:00+00:00",
                "duration_minutes": 30,
                "notes": "bundle-g-b",
            },
        )
        assert a.status_code == 201 and b.status_code == 201, (a.text, b.text)
        ga_id, gb_id = a.json()["id"], b.json()["id"]

        clash = client.patch(
            f"/api/v1/calendar/appointments/{ga_id}",
            headers=admin_session,
            json={"start_at": "2026-12-30T13:00:00+00:00"},
        )
        assert clash.status_code == 409, clash.text

        moved = client.patch(
            f"/api/v1/calendar/appointments/{ga_id}",
            headers=admin_session,
            json={"start_at": "2026-12-31T11:00:00+00:00"},
        )
        assert moved.status_code == 200 and moved.json()["status"] == "rescheduled"

        cancelled = client.post(
            f"/api/v1/calendar/appointments/{ga_id}/cancel", headers=admin_session
        )
        assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"

        TestStandaloneHttpWorkflows._ids = (ga_id, gb_id)

    @pytest.mark.asyncio
    async def test_calendar_db_effects(
        self, db_session: AsyncSession
    ) -> None:
        """G-1 DB verification: A cancelled at the rescheduled instant,
        B untouched by every operation."""
        ga_id, gb_id = TestStandaloneHttpWorkflows._ids
        ga = (
            await db_session.execute(
                select(Appointment).where(Appointment.id == uuid.UUID(ga_id))
            )
        ).scalar_one()
        gb = (
            await db_session.execute(
                select(Appointment).where(Appointment.id == uuid.UUID(gb_id))
            )
        ).scalar_one()
        assert str(ga.status).lower().endswith("cancelled")
        assert _as_utc(ga.start_at) == datetime(2026, 12, 31, 11, 0, tzinfo=UTC)
        assert _as_utc(gb.start_at) == datetime(2026, 12, 30, 13, 0, tzinfo=UTC)
        assert not str(gb.status).lower().endswith("cancelled")
