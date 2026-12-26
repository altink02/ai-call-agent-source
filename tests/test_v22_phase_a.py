"""V2.2 Checkpoint 1 — Phase A: the remaining V2.1 acceptance defects.

Maps to `docs/evidence/v21/defect_register_v21.json`:

* **A1 / V21-N1 + N3** — business-action authorization: the exact acceptance
  failure (SQ ticket request routed to `request_callback` with an invented
  number) must produce a TICKET, and a callback destination must originate
  from verified customer input, the calling line, or the linked contact
  record — placeholders/missing/invented numbers are rejected BEFORE any
  confirmation question; a generic yes never authorizes a fabricated
  argument; ambiguous answers and cancellations store nothing; "completed"
  claims require an actual successful execution.
* **A2 / V21-N4** — timezone: the model never determines the authoritative
  UTC offset; the wall time is read in the business timezone, stored as
  UTC, spoken back in business-local form; DST-ambiguous times resolve
  deterministically, nonexistent local times are refused with a localized
  clarification (DB-evidence tests below).
* **A3 / V21-N2 + N5** — multilingual facts: discount i18n fields persist
  through schema validation → API write → DB → agent config → renderer;
  service aliases bind Albanian/Gheg price requests to the right service
  and qualifier with no ambiguous matches.
* **A4 / V21-N8** — covered by
  `tests/integration/test_migrations.py::test_v22_closes_nullable_json_drifts`.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from app.agent.conversation import (
    AgentSession,
    AgentSessionConfig,
    InMemoryRetriever,
)
from app.agent.fact_answers import answer_from_facts
from app.agent.fact_guard import FactIndex
from app.agent.intent import Intent, detect_intent
from app.agent.provenance import (
    looks_like_placeholder,
    normalize_digits,
    transcript_digits,
    verify_destination_phone,
)
from app.models.contact import Callback, Contact, SupportTicket
from app.schemas.agent import BusinessDiscount, BusinessFacts
from app.services.tool_catalogue import (
    get_tool_registry,
    resolve_business_instant,
)
from app.services.tool_services import build_tool_services
from provider_sdk import LLMChunk, ToolCall
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

# --------------------------------------------------------------------------------------
# harness (same shape as tests/test_v21_repairs.py)
# --------------------------------------------------------------------------------------

_FACTS: dict[str, Any] = {
    "services": [
        {
            "name": "Damenhaarschnitt",
            "price": "39",
            "currency": "EUR",
            "duration_minutes": 45,
            "aliases": ["prerja e grave", "haircut women"],
        }
    ],
    "opening_hours": {"mon": "10:00-16:00", "tue": "10:00-16:00", "wed": "10:00-16:00",
                      "thu": "10:00-16:00", "fri": "10:00-16:00"},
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
async def tenant(client: Any, admin_session: dict[str, str], db_session: AsyncSession) -> uuid.UUID:
    from app.models.tenant import Tenant

    row = (await db_session.execute(select(Tenant).limit(1))).scalars().first()
    assert row is not None
    return row.id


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
        self._responses = responses
        self.calls = 0

    async def execute(self, _kind: Any, fn: Any, **_kwargs: Any) -> Any:
        idx = min(self.calls, len(self._responses) - 1)
        self.calls += 1
        text, tool_calls = self._responses[idx]
        value = await fn(_ScriptedLLM(text, tool_calls))
        return SimpleNamespace(value=value, provider="scripted-test")


def _make_session(
    tenant_id: uuid.UUID,
    db_session: AsyncSession,
    responses: list[tuple[str, list[ToolCall]]],
    *,
    language: str = "de",
    facts: dict[str, Any] | None = None,
    tools: tuple[str, ...] = (
        "create_support_ticket",
        "request_callback",
        "book_appointment",
    ),
    contact_id: str | None = None,
    caller_number: str | None = None,
) -> AgentSession:
    cfg = AgentSessionConfig(
        agent_id=str(uuid.uuid4()),
        agent_name="V2.2 Phase A Test",
        tenant_id=str(tenant_id),
        default_language=language,
        supported_languages=["de", "en", "sq", "gheg"],
        business_facts=_FACTS if facts is None else facts,
        enabled_tools=list(tools),
        permissions=frozenset({"*"}),
        disclosure_required=False,
        tool_top_k=0,
        contact_id=contact_id,
        caller_number=caller_number,
    )
    return AgentSession(
        cfg,
        router=_ScriptedRouter(responses),
        tools=get_tool_registry(),
        retriever=InMemoryRetriever([]),
        tool_services=build_tool_services(db_session, tenant_id, timezone="Europe/Berlin"),
    )


def _cb(phone: str) -> ToolCall:
    return ToolCall(id="cb-1", name="request_callback", arguments={"phone": phone})


async def _callback_rows(db: AsyncSession, tenant_id: uuid.UUID) -> list[Callback]:
    rows = await db.execute(select(Callback).where(Callback.tenant_id == tenant_id))
    return list(rows.scalars().all())


async def _ticket_rows(db: AsyncSession, tenant_id: uuid.UUID) -> list[SupportTicket]:
    rows = await db.execute(
        select(SupportTicket).where(SupportTicket.tenant_id == tenant_id)
    )
    return list(rows.scalars().all())


# --------------------------------------------------------------------------------------
# A1 — business-action authorization (V21-N1 + N3)
# --------------------------------------------------------------------------------------


class TestA1BusinessActionAuthorization:
    @pytest.mark.asyncio
    async def test_exact_sq_ticket_failure_becomes_a_ticket(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        """The verbatim V21-N1 acceptance failure: an Albanian ticket request
        misrouted by the model to request_callback with an INVENTED number
        (`0043123456789`) must end as a ticket after `Po.`, never a callback."""
        session = _make_session(
            tenant,
            db_session,
            [
                ("", [_cb("0043123456789")]),  # model's wrong call
                ("", []),  # approval turn — model not consulted
            ],
            language="sq",
        )
        callbacks_before = len(await _callback_rows(db_session, tenant))
        tickets_before = len(await _ticket_rows(db_session, tenant))

        first = await session.respond(
            "Dua të krijoj një biletë për problemin tim me termin."
        )
        assert first.reply  # the confirmation question is spoken
        assert session._pending_action is not None
        assert session._pending_action.action == "create_support_ticket"
        assert callbacks_before == len(await _callback_rows(db_session, tenant))

        await session.respond("Po.")
        tickets = await _ticket_rows(db_session, tenant)
        assert len(tickets) == tickets_before + 1
        assert len(await _callback_rows(db_session, tenant)) == callbacks_before

    @pytest.mark.asyncio
    async def test_invented_callback_number_rejected_before_any_question(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        """No confirmation question may name a number the caller never said."""
        session = _make_session(
            tenant,
            db_session,
            [("", [_cb("0043123456789")])],
            language="sq",
        )
        before = len(await _callback_rows(db_session, tenant))
        result = await session.respond("Më duhet ndihmë me termin tim.")
        assert session._pending_action is None, "a fabricated number must not reach a question"
        assert "?" not in result.reply or "numrin" in result.reply.lower()
        assert "numrin" in result.reply.lower() or "Nummer" in result.reply
        assert len(await _callback_rows(db_session, tenant)) == before

    @pytest.mark.asyncio
    async def test_placeholder_number_never_produces_a_confirmation(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        session = _make_session(
            tenant,
            db_session,
            [("", [_cb("XXX XXX XXX XXX")])],
        )
        before = len(await _callback_rows(db_session, tenant))
        result = await session.respond("Rufen Sie mich an.")
        assert session._pending_action is None
        # the caller is asked for a REAL number instead of confirming "XXX"
        assert "Nummer" in result.reply
        assert len(await _callback_rows(db_session, tenant)) == before

    @pytest.mark.asyncio
    async def test_dictated_number_flows_through_confirmation(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        session = _make_session(
            tenant,
            db_session,
            [("", [_cb("+491709999999")]), ("", [])],
        )
        before_ids = {r.id for r in await _callback_rows(db_session, tenant)}
        first = await session.respond(
            "Bitte rufen Sie mich zurück. Meine Nummer ist +491709999999."
        )
        assert session._pending_action is not None
        assert "+491709999999" in first.reply
        assert len(await _callback_rows(db_session, tenant)) == len(before_ids)
        await session.respond("Ja.")
        rows = await _callback_rows(db_session, tenant)
        # order-independent: identify THE new row by id, never rows[-1]
        # (the tenant is shared with other test modules)
        created = [r for r in rows if r.id not in before_ids]
        assert len(created) == 1
        assert created[0].phone == "+491709999999"

    @pytest.mark.asyncio
    async def test_contact_record_number_is_authorized(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        """The linked contact's stored phone is an explicitly authorized
        customer record — the model may reference it without the caller
        restating it."""
        contact = Contact(tenant_id=tenant, first_name="Ana", last_name="Berisha",
                          phone="+38344777001")
        db_session.add(contact)
        await db_session.flush()
        session = _make_session(
            tenant,
            db_session,
            [("", [_cb("+38344777001")]), ("", [])],
            language="sq",
            contact_id=str(contact.id),
        )
        before_ids = {r.id for r in await _callback_rows(db_session, tenant)}
        first = await session.respond("Më duhet një kthim telefonatë.")
        assert session._pending_action is not None
        assert "+38344777001" in first.reply
        await session.respond("Po.")
        rows = await _callback_rows(db_session, tenant)
        created = [r for r in rows if r.id not in before_ids]
        assert len(created) == 1
        assert created[0].phone == "+38344777001"

    @pytest.mark.asyncio
    async def test_cross_customer_number_is_not_authorized(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        """A number belonging to nobody in this session (another customer,
        invented) must be rejected even with the confirmation gate reached."""
        mine = Contact(tenant_id=tenant, first_name="Ana", last_name="Berisha",
                       phone="+38344777002")
        db_session.add(mine)
        await db_session.flush()
        session = _make_session(
            tenant,
            db_session,
            [("", [_cb("+491700000000")])],  # not mine, not dictated, not the line
            contact_id=str(mine.id),
        )
        before = len(await _callback_rows(db_session, tenant))
        result = await session.respond("Bitte rufen Sie mich zurück.")
        assert session._pending_action is None
        assert "Nummer" in result.reply or "Gespräch" in result.reply
        assert len(await _callback_rows(db_session, tenant)) == before

    @pytest.mark.asyncio
    async def test_cancel_pending_action_creates_nothing(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        session = _make_session(
            tenant,
            db_session,
            [("", [_cb("+491708888888")]), ("", [])],
        )
        before = len(await _callback_rows(db_session, tenant))
        await session.respond("Bitte rufen Sie mich zurück unter +491708888888.")
        assert session._pending_action is not None
        result = await session.respond("Nein.")
        assert session._pending_action is None
        assert len(await _callback_rows(db_session, tenant)) == before
        assert result.reply

    @pytest.mark.asyncio
    async def test_ambiguous_confirmation_creates_nothing(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        """'Vielleicht / maybe' is not an approval — the proposal is dropped."""
        session = _make_session(
            tenant,
            db_session,
            [("", [_cb("+491707777777")]), ("", [])],
            language="en",
        )
        before = len(await _callback_rows(db_session, tenant))
        await session.respond("Please call me back on +491707777777.")
        assert session._pending_action is not None
        await session.respond("Maybe later.")
        assert session._pending_action is None
        assert len(await _callback_rows(db_session, tenant)) == before

    @pytest.mark.asyncio
    async def test_multi_turn_intent_change_still_routes_each_turn(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        """Turn 1 proposes a callback (cancelled); turn 2 asks for a ticket —
        the second turn's intent routes to the ticket tool, not the stale
        callback proposal."""
        session = _make_session(
            tenant,
            db_session,
            [
                # turn 1: wrong-family callback proposal (cancelled by "Nein.")
                # turn 2 consumes the NEXT script entry (rejects skip the model)
                ("", [_cb("+491706666666")]),
                ("", [ToolCall(id="t-1", name="create_support_ticket",
                               arguments={"subject": "Zweite Anfrage"})]),
                ("", []),
            ],
            language="de",
        )
        cb_before = len(await _callback_rows(db_session, tenant))
        tk_before = len(await _ticket_rows(db_session, tenant))
        await session.respond("Bitte rufen Sie mich zurück unter +491706666666.")
        assert session._pending_action is not None
        await session.respond("Nein.")  # cancel the callback proposal
        assert session._pending_action is None

        first = await session.respond("Ich brauche ein Support-Ticket für den Router.")
        assert first.reply
        assert session._pending_action is not None
        assert session._pending_action.action == "create_support_ticket"
        await session.respond("Ja.")
        tickets = await _ticket_rows(db_session, tenant)
        assert any(t.subject == "Zweite Anfrage" for t in tickets)
        assert len(await _callback_rows(db_session, tenant)) == cb_before
        assert len(await _ticket_rows(db_session, tenant)) == tk_before + 1

    @pytest.mark.asyncio
    async def test_completed_claim_requires_successful_execution(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        """Approving a proposal whose execution FAILS must not report a
        stored reference or a completed action (no fake completion)."""
        session = _make_session(
            tenant,
            db_session,
            [("", [_cb("+491705550123")]), ("", [])],
        )
        # break persistence AFTER the question exists (simulates a failing write)
        session.tool_services.pop("callback_scheduler", None)
        before = len(await _callback_rows(db_session, tenant))
        await session.respond("Bitte rufen Sie mich zurück unter +491705550123.")
        assert session._pending_action is not None
        result = await session.respond("Ja.")
        assert len(await _callback_rows(db_session, tenant)) == before
        # the reply is the honest failure, never a reference/completion claim
        assert "R-" not in result.reply

    # -- provenance units -----------------------------------------------------------------

    def test_transcript_digit_extraction(self) -> None:
        found = transcript_digits(["Bitte anrufen: 0170 123 4567", "keine Nummer"])
        assert normalize_digits("0170 123 4567") in found

    def test_placeholder_detection(self) -> None:
        assert looks_like_placeholder("XXX XXX XXX XXX")
        assert looks_like_placeholder("")
        assert looks_like_placeholder("maybe")
        assert looks_like_placeholder("0170")
        assert not looks_like_placeholder("+491701234567")
        # F14: calendar values carry ≥5 digits but are never destinations
        assert looks_like_placeholder("29.12.2026")
        assert looks_like_placeholder("2026-12-29")
        assert looks_like_placeholder("12/25/26")
        assert not looks_like_placeholder("+43 664 1234567")

    def test_verify_destination_phone_rules(self) -> None:
        auth = {"491701234567"}
        assert verify_destination_phone(
            "+49 170 1234567", authorized=auth, enforce_provenance=True
        ).ok
        assert not verify_destination_phone(
            "0043123456789", authorized=auth, enforce_provenance=True
        ).ok
        # validity only when provenance is not enforced (registry-direct calls)
        assert verify_destination_phone(
            "0043123456789", authorized=set(), enforce_provenance=False
        ).ok
        # long authorized line re-formatted with country code still matches
        auth2 = {"6641234567"}
        assert verify_destination_phone(
            "+436641234567", authorized=auth2, enforce_provenance=True
        ).ok
        # short fragments never authorize longer unrelated numbers
        assert not verify_destination_phone(
            "99123456789", authorized={"12345"}, enforce_provenance=True
        ).ok


# --------------------------------------------------------------------------------------
# A2 — timezone authority (V21-N4)
# --------------------------------------------------------------------------------------


class TestA2BusinessTimezoneAuthority:
    def test_wrong_offset_is_normalized_to_business_wall_time(self) -> None:
        """29.12.2026 Berlin winter: the model's `+02:00` is wrong — the wall
        time 10:00 must be read as 10:00 Europe/Berlin = 09:00Z (the exact
        V21-N4 failure produced 08:00Z)."""
        start, err = resolve_business_instant("2026-12-29T10:00:00+02:00", "Europe/Berlin")
        assert err is None and start is not None
        assert start == datetime(2026, 12, 29, 9, 0, tzinfo=UTC)

    def test_naive_and_correct_offset_agree(self) -> None:
        naive, err1 = resolve_business_instant("2026-12-29T10:00:00", "Europe/Berlin")
        correct, err2 = resolve_business_instant("2026-12-29T10:00:00+01:00", "Europe/Berlin")
        assert err1 is None and err2 is None
        assert naive == correct == datetime(2026, 12, 29, 9, 0, tzinfo=UTC)

    def test_z_suffix_reads_as_wall_time_too(self) -> None:
        start, err = resolve_business_instant("2026-12-29T10:00:00Z", "Europe/Berlin")
        assert err is None
        assert start == datetime(2026, 12, 29, 9, 0, tzinfo=UTC)

    def test_dst_nonexistent_local_time_is_refused(self) -> None:
        # 2027-03-28 02:30 Europe/Berlin does not exist (spring-forward gap)
        start, err = resolve_business_instant("2027-03-28T02:30:00+01:00", "Europe/Berlin")
        assert start is None
        assert err == "nonexistent_local_time"

    def test_dst_ambiguous_local_time_resolves_to_earlier_occurrence(self) -> None:
        # 2026-10-25 02:30 Europe/Berlin happens twice — fold 0 (CEST, first)
        start, err = resolve_business_instant("2026-10-25T02:30:00+02:00", "Europe/Berlin")
        assert err is None and start is not None
        assert start == datetime(2026, 10, 25, 0, 30, tzinfo=UTC)

    def test_garbage_input_is_refused(self) -> None:
        start, err = resolve_business_instant("not-a-date", "Europe/Berlin")
        assert start is None and err == "invalid_start_time"

    @pytest.mark.asyncio
    async def test_booking_stores_business_wall_time_and_speaks_it_back(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        """DB evidence: the model sends a WRONG offset; the stored row is the
        business-local wall time in UTC and the confirmation question shows
        10:00 local (the caller asked for 10:00)."""
        from app.models.contact import Appointment

        session = _make_session(
            tenant,
            db_session,
            [
                (
                    "",
                    [ToolCall(
                        id="bk-1",
                        name="book_appointment",
                        arguments={
                            "start_at": "2026-12-29T10:00:00+02:00",
                            "service": "Damenhaarschnitt",
                        },
                    )],
                ),
                ("", []),
            ],
        )
        before = (
            await db_session.execute(
                select(Appointment).where(Appointment.tenant_id == tenant)
            )
        ).scalars().all()
        first = await session.respond(
            "Ich möchte einen Termin für einen Damenhaarschnitt am 29.12. um 10 Uhr."
        )
        assert session._pending_action is not None
        assert "2026-12-29 10:00" in first.reply  # business-local, not 09:00/08:00
        rows = (
            await db_session.execute(
                select(Appointment).where(Appointment.tenant_id == tenant)
            )
        ).scalars().all()
        assert len(rows) == len(before)  # nothing stored before the yes

        await session.respond("Ja.")
        rows = (
            await db_session.execute(
                select(Appointment).where(Appointment.tenant_id == tenant)
            )
        ).scalars().all()
        assert len(rows) == len(before) + 1
        # order-independent: the new row is the one whose start_at is the
        # business-local wall time this test booked (tenant is shared with
        # other modules — never assume rows[-1] is ours)
        matches = [
            r for r in rows
            if r.start_at is not None
            and (r.start_at if r.start_at.tzinfo else r.start_at.replace(tzinfo=UTC))
            == datetime(2026, 12, 29, 9, 0, tzinfo=UTC)
        ]
        assert len(matches) >= 1, "booked appointment not found by its exact start_at"
        stored = matches[0].start_at
        if stored.tzinfo is None:
            stored = stored.replace(tzinfo=UTC)
        assert stored == datetime(2026, 12, 29, 9, 0, tzinfo=UTC)

    @pytest.mark.asyncio
    async def test_nonexistent_dst_time_never_reaches_a_confirmation(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        from app.models.contact import Appointment

        session = _make_session(
            tenant,
            db_session,
            [
                (
                    "",
                    [ToolCall(
                        id="bk-2",
                        name="book_appointment",
                        arguments={
                            "start_at": "2027-03-28T02:30:00+01:00",
                            "service": "Damenhaarschnitt",
                        },
                    )],
                ),
            ],
        )
        before = (
            await db_session.execute(
                select(Appointment).where(Appointment.tenant_id == tenant)
            )
        ).scalars().all()
        result = await session.respond("Termin um 2:30 nachts bitte.")
        assert session._pending_action is None, "a nonexistent local time must not be proposed"
        assert "Uhrzeit" in result.reply or "existiert" in result.reply
        rows = (
            await db_session.execute(
                select(Appointment).where(Appointment.tenant_id == tenant)
            )
        ).scalars().all()
        assert len(rows) == len(before)


# --------------------------------------------------------------------------------------
# A3 — multilingual facts (V21-N2 + N5)
# --------------------------------------------------------------------------------------


class TestA3MultilingualFacts:
    def test_discount_schema_persists_owner_translations(self) -> None:
        """V21-N2: i18n keys must pass schema validation (they were silently
        dropped before) and survive a model round-trip."""
        raw = {
            "description": "10% Rabatt für Studenten",
            "conditions": "Montag bis Donnerstag",
            "description_en": "10% student discount",
            "conditions_en": "Mon-Thu with ID",
            "description_sq": "10% zbritje për studentët",
            "conditions_sq": "E hënë deri të enjte",
        }
        discount = BusinessDiscount.model_validate(raw)
        dumped = discount.model_dump()
        assert dumped["description_en"] == "10% student discount"
        assert dumped["conditions_en"] == "Mon-Thu with ID"
        assert dumped["description_sq"] == "10% zbritje për studentët"
        assert dumped["conditions_sq"] == "E hënë deri të enjte"

    def test_discount_schema_without_translations_still_valid(self) -> None:
        discount = BusinessDiscount.model_validate({"description": "Stammkunden5%"})
        assert discount.description_en == ""
        assert discount.description_sq == ""

    def test_facts_schema_validates_discounts_end_to_end(self) -> None:
        facts = BusinessFacts.model_validate(
            {
                "services": [],
                "opening_hours": {},
                "exceptions": [],
                "discounts": [
                    {
                        "description": "Frühbucher",
                        "description_en": "Early bird",
                        "conditions_en": "30 days ahead",
                    }
                ],
            }
        )
        assert facts.discounts[0].description_en == "Early bird"

    @pytest.mark.asyncio
    async def test_api_write_roundtrip_keeps_discount_i18n(
        self, client: Any, admin_session: dict[str, str], db_session: AsyncSession
    ) -> None:
        """PATCH the agent with owner-authored translations → GET returns them
        (schema → API → DB → agent config)."""
        created = client.post(
            "/api/v1/agents",
            headers=admin_session,
            json={
                "name": "V22 Discount i18n",
                "system_prompt": "test",
                "default_language": "de",
                "supported_languages": ["de", "en", "sq"],
            },
        )
        assert created.status_code == 201, created.text
        agent_id = created.json()["id"]
        facts = {
            "services": [],
            "opening_hours": {},
            "exceptions": [],
            "discounts": [
                {
                    "description": "10% für Studierende",
                    "conditions": "mit Ausweis",
                    "description_en": "10% for students",
                    "conditions_en": "with student ID",
                    "description_sq": "10% për studentët",
                    "conditions_sq": "me dokument studenti",
                }
            ],
        }
        patched = client.patch(
            f"/api/v1/agents/{agent_id}",
            headers=admin_session,
            json={"business_facts": facts},
        )
        assert patched.status_code == 200, patched.text
        stored = patched.json()["business_facts"]["discounts"][0]
        assert stored["description_en"] == "10% for students"
        assert stored["conditions_en"] == "with student ID"
        assert stored["description_sq"] == "10% për studentët"
        assert stored["conditions_sq"] == "me dokument studenti"

        fetched = client.get(f"/api/v1/agents/{agent_id}", headers=admin_session)
        assert fetched.status_code == 200, fetched.text
        again = fetched.json()["business_facts"]["discounts"][0]
        assert again["description_en"] == "10% for students"

    def test_rendered_discount_uses_owner_translation(self) -> None:
        """The deterministic answer renders the owner's EN text — never a
        machine translation, never the German base string."""
        index = FactIndex.from_facts(_FACTS)
        out = answer_from_facts(
            "Do you have any student discounts?",
            index,
            "en",
            datetime(2026, 12, 21, 12, 0, tzinfo=UTC),
        )
        assert out is not None
        assert "10% student discount" in out
        assert "Montag" not in out  # the German base never leaks into EN

    def test_albanian_alias_binds_the_right_service_and_qualifier(self) -> None:
        """V21-N5: an SQ alias reaches the EXACT service (price qualifier
        intact) instead of a garbled model answer; no other service matches."""
        index = FactIndex.from_facts(_FACTS)
        mentions = index.services_mentioned("Sa kushton prerja e grave?")
        assert mentions, "the SQ alias must bind the service"
        assert mentions[0].name == "Damenhaarschnitt"
        assert mentions[0].qualifier == "exact"

    def test_alias_collision_is_rejected_no_ambiguous_match(self) -> None:
        with pytest.raises(Exception) as exc:
            BusinessFacts.model_validate(
                {
                    "services": [
                        {"name": "Cut A", "price": "10", "aliases": ["prerje"]},
                        {"name": "Cut B", "price": "20", "aliases": ["prerje"]},
                    ],
                    "opening_hours": {},
                    "exceptions": [],
                    "discounts": [],
                }
            )
        assert "ambig" in str(exc.value).lower() or "already" in str(exc.value).lower()


# --------------------------------------------------------------------------------------
# A1 intent layer — the exact acceptance phrases
# --------------------------------------------------------------------------------------


class TestA1IntentPhrases:
    def test_exact_sq_ticket_phrase_routes_to_ticket(self) -> None:
        assert (
            detect_intent("Dua të krijoj një biletë për problemin tim me termin.")
            is Intent.TICKET
        )

    def test_gheg_booking_phrase_routes_to_booking(self) -> None:
        assert detect_intent("Du të lutem më jep një termin për nesër.") in (
            Intent.BOOKING,
            Intent.NONE,  # bare "termin" without an action verb stays ambiguous
        )

    def test_multi_family_with_two_strong_cues_stays_ambiguous(self) -> None:
        assert (
            detect_intent("Ich möchte einen Termin buchen und ein Ticket erstellen")
            is Intent.NONE
        )


# --------------------------------------------------------------------------------------
# Targeted follow-up (second acceptance): N4-R1 MDY provenance leak +
# D-VAL-1 Albanian opening-hours routing
# --------------------------------------------------------------------------------------


class TestN4R1ConversationProvenance:
    """Conversation-level proof for the MDY leak (WorkBuddy live failure):
    a date-only utterance must not authorize a callback whose digits are
    the reformatted date. The caller is asked for a real number; no
    confirmation question, no callback row."""

    @pytest.mark.asyncio
    async def test_mdy_date_digits_cannot_create_a_callback(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        session = _make_session(
            tenant,
            db_session,
            [("", [_cb("12252026")])],  # model reformats the date as a phone
            language="de",
        )
        before = len(await _callback_rows(db_session, tenant))
        result = await session.respond(
            "Am 12-25-2026 ist ein wichtiger Tag für mich. "
            "Bitte rufen Sie mich zurück."
        )
        assert session._pending_action is None, (
            "date digits must never become a confirmation question"
        )
        assert "Nummer" in result.reply, result.reply
        assert len(await _callback_rows(db_session, tenant)) == before

    @pytest.mark.asyncio
    async def test_spaced_mdy_date_digits_cannot_create_a_callback(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        session = _make_session(
            tenant,
            db_session,
            [("", [_cb("12 25 2026")])],
            language="de",
        )
        before = len(await _callback_rows(db_session, tenant))
        await session.respond(
            "Am 12 25 2026 habe ich einen wichtigen Tag. "
            "Bitte rufen Sie mich zurück."
        )
        assert session._pending_action is None
        assert len(await _callback_rows(db_session, tenant)) == before


class TestDVal1AlbanianHoursRouting:
    """Standalone-validation defect D-VAL-1: standard SQ opening-hours
    questions fell through to the model. The deterministic path must
    answer from configured facts (no LLM), weekday-specifically where
    asked, abstain where facts cannot resolve the question, and never
    write business records."""

    @pytest.mark.parametrize(
        "question",
        [
            "Cilat janë oraret e punës?",
            "Kur janë oraret e punës?",
            "Cilat janë oraret e punes?",  # ASCII diacritic-free spelling
            "Kur hapeni dhe kur mbylleni?",
        ],
    )
    def test_reported_sq_hours_questions_answer_deterministically(
        self, question: str
    ) -> None:
        from zoneinfo import ZoneInfo

        from app.agent.fact_answers import answer_from_facts
        from app.agent.fact_guard import FactIndex

        index = FactIndex.from_facts(_FACTS)
        now = datetime(2026, 12, 26, 12, 0, tzinfo=ZoneInfo("Europe/Berlin"))
        out = answer_from_facts(question, index, "sq", now)
        assert out is not None, question
        assert "10:00" in out and "16:00" in out

    @pytest.mark.parametrize(
        "question",
        ["Kur hapeni të martën?", "Kur hapeni te marten?", "Kur hapeni e martë?"],
    )
    def test_sq_weekday_specific_question_answers_that_day(
        self, question: str
    ) -> None:
        from zoneinfo import ZoneInfo

        from app.agent.fact_answers import answer_from_facts
        from app.agent.fact_guard import FactIndex

        index = FactIndex.from_facts(_FACTS)
        now = datetime(2026, 12, 26, 12, 0, tzinfo=ZoneInfo("Europe/Berlin"))
        out = answer_from_facts(question, index, "sq", now)
        assert out is not None, question
        assert "mart" in out and "10:00" in out
        assert "hënë" not in out and "hene" not in out  # only Tuesday, not the week

    def test_sq_date_specific_without_exception_abstains(self) -> None:
        """No configured exception for 29.12.2026 → the deterministic layer
        abstains instead of presenting the generic week as that date's
        answer (existing authoritative path (a), unchanged)."""
        from zoneinfo import ZoneInfo

        from app.agent.fact_answers import answer_from_facts
        from app.agent.fact_guard import FactIndex

        index = FactIndex.from_facts(_FACTS)  # exceptions: []
        now = datetime(2026, 12, 26, 12, 0, tzinfo=ZoneInfo("Europe/Berlin"))
        assert answer_from_facts("A jeni hapur më 29.12.2026?", index, "sq", now) is None

    def test_sq_date_specific_with_exception_uses_exception_record(self) -> None:
        from zoneinfo import ZoneInfo

        from app.agent.fact_answers import answer_from_facts
        from app.agent.fact_guard import FactIndex

        facts = {
            **_FACTS,
            "exceptions": [
                {"date": "2026-12-25", "label": "Krishtlindjet", "closed": True, "hours": ""}
            ],
        }
        index = FactIndex.from_facts(facts)
        now = datetime(2026, 12, 26, 12, 0, tzinfo=ZoneInfo("Europe/Berlin"))
        out = answer_from_facts("A jeni hapur më 25.12.2026?", index, "sq", now)
        assert out is not None and "25.12.2026" in out

    @pytest.mark.parametrize(
        "question",
        [
            "Sa është ora?",  # clock time — "ora" must not route as hours
            "Kam takim në orën 10.",  # statement, no question form
            "Orari i filmit është në orën 20.",  # statement about another schedule
        ],
    )
    def test_sq_negative_cases_do_not_route_to_hours(self, question: str) -> None:
        from zoneinfo import ZoneInfo

        from app.agent.fact_answers import answer_from_facts
        from app.agent.fact_guard import FactIndex

        index = FactIndex.from_facts(_FACTS)
        now = datetime(2026, 12, 26, 12, 0, tzinfo=ZoneInfo("Europe/Berlin"))
        assert answer_from_facts(question, index, "sq", now) is None, question

    def test_sq_hours_without_configured_hours_abstains(self) -> None:
        from zoneinfo import ZoneInfo

        from app.agent.fact_answers import answer_from_facts
        from app.agent.fact_guard import FactIndex

        facts = {k: v for k, v in _FACTS.items() if k != "opening_hours"}
        index = FactIndex.from_facts(facts)
        now = datetime(2026, 12, 26, 12, 0, tzinfo=ZoneInfo("Europe/Berlin"))
        assert answer_from_facts("Cilat janë oraret e punës?", index, "sq", now) is None

    @pytest.mark.asyncio
    async def test_sq_hours_question_needs_no_model_and_writes_nothing(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        from app.models.contact import Appointment

        session = _make_session(
            tenant, db_session, [("UNUSED-SCRIPTED-TEXT", [])], language="sq"
        )
        appt_before = len(
            (await db_session.execute(select(Appointment).where(Appointment.tenant_id == tenant))).scalars().all()
        )
        cb_before = len(await _callback_rows(db_session, tenant))
        tk_before = len(await _ticket_rows(db_session, tenant))

        result = await session.respond("Cilat janë oraret e punës?")
        assert result.provider == "deterministic_facts"
        assert session.router.calls == 0  # type: ignore[attr-defined]
        assert "10:00" in result.reply

        appt_after = len(
            (await db_session.execute(select(Appointment).where(Appointment.tenant_id == tenant))).scalars().all()
        )
        assert appt_after == appt_before
        assert len(await _callback_rows(db_session, tenant)) == cb_before
        assert len(await _ticket_rows(db_session, tenant)) == tk_before
