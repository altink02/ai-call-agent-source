"""Phase 3.1 correctness — end-to-end connection tests (source-review findings).

A source review found gaps between individually-tested components. Each test
here reproduces one finding BEFORE its fix:

1. The conversation executor never passed ``confirmed`` into ``ToolContext``, so
   the confirmation-required ticket tool could never persist in a real
   conversation (the registry tests hand-approved the context themselves).
2. Valid confirmation strings from the handlers were destroyed by the output
   guard: a ticket ``Status: offen`` sentence was classified as business-hours,
   and an English callback confirmation was classified as a ticket claim, so the
   stored reference never reached the caller.
3. The SQLite startup reconciler added missing columns but never missing
   indexes, so an existing (owner) database silently lacked the unique
   ``(tenant_id, reference)`` index that makes retries duplicate-proof.
4. A losing writer on a unique conflict raised out of the persistence service,
   leaving the session unusable and the caller with an uncertain outcome even
   when the row was in fact saved by the twin request.

These are DETERMINISTIC tests with a scripted model. They are not evidence of
real-model tool selection, microphone behaviour, or latency.
"""

from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from app.agent.conversation import AgentSession, AgentSessionConfig
from app.agent.fact_guard import (
    Evidence,
    FactIndex,
    TurnGuard,
    evidence_from_executions,
    neutral,
)
from app.models.contact import Callback, SupportTicket
from app.models.tenant import Tenant
from app.services.tool_catalogue import get_tool_registry
from app.services.tool_services import ToolServices, build_tool_services
from provider_sdk import LLMChunk, ToolCall
from sqlalchemy import func, select
from tool_sdk import ToolContext

# --------------------------------------------------------------------------------------
# scripted model (controlled — no inference here)
# --------------------------------------------------------------------------------------


class _ScriptedLLM:
    """Yields a fixed script: text chunks first, then tool calls, then silence."""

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
        text = self._text
        for start in range(0, len(text), 6):  # deliberately awkward chunk boundaries
            yield LLMChunk(text=text[start : start + 6])
        for call in self._calls:
            yield LLMChunk(tool_call_delta=call)


class _ScriptedRouter:
    """One scripted response per ``execute`` call; repeats the last one."""

    def __init__(self, responses: list[tuple[str, list[ToolCall]]]) -> None:
        self._responses = list(responses)
        self.calls = 0

    async def execute(self, _kind: Any, fn: Any, **_kwargs: Any) -> Any:
        idx = min(self.calls, len(self._responses) - 1)
        self.calls += 1
        text, tool_calls = self._responses[idx]
        value = await fn(_ScriptedLLM(text, tool_calls))
        return SimpleNamespace(value=value, provider="scripted-test")


# --------------------------------------------------------------------------------------
# fixtures / helpers
# --------------------------------------------------------------------------------------


@pytest.fixture
async def tenant(client: Any, admin_session: dict[str, str], db_session: Any) -> uuid.UUID:
    del admin_session  # ordering dependency: provisions the tenant row
    row = (await db_session.execute(select(Tenant).limit(1))).scalar_one()
    return row.id


def _ticket_call(subject: str, **extra: Any) -> ToolCall:
    return ToolCall(
        id=f"c-{uuid.uuid4().hex[:8]}",
        name="create_support_ticket",
        arguments={"subject": subject, **extra},
    )


def _callback_call(phone: str, **extra: Any) -> ToolCall:
    return ToolCall(
        id=f"c-{uuid.uuid4().hex[:8]}",
        name="request_callback",
        arguments={"phone": phone, **extra},
    )


def _config(tenant_id: uuid.UUID, **overrides: Any) -> AgentSessionConfig:
    base: dict[str, Any] = {
        "agent_id": str(uuid.uuid4()),
        "agent_name": "Verbindungs-Test",
        "tenant_id": str(tenant_id),
        "default_language": "de",
        "supported_languages": ["de", "en", "sq"],
        "enabled_tools": ["create_support_ticket", "request_callback"],
        "permissions": frozenset({"*"}),
        "business_facts": {
            "services": [{"name": "Dauerwelle", "price": "79", "currency": "EUR"}],
            "opening_hours": {"mon": "10:00-16:00"},
            "exceptions": [],
        },
    }
    base.update(overrides)
    return AgentSessionConfig(**base)


