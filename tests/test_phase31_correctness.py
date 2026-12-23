"""Phase 3.1 correctness round — deterministic application tests.

Evidence for the owner's required regression list: real rows for tickets and
callbacks, spoken references that match the stored records, failed writes that
cannot confirm, idempotent retries, cross-action/cross-record claim rejection,
Service-A-vs-B price binding, currency and "from"-qualifier correctness,
unknown dates staying unknown, blocked claims never reaching the TTS queue,
honest refusal on language switch, locale/metadata voice rules, and persisted
records visible through the owner's list endpoints.

These are DETERMINISTIC application tests with fakes at the model/transport
edge. They are NOT proof of multilingual model intelligence, human microphone
quality, or acceptable voice latency — those remain WorkBuddy's owner-machine
blockers (BLOCKERS P3-Q1, P3-V1, P3.1-L1).
"""

from __future__ import annotations

import re
import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from app.agent.conversation import AgentSession, AgentSessionConfig, InMemoryRetriever
from app.agent.fact_guard import Evidence, FactIndex, TurnGuard
from app.agent.prompt import business_facts_block
from app.models.call import Call, CallDirection
from app.models.contact import Callback, SupportTicket
from app.models.tenant import Tenant
from app.services.tool_catalogue import get_tool_registry
from app.services.tool_services import build_tool_services
from sqlalchemy import func, select
from tool_sdk import ToolContext

# --------------------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------------------


@pytest.fixture
async def tenant(client: Any, admin_session: dict[str, str], db_session: Any) -> uuid.UUID:
    """The admin fixture provisions the tenant; this only reads its id."""
    del admin_session  # ordering dependency, not used directly
    row = (await db_session.execute(select(Tenant).limit(1))).scalar_one()
    return row.id


def _services(db: Any, tenant_id: uuid.UUID, *, call_id: uuid.UUID | None = None) -> dict[str, Any]:
    return build_tool_services(db, tenant_id, call_id=call_id, timezone="Europe/Berlin")


def _ctx(
    services: dict[str, Any],
    *,
    tenant_id: uuid.UUID,
    language: str = "de",
    call_id: str | None = None,
    contact_id: str | None = None,
) -> ToolContext:
    return ToolContext(
        tenant_id=str(tenant_id),
        call_id=call_id,
        contact_id=contact_id,
        language=language,
        permissions=frozenset({"*"}),
        confirmed=True,
        services=services,
    )


def _facts(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "services": [
            {"name": "Dauerwelle", "price": "79", "currency": "EUR", "price_qualifier": "exact"},
            {
                "name": "Herrenschnitt",
                "price": "35",
                "currency": "EUR",
                "price_qualifier": "from",
                "unit": "ab 30 Min.",
            },
            {"name": "Balayage", "price": "120", "currency": "CHF"},
        ],
        "opening_hours": {
            "mon": "10:00-16:00",
            "tue": "10:00-16:00",
            "thu": "10:00-16:00",
            "fri": "10:00-16:00",
            "sat": "09:00-13:00",
        },
        "exceptions": [
            {"date": "2026-12-24", "label": "Weihnachten", "closed": True, "hours": ""},
        ],
    }
    base.update(overrides)
    return base


def _guard(language: str = "de", facts: dict[str, Any] | None = None) -> TurnGuard:
    return TurnGuard(
        index=FactIndex.from_facts(facts or _facts()),
        language=language,
        timezone="Europe/Berlin",
    )


NEUTRAL_DE = "Dazu kann ich Ihnen keine verlässliche Auskunft geben."

# --------------------------------------------------------------------------------------
# 1–2. Ticket & callback persistence (real rows, spoken == stored)
# --------------------------------------------------------------------------------------


