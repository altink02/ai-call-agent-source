"""V2 §5 — Reports: one filterable aggregation endpoint, computed from real rows.

Runs against the **isolated second tenant** so the numbers are exact: the shared
first-tenant database accumulates rows from every other suite, which would make
count assertions here flaky for reasons that have nothing to do with reports.

Pinned behaviour:
* empty ranges answer honestly (null rates, zero counts, empty lists) — never
  invented or demo numbers;
* counts come from the stored rows inside the window and respect both filters
  (date range and agent);
* simulated evaluation runs are reported in their own section and never leak
  into the conversation metrics;
* inverted date ranges are a 400, unauthenticated access a 401.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from app.models.agent import Agent, AgentStatus
from app.models.audit import AuditLog
from app.models.call import Call, CallDirection, CallState, ToolInvocation
from app.models.contact import Appointment, AppointmentStatus, Contact
from app.models.eval import EvaluationRun, RunStatus
from sqlalchemy import delete as _delete


@pytest.fixture(autouse=True)
async def _isolate(db_session: Any, second_tenant: dict[str, Any]):
    yield
    tid = uuid.UUID(str(second_tenant["tenant_id"]))
    # Agent is deliberately NOT in this list: second_tenant_agent is a
    # session-scoped shared fixture (with agent_versions FKs); the locally
    # created second agent is deleted at the end of its own test.
    for model in (
        ToolInvocation,
        EvaluationRun,
        AuditLog,
        Appointment,
        Call,
        Contact,
    ):
        await db_session.execute(_delete(model).where(model.tenant_id == tid))
    await db_session.commit()


def _T(value: Any) -> uuid.UUID | None:
    if value in (None, "", "None"):
        return None
    return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))


async def _call(
    db: Any,
    tenant_id: uuid.UUID,
    *,
    agent_id: uuid.UUID | None = None,
    created_at: datetime | None = None,
    language: str = "de",
    success: bool | None = True,
    duration: int = 42,
) -> Call:
    row = Call(
        tenant_id=tenant_id,
        agent_id=agent_id,
        direction=CallDirection.INBOUND,
        state=CallState.COMPLETED,
        language=language,
        success=success,
        duration_seconds=duration,
        answered_at=datetime.now(UTC),
    )
    if created_at is not None:
        row.created_at = created_at
    db.add(row)
    await db.flush()
    await db.refresh(row)
    return row


def _url(**params: Any) -> str:
    query = "&".join(f"{key}={value}" for key, value in params.items() if value is not None)
    return f"/api/v1/reports/overview?{query}" if query else "/api/v1/reports/overview"


@pytest.mark.asyncio
async def test_overview_empty_is_honest(
    client: Any, second_tenant: dict[str, Any]
) -> None:
    resp = client.get(_url(), headers=second_tenant["headers"])
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["conversations"]["total"] == 0
    # no calls → no invented rate or duration
    assert body["conversations"]["answer_rate"] is None
    assert body["conversations"]["average_duration_seconds"] is None
    assert body["tools"]["success_rate"] is None
    assert body["tools"]["average_duration_ms"] is None
    assert body["agents"] == []
    assert body["appointments"] == {"total": 0, "by_status": {}}
    assert body["simulations"]["total"] == 0
    assert "never included in conversations" in body["simulations"]["note"]
    assert body["range"]["is_default"] is True


@pytest.mark.asyncio
async def test_overview_counts_stored_rows(
    client: Any,
    second_tenant: dict[str, Any],
    db_session: Any,
    second_tenant_agent: str,
) -> None:
    tenant_id = uuid.UUID(str(second_tenant["tenant_id"]))
    agent_uuid = uuid.UUID(str(second_tenant_agent))

    await _call(db_session, tenant_id, agent_id=agent_uuid, language="de", duration=30)
    await _call(db_session, tenant_id, agent_id=agent_uuid, language="en", success=False, duration=60)
    db_session.add(
        ToolInvocation(
            tenant_id=tenant_id,
            agent_id=agent_uuid,
            tool_name="book_appointment",
            arguments={},
            status="success",
            duration_ms=12.5,
        )
    )
    db_session.add(
        ToolInvocation(
            tenant_id=tenant_id,
            agent_id=agent_uuid,
            tool_name="book_appointment",
            arguments={},
            status="error",
            duration_ms=3.0,
            error="boom",
        )
    )
    contact = Contact(tenant_id=tenant_id, first_name="R", last_name="P", phone="+4915200011122")
    db_session.add(contact)
    await db_session.flush()
    db_session.add(
        Appointment(
            tenant_id=tenant_id,
            contact_id=contact.id,
            start_at=datetime.now(UTC) + timedelta(days=2),
            end_at=datetime.now(UTC) + timedelta(days=2, minutes=30),
            duration_minutes=30,
            status=AppointmentStatus.SCHEDULED,
            notes="reports-test",
        )
    )
    db_session.add(
        EvaluationRun(
            tenant_id=tenant_id,
            agent_id=agent_uuid,
            status=RunStatus.PASSED,
            simulated=True,
            total_cases=3,
            passed=3,
        )
    )
    db_session.add(
        AuditLog(
            tenant_id=tenant_id,
            action="create",
            resource_type="knowledge_document",
            description="reports test",
        )
    )
    await db_session.commit()

    resp = client.get(_url(), headers=second_tenant["headers"])
    assert resp.status_code == 200, resp.text
    body = resp.json()

    conv = body["conversations"]
    assert conv["total"] == 2
    assert conv["answered"] == 2
    assert conv["successful"] == 1
    assert conv["failures"] == 1
    assert conv["answer_rate"] == 1.0
    assert conv["average_duration_seconds"] == 45.0
    assert body["languages"] == {"de": 1, "en": 1}

    tools = body["tools"]
    assert tools["total"] == 2
    assert tools["success"] == 1
    assert tools["failure"] == 1
    assert tools["success_rate"] == 0.5
    assert tools["by_name"]["book_appointment"]["count"] == 2

    assert body["appointments"]["total"] == 1
    assert body["appointments"]["by_status"]["scheduled"] == 1
    assert body["tickets"]["total"] == 0
    assert body["business_actions"]["by_resource"]["knowledge_document"] == 1

    perf = body["agents"]
    assert len(perf) == 1
    assert perf[0]["agent_id"] == str(agent_uuid)
    assert perf[0]["calls"] == 2
    assert perf[0]["success_rate"] == 0.5

    sims = body["simulations"]
    assert sims["total"] == 1
    assert sims["passed"] == 1
    # the simulated run is NOT part of the conversation numbers
    assert body["conversations"]["total"] == 2


@pytest.mark.asyncio
async def test_date_filter_excludes_rows_outside_window(
    client: Any, second_tenant: dict[str, Any], db_session: Any
) -> None:
    tenant_id = uuid.UUID(str(second_tenant["tenant_id"]))
    await _call(db_session, tenant_id, created_at=datetime.now(UTC) - timedelta(days=60))
    await _call(db_session, tenant_id, created_at=datetime.now(UTC))
    await db_session.commit()

    headers = second_tenant["headers"]
    default = client.get(_url(), headers=headers).json()
    assert default["conversations"]["total"] == 1, "60 days ago is outside the default window"

    wide = client.get(
        _url(
            date_from=(datetime.now(UTC) - timedelta(days=90)).date().isoformat(),
            date_to=datetime.now(UTC).date().isoformat(),
        ),
        headers=headers,
    ).json()
    assert wide["conversations"]["total"] == 2

    only_old = client.get(
        _url(
            date_from=(datetime.now(UTC) - timedelta(days=61)).date().isoformat(),
            date_to=(datetime.now(UTC) - timedelta(days=59)).date().isoformat(),
        ),
        headers=headers,
    ).json()
    assert only_old["conversations"]["total"] == 1


@pytest.mark.asyncio
async def test_agent_filter_applies_to_calls_and_tools(
    client: Any,
    second_tenant: dict[str, Any],
    db_session: Any,
    second_tenant_agent: str,
) -> None:
    tenant_id = uuid.UUID(str(second_tenant["tenant_id"]))
    agent_uuid = uuid.UUID(str(second_tenant_agent))
    other_agent = Agent(
        tenant_id=tenant_id,
        name="Reports Other",
        status=AgentStatus.PUBLISHED,
    )
    db_session.add(other_agent)
    await db_session.flush()

    await _call(db_session, tenant_id, agent_id=agent_uuid)
    await _call(db_session, tenant_id, agent_id=other_agent.id)
    db_session.add(
        ToolInvocation(
            tenant_id=tenant_id,
            agent_id=agent_uuid,
            tool_name="list_available_slots",
            arguments={},
            status="success",
            duration_ms=5.0,
        )
    )
    db_session.add(
        ToolInvocation(
            tenant_id=tenant_id,
            agent_id=other_agent.id,
            tool_name="list_available_slots",
            arguments={},
            status="success",
            duration_ms=7.0,
        )
    )
    await db_session.commit()

    try:
        body = client.get(_url(agent_id=agent_uuid), headers=second_tenant["headers"]).json()
        assert body["conversations"]["total"] == 1
        assert body["tools"]["total"] == 1
        assert len(body["agents"]) == 1
        assert body["agents"][0]["agent_id"] == str(agent_uuid)
        assert body["range"]["agent_id"] == str(agent_uuid)
    finally:
        await db_session.execute(_delete(Agent).where(Agent.id == other_agent.id))
        await db_session.commit()


@pytest.mark.asyncio
async def test_inverted_date_range_is_a_400(
    client: Any, second_tenant: dict[str, Any]
) -> None:
    resp = client.get(
        _url(date_from="2026-12-10", date_to="2026-12-01"),
        headers=second_tenant["headers"],
    )
    assert resp.status_code == 400, resp.text


@pytest.mark.asyncio
async def test_requires_authentication(client: Any) -> None:
    resp = client.get(_url())
    assert resp.status_code == 401