def _session(
    tenant_id: uuid.UUID,
    db_session: Any,
    responses: list[tuple[str, list[ToolCall]]],
    **config_overrides: Any,
) -> AgentSession:
    return AgentSession(
        _config(tenant_id, **config_overrides),
        router=_ScriptedRouter(responses),
        tools=get_tool_registry(),
        tool_services=build_tool_services(db_session, tenant_id, timezone="Europe/Berlin"),
    )


async def _ticket_count(db_session: Any, tenant_id: uuid.UUID, subject: str | None = None) -> int:
    stmt = select(func.count()).select_from(SupportTicket).where(
        SupportTicket.tenant_id == tenant_id
    )
    if subject is not None:
        stmt = stmt.where(SupportTicket.subject == subject)
    return int((await db_session.execute(stmt)).scalar_one())


# --------------------------------------------------------------------------------------
# Finding 2 — valid confirmations must survive the approved-output path
# --------------------------------------------------------------------------------------


class TestConfirmationStringsSurviveGuard:
    """The handlers' ACTUAL spoken strings, through the full guard path."""

    @pytest.mark.parametrize("lang", ["de", "en", "sq"])
    @pytest.mark.parametrize("action", ["ticket", "callback"])
    async def test_handler_spoken_survives_streaming_guard(
        self, db_session: Any, tenant: uuid.UUID, lang: str, action: str
    ) -> None:
        registry = get_tool_registry()
        ctx = ToolContext(
            tenant_id=str(tenant),
            language=lang,
            permissions=frozenset({"*"}),
            confirmed=True,
            services=build_tool_services(db_session, tenant, timezone="Europe/Berlin"),
        )
        if action == "ticket":
            result = await registry.execute(
                "create_support_ticket", {"subject": "Kaputter Stuhl"}, ctx
            )
        else:
            result = await registry.execute(
                "request_callback", {"phone": "+491701234567"}, ctx
            )
        assert result.ok, result.error
        reference = result.data["reference"]
        spoken = result.spoken or ""
        assert reference in spoken

        # Simulate the streaming path: tiny chunk boundaries, then flush with the
        # evidence of this turn's execution — exactly what _generate_with_tools does.
        guard = TurnGuard(
            index=FactIndex.from_facts({}),
            language=lang,
            timezone="Europe/Berlin",
        )
        for start in range(0, len(spoken), 5):
            guard.feed(spoken[start : start + 5])
        evidence = evidence_from_executions(
            [
                SimpleNamespace(
                    ok=True, result=result.data, simulated=False, name=f"execute_{action}"
                )
            ]
        )
        approved = guard.flush(evidence)

        # Reference and status must reach the caller; no uncertainty replacement.
        assert reference in approved, f"reference lost: {approved!r}"
        assert neutral(lang) not in approved, f"valid confirmation neutralized: {approved!r}"
        if action == "callback":
            # honest pending semantics — never a placed call, never a promised time
            assert any(word in approved for word in ("vorgemerkt", "pending", "pritje"))
            assert "gerufen" not in approved.lower()

    def test_ticket_status_sentence_is_not_business_hours(self) -> None:
        """`Status: offen` is a ticket status, not an opening-hours claim."""
        guard = TurnGuard(
            index=FactIndex.from_facts({}), language="de", timezone="Europe/Berlin"
        )
        sentence = "Vorgangsnummer T-ABC123DEF45, Status: offen."
        out = guard.approve(
            sentence,
            evidence=[Evidence("support_ticket_created", "rec-1", "T-ABC123DEF45")],
        )
        assert out == sentence

    def test_english_callback_confirmation_is_not_a_ticket_claim(self) -> None:
        """`Your callback request is saved` must classify as callback, not ticket."""
        guard = TurnGuard(
            index=FactIndex.from_facts({}), language="en", timezone="Europe/Berlin"
        )
        sentence = "Your callback request is saved."
        out = guard.approve(
            sentence,
            evidence=[Evidence("callback_requested", "rec-2", "R-ABC123DEF45")],
        )
        # round 2 renders the structured confirmation from the verified evidence:
        # callback domain (never a ticket claim), stored reference and status kept.
        assert out, "the sentence must not be neutralized"
        assert "R-ABC123DEF45" in out
        assert "pending" in out
        assert "T-" not in out

    async def test_failed_write_never_confirms_through_stream(
        self, db_session: Any, tenant: uuid.UUID
    ) -> None:
        async def exploding(**_kwargs: Any) -> dict[str, Any]:
            raise RuntimeError("disk full")

        services = build_tool_services(db_session, tenant, timezone="Europe/Berlin")
        services["ticket_creator"] = exploding
        session = AgentSession(
            _config(tenant),
            router=_ScriptedRouter(
                [
                    (
                        "Ihr Anliegen ist gespeichert. Vorgangsnummer T-FAKE99999.",
                        [_ticket_call("Nicht speicherbar")],
                    ),
                    ("", []),
                ]
            ),
            tools=get_tool_registry(),
            tool_services=services,
        )
        result = await session.respond("Bitte notieren Sie das.")
        assert "T-FAKE99999" not in result.reply
        assert "gespeichert" not in result.reply.lower()
        assert neutral("de") in result.reply or result.reply.strip()

    async def test_wrong_reference_in_model_text_is_blocked_despite_execution(
        self, db_session: Any, tenant: uuid.UUID
    ) -> None:
        registry = get_tool_registry()
        ctx = ToolContext(
            tenant_id=str(tenant),
            language="de",
            permissions=frozenset({"*"}),
            confirmed=True,
            services=build_tool_services(db_session, tenant, timezone="Europe/Berlin"),
        )
        real = await registry.execute(
            "create_support_ticket", {"subject": "Echtes Anliegen"}, ctx
        )
        assert real.ok, real.error
        real_ref = real.data["reference"]
        wrong_ref = "T-WRONG99999"

        session = AgentSession(
            _config(tenant),
            router=_ScriptedRouter(
                [
                    (
                        f"Ihr Anliegen ist gespeichert. Vorgangsnummer {wrong_ref}.",
                        [],
                    ),
                ]
            ),
            tools=get_tool_registry(),
            tool_services=build_tool_services(db_session, tenant, timezone="Europe/Berlin"),
        )
        # evidence of a real, DIFFERENT record from the same turn is not reachable
        # here (no tool ran this turn) — the invented reference must never pass.
        result = await session.respond("War das gespeichert?")
        # the invented reference never passes; the real record's reference is not
        # spoken either (no execution this turn produced it)
        assert wrong_ref not in result.reply
        assert real_ref not in result.reply
        assert neutral("de") in result.reply


