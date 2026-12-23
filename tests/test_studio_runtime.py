"""V2 §6 — Agent Studio: configuration must reach the REAL runtime.

The owner edits fields in the Studio; these tests prove the runtime consumes
them (or refuses a disabled agent) — never merely saves them:

* deleting an agent refuses playground, voice ticket and detail reads;
* a published version's detail endpoint returns the stored configuration the
  draft-vs-published comparison needs;
* the text-mode call simulation builds its session with the SAME inputs the
  voice path uses — business facts, approved examples, model selection —
  verified by capturing the system prompt and request the model would see;
* Chat & Listen language/voice overrides ride the ticket only and never
  silently overwrite the saved agent.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from app.models.agent import Agent, AgentExample
from app.services import call_service
from sqlalchemy import delete as _delete
from sqlalchemy import select


class _CapturingLLM:
    """Fake LLM that records the exact request the session would send."""

    def __init__(self, text: str, sink: list[Any]) -> None:
        self._text = text
        self._sink = sink

    def info(self) -> Any:
        return SimpleNamespace(
            name="capture-fake", description="unit test fake", default_model="capture-fake"
        )

    async def stream(self, request: Any) -> Any:
        from provider_sdk import FinishReason, LLMChunk

        self._sink.append(request)
        yield LLMChunk(text=self._text)
        yield LLMChunk(finish_reason=FinishReason.STOP)


class _CapturingRouter:
    def __init__(self, text: str, sink: list[Any]) -> None:
        self._text = text
        self.sink = sink

    async def execute(self, _kind: Any, fn: Any, **_kwargs: Any) -> Any:
        value = await fn(_CapturingLLM(self._text, self.sink))
        return SimpleNamespace(value=value, provider="capture-fake")


@pytest.mark.asyncio
async def test_deleted_agent_refused_by_playground_voice_and_reads(
    client: Any, admin_session: dict[str, str]
) -> None:
    created = client.post(
        "/api/v1/agents",
        headers=admin_session,
        json={
            "name": f"Disable Check {uuid.uuid4().hex[:6]}",
            "template": "customer_support",
            "default_language": "de",
            "supported_languages": ["de"],
        },
    )
    assert created.status_code == 201, created.text
    agent_id = created.json()["id"]

    # delete = soft-delete (the platform's disable path)
    deleted = client.delete(f"/api/v1/agents/{agent_id}", headers=admin_session)
    assert deleted.status_code == 204, deleted.text

    # every runtime entry point now refuses it
    test_resp = client.post(
        f"/api/v1/agents/{agent_id}/test",
        headers=admin_session,
        json={"message": "Hallo", "allow_simulated": True},
    )
    assert test_resp.status_code == 404, test_resp.text

    ticket = client.post(
        "/api/v1/voice/stream-ticket",
        headers=admin_session,
        json={"agent_id": agent_id, "language": "de"},
    )
    assert ticket.status_code == 404, ticket.text

    detail = client.get(f"/api/v1/agents/{agent_id}", headers=admin_session)
    assert detail.status_code == 404, detail.text


@pytest.mark.asyncio
async def test_version_detail_returns_stored_config(
    client: Any, admin_session: dict[str, str]
) -> None:
    created = client.post(
        "/api/v1/agents",
        headers=admin_session,
        json={
            "name": f"Version Config {uuid.uuid4().hex[:6]}",
            "template": "customer_support",
            "default_language": "de",
            "supported_languages": ["de"],
            "greeting": "Guten Tag bei Studio!",
            "business_facts": {
                "services": [{"name": "Beratung", "price": "80", "currency": "EUR"}],
                "opening_hours": {"mon": "09:00-17:00"},
            },
        },
    )
    assert created.status_code == 201, created.text
    agent_id = created.json()["id"]

    published = client.post(
        f"/api/v1/agents/{agent_id}/publish",
        headers=admin_session,
        json={"label": "v1", "changelog": "first"},
    )
    assert published.status_code == 200, published.text
    version_id = published.json()["id"]

    detail = client.get(
        f"/api/v1/agents/{agent_id}/versions/{version_id}", headers=admin_session
    )
    assert detail.status_code == 200, detail.text
    body = detail.json()
    # the exact snapshot the comparison UI needs
    assert body["config"]["greeting"] == "Guten Tag bei Studio!"
    assert body["config"]["business_facts"]["services"][0]["price"] == "80"
    assert body["prompt_hash"] == published.json()["prompt_hash"]
    assert body["version_number"] == 1

    # unknown version → 404, scoped to this agent
    missing = client.get(
        f"/api/v1/agents/{agent_id}/versions/{uuid.uuid4()}",
        headers=admin_session,
    )
    assert missing.status_code == 404, missing.text


@pytest.mark.asyncio
async def test_simulation_session_receives_facts_examples_and_model(
    db_session: Any, monkeypatch: pytest.MonkeyPatch, agent_id: str
) -> None:
    """The text simulation must build its session exactly like the voice path."""
    from app.models.tenant import Tenant

    tenant = (await db_session.execute(select(Tenant).limit(1))).scalars().first()
    assert tenant is not None
    agent = (
        await db_session.execute(
            select(Agent).where(
                Agent.id == uuid.UUID(str(agent_id)), Agent.deleted_at.is_(None)
            )
        )
    ).scalars().first()
    assert agent is not None

    # owner-maintained inputs the runtime must consume
    original = {
        "business_facts": dict(agent.business_facts or {}),
        "llm_model_key": agent.llm_model_key,
        "greeting": agent.greeting,
    }
    example_row: AgentExample | None = None
    try:
        agent.business_facts = {
            "services": [{"name": "Beratung", "price": "80", "currency": "EUR"}],
            "opening_hours": {"mon": "09:00-17:00"},
        }
        agent.llm_model_key = "llama-test-model"
        agent.greeting = "Willkommen bei Testfirma!"
        example_row = AgentExample(
            tenant_id=agent.tenant_id,
            agent_id=agent.id,
            language="de",
            customer_says="Was kostet die Beratung?",
            assistant_should_say="Unsere Beratung kostet 80 EUR.",
            status="approved",
            origin="manual",
            action_hint="",
            why="owner correction",
        )
        db_session.add(example_row)
        await db_session.commit()

        sink: list[Any] = []
        fake_router = _CapturingRouter("Ich grüße Sie.", sink)

        async def _fake_build(*_a: Any, **_k: Any) -> Any:
            return SimpleNamespace(router=fake_router, failures=[])

        monkeypatch.setattr(call_service, "build_router_for_tenant", _fake_build)

        result = await call_service.run_text_simulation(
            db_session,
            tenant=tenant,
            agent=agent,
            script=["Hallo"],
            label="studio-runtime-test",
        )
        assert result.turns >= 1

        assert sink, "the fake model was never called"
        request = sink[0]
        system_text = " ".join(
            str(getattr(m, "content", "") or "")
            for m in request.messages
            # role may be a ChatRole enum — match on its value/name safely
            if "system" in str(getattr(m, "role", "")).lower()
        )
        # business facts reached the prompt
        assert "80" in system_text and "Beratung" in system_text
        # approved examples reached the prompt
        assert "Unsere Beratung kostet 80 EUR." in system_text
        # greeting reached the session (spoken as the opening turn, not the prompt)
        assert "Willkommen bei Testfirma!" in result.transcript_text
        # model selection reached the request
        assert request.model == "llama-test-model"

        # remove ONLY the call row this test created (agent_id is shared)
        from app.models.call import Call

        await db_session.execute(_delete(Call).where(Call.id == result.call_id))
        await db_session.commit()
    finally:
        # the agent row is a shared session-scoped fixture — restore it
        agent.business_facts = original["business_facts"]
        agent.llm_model_key = original["llm_model_key"]
        agent.greeting = original["greeting"]
        if example_row is not None:
            await db_session.delete(example_row)
        await db_session.commit()


@pytest.mark.asyncio
async def test_stream_ticket_language_override_is_not_saved(
    client: Any, admin_session: dict[str, str]
) -> None:
    created = client.post(
        "/api/v1/agents",
        headers=admin_session,
        json={
            "name": f"Listen Override {uuid.uuid4().hex[:6]}",
            "template": "customer_support",
            "default_language": "de",
            "supported_languages": ["de", "en"],
        },
    )
    assert created.status_code == 201, created.text
    agent_id = created.json()["id"]
    assert created.json()["default_language"] == "de"

    ticket = client.post(
        "/api/v1/voice/stream-ticket",
        headers=admin_session,
        json={"agent_id": agent_id, "language": "en", "voice_id": "en_US-ryan-high"},
    )
    assert ticket.status_code == 200, ticket.text
    assert ticket.json()["ticket"]

    # the override rode the ticket; the saved agent is untouched
    after = client.get(f"/api/v1/agents/{agent_id}", headers=admin_session)
    assert after.status_code == 200
    assert after.json()["default_language"] == "de"
    assert after.json()["supported_languages"] == ["de", "en"]
