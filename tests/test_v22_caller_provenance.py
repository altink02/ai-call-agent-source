"""Caller-line provenance across every session surface (V2.2 audit C4-A).

The trusted calling line flows from *session/call metadata* into
``AgentSessionConfig.caller_number`` on every surface that exists:

* **Console testing** — ``POST /agents/{id}/test`` request field.
* **Live voice** — the single-use WebSocket ticket minted by
  ``POST /voice/stream-ticket`` from the authenticated dashboard request.
* **Simulations** — ``run_text_simulation`` resolves the VERIFIED customer
  record bound via ``contact_id`` (phone column); no contact → None.
* **Evaluation / batch runs** — no call record exists → None on purpose
  (a run must never fabricate trusted metadata).

The conversation layer then uses ``config.caller_number`` as the
``request_callback`` destination fallback and as an authorized provenance
source — never a model-generated digit string.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession


@pytest.fixture
async def tenant(client: Any, admin_session: dict[str, str], db_session: AsyncSession) -> uuid.UUID:
    from app.models.tenant import Tenant

    row = (await db_session.execute(select(Tenant).limit(1))).scalars().first()
    assert row is not None
    return row.id


@pytest.fixture
async def probe_agent(
    client: Any, admin_session: dict[str, str], db_session: AsyncSession
) -> uuid.UUID:
    created = client.post(
        "/api/v1/agents",
        headers=admin_session,
        json={
            "name": f"CallerProvenance {uuid.uuid4().hex[:8]}",
            "system_prompt": "clean",
            "default_language": "de",
        },
    )
    assert created.status_code == 201, created.text
    return uuid.UUID(created.json()["id"])


# --------------------------------------------------------------------------------------
# Console testing
# --------------------------------------------------------------------------------------


class TestConsoleSurface:
    def test_console_test_request_carries_caller_into_session_config(
        self, client: Any, admin_session: dict[str, str], probe_agent: uuid.UUID
    ) -> None:
        """The authenticated console request's caller_number reaches the
        live session config (request metadata, not model output)."""
        from app.api.v1.agents import _console_sessions

        session_id = f"caller-prov-{uuid.uuid4().hex[:8]}"
        resp = client.post(
            f"/api/v1/agents/{probe_agent}/test",
            headers=admin_session,
            json={
                "message": "Hallo",
                "session_id": session_id,
                "allow_simulated": True,
                "caller_number": "+491705550011",
            },
        )
        assert resp.status_code == 200, resp.text

        session = _console_sessions.get(session_id)
        assert session is not None, "console session was not cached"
        assert session.config.caller_number == "+491705550011"

        # a session WITHOUT the field keeps None — nothing invented
        other_id = f"caller-prov-none-{uuid.uuid4().hex[:8]}"
        resp = client.post(
            f"/api/v1/agents/{probe_agent}/test",
            headers=admin_session,
            json={"message": "Hallo", "session_id": other_id, "allow_simulated": True},
        )
        assert resp.status_code == 200, resp.text
        other = _console_sessions.get(other_id)
        assert other is not None
        assert other.config.caller_number is None


# --------------------------------------------------------------------------------------
# Conversation fallback (harness — the real tool-provenance chain)
# --------------------------------------------------------------------------------------


class TestCallbackFallback:
    @pytest.mark.asyncio
    async def test_request_callback_without_phone_uses_session_caller_line(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        """A callback requested with NO phone argument falls back to the
        session's caller line — which is itself inside the authorized set,
        so provenance passes without any model-fabricated digits."""
        from app.agent.conversation import ToolCall

        from tests.test_v22_phase_a import _callback_rows, _make_session

        session = _make_session(
            tenant,
            db_session,
            [("Ich rufe Sie zurück an.", [ToolCall(id="cb-1", name="request_callback", arguments={})])],
            caller_number="+491705550022",
        )
        before_ids = {r.id for r in await _callback_rows(db_session, tenant)}
        first = await session.respond("Bitte rufen Sie mich an.")
        assert session._pending_action is not None, first.reply
        assert "+491705550022" in first.reply, first.reply
        await session.respond("Ja.")
        created = [
            r for r in await _callback_rows(db_session, tenant) if r.id not in before_ids
        ]
        assert len(created) == 1
        assert created[0].phone == "+491705550022"

    @pytest.mark.asyncio
    async def test_callback_without_phone_and_without_caller_line_is_refused(
        self, tenant: uuid.UUID, db_session: AsyncSession
    ) -> None:
        """No argument AND no session caller line → the provenance gate
        refuses before any confirmation question exists."""
        from app.agent.conversation import ToolCall

        from tests.test_v22_phase_a import _make_session

        session = _make_session(
            tenant,
            db_session,
            [("Okay.", [ToolCall(id="cb-2", name="request_callback", arguments={})])],
            caller_number=None,
        )
        reply = await session.respond("Bitte rufen Sie mich an.")
        assert session._pending_action is None, (
            "a destination without provenance must never reach confirmation"
        )
        # the turn must explain the refusal, not silently proceed
        assert reply.reply


# --------------------------------------------------------------------------------------
# Live voice (ticket → prepared session)
# --------------------------------------------------------------------------------------


class TestVoiceSurface:
    def test_stream_ticket_carries_caller_number(
        self, client: Any, admin_session: dict[str, str], probe_agent: uuid.UUID
    ) -> None:
        from app.voice.tickets import tickets

        resp = client.post(
            "/api/v1/voice/stream-ticket",
            headers=admin_session,
            json={
                "agent_id": str(probe_agent),
                "language": "de",
                "caller_number": "+491705550033",
            },
        )
        assert resp.status_code == 200, resp.text
        ticket_value = resp.json()["ticket"]
        stored = tickets._items.get(ticket_value)
        assert stored is not None, "ticket not in the store"
        assert stored.caller_number == "+491705550033"
        # consume it so the store does not leak into other tests
        tickets.consume(ticket_value)

    @pytest.mark.asyncio
    async def test_prepare_voice_session_passes_caller_into_config(
        self, db_session: AsyncSession, probe_agent: uuid.UUID
    ) -> None:
        from app.models.provider import ProviderConfig, ProviderKindEnum
        from app.voice.runtime import prepare_voice_session
        from app.voice.tickets import tickets

        # the voice runtime requires a configured STT provider — seed one
        # for this tenant and remove it afterwards
        stt_name = f"caller-prov-stt-{uuid.uuid4().hex[:6]}"
        db_session.add(
            ProviderConfig(
                tenant_id=await self._tenant(db_session),
                provider_type="faster_whisper",
                kind=ProviderKindEnum.STT,
                display_name=stt_name,
                base_url=None,
                is_local=True,
                default_model="whisper",
                extra={"model_size": "small"},
            )
        )
        await db_session.commit()
        try:
            ticket = tickets.issue(
                user_id=uuid.uuid4(),
                tenant_id=(await self._tenant(db_session)),
                permissions=frozenset(),
                agent_id=probe_agent,
                caller_number="+491705550044",
            )
            prepared = await prepare_voice_session(db_session, ticket, require_tts=False)
            assert prepared.session.config.caller_number == "+491705550044"
            tickets.consume(ticket.ticket)
        finally:
            from sqlalchemy import delete

            await db_session.execute(
                delete(ProviderConfig).where(ProviderConfig.display_name == stt_name)
            )
            await db_session.commit()

    @staticmethod
    async def _tenant(db_session: AsyncSession) -> uuid.UUID:
        from app.models.tenant import Tenant

        row = (await db_session.execute(select(Tenant).limit(1))).scalars().first()
        assert row is not None
        return row.id


# --------------------------------------------------------------------------------------
# Simulations (verified customer record)
# --------------------------------------------------------------------------------------


class TestSimulationSurface:
    @pytest.mark.asyncio
    async def test_text_simulation_uses_verified_contact_phone(
        self,
        db_session: AsyncSession,
        probe_agent: uuid.UUID,
        tenant: uuid.UUID,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The simulation's caller line comes from the VERIFIED contact
        record bound by contact_id — nothing else."""
        import app.services.call_service as call_service
        from app.models.agent import Agent
        from app.models.call import Call
        from app.models.contact import Contact
        from sqlalchemy import delete

        from tests.test_studio_runtime import _CapturingRouter

        agent = (
            await db_session.execute(select(Agent).where(Agent.id == probe_agent))
        ).scalar_one()
        from app.models.tenant import Tenant

        tenant_row = (
            await db_session.execute(select(Tenant).limit(1))
        ).scalars().first()
        assert tenant_row is not None
        contact = Contact(
            tenant_id=tenant,
            first_name="Caller",
            last_name="Provenance",
            phone="+491705550055",
        )
        db_session.add(contact)
        await db_session.commit()

        import app.api.v1.agents as agents_module

        captured: dict[str, Any] = {}
        real = agents_module._session_config

        def spy(*args: Any, **kwargs: Any) -> Any:
            captured.update(kwargs)
            return real(*args, **kwargs)

        monkeypatch.setattr(agents_module, "_session_config", spy)

        sink: list[Any] = []
        fake_router = _CapturingRouter("Alles klar.", sink)

        async def _fake_build(*_a: Any, **_k: Any) -> Any:
            from types import SimpleNamespace

            return SimpleNamespace(router=fake_router, failures=[])

        monkeypatch.setattr(call_service, "build_router_for_tenant", _fake_build)

        result = None
        try:
            result = await call_service.run_text_simulation(
                db_session,
                tenant=tenant_row,
                agent=agent,
                script=["Hallo"],
                contact_id=contact.id,
                label="caller-provenance",
            )
            assert captured.get("caller_number") == "+491705550055", captured
        finally:
            if result is not None:
                await db_session.execute(delete(Call).where(Call.id == result.call_id))
                await db_session.commit()
            await db_session.execute(delete(Contact).where(Contact.id == contact.id))
            await db_session.commit()

    @pytest.mark.asyncio
    async def test_text_simulation_without_contact_has_no_caller(
        self,
        db_session: AsyncSession,
        probe_agent: uuid.UUID,
        tenant: uuid.UUID,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        import app.services.call_service as call_service
        from app.models.agent import Agent
        from app.models.call import Call
        from sqlalchemy import delete

        from tests.test_studio_runtime import _CapturingRouter

        agent = (
            await db_session.execute(select(Agent).where(Agent.id == probe_agent))
        ).scalar_one()

        import app.api.v1.agents as agents_module

        captured: dict[str, Any] = {}
        real = agents_module._session_config

        def spy(*args: Any, **kwargs: Any) -> Any:
            captured.update(kwargs)
            return real(*args, **kwargs)

        monkeypatch.setattr(agents_module, "_session_config", spy)

        sink: list[Any] = []
        fake_router = _CapturingRouter("Alles klar.", sink)

        async def _fake_build(*_a: Any, **_k: Any) -> Any:
            from types import SimpleNamespace

            return SimpleNamespace(router=fake_router, failures=[])

        monkeypatch.setattr(call_service, "build_router_for_tenant", _fake_build)

        from app.models.tenant import Tenant

        tenant_row = (
            await db_session.execute(select(Tenant).limit(1))
        ).scalars().first()
        assert tenant_row is not None
        result = None
        try:
            result = await call_service.run_text_simulation(
                db_session,
                tenant=tenant_row,
                agent=agent,
                script=["Hallo"],
                label="caller-provenance-none",
            )
            assert captured.get("caller_number") is None, (
                f"no verified contact → no caller line, got {captured}"
            )
        finally:
            if result is not None:
                await db_session.execute(delete(Call).where(Call.id == result.call_id))
                await db_session.commit()


# --------------------------------------------------------------------------------------
# Evaluation — no call record → None by policy
# --------------------------------------------------------------------------------------


class TestEvaluationSurface:
    def test_evaluation_run_never_fabricates_a_caller_line(
        self,
        client: Any,
        admin_session: dict[str, str],
        probe_agent: uuid.UUID,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The batch evaluation builds its session WITHOUT a caller_number —
        an eval has no call record, so the field must stay None instead of
        being invented."""
        import app.api.v1.agents as agents_module

        captured: list[Any] = []
        real = agents_module._session_config

        def spy(*args: Any, **kwargs: Any) -> Any:
            config = real(*args, **kwargs)
            captured.append(config)
            return config

        monkeypatch.setattr(agents_module, "_session_config", spy)

        resp = client.post(
            "/api/v1/evaluations/runs",
            headers=admin_session,
            json={"agent_id": str(probe_agent), "max_cases": 1},
        )
        # the run may fail on a model-less box — what matters is that any
        # session it built carries NO fabricated caller line
        assert resp.status_code in (200, 201, 400, 422, 500), resp.text
        assert captured, "evaluation never built a session — test cannot prove anything"
        for config in captured:
            assert config.caller_number is None, (
                f"evaluation fabricated a caller line: {config.caller_number}"
            )