# --------------------------------------------------------------------------------------
# Finding 1 — server-owned caller confirmation for the ticket tool
# --------------------------------------------------------------------------------------


class TestCallerConfirmationWorkflow:
    async def test_request_asks_confirmation_then_approval_saves_one_ticket(
        self, db_session: Any, tenant: uuid.UUID, client: Any, admin_session: dict[str, str]
    ) -> None:
        session = _session(
            tenant,
            db_session,
            [
                ("Gerne, ich lege das an.", [_ticket_call("Termin verschieben Verbindungstest")]),
                ("", []),
            ],
        )
        first = await session.respond("Ich habe ein Problem mit meinem Termin.")
        # a confirmation question in the conversation language must reach the caller
        assert session._pending_action is not None
        assert session._pending_action.action == "create_support_ticket"
        assert "Ja" in first.reply or "ja" in first.reply.lower(), first.reply
        # nothing saved yet, and no success claim
        assert await _ticket_count(db_session, tenant, "Termin verschieben Verbindungstest") == 0
        assert "T-" not in first.reply

        second = await session.respond("Ja.")
        # one saved ticket, spoken reference == stored reference
        assert await _ticket_count(db_session, tenant, "Termin verschieben Verbindungstest") == 1
        row = (
            await db_session.execute(
                select(SupportTicket).where(
                    SupportTicket.tenant_id == tenant,
                    SupportTicket.subject == "Termin verschieben Verbindungstest",
                )
            )
        ).scalar_one()
        assert row.subject == "Termin verschieben Verbindungstest"
        assert row.reference in second.reply
        assert session._pending_action is None
        # transcript (history) carries the same reference
        assert any(row.reference in m.content for m in session.history if m.role.value == "assistant")
        # owner-visible record with the same reference
        listed = client.get("/api/v1/contacts/tickets/list", headers=admin_session)
        assert listed.status_code == 200
        assert row.reference in {item["reference"] for item in listed.json()["items"]}

    @pytest.mark.parametrize(
        ("lang", "approval"),
        [("de", "Ja."), ("en", "Yes."), ("sq", "Po.")],
    )
    async def test_confirmation_question_is_localized(
        self, db_session: Any, tenant: uuid.UUID, lang: str, approval: str
    ) -> None:
        session = _session(
            tenant,
            db_session,
            [
                ("Gerne.", [_ticket_call("Lokalisierung")]),
                ("", []),
            ],
            default_language=lang,
        )
        first = await session.respond("Bitte speichern.", language=lang)
        assert session._pending_action is not None
        if lang == "de":
            assert "Ja" in first.reply
        elif lang == "en":
            assert "yes" in first.reply.lower()
        else:
            assert "po" in first.reply.lower()
        # the approval itself works in that language too
        second = await session.respond(approval, language=lang)
        assert await _ticket_count(db_session, tenant, "Lokalisierung") == 1
        assert "T-" in second.reply

    async def test_rejection_cancels_without_row(
        self, db_session: Any, tenant: uuid.UUID
    ) -> None:
        session = _session(
            tenant,
            db_session,
            [
                ("Gerne.", [_ticket_call("Abgelehnt")]),
                ("Alles gut, dann nicht.", []),
            ],
        )
        await session.respond("Bitte speichern.")
        assert session._pending_action is not None
        await session.respond("Nein.")
        assert session._pending_action is None
        assert await _ticket_count(db_session, tenant, "Abgelehnt") == 0

    async def test_changed_arguments_replace_pending_before_approval(
        self, db_session: Any, tenant: uuid.UUID
    ) -> None:
        session = _session(
            tenant,
            db_session,
            [
                ("Zwei Anliegen.", [_ticket_call("Erstes"), _ticket_call("Zweites")]),
                ("", []),
            ],
        )
        await session.respond("Ich habe zwei Dinge.")
        # approval binds to the LATEST validated argument set only
        assert session._pending_action is not None
        assert session._pending_action.arguments["subject"] == "Zweites"
        await session.respond("Ja.")
        assert await _ticket_count(db_session, tenant, "Zweites") == 1
        assert await _ticket_count(db_session, tenant, "Erstes") == 0

    async def test_repeated_approval_does_not_duplicate(
        self, db_session: Any, tenant: uuid.UUID
    ) -> None:
        session = _session(
            tenant,
            db_session,
            [
                ("Gerne.", [_ticket_call("Nur einmal")]),
                ("", []),
                ("Wie kann ich Ihnen sonst helfen?", []),
            ],
        )
        await session.respond("Bitte speichern.")
        await session.respond("Ja.")
        assert await _ticket_count(db_session, tenant, "Nur einmal") == 1
        # a second "yes" has no pending action to approve — no model flag, no row
        await session.respond("Ja.")
        assert await _ticket_count(db_session, tenant, "Nur einmal") == 1

    async def test_unrelated_answer_invalidates_pending(
        self, db_session: Any, tenant: uuid.UUID
    ) -> None:
        session = _session(
            tenant,
            db_session,
            [
                ("Gerne.", [_ticket_call("Verwaist")]),
                ("Die Dauerwelle kostet 79 EUR.", []),
                ("Verstanden.", []),
            ],
        )
        await session.respond("Bitte speichern.")
        assert session._pending_action is not None
        # an unrelated question is NOT an approval and cancels the pending action
        await session.respond("Was kostet die Dauerwelle?")
        assert session._pending_action is None
        await session.respond("Ja.")
        assert await _ticket_count(db_session, tenant, "Verwaist") == 0

    async def test_model_reproposal_without_approval_never_executes(
        self, db_session: Any, tenant: uuid.UUID
    ) -> None:
        """No approval → the tool never runs, whatever the model emits.

        Round-2 semantics: an unrelated caller turn discards the proposal (an old
        "yes" can never be reused later), and a fresh model proposal is gated
        again — still not executed without a new approval.
        """
        session = _session(
            tenant,
            db_session,
            [
                ("Ich frage nach.", [_ticket_call("Ohne Zustimmung")]),
                ("", []),  # turn 2: caller's unrelated answer -> proposal discarded
                ("Noch einmal:", [_ticket_call("Ohne Zustimmung")]),
                ("", []),  # turn 3: model re-proposes -> gated again
            ],
        )
        await session.respond("Bitte speichern.")
        assert session._pending_action is not None
        await session.respond("Moment noch.")
        # unrelated turn: the proposal is discarded, nothing executed
        assert session._pending_action is None
        assert await _ticket_count(db_session, tenant, "Ohne Zustimmung") == 0
        # a late "yes" must not execute anything (no pending proposal anymore).
        # V2.3 B1: the stale approval is answered from the authoritative
        # SUPERSEDED outcome — the model is not consulted, so no wording can
        # claim the discarded proposal succeeded.
        stale = await session.respond("Ja.")
        assert session._pending_action is None
        assert await _ticket_count(db_session, tenant, "Ohne Zustimmung") == 0
        assert "nichts gespeichert" in stale.reply
        # the caller asking again makes the model re-propose: a NEW gated
        # proposal, still unexecuted without a fresh approval
        await session.respond("Bitte speichern.")
        assert session._pending_action is not None
        assert await _ticket_count(db_session, tenant, "Ohne Zustimmung") == 0
        await session.respond("Nein.")
        assert session._pending_action is None
        assert await _ticket_count(db_session, tenant, "Ohne Zustimmung") == 0

    async def test_model_generated_confirmation_flag_is_not_trusted(
        self, db_session: Any, tenant: uuid.UUID
    ) -> None:
        """A `confirmed: true` argument from the model does not bypass the gate."""
        call = _ticket_call("Flag-Versuch", confirmed=True, confirmation=True)
        session = _session(
            tenant,
            db_session,
            [
                ("So.", [call]),
                ("Wiederhole:", [call]),
                ("", []),
            ],
        )
        await session.respond("Bitte speichern.")
        await session.respond("Weiter.")
        assert await _ticket_count(db_session, tenant, "Flag-Versuch") == 0


