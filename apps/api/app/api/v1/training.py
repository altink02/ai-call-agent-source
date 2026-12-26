"""Training Studio API (V2.2 Phase G) — datasets, versions, comparison.

Owner-facing (TenantPrincipal). There is deliberately **no endpoint that
executes training**: weight fine-tuning is unavailable in V2.2 and this API
does not pretend otherwise (GET /training/taxonomy says so in machine
form).
"""

from __future__ import annotations

import json
import re
import uuid
from typing import Any

from fastapi import APIRouter, Query, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import DbSession, TenantPrincipal
from app.core.errors import BadRequest, Conflict, Forbidden, NotFound
from app.models.agent import Agent
from app.models.eval import EvaluationResult, EvaluationRun
from app.models.training import (
    TrainingDataset,
    TrainingDatasetItem,
    TrainingDatasetVersion,
)
from app.services.training_studio import (
    TAXONOMY,
    VARIANT_LANGUAGES,
    TrainingStudioError,
    assign_splits,
    deduplicate_by_content_key,
    items_from_examples,
    load_approved_examples,
    snapshot_payload,
    validate_items,
)
from app.services.training_studio import compare_runs as _compare_runs

router = APIRouter(prefix="/training", tags=["training"])


async def _load_agent(db: AsyncSession, tenant_id: uuid.UUID, agent_id: uuid.UUID) -> Agent:
    row = (
        await db.execute(
            select(Agent).where(Agent.id == agent_id, Agent.tenant_id == tenant_id)
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("agent not found")
    return row


async def _load_dataset(
    db: AsyncSession, tenant_id: uuid.UUID, dataset_id: uuid.UUID
) -> TrainingDataset:
    row = (
        await db.execute(
            select(TrainingDataset).where(
                TrainingDataset.id == dataset_id,
                TrainingDataset.tenant_id == tenant_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("dataset not found")
    return row


async def _dataset_items(
    db: AsyncSession, dataset_id: uuid.UUID
) -> list[TrainingDatasetItem]:
    rows = (
        (
            await db.execute(
                select(TrainingDatasetItem)
                .where(TrainingDatasetItem.dataset_id == dataset_id)
                .order_by(TrainingDatasetItem.created_at.asc(), TrainingDatasetItem.id.asc())
            )
        )
        .scalars()
        .all()
    )
    return list(rows)


def _item_dict(it: TrainingDatasetItem) -> dict[str, Any]:
    return {
        "id": str(it.id),
        "kind": it.kind,
        "content_key": it.content_key,
        "split": it.split,
        "customer_says": it.customer_says,
        "assistant_should_say": it.assistant_should_say,
        "language": it.language,
        "scenario": it.scenario,
        "origin": it.origin,
        "audio_authorized": it.audio_authorized,
        "recording_id": str(it.recording_id) if it.recording_id else None,
        "recording_checksum": it.recording_checksum,
    }


def _dataset_dict(ds: TrainingDataset, item_count: int | None = None) -> dict[str, Any]:
    return {
        "id": str(ds.id),
        "agent_id": str(ds.agent_id),
        "name": ds.name,
        "description": ds.description,
        "variant": ds.variant,
        "modality": ds.modality,
        "split_seed": ds.split_seed,
        "eval_ratio": ds.eval_ratio,
        "status": ds.status,
        "item_count": ds.item_count if item_count is None else item_count,
        "eval_count": ds.eval_count,
        "created_at": ds.created_at.isoformat() if ds.created_at else None,
    }


@router.get("/taxonomy")
async def get_taxonomy(principal: TenantPrincipal) -> dict[str, Any]:
    """Honest method labels + the allowed language variants."""
    if not principal.can("agent:read"):
        raise Forbidden("missing permission agent:read")
    return {
        "methods": TAXONOMY,
        "variants": [
            {"key": key, "languages": list(langs)}
            for key, langs in VARIANT_LANGUAGES.items()
        ],
        "no_training_execution": (
            "This API never executes training. Weight fine-tuning is "
            "unavailable in V2.2 — no downloads, no simulated progress."
        ),
    }


@router.post("/datasets", status_code=201)
async def create_dataset(
    body: dict[str, Any],
    principal: TenantPrincipal,
    db: DbSession,
) -> dict[str, Any]:
    """Create a dataset from the agent's APPROVED examples for one variant."""
    if not principal.can("agent:write"):
        raise Forbidden("missing permission agent:write")
    agent_id = body.get("agent_id")
    name = str(body.get("name", "")).strip()
    variant = str(body.get("variant", "")).strip()
    if not agent_id or not name or not variant:
        raise BadRequest("agent_id, name and variant are required")
    await _load_agent(db, principal.tenant_id, uuid.UUID(str(agent_id)))
    if variant not in VARIANT_LANGUAGES:
        raise BadRequest(f"unknown variant '{variant}' — allowed: {sorted(VARIANT_LANGUAGES)}")
    modality = str(body.get("modality", "text") or "text")
    if modality not in ("text", "audio", "mixed"):
        raise BadRequest(f"unknown modality '{modality}'")
    try:
        eval_ratio = float(body.get("eval_ratio", 0.2))
    except (TypeError, ValueError) as exc:
        raise BadRequest("eval_ratio must be a number") from exc
    seed = str(body.get("split_seed", "") or "").strip() or uuid.uuid4().hex[:16]

    existing = (
        await db.execute(
            select(func.count())
            .select_from(TrainingDataset)
            .where(
                TrainingDataset.tenant_id == principal.tenant_id,
                TrainingDataset.agent_id == uuid.UUID(str(agent_id)),
                TrainingDataset.name == name,
            )
        )
    ).scalar_one()
    if existing:
        raise Conflict("a dataset with this name already exists for this agent")

    examples = await load_approved_examples(
        db,
        tenant_id=principal.tenant_id,
        agent_id=uuid.UUID(str(agent_id)),
        variant=variant,
    )
    try:
        tagged = assign_splits(
            items_from_examples(examples), seed=seed, eval_ratio=eval_ratio
        )
    except TrainingStudioError as exc:
        raise BadRequest(str(exc)) from exc

    # Canonical content_key dedup (same key function as append/import): a
    # duplicated approved example must fail HERE, at creation — not surface
    # later as a dataset that validates dirty. Nothing is written yet.
    _, dupes = deduplicate_by_content_key(tagged)
    if dupes:
        raise Conflict(
            f"{len(dupes)} duplicated approved example(s) — identical "
            "customer/assistant pairs cannot enter a dataset; remove the "
            "duplicate approved examples first"
        )

    dataset = TrainingDataset(
        tenant_id=principal.tenant_id,
        agent_id=uuid.UUID(str(agent_id)),
        name=name,
        description=str(body.get("description", "") or ""),
        variant=variant,
        modality=modality,
        split_seed=seed,
        eval_ratio=eval_ratio,
        status="draft",
        item_count=len(tagged),
        eval_count=sum(1 for i in tagged if i["split"] == "eval"),
        created_by_id=principal.user.id if principal.user else None,
    )
    db.add(dataset)
    await db.flush()
    for item in tagged:
        db.add(
            TrainingDatasetItem(
                dataset_id=dataset.id,
                tenant_id=principal.tenant_id,
                kind=item["kind"],
                content_key=item["content_key"],
                split=item["split"],
                customer_says=item["customer_says"],
                assistant_should_say=item["assistant_should_say"],
                language=item["language"],
                scenario=item["scenario"],
                origin=item["origin"],
                audio_authorized=False,
                source_example_id=uuid.UUID(str(item["source_example_id"]))
                if item.get("source_example_id")
                else None,
            )
        )
    await db.commit()
    await db.refresh(dataset)
    return _dataset_dict(dataset)


@router.get("/datasets")
async def list_datasets(
    principal: TenantPrincipal,
    db: DbSession,
    agent_id: uuid.UUID | None = Query(default=None),
) -> list[dict[str, Any]]:
    if not principal.can("agent:read"):
        raise Forbidden("missing permission agent:read")
    conditions = [TrainingDataset.tenant_id == principal.tenant_id]
    if agent_id is not None:
        conditions.append(TrainingDataset.agent_id == agent_id)
    rows = (
        (
            await db.execute(
                select(TrainingDataset)
                .where(*conditions)
                .order_by(TrainingDataset.created_at.desc())
                .limit(200)
            )
        )
        .scalars()
        .all()
    )
    return [_dataset_dict(r) for r in rows]


@router.get("/datasets/{dataset_id}")
async def get_dataset(
    dataset_id: uuid.UUID, principal: TenantPrincipal, db: DbSession
) -> dict[str, Any]:
    if not principal.can("agent:read"):
        raise Forbidden("missing permission agent:read")
    dataset = await _load_dataset(db, principal.tenant_id, dataset_id)
    items = await _dataset_items(db, dataset.id)
    versions = (
        await db.execute(
            select(TrainingDatasetVersion)
            .where(TrainingDatasetVersion.dataset_id == dataset.id)
            .order_by(TrainingDatasetVersion.version.desc())
        )
    ).scalars().all()
    return {
        **_dataset_dict(dataset),
        "items": [_item_dict(i) for i in items],
        "versions": [
            {
                "version": v.version,
                "checksum_sha256": v.checksum_sha256,
                "split": v.split,
                "notes": v.notes,
                "created_at": v.created_at.isoformat() if v.created_at else None,
            }
            for v in versions
        ],
    }


@router.post("/datasets/{dataset_id}/validate")
async def validate_import(
    dataset_id: uuid.UUID,
    body: dict[str, Any],
    principal: TenantPrincipal,
    db: DbSession,
) -> dict[str, Any]:
    """Dry-run import report: validity, dedup, language-variant fit,
    audio-authorization gaps. Nothing is written."""
    if not principal.can("agent:write"):
        raise Forbidden("missing permission agent:write")
    dataset = await _load_dataset(db, principal.tenant_id, dataset_id)
    items = body.get("items")
    if not isinstance(items, list):
        raise BadRequest("items must be a list")
    existing = {
        it.content_key
        for it in await _dataset_items(db, dataset.id)
    }
    try:
        report = validate_items(
            items, variant=dataset.variant, modality=dataset.modality,
            existing_keys=existing,
        )
    except TrainingStudioError as exc:
        raise BadRequest(str(exc)) from exc
    return report


@router.post("/datasets/{dataset_id}/items", status_code=201)
async def append_items(
    dataset_id: uuid.UUID,
    body: dict[str, Any],
    principal: TenantPrincipal,
    db: DbSession,
) -> dict[str, Any]:
    """Validate + dedup + append items (text or authorized audio)."""
    if not principal.can("agent:write"):
        raise Forbidden("missing permission agent:write")
    dataset = await _load_dataset(db, principal.tenant_id, dataset_id)
    items = body.get("items")
    if not isinstance(items, list) or not items:
        raise BadRequest("items must be a non-empty list")
    existing = {it.content_key for it in await _dataset_items(db, dataset.id)}
    try:
        report = validate_items(
            items, variant=dataset.variant, modality=dataset.modality,
            existing_keys=existing,
        )
    except TrainingStudioError as exc:
        raise BadRequest(str(exc)) from exc
    if not report["valid"]:
        return {
            "appended": 0,
            "report": report,
            "note": "nothing appended — every submitted item was rejected",
        }
    tagged = assign_splits(
        report["valid"], seed=dataset.split_seed, eval_ratio=dataset.eval_ratio
    )
    for item in tagged:
        db.add(
            TrainingDatasetItem(
                dataset_id=dataset.id,
                tenant_id=principal.tenant_id,
                kind=item["kind"],
                content_key=item["content_key"],
                split=item["split"],
                customer_says=item["customer_says"],
                assistant_should_say=item["assistant_should_say"],
                language=item["language"],
                scenario=item["scenario"],
                origin=item["origin"],
                audio_authorized=bool(item.get("audio_authorized")),
                recording_id=uuid.UUID(str(item["recording_id"]))
                if item.get("recording_id")
                else None,
                recording_checksum=item.get("recording_checksum"),
            )
        )
    # Explicit flush: this session does not rely on autoflush semantics —
    # the counts below must see the rows we just added.
    await db.flush()
    dataset.item_count = (
        await db.execute(
            select(func.count())
            .select_from(TrainingDatasetItem)
            .where(TrainingDatasetItem.dataset_id == dataset.id)
        )
    ).scalar_one()
    dataset.eval_count = (
        await db.execute(
            select(func.count())
            .select_from(TrainingDatasetItem)
            .where(
                TrainingDatasetItem.dataset_id == dataset.id,
                TrainingDatasetItem.split == "eval",
            )
        )
    ).scalar_one()
    await db.commit()
    return {"appended": len(tagged), "report": report}


@router.post("/datasets/{dataset_id}/versions", status_code=201)
async def create_version(
    dataset_id: uuid.UUID,
    body: dict[str, Any],
    principal: TenantPrincipal,
    db: DbSession,
) -> dict[str, Any]:
    """Snapshot the current items as the next immutable version."""
    if not principal.can("agent:write"):
        raise Forbidden("missing permission agent:write")
    dataset = await _load_dataset(db, principal.tenant_id, dataset_id)
    items = await _dataset_items(db, dataset.id)
    if not items:
        raise BadRequest("dataset has no items to snapshot")
    next_version = (
        await db.execute(
            select(func.coalesce(func.max(TrainingDatasetVersion.version), 0)).where(
                TrainingDatasetVersion.dataset_id == dataset.id
            )
        )
    ).scalar_one() + 1
    document = snapshot_payload(dataset, items, version=next_version)
    version = TrainingDatasetVersion(
        dataset_id=dataset.id,
        tenant_id=principal.tenant_id,
        version=next_version,
        items=document["items"],
        split=document["split"],
        checksum_sha256=document["checksum_sha256"],
        notes=str(body.get("notes", "") or ""),
        created_by_id=principal.user.id if principal.user else None,
    )
    db.add(version)
    await db.commit()
    await db.refresh(version)
    return {
        "version": version.version,
        "checksum_sha256": version.checksum_sha256,
        "split": version.split,
        "notes": version.notes,
    }


@router.get("/datasets/{dataset_id}/versions/{version}/export")
async def export_version(
    dataset_id: uuid.UUID,
    version: int,
    principal: TenantPrincipal,
    db: DbSession,
) -> Response:
    """Portable JSON export of one immutable version (audio referenced, not
    embedded — see the manifest's method statement)."""
    if not principal.can("agent:read"):
        raise Forbidden("missing permission agent:read")
    dataset = await _load_dataset(db, principal.tenant_id, dataset_id)
    row = (
        await db.execute(
            select(TrainingDatasetVersion).where(
                TrainingDatasetVersion.dataset_id == dataset.id,
                TrainingDatasetVersion.version == version,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("version not found")
    document = snapshot_payload(dataset, [], version=row.version)
    document["items"] = row.items
    document["split"] = row.split
    document["checksum_sha256"] = row.checksum_sha256
    # Header-safe filename: dataset names are user input — quotes, CR/LF
    # or path separators must never reach Content-Disposition (audit F14).
    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", dataset.name).strip("._-") or "dataset"
    filename = f"{safe_name}-v{version}.json"
    return Response(
        content=json.dumps(document, ensure_ascii=False, indent=2),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/compare")
async def compare(
    left: uuid.UUID,
    right: uuid.UUID,
    principal: TenantPrincipal,
    db: DbSession,
) -> dict[str, Any]:
    """Objective per-case comparison of two completed evaluation runs."""
    if not principal.can("agent:read"):
        raise Forbidden("missing permission agent:read")
    runs: list[EvaluationRun] = []
    for run_id in (left, right):
        run = (
            await db.execute(
                select(EvaluationRun).where(
                    EvaluationRun.id == run_id,
                    EvaluationRun.tenant_id == principal.tenant_id,
                )
            )
        ).scalar_one_or_none()
        if run is None:
            raise NotFound(f"evaluation run not found: {run_id}")
        runs.append(run)

    pairs: list[list[dict[str, Any]]] = []
    meta: list[dict[str, Any]] = []
    for run in runs:
        rows = (
            (
                await db.execute(
                    select(EvaluationResult).where(EvaluationResult.run_id == run.id)
                )
            )
            .scalars()
            .all()
        )
        pairs.append([{"case_key": r.case_key, "score": r.score} for r in rows])
        meta.append(
            {
                "run_id": str(run.id),
                "status": run.status.value if hasattr(run.status, "value") else str(run.status),
                "score": run.score,
                "passed": run.passed,
                "failed": run.failed,
                "agent_version_id": str(run.agent_version_id)
                if run.agent_version_id
                else None,
                "simulated": run.simulated,
                "finished_at": run.finished_at.isoformat() if run.finished_at else None,
            }
        )
    return {
        "left": meta[0],
        "right": meta[1],
        "comparison": _compare_runs(pairs[0], pairs[1]),
        "note": (
            "Objective comparison of recorded evaluation results. A regression "
            "here is evidence about the configuration that produced the right-hand "
            "run — not a training effect: weight fine-tuning is unavailable in V2.2."
        ),
    }