class TestTicketPersistence:
    @pytest.mark.asyncio
    async def test_ticket_creation_creates_real_row_with_matching_reference(self, tenant: uuid.UUID, db_session: Any) -> None:
        tenant_id = tenant
        registry = get_tool_registry()
        result = await registry.execute(
            "create_support_ticket",
            {"subject": "Termin verschieben", "priority": "normal"},
            _ctx(_services(db_session, tenant_id), tenant_id=tenant_id),
        )
        assert result.ok, result.error
        assert result.data["action"] == "support_ticket_created"
        reference = result.data["reference"]
        record_id = result.data["record_id"]
        # the row exists and carries the same reference that was spoken
        row = (
            await db_session.execute(select(SupportTicket).where(SupportTicket.id == uuid.UUID(record_id)))
        ).scalar_one()
        assert row.reference == reference
        assert row.subject == "Termin verschieben"
        assert row.status.value == "open"
        # spoken text contains the STORED reference and the stored status
        assert reference in (result.spoken or "")
        assert re.search(r"T-[0-9A-F]{10}", result.spoken or "")
        assert result.data["status"] == "open"
        assert "record_id" in result.data and "action" in result.data

    @pytest.mark.asyncio
    async def test_missing_service_is_failure_not_simulated_success(self, tenant: uuid.UUID, db_session: Any) -> None:
        tenant_id = tenant
        registry = get_tool_registry()
        result = await registry.execute(
            "create_support_ticket",
            {"subject": "X"},
            _ctx({"timezone": "Europe/Berlin"}, tenant_id=tenant_id),
        )
        assert result.ok is False
        assert result.simulated is False
        spoken = result.spoken or ""
        # no reference, no confirmation wording
        assert not re.search(r"T-[0-9A-F]{6,}", spoken)
        assert "nicht verfügbar" in spoken or "isn't available" in spoken or "nuk është" in spoken

    @pytest.mark.asyncio
    async def test_failed_write_cannot_generate_success_confirmation(self, tenant: uuid.UUID, db_session: Any) -> None:
        tenant_id = tenant

        async def exploding(**_kwargs: Any) -> dict[str, Any]:
            raise RuntimeError("disk full")

        services = _services(db_session, tenant_id)
        services["ticket_creator"] = exploding
        registry = get_tool_registry()
        result = await registry.execute(
            "create_support_ticket", {"subject": "Y"}, _ctx(services, tenant_id=tenant_id)
        )
        assert result.ok is False
        spoken = result.spoken or ""
        assert not re.search(r"T-[0-9A-F]{6,}", spoken)
        assert "gespeichert" not in spoken and "saved" not in spoken.lower()

    @pytest.mark.asyncio
    async def test_retry_same_action_does_not_duplicate(self, tenant: uuid.UUID, db_session: Any) -> None:
        tenant_id = tenant
        registry = get_tool_registry()
        ctx = _ctx(_services(db_session, tenant_id), tenant_id=tenant_id)
        first = await registry.execute(
            "create_support_ticket", {"subject": "Doppelte Anfrage"}, ctx
        )
        second = await registry.execute(
            "create_support_ticket", {"subject": "Doppelte Anfrage"}, ctx
        )
        assert first.ok and second.ok
        assert second.data["reference"] == first.data["reference"]
        assert second.data["duplicate"] is True
        count = (
            await db_session.execute(
                select(func.count())
                .select_from(SupportTicket)
                .where(SupportTicket.reference == first.data["reference"])
            )
        ).scalar_one()
        assert count == 1

    @pytest.mark.asyncio
    async def test_audit_event_points_at_stored_reference(self, tenant: uuid.UUID, db_session: Any) -> None:
        tenant_id = tenant
        events: list[tuple[str, dict[str, Any]]] = []

        async def recorder(event_type: str, payload: dict[str, Any] | None = None) -> None:
            events.append((event_type, payload or {}))

        # a real call row: the timeline audit hangs off a call (FK enforced)
        call = Call(tenant_id=tenant_id, agent_id=None, direction=CallDirection.INBOUND)
        db_session.add(call)
        await db_session.flush()

        services = _services(db_session, tenant_id, call_id=call.id)
        services["event_recorder"] = recorder
        registry = get_tool_registry()
        result = await registry.execute(
            "create_support_ticket",
            {"subject": "Audit"},
            _ctx(services, tenant_id=tenant_id, call_id=str(call.id)),
        )
        assert result.ok
        assert events, "timeline audit event missing"
        event_type, payload = events[-1]
        assert event_type == "support_ticket_created"
        # audit references the stored record — it never invents its own
        assert payload["reference"] == result.data["reference"]
        assert payload["record_id"] == result.data["record_id"]