class TestRegistryConfirmationOrder:
    @pytest.mark.asyncio
    async def test_validation_runs_before_confirmation_gate(
        self, db_session: Any, tenant: uuid.UUID
    ) -> None:
        """Invalid arguments must fail validation even without approval.

        The conversation stores a pending action only from a *validated*
        proposal, so validation has to run before the confirmation gate.
        """
        registry = get_tool_registry()
        ctx = ToolContext(
            tenant_id=str(tenant),
            language="de",
            permissions=frozenset({"*"}),
            confirmed=False,
            services=build_tool_services(db_session, tenant, timezone="Europe/Berlin"),
        )
        result = await registry.execute("create_support_ticket", {}, ctx)  # subject required
        assert result.ok is False
        assert "confirmation" not in (result.error or "").lower(), result.error
        assert result.error_code != "confirmation_required"


# --------------------------------------------------------------------------------------
# Finding 4 — duplicate-request recovery across separate sessions
# --------------------------------------------------------------------------------------


class TestCallbackConversationWorkflow:
    @pytest.mark.asyncio
    async def test_callback_conversation_saves_pending_callback_once(
        self,
        db_session: Any,
        tenant: uuid.UUID,
    ) -> None:
        """Requirement-6B chain at conversation level, V2.1 O5 contract:

        a callback row is a BUSINESS ACTION — the caller must approve it
        explicitly before anything is stored (an unreliable STT transcript can
        never create the record by itself). After the explicit yes, exactly ONE
        pending record exists and the spoken reply carries the stored reference
        and the honest pending status.
        """
        session = _session(
            tenant,
            db_session,
            [
                ("", [_callback_call("+491705550002")]),
            ],
        )

        # V2.2 A1: the destination must be verified customer input — the
        # caller dictates the number in the same utterance.
        first = await session.respond(
            "Bitte anrufen um drei. Meine Nummer ist +491705550002."
        )
        # The server asks first — naming the number it would store.
        assert session._pending_action is not None
        assert "?" in first.reply and "Ja" in first.reply and "Nein" in first.reply
        assert "+491705550002" in first.reply
        stmt = (
            select(Callback)
            .where(
                Callback.tenant_id == tenant,
                Callback.phone == "+491705550002",
            )
            .order_by(Callback.created_at.desc())
        )
        assert (await db_session.execute(stmt)).scalars().first() is None

        reply = await session.respond("Ja, bitte.")
        row = (await db_session.execute(stmt)).scalars().first()
        assert row is not None
        assert reply.reply
        assert row.reference in reply.reply
        # the real stored status, rendered in the conversation language
        assert row.status.value == "pending"
        assert row.status.value in reply.reply or "vorgemerkt" in reply.reply
        assert "bereit" not in reply.reply.lower()  # no invented acceptance/time

        count = int(
            (
                await db_session.execute(
                    select(func.count())
                    .select_from(Callback)
                    .where(
                        Callback.tenant_id == tenant,
                        Callback.phone == "+491705550002",
                    )
                )
            ).scalar_one()
        )
        assert count == 1


