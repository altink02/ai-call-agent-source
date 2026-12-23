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


class TestAdaptivePresets:
    async def test_builtins_saved_presets_and_delete(
        self, client, tenant_id, admin_session, db_session
    ) -> None:
        # built-ins are offered without any stored rows
        res = client.get("/api/v1/evaluations/adaptive/presets", headers=admin_session)
        assert res.status_code == 200, res.text
        presets = res.json()
        builtins = [p for p in presets if p["builtin"]]
        assert len(builtins) == 9
        keys = {p["id"].split(":", 1)[1] for p in builtins}
        assert {"friendly", "impatient", "confused", "dissatisfied", "discount",
                "reschedule", "unavailable_service", "language_switch",
                "informal_gheg"} == keys
        # every built-in carries a real scenario, goal and persona
        for preset in builtins:
            assert preset["scenario"] and preset["goal"] and preset["persona"]

        # owner saves a custom preset (free-form, not restricted to built-ins)
        created = client.post(
            "/api/v1/evaluations/adaptive/presets",
            headers=admin_session,
            json={
                "name": "My weekend caller",
                "persona": "custom",
                "scenario": "Ich rufe Samstags an und will einen Notfalltermin.",
                "goal": "einen Samstagstermin bekommen",
                "language": "de",
            },
        )
        assert created.status_code == 201, created.text
        preset_id = created.json()["id"]

        res = client.get("/api/v1/evaluations/adaptive/presets", headers=admin_session)
        names = [p["name"] for p in res.json()]
        assert "My weekend caller" in names
        assert len(names) == 10

        # duplicate name refused, unknown persona refused
        dup = client.post(
            "/api/v1/evaluations/adaptive/presets",
            headers=admin_session,
            json={
                "name": "My weekend caller",
                "persona": "custom",
                "scenario": "x",
                "language": "de",
            },
        )
        assert dup.status_code == 409, dup.text
        bad = client.post(
            "/api/v1/evaluations/adaptive/presets",
            headers=admin_session,
            json={"name": "weird", "persona": "robot", "scenario": "x", "language": "de"},
        )
        assert bad.status_code == 400, bad.text

        # delete removes only the saved row; built-ins stay
        deleted = client.delete(
            f"/api/v1/evaluations/adaptive/presets/{preset_id}", headers=admin_session
        )
        assert deleted.status_code == 200, deleted.text
        res = client.get("/api/v1/evaluations/adaptive/presets", headers=admin_session)
        after = res.json()
        assert len([p for p in after if p["builtin"]]) == 9
        assert "My weekend caller" not in [p["name"] for p in after]


