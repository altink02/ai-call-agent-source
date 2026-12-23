"""V2 6-C - Client Simulations: saved scenarios, bounded batches, side effects off.

Pinned behaviour:
* a saved scenario is inert data (create/list/delete only - never executes);
* runs default to tool_mode=none: no tool can execute, and cases that EXPECT
  tools are SKIPPED with an explicit reason instead of being scored as the
  model failing to choose a tool;
* tool_mode=real is an explicit owner choice, recorded in run.environment;
* the built-in regression corpus cannot be deleted;
* transcripts record both speakers (genuine agent turns come from the real
  AgentSession - with no model connected those turns are honestly empty, and
  this test never pretends otherwise).
"""

from __future__ import annotations

from typing import Any

import pytest
from app.models.eval import EvaluationCase, EvaluationResult
from sqlalchemy import select


@pytest.fixture(autouse=True)
async def _cleanup_cases(db_session: Any):
    """Remove scenarios this module creates - built-in corpus untouched."""
    yield
    created = (
        (
            await db_session.execute(
                select(EvaluationCase).where(EvaluationCase.key.like("sim-test-%"))
            )
        )
        .scalars()
        .all()
    )
    for case in created:
        results = (
            (
                await db_session.execute(
                    select(EvaluationResult).where(EvaluationResult.case_key == case.key)
                )
            )
            .scalars()
            .all()
        )
        for result in results:
            await db_session.delete(result)
        await db_session.delete(case)
    await db_session.commit()


async def test_saved_scenario_is_inert_until_run(
    client: Any, admin_session: dict[str, str]
) -> None:
    created = client.post(
        "/api/v1/evaluations/cases",
        headers=admin_session,
        json={
            "title": "Sim test booking flow",
            "key": "sim-test-booking",
            "language": "en",
            "script": ["I want an appointment", "Tomorrow morning please"],
            "expectations": {"max_turns": 6},
            "tags": ["booking"],
        },
    )
    assert created.status_code == 201, created.text
    case = created.json()
    assert case["key"] == "sim-test-booking"
    assert len(case["script"]) == 2

    deleted = client.delete(
        f"/api/v1/evaluations/cases/{case['id']}", headers=admin_session
    )
    assert deleted.status_code == 200, deleted.text


async def test_scenario_validation_bounds(client: Any, admin_session: dict[str, str]) -> None:
    bad_expect = client.post(
        "/api/v1/evaluations/cases",
        headers=admin_session,
        json={
            "title": "Bad expectations",
            "script": ["hello"],
            "expectations": {"must_reach_the_moon": True},
        },
    )
    assert bad_expect.status_code == 400, bad_expect.text

    too_long = client.post(
        "/api/v1/evaluations/cases",
        headers=admin_session,
        json={"title": "Long", "script": [f"turn {i}" for i in range(51)]},
    )
    # pydantic's max_length=50 answers 422; the stripped-empty check below is
    # our own 400. Either way the save must be refused.
    assert too_long.status_code in (400, 422), too_long.text

    empty = client.post(
        "/api/v1/evaluations/cases",
        headers=admin_session,
        json={"title": "Empty", "script": ["   "]},
    )
    assert empty.status_code == 400, empty.text


async def test_builtin_corpus_is_protected_from_deletion(
    client: Any, admin_session: dict[str, str]
) -> None:
    ensured = client.post("/api/v1/evaluations/suites/ensure", headers=admin_session)
    assert ensured.status_code == 200, ensured.text
    suite_id = ensured.json()["id"]
    cases = client.get(
        f"/api/v1/evaluations/suites/{suite_id}/cases",
        params={"limit": 5},
        headers=admin_session,
    )
    assert cases.status_code == 200, cases.text
    items = cases.json().get("items") or cases.json().get("results") or []
    assert items, "the built-in corpus must be present"
    response = client.delete(
        f"/api/v1/evaluations/cases/{items[0]['id']}", headers=admin_session
    )
    assert response.status_code == 409, response.text
    assert "built-in" in response.json()["error"]["message"]


