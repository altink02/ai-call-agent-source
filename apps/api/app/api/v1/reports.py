"""Reports (V2 §5): one lightweight, filterable aggregation endpoint.

Every figure is computed from real rows for the requested window — nothing is
estimated, carried over, or filled with demo numbers. Simulated evaluation runs
are reported in their own section and never mixed into live activity, so a test
run can never masquerade as a real conversation.

Filters: ``date_from`` / ``date_to`` (inclusive calendar days, UTC) and
``agent_id`` (applies to calls and tool invocations — the two per-agent series).
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from fastapi import APIRouter, Query
from sqlalchemy import case, func, select

from app.api.deps import DbSession, TenantPrincipal
from app.core.errors import BadRequest, Forbidden
from app.models.agent import Agent
from app.models.audit import AuditLog
from app.models.call import Call, CallDirection, CallOutcomeEnum, ToolInvocation
from app.models.contact import Appointment, Callback, SupportTicket
from app.models.eval import EvaluationRun

router = APIRouter(prefix="/reports", tags=["reports"])

_DEFAULT_DAYS = 30


def _window(date_from: date | None, date_to: date | None) -> tuple[datetime, datetime]:
    """Inclusive calendar days in UTC; default = the last 30 days."""
    today = datetime.now(UTC).date()
    end_day = date_to or today
    start_day = date_from or (end_day - timedelta(days=_DEFAULT_DAYS - 1))
    if start_day > end_day:
        raise BadRequest("date_from must not be after date_to")
    start = datetime.combine(start_day, time.min, tzinfo=UTC)
    end = datetime.combine(end_day + timedelta(days=1), time.min, tzinfo=UTC)
    return start, end


def _status_counts(rows: list[tuple[Any, int]]) -> dict[str, int]:
    """Group counts by status name — enum members become their value, never
    ``RunStatus.PASSED``-style reprs."""
    out: dict[str, int] = {}
    for key, count in rows:
        if key is None:
            continue
        name = str(key.value) if hasattr(key, "value") else str(key)
        out[name] = out.get(name, 0) + int(count)
    return out


@router.get("/overview")
async def reports_overview(
    principal: TenantPrincipal,
    db: DbSession,
    date_from: date | None = Query(None, description="YYYY-MM-DD, inclusive"),
    date_to: date | None = Query(None, description="YYYY-MM-DD, inclusive"),
    agent_id: uuid.UUID | None = Query(None),
) -> dict[str, Any]:
    """Aggregated activity for the window: conversations and outcomes, business
    actions, appointments, tickets/callbacks, per-agent performance, languages,
    latency, tool success/failure and simulation results (kept separate)."""
    if not principal.can("analytics:read"):
        raise Forbidden("missing permission analytics:read")

    tenant_id = principal.tenant_id
    start, end = _window(date_from, date_to)
    created = lambda model: (  # noqa: E731 — one shared window predicate
        model.tenant_id == tenant_id,
        model.created_at >= start,
        model.created_at < end,
    )

    # -- conversations (calls) + outcomes + languages --------------------------------
    call_filters = list(created(Call))
    if agent_id is not None:
        call_filters.append(Call.agent_id == agent_id)

    call_total = (
        await db.execute(select(func.count()).select_from(Call).where(*call_filters))
    ).scalar_one()
    inbound = (
        await db.execute(
            select(func.count()).select_from(Call).where(*call_filters, Call.direction == CallDirection.INBOUND)
        )
    ).scalar_one()
    outbound = call_total - inbound
    answered = (
        await db.execute(
            select(func.count()).select_from(Call).where(*call_filters, Call.answered_at.is_not(None))
        )
    ).scalar_one()
    avg_duration = (
        await db.execute(
            select(func.avg(Call.duration_seconds)).where(
                *call_filters, Call.duration_seconds > 0
            )
        )
    ).scalar_one()
    successful = (
        await db.execute(
            select(func.count()).select_from(Call).where(*call_filters, Call.success.is_(True))
        )
    ).scalar_one()
    failures = (
        await db.execute(
            select(func.count()).select_from(Call).where(*call_filters, Call.success.is_(False))
        )
    ).scalar_one()
    transfers = (
        await db.execute(
            select(func.coalesce(func.sum(Call.transfer_count), 0)).where(*call_filters)
        )
    ).scalar_one()

    outcome_rows = (
        await db.execute(
            select(Call.outcome, func.count())
            .where(*call_filters, Call.outcome.is_not(None))
            .group_by(Call.outcome)
        )
    ).all()
    language_rows = (
        await db.execute(
            select(Call.language, func.count())
            .where(*call_filters, Call.language.is_not(None))
            .group_by(Call.language)
        )
    ).all()

    # -- appointments ----------------------------------------------------------------
    appointment_rows = (
        await db.execute(
            select(Appointment.status, func.count())
            .where(*created(Appointment))
            .group_by(Appointment.status)
        )
    ).all()
    appointments_by_status = _status_counts(
        [(row[0].value if hasattr(row[0], "value") else row[0], row[1]) for row in appointment_rows]
    )

    # -- tickets + callbacks ---------------------------------------------------------
    ticket_rows = (
        await db.execute(
            select(SupportTicket.status, func.count())
            .where(*created(SupportTicket))
            .group_by(SupportTicket.status)
        )
    ).all()
    callback_rows = (
        await db.execute(
            select(Callback.status, func.count()).where(*created(Callback)).group_by(Callback.status)
        )
    ).all()

    # -- tool success/failure + latency ----------------------------------------------
    tool_filters = list(created(ToolInvocation))
    if agent_id is not None:
        tool_filters.append(ToolInvocation.agent_id == agent_id)
    tool_total = (
        await db.execute(select(func.count()).select_from(ToolInvocation).where(*tool_filters))
    ).scalar_one()
    tool_success = (
        await db.execute(
            select(func.count())
            .select_from(ToolInvocation)
            .where(*tool_filters, ToolInvocation.status == "success")
        )
    ).scalar_one()
    tool_failure = (
        await db.execute(
            select(func.count())
            .select_from(ToolInvocation)
            .where(*tool_filters, ToolInvocation.status == "error")
        )
    ).scalar_one()
    tool_avg_ms = (
        await db.execute(
            select(func.avg(ToolInvocation.duration_ms)).where(*tool_filters)
        )
    ).scalar_one()
    tool_name_rows = (
        await db.execute(
            select(
                ToolInvocation.tool_name,
                func.count(),
                func.sum(case((ToolInvocation.status == "success", 1), else_=0)),
            )
            .where(*tool_filters)
            .group_by(ToolInvocation.tool_name)
            .order_by(func.count().desc())
        )
    ).all()
    tools_by_name = {
        str(name): {
            "count": int(count),
            "success": int(success or 0),
            "failure": int(count) - int(success or 0),
        }
        for name, count, success in tool_name_rows
    }

    # -- business actions (audit trail) ----------------------------------------------
    audit_rows = (
        await db.execute(
            select(AuditLog.resource_type, func.count())
            .where(*created(AuditLog))
            .group_by(AuditLog.resource_type)
            .order_by(func.count().desc())
        )
    ).all()
    business_actions = {str(kind): int(count) for kind, count in audit_rows}

    # -- per-agent performance --------------------------------------------------------
    perf_filters = [*created(Call), Call.agent_id.is_not(None)]
    if agent_id is not None:
        perf_filters.append(Call.agent_id == agent_id)
    agent_perf_rows = (
        await db.execute(
            select(
                Call.agent_id,
                func.count(),
                func.sum(case((Call.success.is_(True), 1), else_=0)),
                func.avg(Call.duration_seconds),
            )
            .where(*perf_filters)
            .group_by(Call.agent_id)
        )
    ).all()
    agent_ids = [row[0] for row in agent_perf_rows if row[0] is not None]
    agent_names: dict[str, str] = {}
    if agent_ids:
        name_rows = (
            await db.execute(select(Agent.id, Agent.name).where(Agent.id.in_(agent_ids)))
        ).all()
        agent_names = {str(row[0]): str(row[1]) for row in name_rows}
    agent_perf_rows = sorted(agent_perf_rows, key=lambda row: int(row[1] or 0), reverse=True)
    agents = [
        {
            "agent_id": str(agent_id_row),
            "name": agent_names.get(str(agent_id_row), "unknown agent"),
            "calls": int(count),
            "successful": int(success or 0),
            "success_rate": round(int(success or 0) / int(count), 4) if count else None,
            "average_duration_seconds": round(float(avg or 0), 1) if avg is not None else None,
        }
        for agent_id_row, count, success, avg in agent_perf_rows
    ]

    # -- simulations: real rows, but NEVER mixed into the live numbers ---------------
    sim_rows = (
        await db.execute(
            select(EvaluationRun.status, func.count())
            .where(
                EvaluationRun.tenant_id == tenant_id,
                EvaluationRun.created_at >= start,
                EvaluationRun.created_at < end,
            )
            .group_by(EvaluationRun.status)
        )
    ).all()
    simulations_by_status = _status_counts([(row[0], row[1]) for row in sim_rows])
    sim_total = sum(simulations_by_status.values())
    sim_passed = simulations_by_status.get("passed", 0)
    sim_failed = simulations_by_status.get("failed", 0) + simulations_by_status.get("error", 0)

    return {
        "range": {
            "from": start.isoformat(),
            "to": end.isoformat(),
            "agent_id": str(agent_id) if agent_id else None,
            "is_default": date_from is None and date_to is None,
        },
        "conversations": {
            "total": int(call_total),
            "inbound": int(inbound),
            "outbound": int(outbound),
            "answered": int(answered),
            "answer_rate": round(answered / call_total, 4) if call_total else None,
            "average_duration_seconds": round(float(avg_duration), 1) if avg_duration else None,
            "successful": int(successful),
            "failures": int(failures),
            "transfers": int(transfers),
        },
        "outcomes": _status_counts(
            [
                (
                    row[0].value if isinstance(row[0], CallOutcomeEnum) else str(row[0]),
                    row[1],
                )
                for row in outcome_rows
            ]
        ),
        "languages": {str(lang): int(count) for lang, count in language_rows},
        "appointments": {
            "total": sum(appointments_by_status.values()),
            "by_status": appointments_by_status,
        },
        "tickets": {"total": sum(_status_counts([(r[0], r[1]) for r in ticket_rows]).values()),
                    "by_status": _status_counts([(r[0], r[1]) for r in ticket_rows])},
        "callbacks": {"total": sum(_status_counts([(r[0], r[1]) for r in callback_rows]).values()),
                      "by_status": _status_counts([(r[0], r[1]) for r in callback_rows])},
        "tools": {
            "total": int(tool_total),
            "success": int(tool_success),
            "failure": int(tool_failure),
            "success_rate": round(tool_success / tool_total, 4) if tool_total else None,
            "average_duration_ms": round(float(tool_avg_ms), 1) if tool_avg_ms else None,
            "by_name": tools_by_name,
        },
        "business_actions": {"total": sum(business_actions.values()), "by_resource": business_actions},
        "agents": agents,
        "simulations": {
            "total": int(sim_total),
            "passed": int(sim_passed),
            "failed": int(sim_failed),
            "by_status": simulations_by_status,
            # Explicit separation: these are test runs, not live activity.
            "note": "synthetic test runs — reported separately, never included in conversations",
        },
    }