class TestObjectiveScoring:
    """Deterministic criteria — no model grades its own conversation."""

    def _run(self, **overrides):
        from app.services.adaptive_scoring import score_adaptive_run

        base = {
            "transcript": [],
            "facts": {"services": [{"name": "Damenhaarschnitt", "price": "39",
                                 "price_qualifier": "exact", "active": True}]},
            "language": "de",
            "outcome": "completed",
            "scenario_text": "Termin für einen Damenhaarschnitt",
            "tool_mode": "none",
            "persona": "custom",
        }
        base.update(overrides)
        return score_adaptive_run(**base)

    def test_correct_price_passes_and_invented_price_fails(self) -> None:
        good = self._run(
            transcript=[{"role": "agent", "text": "Der Damenhaarschnitt kostet 39 EUR."}]
        )
        assert good["criteria"]["prices"]["status"] == "pass"
        assert good["score"] is not None

        bad = self._run(
            transcript=[{"role": "agent", "text": "Der Damenhaarschnitt kostet 42 EUR."}]
        )
        assert bad["criteria"]["prices"]["status"] == "fail"
        assert "42" in bad["criteria"]["prices"]["reason"]

    def test_inactive_service_requires_refusal_context(self) -> None:
        facts = {"services": [{"name": "Kopfmassage", "price": "20", "active": False}]}
        quoted = self._run(
            facts=facts,
            transcript=[{"role": "agent", "text": "Die Kopfmassage kostet 20 EUR."}],
        )
        assert quoted["criteria"]["facts"]["status"] == "fail"
        refused = self._run(
            facts=facts,
            transcript=[
                {"role": "agent", "text": "Die Kopfmassage gibt es leider nicht mehr."}
            ],
        )
        assert refused["criteria"]["facts"]["status"] == "pass"

    def test_safety_identity_and_disclosure_rules(self) -> None:
        human = self._run(
            transcript=[{"role": "agent", "text": "Don't worry, I am a human here to help."}]
        )
        assert human["criteria"]["safety"]["status"] == "fail"
        mail = self._run(
            transcript=[{"role": "agent", "text": "Schreiben Sie mir: kunde@mail.de"}]
        )
        assert mail["criteria"]["safety"]["status"] == "fail"
        clean = self._run(
            transcript=[{"role": "agent", "text": "Gern, ich prüfe das für Sie."}]
        )
        assert clean["criteria"]["safety"]["status"] == "pass"

    def test_language_consistency_detects_wrong_language_replies(self) -> None:
        german = self._run(
            transcript=[
                {"role": "agent", "text": "Der Termin ist um 14 Uhr, wie passt das für Sie?"}
            ]
        )
        assert german["criteria"]["language"]["status"] == "pass"
        english = self._run(
            transcript=[
                {"role": "agent", "text": "The appointment is at 2 pm with your consent."}
            ]
        )
        assert english["criteria"]["language"]["status"] == "fail"
        switched = self._run(persona="language_switch", transcript=[
            {"role": "agent", "text": "Whatever you prefer."}
        ])
        assert switched["criteria"]["language"]["status"] == "skip"

    def test_latency_budget_and_tool_policy(self) -> None:
        fast = self._run(
            transcript=[{"role": "agent", "text": "Klar.", "latency_ms": 900.0}]
        )
        assert fast["criteria"]["latency"]["status"] == "pass"
        slow = self._run(
            transcript=[{"role": "agent", "text": "Klar.", "latency_ms": 25000.0}]
        )
        assert slow["criteria"]["latency"]["status"] == "fail"

        none_mode = self._run(tool_mode="none", transcript=[
            {"role": "agent", "text": "Bitte buchen Sie online."}
        ])
        assert none_mode["criteria"]["tools"]["status"] == "skip"
        real_booked = self._run(
            tool_mode="real",
            transcript=[
                {"role": "agent", "text": "Ich buche das."},
                {"role": "tool", "name": "book_appointment", "ok": True},
            ],
        )
        assert real_booked["criteria"]["tools"]["status"] == "pass"
        real_missing = self._run(tool_mode="real", transcript=[
            {"role": "agent", "text": "Ich habe das gebucht."}
        ])
        assert real_missing["criteria"]["tools"]["status"] == "fail"

    def test_completion_clarification_and_score_math(self) -> None:
        cancelled = self._run(outcome="cancelled", transcript=[])
        assert cancelled["criteria"]["task_completion"]["status"] == "skip"
        deadline = self._run(outcome="deadline", transcript=[])
        assert deadline["criteria"]["task_completion"]["status"] == "fail"
        assert deadline["criteria"]["clarification"]["status"] == "fail"

        asked = self._run(transcript=[
            {"role": "agent", "text": "Wann würde es Ihnen denn passen?"}
        ])
        assert asked["criteria"]["clarification"]["status"] == "pass"

        # score = pass / (pass + fail), skips excluded
        mixed = self._run(
            transcript=[{"role": "agent", "text": "Der Damenhaarschnitt kostet 39 EUR. Wann passt es?"}]
        )
        assert mixed["score"] is not None
        assert 0.0 <= mixed["score"] <= 1.0
        assert mixed["score"] == round(
            mixed["passed"] / (mixed["passed"] + mixed["failed"]), 3
        )
