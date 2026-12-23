"""V2 §7 — adaptive customer simulations.

Sequential inference through the SAME local router (never two resident
models), customer prompt carries only the caller's own scenario (no grading
answers or agent facts), hard turn/deadline bounds, and a saved
EvaluationRun per conversation — labelled simulated, never as real testing.
"""

from __future__ import annotations

import asyncio
import uuid
from collections import deque
from types import SimpleNamespace
from typing import Any

import pytest
from app.models.eval import EvaluationResult, EvaluationRun
from sqlalchemy import delete as _delete
from sqlalchemy import select


class _ScriptedProvider:
    """Records every request so tests can inspect customer prompts."""

    def __init__(self, lines: list[str], sleep: float = 0.0) -> None:
        self.lines = deque(lines)
        self.sleep = sleep
        self.requests: list[Any] = []

    async def stream(self, request: Any) -> Any:
        self.requests.append(request)
        if self.sleep:
            await asyncio.sleep(self.sleep)
        text = self.lines.popleft() if self.lines else "[END]"
        yield SimpleNamespace(
            text=text, tool_call_delta=None, usage=None, finish_reason="stop"
        )

    def info(self) -> Any:
        return SimpleNamespace(
            name="scripted-customer",
            description="simulated scripted test model",
            supports_json_mode=True,
        )


class _ScriptedRouter:
    def __init__(self, lines: list[str], sleep: float = 0.0) -> None:
        self.provider = _ScriptedProvider(lines, sleep=sleep)
        self.failures: list[Any] = []
        self.failures_used = 0

    async def execute(
        self, kind: Any, fn: Any, *, tenant_id: str = "", call_id: str = ""
    ) -> Any:
        value = await fn(self.provider)
        return SimpleNamespace(
            value=value, usage=None, retries=0, provider="scripted", model="scripted-test"
        )


async def _wipe_runs(db) -> None:
    rows = (
        (
            await db.execute(
                select(EvaluationRun).where(
                    EvaluationRun.environment["mode"].as_string() == "adaptive"
                )
            )
        )
        .scalars()
        .all()
    )
    ids = [r.id for r in rows]
    if ids:
        await db.execute(
            _delete(EvaluationResult).where(EvaluationResult.run_id.in_(ids))
        )
        await db.execute(_delete(EvaluationRun).where(EvaluationRun.id.in_(ids)))
    await db.commit()


@pytest.fixture(autouse=True)
async def _isolate(db_session):
    yield
    await _wipe_runs(db_session)


def _patch_router(monkeypatch: pytest.MonkeyPatch, router: _ScriptedRouter) -> None:
    from app.services import provider_manager

    async def _fake(db: Any, tenant_id: Any, *, include_scripted: bool = True) -> Any:
        return SimpleNamespace(
            router=router,
            source="local",
            provider="scripted",
            model="scripted-test",
            endpoint="http://localhost:8080/v1/chat/completions",
        )

    monkeypatch.setattr(provider_manager, "build_router_for_tenant", _fake)


def _payload(**overrides: Any) -> dict[str, Any]:
    body = {
        "scenario": "Ich habe zu lang meine Fringe und will einen Termin buchen.",
        "goal": "einen Damenhaarschnitt im Wochenende bekommen",
        "language": "de",
        "max_turns": 6,
        "deadline_seconds": 30,
        "tool_mode": "none",
    }
    body.update(overrides)
    return body


def _events(text: str) -> list[dict[str, Any]]:
    import json

    out = []
    for line in text.splitlines():
        if line.startswith("data: "):
            out.append(json.loads(line[6:]))
    return out