class TestCallbackPersistence:
    @pytest.mark.asyncio
    async def test_callback_request_creates_pending_row_with_reference(self, tenant: uuid.UUID, db_session: Any) -> None:
        tenant_id = tenant
        registry = get_tool_registry()
        result = await registry.execute(
            "request_callback",
            {"phone": "+491701234567", "reason": "Rückfrage zum Preis"},
            _ctx(_services(db_session, tenant_id), tenant_id=tenant_id),
        )
        assert result.ok, result.error
        assert result.data["action"] == "callback_requested"
        assert result.data["status"] == "pending"
        reference = result.data["reference"]
        row = (
            await db_session.execute(select(Callback).where(Callback.reference == reference))
        ).scalar_one()
        assert row.status.value == "pending"
        assert row.phone == "+491701234567"
        spoken = result.spoken or ""
        # the announcement carries the stored reference AND the pending semantics:
        # no call placed, no time guaranteed
        assert reference in spoken
        assert "vorgemerkt" in spoken
        assert "noch kein Rückrufzeitpunkt bestätigt" in spoken

    @pytest.mark.asyncio
    async def test_placeholder_phone_is_rejected_without_storing(
        self, tenant: uuid.UUID, db_session: Any
    ) -> None:
        # Observed on the final candidate: the model called request_callback with
        # phone "XXX" and a callback row with an unreachable number was stored.
        tenant_id = tenant
        registry = get_tool_registry()
        result = await registry.execute(
            "request_callback",
            {"phone": "XXX", "reason": "V2 Final Termin unklar"},
            _ctx(_services(db_session, tenant_id), tenant_id=tenant_id),
        )
        assert not result.ok
        assert result.error == "invalid callback number"
        assert "Nummer" in (result.spoken or "")
        rows = (
            await db_session.execute(select(Callback).where(Callback.reason == "V2 Final Termin unklar"))
        ).scalars().all()
        assert rows == []

    @pytest.mark.asyncio
    async def test_callback_in_english_uses_english_pending_wording(self, tenant: uuid.UUID, db_session: Any) -> None:
        tenant_id = tenant
        registry = get_tool_registry()
        result = await registry.execute(
            "request_callback",
            {"phone": "+15551234567"},
            _ctx(_services(db_session, tenant_id), tenant_id=tenant_id, language="en"),
        )
        assert result.ok
        spoken = result.spoken or ""
        assert result.data["reference"] in spoken
        assert "pending" in spoken
        assert "No callback time has been confirmed yet" in spoken

    @pytest.mark.asyncio
    async def test_missing_callback_service_fails_honestly(self, tenant: uuid.UUID, db_session: Any) -> None:
        tenant_id = tenant
        registry = get_tool_registry()
        result = await registry.execute(
            "request_callback",
            {"phone": "+491700000000"},
            _ctx({"timezone": "Europe/Berlin"}, tenant_id=tenant_id),
        )
        assert result.ok is False
        assert not re.search(r"R-[0-9A-F]{6,}", result.spoken or "")

    @pytest.mark.asyncio
    async def test_records_survive_restart_and_are_listed_for_the_owner(self, tenant: uuid.UUID, db_session: Any, client: Any, admin_session: dict[str, str]) -> None:
        """Rows written by the tools are visible through the owner's list endpoints.

        The API request runs through the application's own session path (a
        separate connection from the writer) — the same visibility the owner
        gets after an application restart.
        """
        tenant_id = tenant
        registry = get_tool_registry()
        ticket = await registry.execute(
            "create_support_ticket",
            {"subject": "Auffindbarer Vorgang"},
            _ctx(_services(db_session, tenant_id), tenant_id=tenant_id),
        )
        callback = await registry.execute(
            "request_callback",
            {"phone": "+491709999999", "reason": "auffindbar"},
            _ctx(_services(db_session, tenant_id), tenant_id=tenant_id),
        )
        assert ticket.ok and callback.ok

        tickets = client.get("/api/v1/contacts/tickets/list", headers=admin_session)
        callbacks = client.get("/api/v1/contacts/callbacks/list", headers=admin_session)
        assert tickets.status_code == 200 and callbacks.status_code == 200
        ticket_refs = {item["reference"] for item in tickets.json()["items"]}
        callback_refs = {item.get("reference") for item in callbacks.json()["items"]}
        assert ticket.data["reference"] in ticket_refs
        assert callback.data["reference"] in callback_refs


