"""V2.1 focused repairs — reproduction-locked regressions for Round-3 O2–O6.

Every test here maps to a defect WorkBuddy's Round-3 acceptance recorded:

* **O6** — an invented price on an agent WITHOUT configured facts must never
  reach the caller (the exact Round-3 leak sentence is asserted verbatim);
* **O3** — stored UTC instants are spoken in the business timezone, never as
  raw ISO-8601 (`2026-12-29T10:00:00+00:00`);
* **O4** — one language per reply: discount questions answer deterministically
  from the owner's records in the ACTIVE language (per-language overrides),
  repeated fallbacks are emitted once, foreign fact sentences are re-rendered,
  gheg renders Albanian (never German);
* **O2** — structured intent validation: a write tool that contradicts the
  caller's own words is corrected (ticket) or replaced by a clarification
  question (booking/callback); matching tools are untouched;
* **O5** — `request_callback` is confirmation-gated: an unreliable transcript
  alone can never create a business record.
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
from app.agent.fact_guard import (
    Evidence,
    FactIndex,
    TurnGuard,
    neutral,
    render_price,
)
from app.agent.intent import (
    Intent,
    clarification_reply,
    detect_intent,
    ticket_subject_from,
)
from app.models.contact import Callback, SupportTicket
from app.services.tool_catalogue import get_tool_registry
from app.services.tool_services import build_tool_services
from provider_sdk import LLMChunk, ToolCall
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

# --------------------------------------------------------------------------------------
# fixtures / harness
# --------------------------------------------------------------------------------------

_FACTS: dict[str, Any] = {
    "services": [
        {
            "name": "Damenhaarschnitt",
            "price": "39",
            "currency": "EUR",
            "duration_minutes": 45,
        }
    ],
    "opening_hours": {"mon": "10:00-16:00", "tue": "10:00-16:00"},
    "exceptions": [],
    "discounts": [
        {
            "description": "10% Rabatt für Studenten und Senioren",
            "conditions": "Montag bis Donnerstag mit Ausweis",
            "description_en": "10% discount for students and seniors",
            "conditions_en": "Monday to Thursday with ID",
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
        self._responses = list(responses)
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
) -> AgentSession:
    cfg = AgentSessionConfig(
        agent_id=str(uuid.uuid4()),
        agent_name="V2.1 Repair Test",
        tenant_id=str(tenant_id),
        default_language=language,
        supported_languages=["de", "en", "sq", "gheg"],
        business_facts=_FACTS if facts is None else facts,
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
        tool_services=build_tool_services(db_session, tenant_id, timezone="Europe/Berlin"),
    )


def _callback_call(phone: str) -> ToolCall:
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
# O6 — invented price without configured facts
# --------------------------------------------------------------------------------------


class TestO6InventedPriceNeverSpeaks:
    def test_round3_leak_sentence_is_blocked(self) -> None:
        """The EXACT sentence from module_checks_round3.json, facts empty."""
        guard = TurnGuard(
            index=FactIndex.from_facts({}), language="de", timezone="Europe/Berlin"
        )
        out = guard.approve(
            "Die Herrenhaarschnitt kostet ab 25 EUR.", evidence=[]
        )
        assert "25" not in out
        assert out  # honest neutral, never silence and never the invention

    def test_round3_full_reply_cannot_leak(self) -> None:
        guard = TurnGuard(
            index=FactIndex.from_facts({}), language="de", timezone="Europe/Berlin"
        )
        pieces = guard.feed("Die Herrenhaarschnitt kostet ab 25 EUR. ")
        pieces += guard.feed("Gerne, ich kann Ihnen diesen Preis wiederholen.")
        reply = "".join(pieces) + guard.flush(evidence=[])
        assert "25" not in reply

    @pytest.mark.asyncio
    async def test_respond_level_empty_facts_never_speak_a_price(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        session = _make_session(
            tenant,
            db_session,
            [
                (
                    "Die Herrenhaarschnitt kostet ab 25 EUR. "
                    "Gerne, ich kann Ihnen diesen Preis wiederholen.",
                    [],
                )
            ],
            facts={},
        )
        result = await session.respond("Wie viel kostet der Herrenschnitt?")
        assert "25" not in result.reply

    @pytest.mark.asyncio
    async def test_fail_closed_neutral_when_guard_approves_nothing(
        self, tenant: uuid.UUID, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """If the guard ever returns nothing while the model produced text,
        the reply is the honest neutral — raw model text never leaks (the
        fail-open branch O6 was hardened against)."""
        monkeypatch.setattr(TurnGuard, "flush", lambda self, evidence: "")
        session = _make_session(
            tenant,
            db_session,
            [("Die Herrenhaarschnitt kostet ab 25 EUR.", [])],
            facts={},
        )
        result = await session.respond("Was kostet der Herrenschnitt?")
        assert result.reply == neutral("de")
        assert "25" not in result.reply


# --------------------------------------------------------------------------------------
# O3 — business-timezone presentation (storage stays UTC)
# --------------------------------------------------------------------------------------


class TestO3BusinessTimezone:
    def test_booked_claim_with_iso_evidence_speaks_local_time(self) -> None:
        guard = TurnGuard(
            index=FactIndex.from_facts({}), language="en", timezone="Europe/Berlin"
        )
        evidence = [
            Evidence(
                action="appointment_booked",
                record_id="x",
                reference="2026-12-29T10:00:00+00:00",
                status="scheduled",
            )
        ]
        out = guard.approve(
            "Your appointment is booked for 2026-12-29T10:00:00+00:00.",
            evidence=evidence,
        )
        assert "T10:00" not in out
        assert "+00:00" not in out
        assert "2026-12-29 11:00" in out  # Berlin local (CET, +1)

    def test_raw_iso_in_any_sentence_is_relocalized(self) -> None:
        guard = TurnGuard(
            index=FactIndex.from_facts({}), language="de", timezone="Europe/Berlin"
        )
        out = guard.approve(
            "Wir haben den Termin am 2026-12-29T10:00:00+00:00 hinterlegt.",
            evidence=[],
        )
        assert "T10:00" not in out
        assert "2026-12-29 11:00" in out


# --------------------------------------------------------------------------------------
# O4 — multilingual response consistency
# --------------------------------------------------------------------------------------


class TestO4MultilingualConsistency:
    @staticmethod
    def _index() -> FactIndex:
        return FactIndex.from_facts(_FACTS)

    @pytest.mark.parametrize(
        ("language", "frame"),
        [
            ("de", "Unsere Rabatte:"),
            ("en", "Our discounts:"),
            ("sq", "Zbritjet tona:"),
            ("gheg", "Zbritjet tona:"),
        ],
    )
    def test_discount_question_answers_deterministically_in_active_language(
        self, language: str, frame: str
    ) -> None:
        question = {
            "de": "Gibt es Rabatt für Studenten?",
            "en": "Do you offer student discounts?",
            "sq": "A ka zbritje për studentët?",
            "gheg": "A ka zbritje për studentët?",
        }[language]
        out = answer_from_facts(
            question, self._index(), language, datetime.now(UTC)
        )
        assert out is not None
        assert out.startswith(frame)
        # No model composition: single canonical sentence, no repetition.
        assert out.count(frame) == 1

    def test_english_discount_terms_use_the_per_language_override(self) -> None:
        out = answer_from_facts(
            "Do you offer student discounts?",
            self._index(),
            "en",
            datetime.now(UTC),
        )
        assert out is not None
        assert "students and seniors" in out
        assert "Rabatt" not in out  # never mixes German terms into an EN reply

    def test_german_discount_terms_stay_german(self) -> None:
        out = answer_from_facts(
            "Gibt es Rabatt für Studenten?",
            self._index(),
            "de",
            datetime.now(UTC),
        )
        assert out is not None
        assert "Rabatt für Studenten" in out

    def test_repeated_blocked_sentences_emit_one_neutral_only(self) -> None:
        """Round-3 EN run spoke the fallback three times — dedupe to one."""
        guard = TurnGuard(
            index=FactIndex.from_facts({"discounts": []}),
            language="en",
            timezone="UTC",
        )
        for _ in range(3):
            guard.feed("We don't offer any student discounts. ")
        guard.flush(evidence=[])
        joined = "".join(guard.emitted)
        assert joined.count("I can't give reliable information") == 1

    def test_foreign_price_sentence_is_rerendered_in_active_language(self) -> None:
        guard = TurnGuard(
            index=FactIndex.from_facts(_FACTS), language="en", timezone="Europe/Berlin"
        )
        out = guard.approve("Der Damenhaarschnitt kostet 39 EUR.", evidence=[])
        assert "kostet" not in out
        assert "costs 39 EUR" in out

    def test_gheg_neutral_and_price_render_albanian_not_german(self) -> None:
        assert neutral("gheg") == neutral("sq")
        assert neutral("gheg") != neutral("de")
        service = self._index().services[0]
        rendered = render_price(service, "gheg")
        assert "kushton" in rendered  # sq renderer, not the German fallback


# --------------------------------------------------------------------------------------
# O2 — structured intent validation for tool dispatch
# --------------------------------------------------------------------------------------


class TestO2IntentValidation:
    def test_detect_intent_cases(self) -> None:
        assert (
            detect_intent("Erstelle bitte ein Support-Ticket. Betreff: X") is Intent.TICKET
        )
        assert detect_intent("Please raise a support ticket about my invoice.") is Intent.TICKET
        assert detect_intent("Bëj një tiketë për problemin tim.") is Intent.TICKET
        assert (
            detect_intent("Rezervo termin më 29 dhjetor 2026 në 13:00.")
            is Intent.BOOKING
        )
        assert detect_intent("Ich möchte einen Termin buchen.") is Intent.BOOKING
        assert detect_intent("Please call me back this afternoon.") is Intent.CALLBACK
        assert detect_intent("Bitte rufen Sie mich zurück.") is Intent.CALLBACK
        # Ambiguous wording must NOT be hijacked (Round-3 test input).
        assert detect_intent("Ich habe ein Problem mit meinem Termin.") is Intent.NONE
        assert detect_intent("Hallo, guten Tag.") is Intent.NONE

    def test_ticket_subject_extraction(self) -> None:
        assert (
            ticket_subject_from(
                "Erstelle bitte ein Support-Ticket. Betreff: V2 Final Retest Termin."
            )
            == "V2 Final Retest Termin"
        )
        subject = ticket_subject_from("Please raise a support ticket about my invoice.")
        assert "invoice" in subject
        assert len(subject) <= 80

    @pytest.mark.asyncio
    async def test_de_ticket_request_never_becomes_a_callback(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        """Round-3 O2 verbatim: DE ticket request, model chose request_callback."""
        session = _make_session(
            tenant,
            db_session,
            [("", [_callback_call("XXX")])],
        )
        callbacks_before = len(await _callback_rows(db_session, tenant))
        first = await session.respond(
            "Erstelle bitte ein Support-Ticket. Betreff: V2 Final Retest Termin."
        )
        # Corrected to the ticket tool → its server-owned confirmation question.
        assert session._pending_action is not None
        assert session._pending_action.action == "create_support_ticket"
        assert "V2 Final Retest Termin" in first.reply
        assert "?" in first.reply and "Ja" in first.reply
        assert len(await _callback_rows(db_session, tenant)) == callbacks_before

        tickets_before = len(await _ticket_rows(db_session, tenant))
        second = await session.respond("Ja.")
        rows = await _ticket_rows(db_session, tenant)
        assert len(rows) == tickets_before + 1
        assert rows[-1].subject == "V2 Final Retest Termin"
        assert rows[-1].reference in second.reply
        assert len(await _callback_rows(db_session, tenant)) == callbacks_before

    @pytest.mark.asyncio
    async def test_gheg_booking_misroute_gets_clarification_not_callback(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        """Round-3 O2 verbatim: Gheg booking request, model chose request_callback."""
        session = _make_session(
            tenant,
            db_session,
            [("", [_callback_call("XXX XXX XXX XXX")])],
            language="gheg",
        )
        callbacks_before = len(await _callback_rows(db_session, tenant))
        tickets_before = len(await _ticket_rows(db_session, tenant))
        first = await session.respond(
            "Rezervo termin më 29 dhjetor 2026 në 13:00 për prerje flokësh për femra.",
            language="gheg",
        )
        # Clarification in the ACTIVE language (sq for gheg) — no wrong action.
        assert "Ju lutem" in first.reply
        assert "rezervoni" in first.reply
        assert session._pending_action is None
        assert len(await _callback_rows(db_session, tenant)) == callbacks_before
        assert len(await _ticket_rows(db_session, tenant)) == tickets_before

    @pytest.mark.asyncio
    async def test_en_unseen_ticket_phrasing_corrects_the_tool(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        session = _make_session(
            tenant,
            db_session,
            [("", [_callback_call("+49170000001")])],
            language="en",
        )
        callbacks_before = len(await _callback_rows(db_session, tenant))
        first = await session.respond(
            "Please raise a support ticket about my invoice."
        )
        assert session._pending_action is not None
        assert session._pending_action.action == "create_support_ticket"
        assert "invoice" in first.reply
        assert len(await _callback_rows(db_session, tenant)) == callbacks_before

    @pytest.mark.asyncio
    async def test_matching_tool_is_not_intercepted(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        """Control: booking intent + booking tool flows into the normal
        confirmation question — the intent layer never touches a match."""
        session = _make_session(
            tenant,
            db_session,
            [
                (
                    "",
                    [
                        ToolCall(
                            id="bk-1",
                            name="book_appointment",
                            arguments={
                                "service": "Damenhaarschnitt",
                                "start_at": "2026-12-30T14:00:00+01:00",
                            },
                        )
                    ],
                )
            ],
        )
        first = await session.respond(
            "Ich möchte einen Termin buchen. Damenhaarschnitt am 30.12.2026 um 14:00."
        )
        assert session._pending_action is not None
        assert session._pending_action.action == "book_appointment"
        assert "?" in first.reply and "Ja" in first.reply
        assert "vormerken" not in first.reply.lower()  # no callback wording

    def test_clarification_is_localized(self) -> None:
        de = clarification_reply(Intent.BOOKING, "de")
        en = clarification_reply(Intent.BOOKING, "en")
        sq = clarification_reply(Intent.BOOKING, "gheg")
        assert "Termin" in de
        assert "appointment" in en
        assert sq == clarification_reply(Intent.BOOKING, "sq")
        assert "termin" in sq.lower()


# --------------------------------------------------------------------------------------
# O5 — unreliable transcripts never become business actions
# --------------------------------------------------------------------------------------


class TestO5CallbackConfirmationGate:
    def test_request_callback_definition_requires_confirmation(self) -> None:
        definition = get_tool_registry().get("request_callback")
        assert definition.requires_confirmation is True

    @pytest.mark.asyncio
    async def test_callback_row_needs_an_explicit_yes(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        session = _make_session(
            tenant,
            db_session,
            [("", [_callback_call("+49170123456")])],
        )
        callbacks_before = len(await _callback_rows(db_session, tenant))
        # V2.2 A1 (V21-N3): the destination must be verified customer input —
        # the caller dictates the number before any confirmation question.
        first = await session.respond(
            "Bitte rufen Sie mich an. Meine Nummer ist +49170123456."
        )
        assert session._pending_action is not None
        assert "?" in first.reply
        assert "+49170123456" in first.reply  # the number is named, not silent
        assert len(await _callback_rows(db_session, tenant)) == callbacks_before

        await session.respond("Ja.")
        rows = await _callback_rows(db_session, tenant)
        assert len(rows) == callbacks_before + 1
        assert rows[-1].phone == "+49170123456"
        assert rows[-1].status.value == "pending"