class TestAdaptiveRun:
    async def test_streams_turns_and_saves_the_run(
        self, client, tenant_id, agent_id, db_session, admin_session, monkeypatch
    ) -> None:
        # order: customer line, agent reply, customer ends the call
        router = _ScriptedRouter(
            [
                "Guten Tag, ich brauche einen Termin für einen Damenhaarschnitt.",
                "Hallo! Wann passt es Ihnen denn?",
                "[END]",
            ]
        )
        _patch_router(monkeypatch, router)

        with client.stream(
            "POST",
            "/api/v1/evaluations/adaptive",
            json=_payload(agent_id=str(agent_id)),
            headers=admin_session,
        ) as response:
            assert response.status_code == 200
            assert "text/event-stream" in response.headers["content-type"]
            body = response.read().decode()

        events = _events(body)
        errs = [e for e in events if e["type"] == "error"]
        assert not errs, errs
        kinds = [e["type"] for e in events]
        assert kinds[0] == "status"
        assert kinds[-1] == "done"
        done = events[-1]
        assert done["outcome"] == "completed"
        assert done["saved"] is True
        assert done["simulated"] is True
        turns = [e for e in events if e["type"] == "turn"]
        assert [t["role"] for t in turns] == ["customer", "agent"]
        assert "Damenhaarschnitt" in turns[0]["text"]

        # saved separately from the stream
        db_session.expire_all()
        run = (await db_session.execute(
            select(EvaluationRun).where(
                EvaluationRun.id == uuid.UUID(str(done["run_id"])),
                EvaluationRun.tenant_id == uuid.UUID(str(tenant_id)),
            )
        )).scalar_one()
        assert run.simulated is True
        assert run.status.value == "passed"
        assert run.environment["mode"] == "adaptive"
        assert run.environment["config_source"] == "draft"
        assert "sequential" in run.environment["note"]
        result = (await db_session.execute(
            select(EvaluationResult).where(EvaluationResult.run_id == run.id)
        )).scalar_one()
        assert [t["role"] for t in result.transcript] == ["customer", "agent"]

    async def test_customer_prompt_carries_no_agent_facts_or_answers(
        self, client, tenant_id, agent_id, db_session, admin_session, monkeypatch
    ) -> None:
        router = _ScriptedRouter(
            [
                "Was kostet bei euch ein Damenhaarschnitt ungefähr?",
                "Klingt gut, danke!",
                "[END]",
            ]
        )
        _patch_router(monkeypatch, router)

        with client.stream(
            "POST",
            "/api/v1/evaluations/adaptive",
            json=_payload(agent_id=str(agent_id), scenario="Ich frage nach dem Preis."),
            headers=admin_session,
        ) as response:
            assert response.status_code == 200
            body = response.read().decode()
        assert _events(body)[-1]["outcome"] == "completed"

        customer_systems = [
            m.content
            for req in router.provider.requests
            for m in req.messages
            if m.role == "system" and "You are a customer" in str(m.content)
        ]
        assert customer_systems, "the customer role must be prompted"
        for system in customer_systems:
            assert "Ich frage nach dem Preis." in system
            # the agent's business facts must never leak into the customer prompt
            assert "39" not in system, "agent facts leaked into the customer prompt"
            assert "Herrenschnitt" not in system
            assert "expected" not in system.lower()

    async def test_run_is_bounded_by_max_turns(
        self, client, tenant_id, agent_id, db_session, admin_session, monkeypatch
    ) -> None:
        # the customer never says [END] — the bound must stop the run
        router = _ScriptedRouter(
            [
                "Noch eine Frage: geht das auch am Samstag?",
                "Und wie lange dauert das?",
                "Und am Sonstag?",
                "Und am Montag?",
                "Und am Dienstag?",
            ]
        )
        _patch_router(monkeypatch, router)

        with client.stream(
            "POST",
            "/api/v1/evaluations/adaptive",
            json=_payload(agent_id=str(agent_id), max_turns=2),
            headers=admin_session,
        ) as response:
            body = response.read().decode()

        events = _events(body)
        done = events[-1]
        assert done["outcome"] == "completed"
        assert done["turns"] == 2
        turns = [e for e in events if e["type"] == "turn"]
        assert len(turns) == 4  # 2 customer + 2 agent lines, then the bound

        db_session.expire_all()
        run = (await db_session.execute(
            select(EvaluationRun).where(
                EvaluationRun.id == uuid.UUID(str(done["run_id"]))
            )
        )).scalar_one()
        assert run.environment["max_turns"] == 2

    async def test_deadline_saves_a_partial_run(
        self, client, tenant_id, agent_id, db_session, admin_session, monkeypatch
    ) -> None:
        # a slow model pushes past the hard deadline → partial transcript saved
        router = _ScriptedRouter(
            ["Das dauert aber lange bei euch.", "Hallo? Noch da?", "Ah, okay."],
            sleep=7.0,
        )
        _patch_router(monkeypatch, router)

        with client.stream(
            "POST",
            "/api/v1/evaluations/adaptive",
            json=_payload(
                agent_id=str(agent_id), deadline_seconds=5, max_turns=6
            ),
            headers=admin_session,
        ) as response:
            body = response.read().decode()

        events = _events(body)
        done = events[-1]
        assert done["outcome"] == "deadline"
        assert done["saved"] is True

        db_session.expire_all()
        run = (await db_session.execute(
            select(EvaluationRun).where(
                EvaluationRun.id == uuid.UUID(str(done["run_id"]))
            )
        )).scalar_one()
        assert run.status.value == "failed"
        assert run.environment["mode"] == "adaptive"
        # no fabricated completion: transcript holds only what really happened
        result = (await db_session.execute(
            select(EvaluationResult).where(EvaluationResult.run_id == run.id)
        )).scalar_one()
        assert result.transcript == []