async def test_run_defaults_to_no_tools_and_skips_tool_expectations(
    client: Any, admin_session: dict[str, str], agent_id: str
) -> None:
    created = client.post(
        "/api/v1/evaluations/cases",
        headers=admin_session,
        json={
            "title": "Sim test tool expectation",
            "key": "sim-test-tools-expect",
            "language": "en",
            "script": ["Please book me a slot"],
            "expectations": {"expected_tools": ["book_appointment"]},
        },
    )
    assert created.status_code == 201, created.text

    run = client.post(
        "/api/v1/evaluations/runs",
        headers=admin_session,
        json={"agent_id": agent_id, "languages": ["en"], "max_cases": 30},
    )
    assert run.status_code in (200, 201), run.text
    body = run.json()
    assert body["environment"].get("tool_mode") == "none", "side effects OFF is the default"

    detail = client.get(f"/api/v1/evaluations/runs/{body['id']}", headers=admin_session)
    assert detail.status_code == 200, detail.text
    results = detail.json().get("results", [])
    target = [r for r in results if r["case_key"] == "sim-test-tools-expect"]
    assert target, "the custom scenario must be part of the scoped run"
    result = target[0]
    assert result["status"] == "skipped", result
    reason = str(result.get("skip_reason") or "") + str(result.get("failure_reason") or "")
    assert "tool_mode=real" in reason
    assert "Not a model failure" in reason


async def test_run_with_real_tools_is_explicit_and_recorded(
    client: Any, admin_session: dict[str, str], agent_id: str
) -> None:
    created = client.post(
        "/api/v1/evaluations/cases",
        headers=admin_session,
        json={
            "title": "Sim test real tools",
            "key": "sim-test-tools-real",
            "language": "en",
            "script": ["Book me a slot please"],
            "expectations": {"expected_tools": ["book_appointment"]},
        },
    )
    assert created.status_code == 201, created.text

    run = client.post(
        "/api/v1/evaluations/runs",
        headers=admin_session,
        json={
            "agent_id": agent_id,
            "languages": ["en"],
            "max_cases": 30,
            "tool_mode": "real",
        },
    )
    assert run.status_code in (200, 201), run.text
    body = run.json()
    assert body["environment"].get("tool_mode") == "real"

    detail = client.get(f"/api/v1/evaluations/runs/{body['id']}", headers=admin_session)
    results = detail.json().get("results", [])
    target = [r for r in results if r["case_key"] == "sim-test-tools-real"]
    assert target, "custom scenario must run"
    # With tool execution enabled the case is NOT skipped: whatever the model
    # (or the absent model) did, the tool layer was actually evaluated.
    assert target[0]["status"] != "skipped", target[0]


async def test_transcript_records_both_speakers(
    client: Any, admin_session: dict[str, str], agent_id: str
) -> None:
    created = client.post(
        "/api/v1/evaluations/cases",
        headers=admin_session,
        json={
            "title": "Sim test transcript",
            "key": "sim-test-transcript",
            "language": "en",
            "script": ["First customer turn", "Second customer turn"],
        },
    )
    assert created.status_code == 201, created.text

    run = client.post(
        "/api/v1/evaluations/runs",
        headers=admin_session,
        json={"agent_id": agent_id, "languages": ["en"], "max_cases": 30},
    )
    assert run.status_code in (200, 201), run.text
    detail = client.get(
        f"/api/v1/evaluations/runs/{run.json()['id']}", headers=admin_session
    )
    results = detail.json().get("results", [])
    target = [r for r in results if r["case_key"] == "sim-test-transcript"]
    assert target, "scenario must have executed"
    transcript = target[0].get("transcript") or []
    speakers = [t.get("speaker") for t in transcript]
    assert "caller" in speakers, transcript
    # Agent turns come from the real AgentSession; with no model connected the
    # text may be empty, but the turn must exist and never be invented here.
    if target[0]["status"] != "error":
        assert "agent" in speakers, transcript
