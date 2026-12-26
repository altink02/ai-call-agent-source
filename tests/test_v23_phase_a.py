"""V2.3 Phase A — real-model reliability and business-action safety regressions.

Every test here drives a real ``AgentSession`` with a scripted model against a
real (scratch) database and asserts **persisted effects**, not just wording:

* **B1** — consequential success text derives from an authoritative outcome:
  the de_booking_correction T3 shape (proposal superseded, bare "Ja", model
  poised to claim "gespeichert") writes nothing and never claims success;
  failed executions are honest; repeated confirmation writes once; streamed
  deltas on a protected turn contain no success claim before confirmation.
* **B2** — caller-stated slots survive across turns: a complete draft the
  model failed to propose is proposed deterministically; only genuinely
  missing slots are asked for; a correction invalidates the old proposal and
  the stale model time must not win; intent-family tools are selected first
  under a small schema budget.
* **B4/B5/B6** — unsupported explicit/spoken language selection gets an
  explicit localized refusal (never silent German); region/variant tags
  (en-US, gheg) resolve to the supported base language; a provenance-rejected
  callback number produces a clear localized ask and a subsequently dictated
  valid number flows through confirmation to a stored row.
* **B7** — ASCII-Albanian price questions bind to structured facts; bus
  timetable questions never answer with business opening hours.
* **B8/provider** — tool summary is names-only; approved examples are
  char-budgeted; a streamed tool call without a ``tool_calls`` finish is
  still delivered once (complete JSON), and never on a ``length`` finish.

Scripted-model evidence only — this file proves application-state behaviour,
not real-model quality (real-model validation is NOT_RUN in this sandbox).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from app.agent.conversation import AgentSession, AgentSessionConfig, InMemoryRetriever
from app.agent.intent import detect_intent
from app.models.contact import Appointment, Callback
from app.services.tool_catalogue import get_tool_registry
from app.services.tool_services import build_tool_services
from provider_sdk import LLMChunk, ToolCall
from provider_sdk.builtin.storage import ConsoleMessaging
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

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
    "opening_hours": {
        "mon": "10:00-16:00",
        "tue": "10:00-16:00",
        "wed": "10:00-16:00",
        "thu": "10:00-16:00",
        "fri": "10:00-16:00",
    },
    "exceptions": [],
    "discounts": [],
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
    supported: tuple[str, ...] = ("de", "en", "sq"),
    facts: dict[str, Any] | None = None,
    tools: tuple[str, ...] = ("create_support_ticket", "request_callback", "book_appointment"),
    tool_top_k: int = 0,
    caller_number: str | None = None,
    tool_services: dict[str, Any] | None = None,
    enabled_extra: dict[str, Any] | None = None,
) -> AgentSession:
    cfg_kwargs: dict[str, Any] = {
        "agent_id": str(uuid.uuid4()),
        "agent_name": "V2.3 Phase A Test",
        "tenant_id": str(tenant_id),
        "default_language": language,
        "supported_languages": list(supported),
        "business_facts": _FACTS if facts is None else facts,
        "enabled_tools": list(tools),
        "permissions": frozenset({"*"}),
        "disclosure_required": False,
        "tool_top_k": tool_top_k,
        "caller_number": caller_number,
    }
    if enabled_extra:
        cfg_kwargs.update(enabled_extra)
    cfg = AgentSessionConfig(**cfg_kwargs)
    services = (
        tool_services
        if tool_services is not None
        else build_tool_services(db_session, tenant_id, timezone="Europe/Berlin")
    )
    return AgentSession(
        cfg,
        router=_ScriptedRouter(responses),
        tools=get_tool_registry(),
        retriever=InMemoryRetriever([]),
        tool_services=services,
    )


async def _rows(db: AsyncSession, model: Any, tenant_id: uuid.UUID) -> list[Any]:
    found = list(
        (
            await db.execute(select(model).where(model.tenant_id == tenant_id))
        ).scalars().all()
    )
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


def _booking(tool_id: str, start_at: str, service: str | None = "Damenhaarschnitt") -> ToolCall:
    args: dict[str, Any] = {"start_at": start_at}
    if service is not None:
        args["service"] = service
    return ToolCall(id=tool_id, name="book_appointment", arguments=args)


def _cb(phone: str) -> ToolCall:
    return ToolCall(id="cb-v23", name="request_callback", arguments={"phone": phone})


# --------------------------------------------------------------------------------------
# B1 — authoritative action outcomes
# --------------------------------------------------------------------------------------


class TestB1AuthoritativeOutcomes:
    @pytest.mark.asyncio
    async def test_t3_shape_superseded_proposal_bare_yes_never_claims_saved(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        """The de_booking_correction T3 reproduction: proposal made, caller
        pauses with a non-answer (proposal superseded), model poised to claim
        "gespeichert", caller says "Ja." — nothing may be stored and no
        success text may be spoken."""
        session = _make_session(
            tenant,
            db_session,
            [
                ("", [_booking("bk-v23-t3", "2027-01-08T10:00:00+01:00")]),
                ("Ich habe den Termin gespeichert.", []),  # would-be false claim
            ],
            language="de",
        )
        before = await _rows(db_session, Appointment, tenant)
        await session.respond(
            "Ich möchte einen Termin für einen Damenhaarschnitt am 08.01.2027 um 10 Uhr."
        )
        assert session._pending_action is not None

        paused = await session.respond("Warten Sie, ich schaue im Kalender nach.")
        assert session._pending_action is None
        assert "ist gebucht für" not in paused.reply
        assert "habe den Termin gespeichert" not in paused.reply
        assert _new(before, await _rows(db_session, Appointment, tenant)) == []

        calls_before = session.router.calls  # type: ignore[attr-defined]
        stale = await session.respond("Ja.")
        assert session.router.calls == calls_before  # type: ignore[attr-defined]
        assert "nichts gespeichert" in stale.reply
        assert _new(before, await _rows(db_session, Appointment, tenant)) == []

    @pytest.mark.asyncio
    async def test_repeated_confirmation_writes_once(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        session = _make_session(
            tenant,
            db_session,
            [("", [_booking("bk-v23-rpt", "2027-01-11T15:00:00+01:00")]), ("", [])],
            language="de",
        )
        before = await _rows(db_session, Appointment, tenant)
        await session.respond(
            "Ich möchte einen Termin für einen Damenhaarschnitt am 11.01.2027 um 15 Uhr."
        )
        await session.respond("Ja.")
        assert len(_new(before, await _rows(db_session, Appointment, tenant))) == 1

        again = await session.respond("Ja.")
        assert again.tool_executions == []
        assert len(_new(before, await _rows(db_session, Appointment, tenant))) == 1
        # truthful: the stored booking may be re-mentioned, never re-claimed as new
        assert "gebucht für" in again.reply

    @pytest.mark.asyncio
    async def test_failed_execution_after_approval_is_honest(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        """Slot taken between proposal and approval → the approval executes,
        fails on the conflict, and the reply must say so (no success text)."""
        slot = "2027-01-14T10:00:00+01:00"
        text = "Ich möchte einen Damenhaarschnitt am 14.01.2027 um 10 Uhr."
        session_a = _make_session(
            tenant, db_session, [("", [_booking("bk-v23-a", slot)])], language="de"
        )
        session_b = _make_session(
            tenant,
            db_session,
            [("", [_booking("bk-v23-b", slot)]), ("", [])],
            language="de",
        )
        before = await _rows(db_session, Appointment, tenant)
        await session_a.respond(text)
        assert session_a._pending_action is not None
        await session_b.respond(text)
        await session_b.respond("Ja.")
        assert len(_new(before, await _rows(db_session, Appointment, tenant))) == 1

        failed = await session_a.respond("Ja.")
        assert "nicht verfügbar" in failed.reply
        assert "ist gebucht für" not in failed.reply
        assert len(_new(before, await _rows(db_session, Appointment, tenant))) == 1

    @pytest.mark.asyncio
    async def test_cancelled_proposal_stray_yes_writes_nothing(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        session = _make_session(
            tenant,
            db_session,
            [("", [_booking("bk-v23-cx", "2027-01-13T10:00:00+01:00")]), ("", [])],
            language="de",
        )
        before = await _rows(db_session, Appointment, tenant)
        await session.respond(
            "Ich möchte einen Damenhaarschnitt am 13.01.2027 um 10 Uhr."
        )
        await session.respond("Nein.")
        calls_before = session.router.calls  # type: ignore[attr-defined]
        stale = await session.respond("Ja.")
        assert session.router.calls == calls_before  # type: ignore[attr-defined]
        assert "nichts gespeichert" in stale.reply
        assert _new(before, await _rows(db_session, Appointment, tenant)) == []

    @pytest.mark.asyncio
    async def test_streamed_deltas_carry_no_success_claim_before_confirmation(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        """Voice path: on_delta (→ TTS) must only ever carry the confirmation
        question on a protected turn — never the model's "gebucht" claim that
        streamed alongside its tool call."""
        session = _make_session(
            tenant,
            db_session,
            [
                (
                    "Der Termin ist gebucht für Montag zehn Uhr. Ich buche jetzt.",
                    [_booking("bk-v23-str", "2027-01-12T10:00:00+01:00")],
                )
            ],
            language="de",
        )
        pieces: list[str] = []
        result = await session.respond(
            "Ich möchte einen Damenhaarschnitt am 12.01.2027 um 10 Uhr.",
            on_delta=pieces.append,
        )
        spoken = "".join(pieces)
        assert spoken == result.reply
        assert "Soll ich den Termin" in spoken
        assert "ist gebucht für Montag" not in spoken
        assert session._pending_action is not None

    @pytest.mark.asyncio
    async def test_simulated_sms_outcome_is_honest(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        """Console (simulated) messaging must never be reported as sent."""
        services = build_tool_services(
            db_session, tenant, timezone="Europe/Berlin"
        )
        services["messaging_provider"] = ConsoleMessaging()
        session = _make_session(
            tenant,
            db_session,
            [
                (
                    "",
                    [
                        ToolCall(
                            id="sms-v23",
                            name="send_sms",
                            arguments={
                                "to": "+491715551234",
                                "body": "Ihr Termin am Dienstag um 10 Uhr.",
                            },
                        )
                    ],
                ),
                ("", []),
            ],
            language="de",
            tools=("send_sms",),
            caller_number="+491715551234",
            tool_services=services,
        )
        await session.respond("Schicken Sie mir die Uhrzeit bitte per SMS.")
        assert session._pending_action is not None
        done = await session.respond("Ja.")
        assert done.tool_executions and done.tool_executions[0].simulated is True
        assert "nicht tatsächlich gesendet" in done.reply


# --------------------------------------------------------------------------------------
# B2 — booking draft retention, deterministic proposal, slot asking, routing
# --------------------------------------------------------------------------------------


class TestB2DraftAndRouting:
    @pytest.mark.asyncio
    async def test_complete_draft_without_model_call_is_proposed_deterministically(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        """Model claims success but calls nothing: the server proposes from
        the caller's own stated slots instead of trusting the claim."""
        session = _make_session(
            tenant,
            db_session,
            [("Ich habe den Termin gespeichert.", []), ("", [])],
            language="de",
        )
        before = await _rows(db_session, Appointment, tenant)
        first = await session.respond(
            "Ich möchte einen Damenhaarschnitt am 05.01.2027 um 10:30 Uhr buchen."
        )
        assert session._pending_action is not None
        assert session._pending_action.action == "book_appointment"
        assert "2027-01-05 10:30" in first.reply
        assert "Ich habe" not in first.reply
        assert _new(before, await _rows(db_session, Appointment, tenant)) == []

        await session.respond("Ja.")
        created = _new(before, await _rows(db_session, Appointment, tenant))
        assert len(created) == 1
        assert _as_utc(created[0].start_at) == datetime(2027, 1, 5, 9, 30, tzinfo=UTC)
        assert created[0].service == "Damenhaarschnitt"

    @pytest.mark.asyncio
    async def test_only_genuinely_missing_slots_are_asked(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        session = _make_session(
            tenant,
            db_session,
            [
                ("Gerne, wann passt es Ihnen?", []),
                ("", [_booking("bk-v23-miss", "2027-01-07T12:00:00+01:00", service=None)]),
                ("", []),
            ],
            language="de",
        )
        before = await _rows(db_session, Appointment, tenant)
        first = await session.respond("Ich möchte einen Termin buchen.")
        assert session._pending_action is None
        assert "Datum" in first.reply and "Uhrzeit" in first.reply
        assert _new(before, await _rows(db_session, Appointment, tenant)) == []

        # service stated by the caller this turn; the model omits it — the
        # server merges the caller's own slot into the proposal.
        second = await session.respond("Einen Damenhaarschnitt am 07.01.2027 um 12 Uhr bitte.")
        assert session._pending_action is not None
        assert "Damenhaarschnitt" in second.reply
        await session.respond("Ja.")
        created = _new(before, await _rows(db_session, Appointment, tenant))
        assert len(created) == 1
        assert created[0].service == "Damenhaarschnitt"

    @pytest.mark.asyncio
    async def test_correction_invalidates_proposal_and_stale_model_time_loses(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        """10:00 proposed; caller corrects to 11:00; the model (stale) calls
        10:00 again — the caller's correction must win and a NEW confirmation
        is required before anything is stored."""
        session = _make_session(
            tenant,
            db_session,
            [
                ("", [_booking("bk-v23-cor-a", "2027-01-06T10:00:00+01:00")]),
                ("", [_booking("bk-v23-cor-b", "2027-01-06T10:00:00+01:00")]),  # stale
                ("", []),
            ],
            language="de",
        )
        before = await _rows(db_session, Appointment, tenant)
        await session.respond(
            "Ich möchte einen Damenhaarschnitt am 06.01.2027 um 10 Uhr."
        )
        corrected = await session.respond("Nein, um 11 Uhr bitte.")
        assert session._pending_action is not None
        assert "11:00" in corrected.reply
        assert _new(before, await _rows(db_session, Appointment, tenant)) == []

        await session.respond("Ja.")
        created = _new(before, await _rows(db_session, Appointment, tenant))
        assert len(created) == 1
        assert _as_utc(created[0].start_at) == datetime(2027, 1, 6, 10, 0, tzinfo=UTC)

    @pytest.mark.asyncio
    async def test_intent_first_tool_selection_under_budget(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        """With a small schema budget the caller's action family ships first —
        the booking schema can no longer be crowded out by always-on tools."""
        session = _make_session(
            tenant,
            db_session,
            [("", [])],
            tools=(
                "book_appointment",
                "list_available_slots",
                "find_next_available_slot",
                "list_customer_appointments",
                "reschedule_appointment",
                "cancel_appointment",
                "request_callback",
                "create_support_ticket",
                "send_sms",
                "check_calling_hours",
                "get_business_location",
                "check_do_not_call",
            ),
            tool_top_k=4,
        )

        def names(text: str) -> list[str]:
            intent = detect_intent(text)
            return [s.name for s in session._available_tool_specs(text, intent=intent)]

        booking = names("Ich möchte einen Termin buchen.")
        assert booking[0] == "book_appointment" and len(booking) <= 4
        sq_booking = names("Dua të rezervoj një takim për prerje.")
        assert "book_appointment" in sq_booking
        callback = names("Bitte rufen Sie mich zurück.")
        assert callback[0] == "request_callback" and len(callback) <= 4


# --------------------------------------------------------------------------------------
# B6 — language selection and missing-phone UX
# --------------------------------------------------------------------------------------


class TestB6LanguageAndPhone:
    @pytest.mark.asyncio
    async def test_unsupported_explicit_language_gets_explicit_reply(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        session = _make_session(tenant, db_session, [("UNUSED", [])], language="de")
        result = await session.respond(
            "Bonjour, je voudrais un rendez-vous.", language="fr"
        )
        assert result.blocked_reason == "language_not_supported"
        assert "Französisch" in result.reply
        assert "wird nicht angeboten" in result.reply
        assert session.router.calls == 0  # type: ignore[attr-defined]

    @pytest.mark.asyncio
    async def test_spoken_switch_to_unsupported_language_is_refused_explicitly(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        session = _make_session(tenant, db_session, [("UNUSED", [])], language="de")
        result = await session.respond("Sprechen wir Französisch?")
        assert result.blocked_reason == "language_not_supported"
        assert "Französisch" in result.reply
        assert session.router.calls == 0  # type: ignore[attr-defined]

    @pytest.mark.asyncio
    async def test_region_and_variant_tags_resolve_to_supported_base(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        en_session = _make_session(
            tenant, db_session, [("Hello! How can I help?", [])], language="de"
        )
        en_result = await en_session.respond(
            "Hello, I would like to book an appointment.", language="en-US"
        )
        assert en_result.language == "en"
        assert en_result.blocked_reason != "language_not_supported"
        assert en_result.reply  # answered (missing-slot ask), not silent German

        sq_session = _make_session(
            tenant, db_session, [("Përshëndetje!", [])], language="de"
        )
        sq_result = await sq_session.respond(
            "Përshëndetje, dua një takim.", language="gheg"
        )
        assert sq_result.language == "sq"
        assert sq_result.blocked_reason != "language_not_supported"

    @pytest.mark.asyncio
    async def test_provenance_rejection_asks_then_valid_number_flows(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        """Invented number → localized ask (no confirmation question, no row).
        Caller then dictates a valid number → confirmation workflow → row."""
        session = _make_session(
            tenant,
            db_session,
            [
                ("", [_cb("0043123456789")]),  # invented by the model
                ("", [_cb("0171 5551234")]),  # the caller's dictated number
                ("", []),
            ],
            language="de",
        )
        before = await _rows(db_session, Callback, tenant)
        first = await session.respond("Rufen Sie mich bitte zurück.")
        assert session._pending_action is None
        assert "Nummer" in first.reply
        assert _new(before, await _rows(db_session, Callback, tenant)) == []

        await session.respond("Meine Nummer ist 0171 5551234.")
        assert session._pending_action is not None
        assert session._pending_action.action == "request_callback"
        await session.respond("Ja.")
        assert len(_new(before, await _rows(db_session, Callback, tenant))) == 1


# --------------------------------------------------------------------------------------
# B7 — lexical/fact regressions
# --------------------------------------------------------------------------------------


class TestB7Lexical:
    @pytest.mark.asyncio
    async def test_ascii_albanian_price_question_hits_facts(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        session = _make_session(tenant, db_session, [("UNUSED", [])], language="sq")
        result = await session.respond(
            "Sa eshte cmimi i prerjes se grave?", language="sq"
        )
        assert result.provider == "deterministic_facts"
        assert "39" in result.reply
        assert session.router.calls == 0  # type: ignore[attr-defined]

    @pytest.mark.asyncio
    async def test_bus_question_never_returns_opening_hours(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        session = _make_session(
            tenant,
            db_session,
            [("Der Bus fährt um 8 Uhr und um 9 Uhr.", [])],
            language="de",
        )
        result = await session.respond("Wann fährt der Bus zum Bahnhof?", language="de")
        assert result.provider != "deterministic_facts"
        assert "10:00" not in result.reply  # not the salon's opening hours


# --------------------------------------------------------------------------------------
# B8 — prompt/tool budget behaviour
# --------------------------------------------------------------------------------------


class TestB8BudgetBehaviour:
    @pytest.mark.asyncio
    async def test_tool_summary_is_names_only(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        session = _make_session(tenant, db_session, [("", [])], language="de")
        summary = session._tool_summary()
        assert summary
        assert all(" " not in line for line in summary)
        assert "book_appointment" in summary

    @pytest.mark.asyncio
    async def test_approved_examples_are_char_budgeted(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        big = {
            "language": "de",
            "customer_says": "x" * 400,
            "assistant_should_say": "y" * 400,
            "action_hint": "a" * 200,
            "why": "w" * 300,
        }
        session = _make_session(
            tenant,
            db_session,
            [("", [])],
            language="de",
            enabled_extra={"approved_examples": [dict(big), dict(big), dict(big)]},
        )
        matches = session._approved_example_texts()
        assert len(matches) == 2
        assert sum(len(m) for m in matches) <= 2700


# --------------------------------------------------------------------------------------
# provider — streamed tool calls without an explicit tool_calls finish (B2)
# --------------------------------------------------------------------------------------


def _sse(*chunks: str) -> bytes:
    lines = [f"data: {c}" for c in chunks] + ["data: [DONE]", ""]
    return "\n".join(lines).encode()


def _provider(monkeypatch: pytest.MonkeyPatch, handler: Any) -> Any:
    from provider_sdk.builtin import build_provider

    class _MockClient(httpx.AsyncClient):
        def __init__(self, **kwargs: Any) -> None:
            kwargs.pop("transport", None)
            super().__init__(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", _MockClient)
    return build_provider(
        "openai_compatible",
        {
            "name": "stream-test-v23",
            "base_url": "http://127.0.0.1:9/v1",
            "model": "qwen3-1.7b",
            "timeout_s": 5.0,
        },
    )


def _tool_fragment(arguments: str) -> str:
    import json as _json

    return _json.dumps(
        {
            "choices": [
                {
                    "delta": {
                        "tool_calls": [
                            {
                                "index": 0,
                                "id": "call_1",
                                "type": "function",
                                "function": {
                                    "name": "book_appointment",
                                    "arguments": arguments,
                                },
                            }
                        ]
                    }
                }
            ]
        }
    )


class TestProviderStreamedToolCalls:
    @pytest.mark.asyncio
    async def test_tool_call_flushed_at_stream_end_without_tool_calls_finish(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Some compatible servers end with a usage-only chunk (no
        finish_reason="tool_calls") — the complete buffered call must still
        reach the agent exactly once instead of vanishing."""
        body = _sse(
            _tool_fragment('{"start_at": "2027-01-05T10:30:00+01:00"}'),
            '{"choices":[],"usage":{"prompt_tokens":42,"completion_tokens":7}}',
            '{"choices":[{"delta":{},"finish_reason":"stop"}]}',
        )

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=body)

        provider = _provider(monkeypatch, handler)
        from provider_sdk import LLMRequest

        calls: list[Any] = []
        async for chunk in provider.stream(
            LLMRequest(messages=[{"role": "user", "content": "hi"}])  # type: ignore[list-item]
        ):
            if chunk.tool_call_delta is not None:
                calls.append(chunk.tool_call_delta)
        await provider.aclose()
        assert len(calls) == 1
        assert calls[0].name == "book_appointment"
        assert calls[0].arguments == {"start_at": "2027-01-05T10:30:00+01:00"}

    @pytest.mark.asyncio
    async def test_partial_tool_call_never_yielded_on_length_finish(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A length-truncated call has incomplete arguments — it must never
        be executed (or even yielded) as if it were a proposal."""
        body = _sse(
            _tool_fragment('{"start_at": "2027-01-05T10:3'),
            '{"choices":[{"delta":{},"finish_reason":"length"}]}',
        )

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=body)

        provider = _provider(monkeypatch, handler)
        from provider_sdk import LLMRequest

        calls = [
            chunk.tool_call_delta
            async for chunk in provider.stream(
                LLMRequest(messages=[{"role": "user", "content": "hi"}])  # type: ignore[list-item]
            )
            if chunk.tool_call_delta is not None
        ]
        await provider.aclose()
        assert calls == []