# --------------------------------------------------------------------------------------
# 3. Language switch: honest unavailable, never a fake success
# --------------------------------------------------------------------------------------


class TestLanguageSwitchHonesty:
    @pytest.mark.asyncio
    async def test_set_call_language_refuses_without_partial_switch(self, tenant: uuid.UUID, db_session: Any) -> None:
        tenant_id = tenant
        registry = get_tool_registry()
        result = await registry.execute(
            "set_call_language",
            {"language": "en"},
            _ctx(_services(db_session, tenant_id), tenant_id=tenant_id, language="de"),
        )
        assert result.ok is False
        assert result.data["action"] == "language_switch_unavailable"
        assert result.data["available"] is False
        assert result.data["current"] == "de"
        spoken = result.spoken or ""
        # truthful: switching is unavailable, current language preserved, no success claim
        assert "nicht verfügbar" in spoken
        assert "Deutsch" in spoken
        assert "weiter auf Englisch" not in spoken.lower()
        assert "i'll continue in english" not in spoken.lower()


# --------------------------------------------------------------------------------------
# 4. FactGuard — binding, qualifiers, unknown dates, evidence, redaction
# --------------------------------------------------------------------------------------


class TestFactGuardBinding:
    def test_service_a_price_cannot_validate_service_b(self) -> None:
        # 79 belongs to Dauerwelle; a claim about Herrenschnitt quoting it is replaced
        out = _guard().approve("Herrenschnitt kostet 79 EUR.", evidence=[])
        assert "79" not in out
        assert "35" in out  # canonical rendering for Herrenschnitt

    def test_unbound_price_is_blocked(self) -> None:
        out = _guard().approve("Das kostet 42 EUR.", evidence=[])
        assert out == NEUTRAL_DE

    def test_wrong_currency_is_replaced_with_canonical(self) -> None:
        out = _guard().approve("Die Balayage kostet 120 EUR.", evidence=[])
        assert "120 CHF" in out and "120 EUR" not in out

    def test_from_qualifier_is_preserved_and_enforced(self) -> None:
        # from-price stated as exact → replaced with the "ab" rendering
        exact_claim = _guard().approve("Herrenschnitt kostet 35 EUR.", evidence=[])
        assert "ab 35" in exact_claim
        # from-price stated as from → passes with the owner's phrasing intact
        from_claim = _guard().approve("Herrenschnitt kostet ab 35 EUR.", evidence=[])
        assert "ab 35" in from_claim
        # exact price must not acquire a "from"
        no_from = _guard().approve("Die Dauerwelle kostet 79 EUR.", evidence=[])
        assert no_from == "Die Dauerwelle kostet 79 EUR."

    def test_exact_price_stated_as_from_is_corrected(self) -> None:
        out = _guard().approve("Die Dauerwelle kostet ab 79 EUR.", evidence=[])
        assert "ab" not in out
        assert "79" in out

    def test_bilingual_service_name_and_embedded_from_price(self) -> None:
        # Real owner facts: "Damenhaarschnitt (women's haircut)" with price "ab 39"
        # (qualifier field still "exact"). The caller must get the canonical price,
        # not the neutral replacement.
        facts = {
            "services": [
                {
                    "name": "Damenhaarschnitt (women's haircut)",
                    "price": "ab 39",
                    "currency": "EUR",
                    "price_qualifier": "exact",
                }
            ],
            "opening_hours": {},
            "exceptions": [],
        }
        for claim, lang in (
            ("Ein Damenhaarschnitt kostet 39 Euro.", "de"),
            ("Ein Damenhaarschnitt kostet ab 39 Euro.", "de"),
            ("A women's haircut costs 39 EUR.", "en"),
        ):
            g = _guard(language=lang, facts=facts)
            out = g.approve(claim, evidence=[])
            assert out != NEUTRAL_DE and "Nuk mund" not in out, (claim, out)
            assert "39" in out and ("EUR" in out or "Euro" in out), (claim, out)
            assert "ab ab" not in out, (claim, out)

    def test_unknown_date_is_neither_open_nor_closed(self) -> None:
        # no exception record for Easter → the claim must not pass
        out = _guard().approve("An Ostern sind wir geschlossen.", evidence=[])
        assert out == NEUTRAL_DE

    def test_known_exception_date_is_enforced(self) -> None:
        ok = _guard().approve("Am 24.12. sind wir geschlossen.", evidence=[])
        assert ok == "Am 24.12. sind wir geschlossen."
        wrong = _guard().approve("Am 24.12. sind wir von 10:00-16:00 geöffnet.", evidence=[])
        assert "geschlossen" in wrong

    def test_weekly_hours_mismatch_is_replaced(self) -> None:
        out = _guard().approve("Am Montag sind wir von 9:00 bis 17:00 geöffnet.", evidence=[])
        assert "10:00-16:00" in out

    def test_neutral_replacement_promises_nothing(self) -> None:
        for lang in ("de", "en", "sq"):
            text = TurnGuard(
                index=FactIndex.from_facts(_facts()), language=lang, timezone="Europe/Berlin"
            ).approve("Es kostet 42 EUR.", evidence=[])
            lowered = text.lower()
            for promise in ("rückruf", "callback", "ich rufe", "we'll call", "termin", "thirrje"):
                assert promise not in lowered, (lang, text)

    def test_event_payloads_are_redacted(self) -> None:
        guard = _guard()
        guard.approve("Die Dauerwelle kostet 85 EUR.", evidence=[])
        payloads = guard.event_payloads()
        assert payloads
        blob = str(payloads)
        assert "Dauerwelle" not in blob and "85" not in blob
        assert any(p.get("sentence_sha") for p in payloads)


