"""Phase 3.1 correctness round 2 — end-to-end conversation connections.

Regression tests for the gaps found between individually tested components:

1. Caller confirmation is server-owned: the conversation executor must ask for
   confirmation in the conversation language, bind approval to session/action/
   customer/arguments, execute only the approved action, treat rejection as
   cancellation and invalidate approval when arguments change.
2. Valid confirmations survive the FactGuard: ticket/callback spoken strings
   keep their stored reference and status (ticket status "offen" is not an
   opening-hours claim; callbacks are not misread as tickets; references are
   never dropped from the approved stream).
3. Existing SQLite databases upgrade safely: missing columns AND indexes are
   added, pre-existing duplicates are reported without deleting rows, repeated
   startup is safe.
4. Concurrent duplicate requests with separate sessions yield one row and the
   same stored result for both callers; sessions stay usable.

All tests are deterministic with a scripted model/provider; they are not
evidence of real-model quality.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from app.agent.conversation import AgentSession, AgentSessionConfig, InMemoryRetriever
from app.agent.fact_guard import Evidence, FactIndex, TurnGuard, neutral
from app.models.call import Call, CallDirection
from app.models.contact import Callback, CallbackStatus, SupportTicket
from app.models.tenant import Tenant
from app.services.tool_catalogue import get_tool_registry
from app.services.tool_services import ToolServices, build_tool_services
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from tool_sdk import ToolContext

# --------------------------------------------------------------------------------------
# fixtures / helpers
# --------------------------------------------------------------------------------------


@pytest.fixture
async def tenant(client: Any, admin_session: dict[str, str], db_session: Any) -> uuid.UUID:
    del admin_session
    row = (await db_session.execute(select(Tenant).limit(1))).scalar_one()
    return row.id


def _facts() -> dict[str, Any]:
    return {
        "services": [{"name": "Dauerwelle", "price": "79", "currency": "EUR"}],
        "opening_hours": {
            "mon": "10:00-16:00",
            "tue": "10:00-16:00",
            "wed": "10:00-16:00",
            "thu": "10:00-16:00",
            "fri": "10:00-16:00",
            "sat": "09:00-13:00",
            "sun": "closed",
        },
        "exceptions": [
            {"date": "2026-12-24", "label": "Weihnachten", "closed": True, "hours": ""},
        ],
    }


class _ScriptedLLM:
    """Fake provider: yields the scripted tool calls/text chunks of one step."""

    def __init__(self, step: dict[str, Any]) -> None:
        self._step = step

    def info(self) -> Any:
        return SimpleNamespace(name="fake-test", description="unit test fake", default_model="fake")

    async def stream(self, _request: Any) -> Any:
        from provider_sdk import FinishReason, LLMChunk, ToolCall

        for call in self._step.get("tool_calls", []):
            yield LLMChunk(
                tool_call_delta=ToolCall(
                    id=f"call-{uuid.uuid4().hex[:8]}",
                    name=call["name"],
                    arguments=call.get("arguments", {}),
                )
            )
        text = self._step.get("text", "")
        size = int(self._step.get("chunk", 8))
        for start in range(0, len(text), size):
            yield LLMChunk(text=text[start : start + size])
        yield LLMChunk(finish_reason=FinishReason.STOP)


class _ScriptedRouter:
    """Router returning one scripted step per LLM call (in order)."""

    def __init__(self, steps: list[dict[str, Any]]) -> None:
        self._steps = list(steps)
        self.calls = 0

    async def execute(self, _kind: Any, fn: Any, **_kwargs: Any) -> Any:
        step = self._steps[min(self.calls, len(self._steps) - 1)]
        self.calls += 1
        value = await fn(_ScriptedLLM(step))
        return SimpleNamespace(value=value, provider="fake-test")


def _make_session(
    router: Any,
    tenant_id: uuid.UUID,
    db_session: Any,
    *,
    language: str = "de",
    permissions: frozenset[str] = frozenset({"*"}),
    tools: tuple[str, ...] = ("create_support_ticket", "request_callback", "save_opt_out"),
    call_id: uuid.UUID | None = None,
    contact_id: str | None = None,
    services: dict[str, Any] | None = None,
    registry: Any = None,
) -> AgentSession:
    cfg = AgentSessionConfig(
        agent_id=str(uuid.uuid4()),
        agent_name="Test Agent",
        tenant_id=str(tenant_id),
        call_id=str(call_id) if call_id else None,
        contact_id=contact_id,
        default_language=language,
        supported_languages=["de", "en", "sq"],
        business_facts=_facts(),
        enabled_tools=list(tools),
        permissions=permissions,
        disclosure_required=False,
        tool_top_k=0,
    )
    tool_services = services if services is not None else build_tool_services(db_session, tenant_id, call_id=call_id)
    return AgentSession(
        cfg,
        router=router,
        tools=registry if registry is not None else get_tool_registry(),
        retriever=InMemoryRetriever([]),
        tool_services=tool_services,
    )


async def _ticket_rows(db: Any, tenant_id: uuid.UUID) -> list[SupportTicket]:
    rows = await db.execute(
        select(SupportTicket).where(SupportTicket.tenant_id == tenant_id).order_by(SupportTicket.created_at)
    )
    return list(rows.scalars().all())


async def _callback_rows(db: Any, tenant_id: uuid.UUID) -> list[Callback]:
    rows = await db.execute(select(Callback).where(Callback.tenant_id == tenant_id))
    return list(rows.scalars().all())


# --------------------------------------------------------------------------------------
# 1. Server-owned confirmation workflow (conversation level)
# --------------------------------------------------------------------------------------


class TestTicketConfirmationWorkflow:
    @pytest.mark.asyncio
    async def test_request_asks_confirmation_and_approval_saves_exactly_one_ticket(
        self, tenant: uuid.UUID, db_session: Any, client: Any, admin_session: dict[str, str]
    ) -> None:
        tenant_id = tenant
        call = Call(tenant_id=tenant_id, agent_id=None, direction=CallDirection.INBOUND)
        db_session.add(call)
        await db_session.flush()
        before = len(await _ticket_rows(db_session, tenant_id))

        router = _ScriptedRouter([
            {"tool_calls": [{"name": "create_support_ticket", "arguments": {"subject": "Termin verschieben"}}]},
            {"text": "Soll ich das für Sie erledigen?"},
        ])
        session = _make_session(router, tenant_id, db_session, call_id=call.id)

        first = await session.respond("Ich habe ein Problem mit meinem Termin.")
        # No row is written before explicit approval.
        assert len(await _ticket_rows(db_session, tenant_id)) == before
        # The server asks a German confirmation question naming the proposed action.
        assert "Termin verschieben" in first.reply
        assert "?" in first.reply and "Ja" in first.reply and "Nein" in first.reply
        assert any(w in first.reply.lower() for w in ("ja", "nein", "bestätig"))
        assert not any(w in first.reply.lower() for w in ("gespeichert", "vorgangsnummer t-"))

        second = await session.respond("Ja, bitte.")
        rows = await _ticket_rows(db_session, tenant_id)
        assert len(rows) == before + 1
        saved = rows[-1]
        assert saved.subject == "Termin verschieben"
        assert saved.status == "open" if isinstance(saved.status, str) else saved.status.value == "open"
        assert saved.reference in second.reply
        assert "offen" in second.reply
        assert any(ex.ok and ex.result.get("reference") == saved.reference for ex in second.tool_executions)

        # Owner-visible record carries the same reference.
        listed = client.get("/api/v1/contacts/tickets/list", headers=admin_session)
        assert listed.status_code == 200
        assert saved.reference in {item["reference"] for item in listed.json()["items"]}

    @pytest.mark.asyncio
    async def test_confirmation_question_is_localized(
        self, tenant: uuid.UUID, db_session: Any
    ) -> None:
        tenant_id = tenant
        for lang, words in (("en", ("save", "yes")), ("sq", ("ruaj", "po"))):
            router = _ScriptedRouter([
                {"tool_calls": [{"name": "create_support_ticket", "arguments": {"subject": f"Issue {lang}"}}]},
            ])
            session = _make_session(router, tenant_id, db_session, language=lang)
            result = await session.respond("I need help." if lang == "en" else "Më duhet ndihmë.")
            low = result.reply.lower()
            assert any(w in low for w in words), (lang, result.reply)
            assert "?" in result.reply

    @pytest.mark.asyncio
    async def test_rejection_cancels_without_saving(self, tenant: uuid.UUID, db_session: Any) -> None:
        tenant_id = tenant
        before = len(await _ticket_rows(db_session, tenant_id))
        router = _ScriptedRouter([
            {"tool_calls": [{"name": "create_support_ticket", "arguments": {"subject": "Reklamation"}}]},
        ])
        session = _make_session(router, tenant_id, db_session)
        await session.respond("Ich möchte etwas melden.")
        reply = await session.respond("Nein, doch nicht.")
        assert len(await _ticket_rows(db_session, tenant_id)) == before
        assert "nicht" in reply.reply.lower() or "nichts" in reply.reply.lower()
        assert not reply.tool_executions
        # The pending action is gone: a later "yes" cannot resurrect it.
        router2 = _ScriptedRouter([{"text": "Alles klar."}])
        session.router = router2
        late = await session.respond("Ja.")
        assert len(await _ticket_rows(db_session, tenant_id)) == before
        assert "T-" not in late.reply

    @pytest.mark.asyncio
    async def test_changed_arguments_require_new_confirmation(self, tenant: uuid.UUID, db_session: Any) -> None:
        tenant_id = tenant
        before = len(await _ticket_rows(db_session, tenant_id))
        router = _ScriptedRouter([
            {"tool_calls": [{"name": "create_support_ticket", "arguments": {"subject": "Termin verschieben"}}]},
            {"tool_calls": [{"name": "create_support_ticket", "arguments": {"subject": "Reklamation Haarfarbe"}}]},
        ])
        session = _make_session(router, tenant_id, db_session)
        # Ticket-intent wording: the intent layer must not intercept a model
        # that CHOSE the ticket tool (V2.1 O2 only blocks contradictions).
        first = await session.respond("Erstelle bitte ein Support-Ticket. Betreff: Termin verschieben.")
        assert "Termin verschieben" in first.reply
        # Caller changes the request; the model proposes the tool with new arguments.
        second = await session.respond("Eigentlich geht es um eine Reklamation meiner Haarfarbe.")
        assert "Reklamation Haarfarbe" in second.reply
        assert "Termin verschieben" not in second.reply
        assert len(await _ticket_rows(db_session, tenant_id)) == before
        third = await session.respond("Ja.")
        rows = await _ticket_rows(db_session, tenant_id)
        assert len(rows) == before + 1
        assert rows[-1].subject == "Reklamation Haarfarbe"
        assert rows[-1].reference in third.reply

    @pytest.mark.asyncio
    async def test_old_yes_is_not_reused_after_an_unrelated_turn(self, tenant: uuid.UUID, db_session: Any) -> None:
        tenant_id = tenant
        before = len(await _ticket_rows(db_session, tenant_id))
        router = _ScriptedRouter([
            {"tool_calls": [{"name": "create_support_ticket", "arguments": {"subject": "Angebot"}}]},
            {"text": "Die Dauerwelle kostet 79 EUR."},
            {"text": "Gerne."},
        ])
        session = _make_session(router, tenant_id, db_session)
        await session.respond("Bitte ein Angebot anlegen.")
        await session.respond("Was kostet eine Dauerwelle?")  # unrelated turn clears the proposal
        late = await session.respond("Ja.")
        assert len(await _ticket_rows(db_session, tenant_id)) == before
        assert "T-" not in late.reply

    @pytest.mark.asyncio
    async def test_repeated_request_requires_confirmation_again(self, tenant: uuid.UUID, db_session: Any) -> None:
        tenant_id = tenant
        before = len(await _ticket_rows(db_session, tenant_id))
        router = _ScriptedRouter([
            {"tool_calls": [{"name": "create_support_ticket", "arguments": {"subject": "Wiederholung"}}]},
            {"tool_calls": [{"name": "create_support_ticket", "arguments": {"subject": "Wiederholung"}}]},
        ])
        session = _make_session(router, tenant_id, db_session)
        await session.respond("Bitte Vorgang anlegen.")
        first_yes = await session.respond("Ja.")
        assert len(await _ticket_rows(db_session, tenant_id)) == before + 1
        assert "T-" in first_yes.reply

        again = await session.respond("Bitte noch einmal Vorgang anlegen.")
        # A second request must ask again — never silently reuse the earlier yes.
        assert len(await _ticket_rows(db_session, tenant_id)) == before + 1
        assert "Wiederholung" in again.reply and "?" in again.reply
        second_yes = await session.respond("Ja.")
        rows = await _ticket_rows(db_session, tenant_id)
        assert len(rows) == before + 1  # same action → same row, not a duplicate
        assert rows[-1].reference in second_yes.reply

    @pytest.mark.asyncio
    async def test_approval_still_respects_authorization_outside_the_model(
        self, tenant: uuid.UUID, db_session: Any
    ) -> None:
        from tool_sdk import (
            ToolCategory,
            ToolDefinition,
            ToolImplementation,
            ToolRegistry,
            ToolResult,
        )

        registry = ToolRegistry()

        async def guarded(_args: dict[str, Any], _ctx: ToolContext) -> ToolResult:
            return ToolResult(ok=True, data={"action": "secret_action", "record_id": "1", "reference": "S-0000000001"})

        registry.register(
            ToolDefinition(
                name="guarded_write",
                description="Guarded write",
                parameters={"type": "object", "properties": {"note": {"type": "string"}}, "required": ["note"]},
                handler=guarded,
                category=ToolCategory.GENERIC,
                permission="guarded:write",
                requires_confirmation=True,
                implementation=ToolImplementation.IMPLEMENTED,
            )
        )
        router = _ScriptedRouter([
            {"tool_calls": [{"name": "guarded_write", "arguments": {"note": "x"}}]},
        ])
        session = _make_session(
            router, tenant, db_session, tools=("guarded_write",), permissions=frozenset(), registry=registry
        )
        await session.respond("Bitte ausführen.")
        reply = await session.respond("Ja.")
        assert "S-0000000001" not in reply.reply
        assert not any(ex.ok for ex in reply.tool_executions)

    @pytest.mark.asyncio
    async def test_unbound_tool_cannot_be_invoked_by_the_model(self, tenant: uuid.UUID, db_session: Any) -> None:
        before = len(await _ticket_rows(db_session, tenant))
        router = _ScriptedRouter([
            {"tool_calls": [{"name": "create_support_ticket", "arguments": {"subject": "Nicht gebunden"}}]},
            {"text": "Erledigt."},
        ])
        session = _make_session(router, tenant, db_session, tools=("request_callback",))
        result = await session.respond("Bitte Vorgang anlegen.")
        assert len(await _ticket_rows(db_session, tenant)) == before
        assert "T-" not in result.reply


# --------------------------------------------------------------------------------------
# 2. Spoken confirmations survive the output guard (de / en / sq, streaming)
# --------------------------------------------------------------------------------------


def _ctx(services: dict[str, Any], tenant_id: uuid.UUID, language: str) -> ToolContext:
    return ToolContext(
        tenant_id=str(tenant_id), language=language, permissions=frozenset({"*"}), confirmed=True, services=services
    )


class TestConfirmationsSurviveGuard:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("lang", ["de", "en", "sq"])
    async def test_ticket_spoken_text_through_guard_stream_and_fallback(
        self, tenant: uuid.UUID, db_session: Any, lang: str
    ) -> None:
        registry = get_tool_registry()
        result = await registry.execute(
            "create_support_ticket",
            {"subject": f"Guard {lang}"},
            _ctx(build_tool_services(db_session, tenant), tenant, lang),
        )
        assert result.ok and result.spoken
        ref = result.data["reference"]
        evidence = [Evidence("support_ticket_created", result.data["record_id"], ref, result.data["status"])]

        # (a) whole string via approve
        guard = TurnGuard(index=FactIndex.from_facts(_facts()), language=lang, timezone="Europe/Berlin")
        out = guard.approve(result.spoken, evidence)
        assert ref in out, (lang, result.spoken, out)
        assert out != neutral(lang)

        # (b) streaming with different chunk boundaries
        for chunk in (1, 5, 13, len(result.spoken)):
            emitted: list[str] = []
            g = TurnGuard(
                index=FactIndex.from_facts(_facts()), language=lang, timezone="Europe/Berlin", emit=emitted.append
            )
            for i in range(0, len(result.spoken), chunk):
                g.feed(result.spoken[i : i + chunk])
            text = g.flush(evidence)
            assert ref in text and ref in "".join(emitted), (lang, chunk, text)
            assert neutral(lang) not in text

        # (c) tool-only fallback path
        emitted2: list[str] = []
        g2 = TurnGuard(
            index=FactIndex.from_facts(_facts()), language=lang, timezone="Europe/Berlin", emit=emitted2.append
        )
        fallback = g2.emit_fallback(result.spoken, evidence)
        assert ref in fallback and ref in "".join(emitted2)
        assert neutral(lang) not in fallback

    @pytest.mark.asyncio
    @pytest.mark.parametrize("lang", ["de", "en", "sq"])
    async def test_callback_spoken_text_is_not_a_ticket_claim_and_keeps_reference(
        self, tenant: uuid.UUID, db_session: Any, lang: str
    ) -> None:
        registry = get_tool_registry()
        result = await registry.execute(
            "request_callback",
            {"phone": "+491701234567", "reason": f"guard {lang}"},
            _ctx(build_tool_services(db_session, tenant), tenant, lang),
        )
        assert result.ok and result.spoken
        ref = result.data["reference"]
        evidence = [Evidence("callback_requested", result.data["record_id"], ref, result.data["status"])]
        spoken = result.spoken

        guard = TurnGuard(index=FactIndex.from_facts(_facts()), language=lang, timezone="Europe/Berlin")
        out = guard.approve(spoken, evidence)
        assert ref in out and out != neutral(lang), (lang, spoken, out)
        # No invented callback time or completed call.
        assert "9 Uhr" not in out and "9am" not in out.lower() and "09:00" not in out

        emitted: list[str] = []
        g = TurnGuard(
            index=FactIndex.from_facts(_facts()), language=lang, timezone="Europe/Berlin", emit=emitted.append
        )
        for i in range(0, len(spoken), 9):
            g.feed(spoken[i : i + 9])
        streamed = g.flush(evidence)
        assert ref in streamed and ref in "".join(emitted), (lang, streamed)
        assert neutral(lang) not in streamed

    def test_ticket_status_is_not_an_opening_hours_claim(self) -> None:
        ev = [Evidence("support_ticket_created", "id1", "T-ABC123DEF", "open")]
        for sentence in (
            "Vorgangsnummer T-ABC123DEF, Status: offen.",
            "Reference T-ABC123DEF, status: open.",
            "Referenca T-ABC123DEF, statusi: hapur.",
        ):
            guard = TurnGuard(index=FactIndex.from_facts(_facts()), language="de", timezone="Europe/Berlin")
            out = guard.approve(sentence, ev)
            assert out == sentence, (sentence, out)
            assert out != neutral("de")

    def test_callback_claim_not_misclassified_as_ticket(self) -> None:
        ev = [Evidence("callback_requested", "id2", "R-ABCDEF1234", "pending")]
        sentence = "Your callback request is saved — reference R-ABCDEF1234, status: pending."
        guard = TurnGuard(index=FactIndex.from_facts(_facts()), language="en", timezone="Europe/Berlin")
        out = guard.approve(sentence, ev)
        assert "R-ABCDEF1234" in out and out != neutral("en"), out

    def test_model_claim_without_reference_gets_structured_confirmation(self) -> None:
        ev = [Evidence("support_ticket_created", "id1", "T-ABC123DEF", "open")]
        guard = TurnGuard(index=FactIndex.from_facts(_facts()), language="en", timezone="Europe/Berlin")
        out = guard.approve("Your request has been saved.", ev)
        assert "T-ABC123DEF" in out and out != neutral("en"), out
        assert "open" in out.lower()

    def test_invented_callback_time_is_not_spoken(self) -> None:
        ev = [Evidence("callback_requested", "id2", "R-ABCDEF1234", "pending")]
        claim = "Ihre Rückrufanfrage ist gespeichert — wir rufen Sie morgen um 9 Uhr zurück."
        guard = TurnGuard(index=FactIndex.from_facts(_facts()), language="de", timezone="Europe/Berlin")
        out = guard.approve(claim, ev)
        assert "R-ABCDEF1234" in out, out
        assert "9 Uhr" not in out and "morgen" not in out.lower(), out
        assert "vorgemerkt" in out.lower()

    def test_paraphrased_callback_receipt_and_call_promise_are_replaced(self) -> None:
        """Real 1.7B wording: 'Callback ... erhalten. Sie werden bald zurückgerufen.'

        Both sentences claim a saved callback / promise a call. With saved evidence
        the guard must emit ONE canonical pending confirmation (stored reference,
        no call/time promise); without evidence both must be neutral.
        """
        claim = (
            "Ich habe den Callback für den Ruf unter 0170 1234567 erhalten. "
            "Sie werden bald zurückgerufen."
        )
        ev = [Evidence("callback_requested", "id2", "R-ABCDEF1234", "pending")]
        emitted: list[str] = []
        guard = TurnGuard(
            index=FactIndex.from_facts(_facts()),
            language="de",
            timezone="Europe/Berlin",
            emit=emitted.append,
        )
        out = guard.emit_fallback(claim, ev)
        assert "R-ABCDEF1234" in out, out
        assert "vorgemerkt" in out.lower(), out
        assert "noch kein Rückrufzeitpunkt bestätigt" in out, out
        assert "bald zurückgerufen" not in out.lower(), out
        assert out.count("R-ABCDEF1234") == 1, out
        assert neutral("de") not in out

        # No saved evidence: neither sentence may sound like a receipt or promise.
        for sentence in (
            "Ich habe den Callback für den Ruf unter 0170 1234567 erhalten.",
            "Sie werden bald zurückgerufen.",
            "I have received your callback request.",
            "You will be called back soon.",
        ):
            lang = "de" if "Callback für" in sentence or "zurückgerufen" in sentence else "en"
            g = TurnGuard(index=FactIndex.from_facts(_facts()), language=lang, timezone="Europe/Berlin")
            assert g.approve(sentence, []) == neutral(lang), (sentence, g.approve(sentence, []))

    def test_callback_request_paraphrase_and_contact_promise_are_replaced(self) -> None:
        # Real 1.7B wording observed on the final candidate: the callback row
        # existed but the reply promised contact without a reference.
        claim = "Ich habe den Rückruf angefragt. Bitte warten Sie, bis ich Sie kontaktiere."
        g = TurnGuard(
            index=FactIndex.from_facts(_facts()), language="de", timezone="Europe/Berlin"
        )
        out = g.approve(claim, [Evidence("callback_requested", "id", "R-ABCDEF1234", "pending")])
        assert "R-ABCDEF1234" in out, out
        assert "vorgemerkt" in out.lower(), out
        assert "kontaktiere" not in out.lower(), out
        assert "warten sie" not in out.lower(), out
        # Without saved evidence the promise must be replaced by neutral text.
        g2 = TurnGuard(
            index=FactIndex.from_facts(_facts()), language="de", timezone="Europe/Berlin"
        )
        assert g2.approve(claim, []) == neutral("de")

    def test_negative_cases_never_confirm(self) -> None:
        # failed write: no evidence
        g = TurnGuard(index=FactIndex.from_facts(_facts()), language="de", timezone="Europe/Berlin")
        assert g.approve("Ihr Anliegen ist gespeichert. Vorgangsnummer T-ABC123DEF.", []) == neutral("de")
        # wrong action evidence
        g = TurnGuard(index=FactIndex.from_facts(_facts()), language="de", timezone="Europe/Berlin")
        assert g.approve(
            "Ihr Anliegen ist gespeichert. Vorgangsnummer T-ABC123DEF.",
            [Evidence("callback_requested", "id", "R-XYZ123456", "pending")],
        ) == neutral("de")
        # unrelated record (different reference)
        g = TurnGuard(index=FactIndex.from_facts(_facts()), language="en", timezone="Europe/Berlin")
        assert g.approve(
            "Your request is saved. Reference T-OTHER9999.",
            [Evidence("support_ticket_created", "id", "T-ABC123DEF", "open")],
        ) == neutral("en")
        # a reference-only sentence with an incorrect reference is blocked too
        g = TurnGuard(index=FactIndex.from_facts(_facts()), language="en", timezone="Europe/Berlin")
        assert g.approve(
            "Reference T-OTHER9999.", [Evidence("support_ticket_created", "id", "T-ABC123DEF", "open")]
        ) == neutral("en")
        # raw internal record ids are never spoken, even with valid evidence
        g = TurnGuard(index=FactIndex.from_facts(_facts()), language="de", timezone="Europe/Berlin")
        leaked = "Wir rufen Sie unter Record-ID c74325c2-0e40-4ac8-a930-7f63de40cedf zurück."
        assert g.approve(leaked, [Evidence("callback_requested", "id", "R-ABCDEF1234", "pending")]) == neutral("de")


# --------------------------------------------------------------------------------------
# 3. Existing SQLite database upgrade
# --------------------------------------------------------------------------------------


async def _old_database(path: Path) -> tuple[uuid.UUID, uuid.UUID]:
    """Create a pre-correctness SQLite database: callbacks without reference + no new indexes.

    Returns (tenant_id, callback_id) of one pre-existing tenant + callback row.
    """
    import app.models  # noqa: F401
    from app.db.base import Base

    eng = create_async_engine(f"sqlite+aiosqlite:///{path.as_posix()}")
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(eng, expire_on_commit=False)
    tenant_id = uuid.uuid4()
    callback_id = uuid.uuid4()
    async with maker() as session:
        session.add(Tenant(id=tenant_id, name="Old Tenant", slug=f"old-{tenant_id.hex[:6]}"))
        await session.flush()
        session.add(
            Callback(
                id=callback_id,
                tenant_id=tenant_id,
                phone="+491700000001",
                status=CallbackStatus.PENDING,
                reference="R-OLDROW0001",
            )
        )
        await session.commit()
    await eng.dispose()
    sync = sqlite3.connect(path)
    sync.execute("PRAGMA foreign_keys=OFF")
    sync.execute("DROP INDEX IF EXISTS uq_callbacks_tenant_reference")
    sync.execute("DROP INDEX IF EXISTS ix_callbacks_reference")
    sync.execute("ALTER TABLE callbacks DROP COLUMN reference")
    sync.commit()
    sync.close()
    return tenant_id, callback_id


class TestSqliteUpgrade:
    @pytest.mark.asyncio
    async def test_existing_database_is_upgraded_with_columns_indexes_and_data(self, tmp_path: Path) -> None:
        from app.db.session import _reconcile_sqlite_columns, _reconcile_sqlite_indexes

        db_path = tmp_path / "old.db"
        tenant_id, callback_id = await _old_database(db_path)

        eng = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}")
        async with eng.begin() as conn:
            added = await _reconcile_sqlite_columns(conn)
            created, conflicts = await _reconcile_sqlite_indexes(conn)
            # repeated startup is safe
            created2, conflicts2 = await _reconcile_sqlite_indexes(conn)
            added2 = await _reconcile_sqlite_columns(conn)
        await eng.dispose()
        assert "callbacks.reference" in added
        assert added2 == []
        assert conflicts == [] and conflicts2 == []
        assert any("uq_callbacks_tenant_reference" in c for c in created)
        assert any("ix_callbacks_reference" in c for c in created)
        assert created2 == []

        check = sqlite3.connect(db_path)
        cols = [r[1] for r in check.execute("PRAGMA table_info(callbacks)")]
        assert "reference" in cols
        idx = {r[0] for r in check.execute("SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='callbacks'")}
        assert "uq_callbacks_tenant_reference" in idx and "ix_callbacks_reference" in idx
        # existing row preserved
        assert check.execute("SELECT count(*) FROM callbacks").fetchone()[0] == 1
        row = check.execute("SELECT phone, reference FROM callbacks WHERE id = ?", (callback_id.hex,)).fetchone()
        assert row[0] == "+491700000001" and row[1] is None
        assert check.execute("SELECT count(*) FROM tenants").fetchone()[0] >= 1
        check.close()

        # ticket/callback writes work on the upgraded database and keep references
        eng2 = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}")
        maker = async_sessionmaker(eng2, expire_on_commit=False)
        async with maker() as session:
            services = ToolServices(db=session, tenant_id=tenant_id)
            ticket = await services.create_ticket(subject="Upgraded")
            cb = await services.queue_callback(phone="+491700000002", reason="upgraded")
        await eng2.dispose()
        assert ticket["reference"].startswith("T-") and cb["reference"].startswith("R-")

    @pytest.mark.asyncio
    async def test_pre_existing_duplicate_references_are_reported_not_deleted(self, tmp_path: Path) -> None:
        from app.db.session import _reconcile_sqlite_columns, _reconcile_sqlite_indexes

        db_path = tmp_path / "dup.db"
        tenant_id, _old_cb = await _old_database(db_path)
        con = sqlite3.connect(db_path)
        con.execute("ALTER TABLE callbacks ADD COLUMN reference VARCHAR(64)")
        con.execute("PRAGMA table_info(callbacks)")
        for _ in range(2):
            con.execute(
                "INSERT INTO callbacks (id, tenant_id, reference, phone, status, attempts, "
                "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
                (
                    uuid.uuid4().hex, tenant_id.hex, "R-DUPLICATE01", "+491700000003", "pending", 0,
                    "2026-12-01 00:00:00", "2026-12-01 00:00:00",
                ),
            )
        con.commit()
        con.close()

        eng = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}")
        async with eng.begin() as conn:
            await _reconcile_sqlite_columns(conn)
            created, conflicts = await _reconcile_sqlite_indexes(conn)
        await eng.dispose()
        assert conflicts, "duplicate references must be reported"
        assert conflicts[0]["index"] == "uq_callbacks_tenant_reference"
        assert "R-DUPLICATE01" in json.dumps(conflicts[0])
        assert not any("uq_callbacks_tenant_reference" in c for c in created)
        check = sqlite3.connect(db_path)
        assert check.execute("SELECT count(*) FROM callbacks WHERE reference='R-DUPLICATE01'").fetchone()[0] == 2
        check.close()


# --------------------------------------------------------------------------------------
# 4. Concurrent duplicate requests (separate sessions)
# --------------------------------------------------------------------------------------


class TestConcurrentDuplicateRequests:
    @pytest.mark.asyncio
    async def test_simultaneous_ticket_retries_create_one_row_and_share_result(self, tenant: uuid.UUID) -> None:
        from app.db.session import get_sessionmaker

        maker = get_sessionmaker()
        before = 0
        async with maker() as s:
            before = (
                await s.execute(select(func.count()).select_from(SupportTicket).where(SupportTicket.tenant_id == tenant))
            ).scalar_one()

        async def submit(subject: str) -> tuple[dict[str, Any], bool]:
            async with maker() as session:
                services = ToolServices(db=session, tenant_id=tenant)
                res = await services.create_ticket(subject=subject, description="parallel")
                # the session must remain usable after the race
                await session.execute(select(func.count()).select_from(SupportTicket))
                return res, True

        results = await asyncio.gather(submit("Parallel ticket"), submit("Parallel ticket"))
        refs = {r[0]["reference"] for r in results}
        assert len(refs) == 1
        assert all(r[1] for r in results)
        assert sorted(bool(r[0]["duplicate"]) for r in results) == [False, True]
        async with maker() as s:
            count = (
                await s.execute(
                    select(func.count())
                    .select_from(SupportTicket)
                    .where(SupportTicket.reference == next(iter(refs)))
                )
            ).scalar_one()
        assert count == 1
        assert before >= 0

        # A different legitimate request is not merged into the same row.
        async with maker() as session:
            other = await ToolServices(db=session, tenant_id=tenant).create_ticket(subject="Different ticket")
        assert other["reference"] not in refs and other["duplicate"] is False

    @pytest.mark.asyncio
    async def test_simultaneous_callback_retries_create_one_pending_row(self, tenant: uuid.UUID) -> None:
        from app.db.session import get_sessionmaker

        maker = get_sessionmaker()

        async def submit() -> dict[str, Any]:
            async with maker() as session:
                res = await ToolServices(db=session, tenant_id=tenant).queue_callback(
                    phone="+491701112223", reason="parallel callback"
                )
                await session.execute(select(func.count()).select_from(Callback))
                return res

        results = await asyncio.gather(submit(), submit())
        refs = {r["reference"] for r in results}
        assert len(refs) == 1
        assert all(r["status"] == "pending" for r in results)
        async with maker() as session:
            rows = (
                await session.execute(select(Callback).where(Callback.reference == next(iter(refs))))
            ).scalars().all()
        assert len(rows) == 1 and rows[0].status == CallbackStatus.PENDING


# --------------------------------------------------------------------------------------
# 5. Complete demonstration (deterministic, scripted model)
# --------------------------------------------------------------------------------------


class TestCompleteDemonstration:
    @pytest.mark.asyncio
    async def test_A_ticket_request_confirmation_saved_speech_and_owner_view(
        self, tenant: uuid.UUID, db_session: Any, client: Any, admin_session: dict[str, str]
    ) -> None:
        tenant_id = tenant
        router = _ScriptedRouter([
            {"tool_calls": [{"name": "create_support_ticket", "arguments": {"subject": "Demo Vorgang"}}]},
            {"text": "Ihr Anliegen ist gespeichert."},  # model text alone must not fabricate a reference
        ])
        session = _make_session(router, tenant_id, db_session)
        spoken: list[str] = []
        q = await session.respond("Bitte ein Anliegen aufnehmen.", on_delta=spoken.append)
        assert "?" in q.reply
        result = await session.respond("Ja.", on_delta=spoken.append)
        row = (await db_session.execute(select(SupportTicket).where(SupportTicket.subject == "Demo Vorgang"))).scalars().one()
        assert row.reference in result.reply
        assert row.reference in "".join(spoken)
        assert "offen" in result.reply
        listed = client.get("/api/v1/contacts/tickets/list", headers=admin_session).json()["items"]
        assert any(item["reference"] == row.reference and item["status"] == "open" for item in listed)

    @pytest.mark.asyncio
    async def test_B_callback_request_pending_record_and_honest_announcement(
        self, tenant: uuid.UUID, db_session: Any, client: Any, admin_session: dict[str, str]
    ) -> None:
        tenant_id = tenant
        call = Call(tenant_id=tenant_id, agent_id=None, direction=CallDirection.INBOUND)
        db_session.add(call)
        await db_session.flush()
        router = _ScriptedRouter([
            {"tool_calls": [{"name": "request_callback", "arguments": {"phone": "+491705550001", "reason": "Rückruf"}}]},
            {"text": "Your callback request is saved."},  # never used: approval skips the model
        ])
        session = _make_session(router, tenant_id, db_session, call_id=call.id, language="en")
        spoken: list[str] = []
        # V2.1 O5: the callback row is a business action — the caller must
        # approve it first; the question names the exact number.
        # V2.2 A1: the destination must be verified customer input — the
        # caller dictates the number in the same utterance.
        first = await session.respond(
            "Please call me back on +491705550001.", on_delta=spoken.append
        )
        assert session._pending_action is not None
        assert "?" in first.reply and "yes" in first.reply.lower()
        assert "+491705550001" in first.reply
        rows = await _callback_rows(db_session, tenant_id)
        assert not any(r.phone == "+491705550001" for r in rows)

        spoken.clear()
        result = await session.respond("Yes, please.", on_delta=spoken.append)
        rows = await _callback_rows(db_session, tenant_id)
        row = next(r for r in rows if r.phone == "+491705550001")
        assert row.status == CallbackStatus.PENDING
        assert row.reference in result.reply and row.reference in "".join(spoken)
        assert "pending" in result.reply.lower()
        assert "no callback time" in result.reply.lower()
        listed = client.get("/api/v1/contacts/callbacks/list", headers=admin_session).json()["items"]
        assert any(item.get("reference") == row.reference for item in listed)

    @pytest.mark.asyncio
    async def test_C_failed_write_never_confirms(self, tenant: uuid.UUID, db_session: Any) -> None:
        tenant_id = tenant

        async def exploding(**_kwargs: Any) -> dict[str, Any]:
            raise RuntimeError("disk full")

        services = build_tool_services(db_session, tenant_id)
        services["ticket_creator"] = exploding
        router = _ScriptedRouter([
            {"tool_calls": [{"name": "create_support_ticket", "arguments": {"subject": "Fails"}}]},
        ])
        session = _make_session(router, tenant_id, db_session, services=services)
        await session.respond("Bitte aufnehmen.")
        result = await session.respond("Ja.")
        assert "T-" not in result.reply
        assert "gespeichert" not in result.reply.lower() or "nicht" in result.reply.lower()

    @pytest.mark.asyncio
    async def test_D_records_remain_after_engine_restart(self, tenant: uuid.UUID) -> None:
        from app.core.config import get_settings
        from app.db.session import get_sessionmaker

        settings = get_settings()
        db_url = settings.database_url
        maker = get_sessionmaker()
        async with maker() as session:
            ticket = await ToolServices(db=session, tenant_id=tenant).create_ticket(subject="Restart ticket")
            cb = await ToolServices(db=session, tenant_id=tenant).queue_callback(phone="+491709998887", reason="restart")

        # A brand-new engine (as a restarted application would create) sees both rows.
        engine = create_async_engine(db_url)
        new_maker = async_sessionmaker(engine, expire_on_commit=False)
        async with new_maker() as fresh:
            t = (
                await fresh.execute(select(SupportTicket).where(SupportTicket.reference == ticket["reference"]))
            ).scalar_one()
            c = (await fresh.execute(select(Callback).where(Callback.reference == cb["reference"]))).scalar_one()
        await engine.dispose()
        assert t.subject == "Restart ticket" and c.phone == "+491709998887"