class TestDuplicateRequestRecovery:
    async def test_conflict_rolls_back_rereads_and_session_stays_usable(
        self, db_session: Any, tenant: uuid.UUID, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from app.db.session import get_sessionmaker
        from sqlalchemy.exc import IntegrityError

        subject = "Doppelte Anfrage Verbindungstest"
        expected_ref = ToolServices._deterministic_reference(
            "T", tenant, None, None, subject, "", "normal", ""
        )

        loser = ToolServices(db=db_session, tenant_id=tenant)
        real_commit = loser.db.commit
        state = {"failed": False}

        async def commit_fails_once() -> None:
            if not state["failed"]:
                state["failed"] = True
                # the unique index rejects the losing transaction
                raise IntegrityError("INSERT ...", {}, Exception("unique violation"))
            await real_commit()

        async def twin_commits_then_reread(lookup: Any) -> Any:
            # the competing writer (a SEPARATE session) has stored the row;
            # the loser rolls back and must find it by rereading.
            maker = get_sessionmaker()
            async with maker() as twin:
                twin.add(
                    SupportTicket(
                        tenant_id=tenant,
                        reference=expected_ref,
                        subject=subject,
                        priority="normal",
                    )
                )
                await twin.commit()
            return await lookup()

        monkeypatch.setattr(loser.db, "commit", commit_fails_once)
        monkeypatch.setattr(loser, "_reread_after_conflict", twin_commits_then_reread)

        second = await loser.create_ticket(subject=subject)

        # The losing transaction rolled back, reread, and confirmed the SAME record.
        assert second["duplicate"] is True
        assert second["reference"] == expected_ref
        assert state["failed"] is True

        # The session remains usable afterwards (the one-shot commit now works).
        other = await loser.create_ticket(subject="Anderes Anliegen")
        assert other["duplicate"] is False
        assert other["reference"] != expected_ref

        count = await _ticket_count(db_session, tenant, subject)
        assert count == 1

    async def test_simultaneous_retries_converge_on_one_row(
        self, tenant: uuid.UUID
    ) -> None:
        from app.db.session import session_scope

        async def attempt() -> dict[str, Any]:
            async with session_scope() as session:
                svc = ToolServices(db=session, tenant_id=tenant)
                return await svc.create_ticket(subject="Rennender Wiederholer")

        results = await asyncio.gather(attempt(), attempt())
        assert len(results) == 2
        assert results[0]["reference"] == results[1]["reference"]
        assert results[0]["record_id"] == results[1]["record_id"]
        assert sorted(r["duplicate"] for r in results) == [False, True]

        async with session_scope() as check:
            count = int(
                (
                    await check.execute(
                        select(func.count())
                        .select_from(SupportTicket)
                        .where(
                            SupportTicket.tenant_id == tenant,
                            SupportTicket.subject == "Rennender Wiederholer",
                        )
                    )
                ).scalar_one()
            )
        assert count == 1

    async def test_different_requests_are_not_merged(
        self, db_session: Any, tenant: uuid.UUID
    ) -> None:
        svc = ToolServices(db=db_session, tenant_id=tenant)
        a = await svc.create_ticket(subject="Anliegen A")
        b = await svc.create_ticket(subject="Anliegen B")
        assert a["reference"] != b["reference"]
        assert await _ticket_count(db_session, tenant, "Anliegen A") == 1
        assert await _ticket_count(db_session, tenant, "Anliegen B") == 1

    async def test_conflict_does_not_report_confirmed_failure(
        self, db_session: Any, tenant: uuid.UUID, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A conflict where nothing can be reread stays UNCERTAIN, not 'failed'."""
        from sqlalchemy.exc import IntegrityError

        svc = ToolServices(db=db_session, tenant_id=tenant)

        async def no_row_found(lookup: Any) -> Any:
            del lookup
            return None  # the twin's row genuinely cannot be found

        async def broken_commit() -> None:
            raise IntegrityError("stmt", {}, Exception("unique violation"))

        monkeypatch.setattr(svc, "_reread_after_conflict", no_row_found)
        monkeypatch.setattr(svc.db, "commit", broken_commit)
        with pytest.raises(IntegrityError):  # imported locally above
            await svc.create_ticket(subject="Nie sichtbar")
        # rollback happened: the session must still be usable
        monkeypatch.undo()
        ok = await ToolServices(db=db_session, tenant_id=tenant).create_ticket(
            subject="Nach dem Fehler"
        )
        assert ok["duplicate"] is False


# --------------------------------------------------------------------------------------
# Conversation-level streaming: chunk boundaries + tool-only fallback
# --------------------------------------------------------------------------------------


class TestStreamingPaths:
    async def test_model_claim_with_execution_resolves_at_flush_across_chunks(
        self, db_session: Any, tenant: uuid.UUID
    ) -> None:
        """A claim stated BEFORE the tool ran is held, then resolved against the
        execution's evidence at flush (text chunked at 6-char boundaries above).

        Uses transfer_call — the one action tool that executes on the model turn
        without a prior confirmation round (V2.1 O5 made callbacks/tickets/
        bookings confirmation-gated, so the claim-then-flush path is exercised
        through transfer).
        """
        session = _session(
            tenant,
            db_session,
            [
                (
                    "Einen Moment bitte, ich verbinde Sie gleich.",
                    [
                        ToolCall(
                            id="t-transfer",
                            name="transfer_call",
                            arguments={"target": "support"},
                        )
                    ],
                ),
                ("", []),
            ],
            enabled_tools=["transfer_call"],
        )
        result = await session.respond("Verbinden Sie mich bitte mit dem Support.")
        assert "ich verbinde Sie" in result.reply
        assert neutral("de") not in result.reply

    async def test_tool_only_fallback_speaks_the_callback_reference(
        self, db_session: Any, tenant: uuid.UUID
    ) -> None:
        """Tool-only model turn → the server asks for confirmation first (O5);
        the approved turn speaks the stored reference and honest status."""
        session = _session(
            tenant,
            db_session,
            [
                ("", [_callback_call("+491705550999")]),  # model emits ONLY a tool call
            ],
        )
        # V2.2 A1: verified customer input — the number is dictated here.
        first = await session.respond("Rufen Sie mich zurück unter +491705550999.")
        assert session._pending_action is not None
        assert "?" in first.reply and "Ja" in first.reply
        row = (
            await db_session.execute(
                select(Callback).where(
                    Callback.tenant_id == tenant,
                    Callback.phone == "+491705550999",
                )
            )
        ).scalars().first()
        assert row is None  # nothing stored before the caller's yes

        result = await session.respond("Ja.")
        row = (
            await db_session.execute(
                select(Callback).where(
                    Callback.tenant_id == tenant,
                    Callback.phone == "+491705550999",
                )
            )
        ).scalar_one()
        assert row.reference in result.reply
        assert "vorgemerkt" in result.reply
        assert "noch kein Rückrufzeitpunkt bestätigt" in result.reply


# --------------------------------------------------------------------------------------
# language helper sanity (approval words must be detectable in-session)
# --------------------------------------------------------------------------------------


def test_confirmation_verdict_recognizes_approvals_and_rejections() -> None:
    """The server-owned verdict classifies the CALLER's answer to the question.

    ``approve``/``reject`` decide the pending action; ``None`` (unrelated text)
    discards the proposal — so an old "yes" can never authorize a later action.
    """
    from app.agent.conversation import _approval_decision

    for text in ("Ja.", "Ja, bitte!", "Yes.", "Sure.", "Po.", "Okay."):
        assert _approval_decision(text) == "approve", text
    for text in ("Nein.", "No thanks.", "Jo.", "No, thanks!"):
        assert _approval_decision(text) == "reject", text
    for text in (
        "Was kostet die Dauerwelle?",
        "Moment noch.",
        "Ja, aber ohne Beschreibung.",
        "Nej.",
    ):
        assert _approval_decision(text) is None, text