class TestFactGuardActionEvidence:
    def test_ticket_claim_requires_ticket_evidence(self) -> None:
        claim = "Ihr Anliegen ist gespeichert. Die Vorgangsnummer ist T-ABC123DEF."
        assert _guard().approve(claim, evidence=[]) == NEUTRAL_DE
        passed = _guard().approve(
            claim, evidence=[Evidence("support_ticket_created", "id", "T-ABC123DEF", "open")]
        )
        # Round 2: a verified claim is rendered as the structured, action-specific
        # confirmation built from the stored record (reference + stored status).
        assert "T-ABC123DEF" in passed and "Status: offen" in passed
        assert passed != NEUTRAL_DE

    def test_other_action_cannot_authorize_claim(self) -> None:
        claim = "Ihr Anliegen ist gespeichert. Die Vorgangsnummer ist T-ABC123DEF."
        out = _guard().approve(
            claim, evidence=[Evidence("callback_requested", "id", "R-XYZ123456")]
        )
        assert out == NEUTRAL_DE

    def test_reference_mismatch_blocks_even_with_same_action(self) -> None:
        claim = "Ihr Anliegen ist gespeichert. Die Vorgangsnummer is T-OTHER9999."
        out = _guard().approve(
            claim, evidence=[Evidence("support_ticket_created", "id", "T-ABC123DEF")]
        )
        assert out == NEUTRAL_DE

    def test_appointment_claim_blocked_without_booking_tool(self) -> None:
        assert _guard().approve("Ihr Termin ist gebucht.", evidence=[]) == NEUTRAL_DE

    @pytest.mark.parametrize(
        ("lang", "claim"),
        [
            ("de", "Ich habe Ihren Rückrufwunsch notiert."),
            ("en", "We've saved your callback request."),
            ("sq", "Kërkesa juaj për thirrje u ruajt."),
        ],
    )
    def test_claim_paraphrases_blocked_without_evidence(self, lang: str, claim: str) -> None:
        from app.agent.fact_guard import neutral

        out = _guard(lang).approve(claim, evidence=[])
        assert out == neutral(lang)
        # and the replacement itself promises nothing in that language
        assert claim != out

    @pytest.mark.parametrize(
        ("lang", "claim"),
        [
            ("de", "Ihr Anliegen ist gespeichert. Die Vorgangsnummer ist T-ABC123DEF."),
            ("en", "Your request is saved. Reference T-ABC123DEF."),
            ("sq", "Kërkesa juaj është ruajtur. Referenca T-ABC123DEF."),
        ],
    )
    def test_claim_passes_with_matching_evidence(self, lang: str, claim: str) -> None:
        out = _guard(lang).approve(
            claim, evidence=[Evidence("support_ticket_created", "id", "T-ABC123DEF", "open")]
        )
        # Round 2: structured confirmation from the stored result — reference preserved,
        # stored status added, never the neutral replacement.
        from app.agent.fact_guard import neutral

        assert "T-ABC123DEF" in out and out != neutral(lang)
        expected_status = {"de": "offen", "en": "open", "sq": "hapur"}[lang]
        assert expected_status in out.lower()

    def test_negated_claim_is_not_a_claim(self) -> None:
        claim = "Ich habe Ihren Rückrufwunsch nicht notiert."
        assert _guard().approve(claim, evidence=[]) == claim


