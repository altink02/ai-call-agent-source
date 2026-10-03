"""Evaluation suites, runs and results (spec §30, §74).

Runs are synchronous by design. The corpus is 40 short text conversations; running them inline
means the operator gets a real answer instead of a job id and a promise, and there is no worker
process to keep alive on a machine that cannot run one.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from app.api.deps import DbSession, PaginationParams, TenantPrincipal
from app.core.errors import Forbidden, NotFound
from app.core.logging import get_logger
from app.models.agent import Agent
from app.models.audit import AuditAction
from app.models.eval import (
    EvaluationCase,
    EvaluationResult,
    EvaluationRun,
    EvaluationSuite,
    RunStatus,
    ScenarioLanguage,
)
from app.schemas.common import Message, Page
from app.schemas.integration import (
    EvaluationCasePublic,
    EvaluationResultPublic,
    EvaluationRunDetail,
    EvaluationRunPublic,
    EvaluationRunRequest,
    EvaluationSuitePublic,
)
from app.services import audit, evaluation

router = APIRouter(prefix="/evaluations", tags=["evaluations"])
logger = get_logger(__name__)


def _run_detail(run: EvaluationRun, results: list[EvaluationResult]) -> EvaluationRunDetail:
    """Build the detail payload without touching the lazy ``results`` relationship.

    Validating straight from the ORM object makes pydantic read ``run.results``, which triggers a
    lazy load outside the greenlet context and raises ``MissingGreenlet``. Converting through the
    flat schema first keeps the relationship untouched.
    """
    base = EvaluationRunPublic.model_validate(run).model_dump()
    return EvaluationRunDetail(
        **base,
        results=[EvaluationResultPublic.model_validate(row) for row in results],
    )


@router.get("/scenarios")
async def list_scenarios(principal: TenantPrincipal) -> dict[str, Any]:
    """The built-in regression corpus, without needing an agent to exist."""
    if not principal.can("eval:read"):
        raise Forbidden("missing permission eval:read")

    return {
        "summary": evaluation.scenario_summary(),
        "scenarios": [
            {
                "key": scenario.key,
                "title": scenario.title,
                "language": scenario.language.value,
                "tags": list(scenario.tags),
                "script": list(scenario.script),
                "expectations": scenario.expectations,
                "requires_hardware": scenario.requires_hardware,
            }
            for scenario in evaluation.ALL_SCENARIOS
        ],
    }


@router.post("/suites/ensure", response_model=EvaluationSuitePublic)
async def ensure_suite(principal: TenantPrincipal, db: DbSession) -> EvaluationSuitePublic:
    """Create the standard suite if it does not exist. Safe to call repeatedly."""
    if not principal.can("eval:run"):
        raise Forbidden("missing permission eval:run")

    suite = await evaluation.ensure_default_suite(db, principal.tenant_id)
    await db.commit()

    count = (
        await db.execute(
            select(func.count())
            .select_from(EvaluationCase)
            .where(EvaluationCase.suite_id == suite.id)
        )
    ).scalar_one()

    public = EvaluationSuitePublic.model_validate(suite)
    public.case_count = count
    return public


@router.get("/suites", response_model=Page[EvaluationSuitePublic])
async def list_suites(
    principal: TenantPrincipal, db: DbSession, pagination: PaginationParams
) -> Page[EvaluationSuitePublic]:
    if not principal.can("eval:read"):
        raise Forbidden("missing permission eval:read")

    conditions = [
        EvaluationSuite.tenant_id == principal.tenant_id,
        EvaluationSuite.deleted_at.is_(None),
    ]
    total = (
        await db.execute(select(func.count()).select_from(EvaluationSuite).where(*conditions))
    ).scalar_one()
    rows = (
        (
            await db.execute(
                select(EvaluationSuite)
                .where(*conditions)
                .order_by(EvaluationSuite.created_at.desc())
                .limit(pagination.limit)
                .offset(pagination.offset)
            )
        )
        .scalars()
        .all()
    )

    items: list[EvaluationSuitePublic] = []
    for row in rows:
        count = (
            await db.execute(
                select(func.count())
                .select_from(EvaluationCase)
                .where(EvaluationCase.suite_id == row.id)
            )
        ).scalar_one()
        public = EvaluationSuitePublic.model_validate(row)
        public.case_count = count
        items.append(public)

    return Page[EvaluationSuitePublic](
        items=items, total=total, limit=pagination.limit, offset=pagination.offset
    )


@router.get("/suites/{suite_id}/cases", response_model=Page[EvaluationCasePublic])
async def list_cases(
    suite_id: uuid.UUID,
    principal: TenantPrincipal,
    db: DbSession,
    pagination: PaginationParams,
    language: ScenarioLanguage | None = Query(default=None),
) -> Page[EvaluationCasePublic]:
    if not principal.can("eval:read"):
        raise Forbidden("missing permission eval:read")

    conditions = [EvaluationCase.suite_id == suite_id]
    if language is not None:
        conditions.append(EvaluationCase.language == language)

    total = (
        await db.execute(select(func.count()).select_from(EvaluationCase).where(*conditions))
    ).scalar_one()
    rows = (
        (
            await db.execute(
                select(EvaluationCase)
                .where(*conditions)
                .order_by(EvaluationCase.key)
                .limit(pagination.limit)
                .offset(pagination.offset)
            )
        )
        .scalars()
        .all()
    )
    return Page[EvaluationCasePublic](
        items=[EvaluationCasePublic.model_validate(row) for row in rows],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.get("/runs", response_model=Page[EvaluationRunPublic])
async def list_runs(
    principal: TenantPrincipal,
    db: DbSession,
    pagination: PaginationParams,
    agent_id: uuid.UUID | None = Query(default=None),
) -> Page[EvaluationRunPublic]:
    if not principal.can("eval:read"):
        raise Forbidden("missing permission eval:read")

    conditions = [EvaluationRun.tenant_id == principal.tenant_id]
    if agent_id is not None:
        conditions.append(EvaluationRun.agent_id == agent_id)

    total = (
        await db.execute(select(func.count()).select_from(EvaluationRun).where(*conditions))
    ).scalar_one()
    rows = (
        (
            await db.execute(
                select(EvaluationRun)
                .where(*conditions)
                .order_by(EvaluationRun.created_at.desc())
                .limit(pagination.limit)
                .offset(pagination.offset)
            )
        )
        .scalars()
        .all()
    )
    return Page[EvaluationRunPublic](
        items=[EvaluationRunPublic.model_validate(row) for row in rows],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.get("/runs/{run_id}", response_model=EvaluationRunDetail)
async def get_run(
    run_id: uuid.UUID, principal: TenantPrincipal, db: DbSession
) -> EvaluationRunDetail:
    if not principal.can("eval:read"):
        raise Forbidden("missing permission eval:read")

    run = (
        await db.execute(
            select(EvaluationRun)
            .where(EvaluationRun.id == run_id, EvaluationRun.tenant_id == principal.tenant_id)
            .options(selectinload(EvaluationRun.results))
        )
    ).scalar_one_or_none()
    if run is None:
        raise NotFound("evaluation run not found")

    return _run_detail(run, list(run.results))


@router.post("/runs", response_model=EvaluationRunDetail, status_code=status.HTTP_201_CREATED)
async def start_run(
    payload: EvaluationRunRequest, principal: TenantPrincipal, db: DbSession
) -> EvaluationRunDetail:
    """Run the suite now and return the scored results."""
    if not principal.can("eval:run"):
        raise Forbidden("missing permission eval:run")

    if payload.agent_id is None:
        raise NotFound("agent_id is required: an evaluation needs an agent to evaluate")

    agent = (
        await db.execute(
            select(Agent).where(
                Agent.id == payload.agent_id,
                Agent.tenant_id == principal.tenant_id,
                Agent.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if agent is None:
        raise NotFound("agent not found")

    suite = None
    if payload.suite_id is not None:
        suite = (
            await db.execute(
                select(EvaluationSuite).where(
                    EvaluationSuite.id == payload.suite_id,
                    EvaluationSuite.tenant_id == principal.tenant_id,
                )
            )
        ).scalar_one_or_none()
        if suite is None:
            raise NotFound("evaluation suite not found")

    run = await evaluation.run_suite(
        db,
        tenant_id=principal.tenant_id,
        agent=agent,
        suite=suite,
        languages=payload.languages or None,
        max_cases=payload.max_cases,
    )

    await audit.record(
        db,
        action=AuditAction.UPDATE,
        resource_type="evaluation_run",
        resource_id=run.id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        description=(
            f"ran evaluation suite against agent '{agent.name}': "
            f"{run.passed}/{run.total_cases} passed"
        ),
        changes={
            "passed": run.passed,
            "failed": run.failed,
            "skipped": run.skipped,
            "score": run.score,
            "mode": "text",
        },
    )
    await db.commit()

    results = (
        (await db.execute(select(EvaluationResult).where(EvaluationResult.run_id == run.id)))
        .scalars()
        .all()
    )

    return _run_detail(run, list(results))


@router.get("/runs/{run_id}/failures", response_model=list[EvaluationResultPublic])
async def list_failures(
    run_id: uuid.UUID, principal: TenantPrincipal, db: DbSession
) -> list[EvaluationResultPublic]:
    """Only the failures, grouped by the layer that broke — the actionable view."""
    if not principal.can("eval:read"):
        raise Forbidden("missing permission eval:read")

    rows = (
        (
            await db.execute(
                select(EvaluationResult).where(
                    EvaluationResult.run_id == run_id,
                    EvaluationResult.status != RunStatus.PASSED,
                )
            )
        )
        .scalars()
        .all()
    )

    ordered = sorted(rows, key=lambda r: (r.failure_layer or "zz", r.case_key))
    return [EvaluationResultPublic.model_validate(row) for row in ordered]


@router.get("/runs/{run_id}/report")
async def run_report(
    run_id: uuid.UUID, principal: TenantPrincipal, db: DbSession
) -> dict[str, Any]:
    """A report shaped for pasting into docs/TEST_REPORT.md."""
    if not principal.can("eval:read"):
        raise Forbidden("missing permission eval:read")

    run = (
        await db.execute(
            select(EvaluationRun).where(
                EvaluationRun.id == run_id, EvaluationRun.tenant_id == principal.tenant_id
            )
        )
    ).scalar_one_or_none()
    if run is None:
        raise NotFound("evaluation run not found")

    results = (
        (await db.execute(select(EvaluationResult).where(EvaluationResult.run_id == run_id)))
        .scalars()
        .all()
    )

    by_layer: dict[str, int] = {}
    by_language: dict[str, dict[str, int]] = {}
    for row in results:
        if row.failure_layer:
            by_layer[row.failure_layer] = by_layer.get(row.failure_layer, 0) + 1
        language = row.case_key.split("_")[0]
        bucket = by_language.setdefault(language, {"passed": 0, "failed": 0, "other": 0})
        if row.status is RunStatus.PASSED:
            bucket["passed"] += 1
        elif row.status is RunStatus.FAILED:
            bucket["failed"] += 1
        else:
            bucket["other"] += 1

    latencies = [
        float((row.latency or {}).get("total_ms", 0.0))
        for row in results
        if (row.latency or {}).get("total_ms")
    ]
    latencies.sort()

    def percentile(p: float) -> float:
        if not latencies:
            return 0.0
        index = max(0, min(len(latencies) - 1, round(p / 100 * len(latencies) + 0.5) - 1))
        return round(latencies[index], 2)

    return {
        "run_id": str(run.id),
        "agent_id": str(run.agent_id) if run.agent_id else None,
        "status": run.status.value,
        "simulated": run.simulated,
        "environment": run.environment,
        "totals": {
            "cases": run.total_cases,
            "passed": run.passed,
            "failed": run.failed,
            "skipped": run.skipped,
            "pass_rate": run.score,
        },
        "by_language": by_language,
        "failures_by_layer": by_layer,
        "latency_ms": {
            "p50": percentile(50),
            "p90": percentile(90),
            "p95": percentile(95),
            "p99": percentile(99),
        },
        "failed_cases": [
            {
                "case_key": row.case_key,
                "layer": row.failure_layer,
                "reason": row.failure_reason,
            }
            for row in results
            if row.status is RunStatus.FAILED
        ],
        "caveat": (
            "Text-mode evaluation: it exercises the agent's language, tool selection, compliance "
            "and grounding behaviour. It does NOT measure audio quality, ASR accuracy or "
            "end-to-end speech latency, which require the voice transport."
        ),
    }


@router.delete("/runs/{run_id}", response_model=Message)
async def delete_run(run_id: uuid.UUID, principal: TenantPrincipal, db: DbSession) -> Message:
    if not principal.can("eval:run"):
        raise Forbidden("missing permission eval:run")
    run = (
        await db.execute(
            select(EvaluationRun).where(
                EvaluationRun.id == run_id, EvaluationRun.tenant_id == principal.tenant_id
            )
        )
    ).scalar_one_or_none()
    if run is None:
        raise NotFound("evaluation run not found")
    await db.delete(run)
    await db.commit()
    return Message(message="run deleted")