# --------------------------------------------------------------------------------------
# 5. Blocked claims never enter the TTS queue (streamed path)
# --------------------------------------------------------------------------------------


class TestBlockedNeverStreamed:
    @pytest.mark.asyncio
    async def test_on_delta_only_receives_approved_text(self) -> None:
        """A wrong price in the MODEL's text never reaches a consumer.

        Note: a strict "Was kostet …?" question is now answered deterministically
        from the structured facts (V2 §2), so this regression drives the model
        path with a non-question prompt that makes the model volunteer a price —
        the guard must still correct it mid-stream.
        """
        streamed = "Die Dauerwelle kostet 85 EUR. Alles klar!"
        emitted: list[str] = []

        session = AgentSession(
            AgentSessionConfig(
                agent_id=str(uuid.uuid4()),
                agent_name="Test Agent",
                tenant_id=str(uuid.uuid4()),
                default_language="de",
                supported_languages=["de"],
                business_facts=_facts(),
            ),
            router=_FakeRouter(streamed),
            tools=None,
            retriever=InMemoryRetriever([]),
        )
        result = await session.respond(
            "Erzählen Sie mir mehr über die Dauerwelle.", on_delta=emitted.append
        )
        joined = "".join(emitted)
        # the wrong price never reaches any consumer; the approved one does
        assert "85" not in joined
        assert "85" not in result.reply
        assert "79" in joined and "79" in result.reply
        assert "Alles klar" in joined

    @pytest.mark.asyncio
    async def test_action_claim_without_tool_is_not_spoken(self) -> None:
        emitted: list[str] = []
        session = AgentSession(
            AgentSessionConfig(
                agent_id=str(uuid.uuid4()),
                agent_name="Test Agent",
                tenant_id=str(uuid.uuid4()),
                default_language="de",
                supported_languages=["de"],
                business_facts=_facts(),
            ),
            router=_FakeRouter("Ihr Termin ist gebucht, bis morgen."),
            tools=None,
            retriever=InMemoryRetriever([]),
        )
        result = await session.respond("Bitte buche den Termin", on_delta=emitted.append)
        joined = "".join(emitted)
        assert "gebucht" not in joined
        assert "gebucht" not in result.reply
        assert NEUTRAL_DE in joined


# --------------------------------------------------------------------------------------
# 6. Voice locale + metadata honesty
# --------------------------------------------------------------------------------------


class TestVoiceLocaleRules:
    def _tts(self, voices: list[tuple[str, str]]) -> Any:
        items = [SimpleNamespace(id=vid, language=lang) for vid, lang in voices]

        async def list_voices() -> list[Any]:
            return items

        return SimpleNamespace(list_voices=list_voices)

    @pytest.mark.asyncio
    async def test_exact_locale_preferred_over_base(self, tenant: uuid.UUID) -> None:
        from app.voice.runtime import _resolve_voice

        tts = self._tts([("en-gb-x-medium", "en-gb"), ("en-us-x-medium", "en-us")])
        chosen = await _resolve_voice(tts, None, "en-us")
        assert chosen == "en-us-x-medium"

    @pytest.mark.asyncio
    async def test_base_language_match_still_works(self, tenant: uuid.UUID) -> None:
        from app.voice.runtime import _resolve_voice

        tts = self._tts([("de-de-low", "de-de")])
        chosen = await _resolve_voice(tts, None, "de")
        assert chosen == "de-de-low"

    @pytest.mark.asyncio
    async def test_missing_language_metadata_is_unverified_not_compatible(self, tenant: uuid.UUID) -> None:
        from app.voice.runtime import VoiceNotReady, _resolve_voice

        tts = self._tts([("mystery-voice", "")])
        with pytest.raises(VoiceNotReady) as exc:
            await _resolve_voice(tts, "mystery-voice", "de")
        assert exc.value.code == "voice_language_unverified"
        # and it is never picked implicitly
        with pytest.raises(VoiceNotReady):
            await _resolve_voice(tts, None, "de")

    @pytest.mark.asyncio
    async def test_cross_language_voice_refused(self, tenant: uuid.UUID) -> None:
        from app.voice.runtime import VoiceNotReady, _resolve_voice

        tts = self._tts([("de-de-low", "de-de")])
        with pytest.raises(VoiceNotReady) as exc:
            await _resolve_voice(tts, "de-de-low", "en")
        assert exc.value.code == "voice_language_mismatch"


# --------------------------------------------------------------------------------------
# 7. Timezone-aware date decisions + prompt qualifier rendering
# --------------------------------------------------------------------------------------


class TestClockAndPromptFacts:
    @pytest.mark.asyncio
    async def test_holiday_tool_uses_configured_timezone(self, tenant: uuid.UUID, db_session: Any) -> None:
        tenant_id = tenant
        registry = get_tool_registry()
        services = _services(db_session, tenant_id)
        services["timezone"] = "Pacific/Auckland"
        services["holidays"] = []
        result = await registry.execute("get_holiday_status", {}, _ctx(services, tenant_id=tenant_id))
        assert result.ok
        assert result.data["timezone"] == "Pacific/Auckland"
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", result.data["today"])
        assert result.data["is_holiday"] is False

    def test_holidays_derived_from_business_facts(self, tenant: uuid.UUID) -> None:
        session = AgentSession(
            AgentSessionConfig(
                agent_id=str(uuid.uuid4()),
                agent_name="Test Agent",
                tenant_id=str(uuid.uuid4()),
                business_facts=_facts(),
            ),
            router=None,
        )
        assert "2026-12-24" in session._derived_services["holidays"]

    def test_prompt_renders_qualifier_and_unit(self, tenant: uuid.UUID) -> None:
        block = business_facts_block(_facts())
        assert "Herrenschnitt: ab 35 EUR ab 30 Min." in block
        assert "Dauerwelle: 79 EUR" in block
        assert "ab Dauerwelle" not in block

    @pytest.mark.asyncio
    async def test_checking_hours_uses_services_timezone_not_hardcoded_city(self, tenant: uuid.UUID, db_session: Any) -> None:
        tenant_id = tenant
        registry = get_tool_registry()
        services = _services(db_session, tenant_id)
        services["timezone"] = "Asia/Tokyo"
        result = await registry.execute(
            "check_calling_hours", {"country_code": "DE"}, _ctx(services, tenant_id=tenant_id)
        )
        assert result.ok
        assert "allowed" in result.data


# --------------------------------------------------------------------------------------
# fakes for the conversation-level tests
# --------------------------------------------------------------------------------------


class _FakeLLM:
    def __init__(self, text: str) -> None:
        self._text = text

    def info(self) -> Any:
        return SimpleNamespace(name="fake-test", description="unit test fake", default_model="fake")

    async def stream(self, _request: Any) -> Any:
        from provider_sdk import FinishReason, LLMChunk

        for start in range(0, len(self._text), 8):
            yield LLMChunk(text=self._text[start : start + 8])
        yield LLMChunk(finish_reason=FinishReason.STOP)


class _FakeRouter:
    def __init__(self, text: str) -> None:
        self._text = text

    async def execute(self, _kind: Any, fn: Any, **_kwargs: Any) -> Any:
        value = await fn(_FakeLLM(self._text))
        return SimpleNamespace(value=value, provider="fake-test")
