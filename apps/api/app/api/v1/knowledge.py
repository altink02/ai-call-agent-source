"""Knowledge base management, ingestion and retrieval (spec §31, §32, §63).

The Knowledge Gap list is the part that makes this module earn its keep: an agent that cannot
answer a question records the question, and the operator sees a ranked list of what the knowledge
base is missing. That turns "the bot said something dumb" into a work item.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Query, Request, status
from sqlalchemy import func, select

from app.api.deps import DbSession, PaginationParams, TenantPrincipal
from app.core.errors import Conflict, Forbidden, NotFound
from app.core.logging import get_logger
from app.models.audit import AuditAction
from app.models.knowledge import (
    Document,
    DocumentChunk,
    IngestionStatus,
    KnowledgeBase,
    KnowledgeGap,
    KnowledgeSource,
    SourceType,
)
from app.schemas.common import Message, Page
from app.schemas.knowledge import (
    ChunkPublic,
    DocumentPublic,
    IngestResult,
    KnowledgeBaseCreate,
    KnowledgeBasePublic,
    KnowledgeBaseUpdate,
    KnowledgeGapPublic,
    KnowledgeSearchRequest,
    KnowledgeSearchResponse,
    KnowledgeSourceCreate,
    KnowledgeSourcePublic,
    RetrievalHit,
)
from app.services import audit, knowledge

router = APIRouter(prefix="/knowledge", tags=["knowledge"])
logger = get_logger(__name__)


async def _load_base(db: DbSession, tenant_id: uuid.UUID, base_id: uuid.UUID) -> KnowledgeBase:
    base = (
        await db.execute(
            select(KnowledgeBase).where(
                KnowledgeBase.id == base_id,
                KnowledgeBase.tenant_id == tenant_id,
                KnowledgeBase.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if base is None:
        raise NotFound("knowledge base not found")
    return base


# --------------------------------------------------------------------------------------
# Static paths first (see the route-ordering note in contacts.py)
# --------------------------------------------------------------------------------------


@router.get("/stats")
async def knowledge_stats(principal: TenantPrincipal, db: DbSession) -> dict:
    if not principal.can("knowledge:read"):
        raise Forbidden("missing permission knowledge:read")
    return await knowledge.corpus_stats(db, principal.tenant_id)


@router.post("/search", response_model=KnowledgeSearchResponse)
async def search_knowledge(
    payload: KnowledgeSearchRequest, principal: TenantPrincipal, db: DbSession
) -> KnowledgeSearchResponse:
    """Retrieval playground. The response names the backend that actually served the query."""
    if not principal.can("knowledge:read"):
        raise Forbidden("missing permission knowledge:read")

    outcome = await knowledge.search(
        db,
        tenant_id=principal.tenant_id,
        query=payload.query,
        knowledge_base_id=payload.knowledge_base_id,
        top_k=payload.top_k,
        mode=payload.mode,
    )
    return KnowledgeSearchResponse(
        query=payload.query,
        hits=[RetrievalHit(**hit) for hit in outcome.hits],
        backend=outcome.backend,
        simulated=outcome.simulated,
        embedding_model=outcome.embedding_model,
        took_ms=round(outcome.took_ms, 2),
        notes=outcome.notes,
    )


@router.post("/chunk-preview")
async def chunk_preview(
    principal: TenantPrincipal,
    text: str = Query(min_length=1, max_length=200_000),
    chunk_size: int = Query(default=800, ge=100, le=4000),
    overlap: int = Query(default=120, ge=0, le=1000),
) -> dict:
    """Show how a document will be split *before* anything is stored.

    Chunking is the step that most often ruins retrieval quality, so being able to see it first is
    worth the extra endpoint.
    """
    if not principal.can("knowledge:read"):
        raise Forbidden("missing permission knowledge:read")

    chunks = knowledge.chunk_text(text, chunk_size=chunk_size, overlap=overlap)
    return {
        "count": len(chunks),
        "total_tokens_estimated": sum(c.token_count for c in chunks),
        "chunks": [
            {"ordinal": c.ordinal, "text": c.text, "token_count": c.token_count}
            for c in chunks[:25]
        ],
        "note": "token counts are estimates (~4 characters per token), not model-reported values",
    }


@router.get("/gaps", response_model=Page[KnowledgeGapPublic])
async def list_gaps(
    principal: TenantPrincipal,
    db: DbSession,
    pagination: PaginationParams,
    unresolved_only: bool = Query(default=True),
) -> Page[KnowledgeGapPublic]:
    """The questions the agent could not answer — ranked by how often they came up."""
    if not principal.can("knowledge:read"):
        raise Forbidden("missing permission knowledge:read")

    conditions = [KnowledgeGap.tenant_id == principal.tenant_id]
    if unresolved_only:
        conditions.append(KnowledgeGap.resolved_at.is_(None))

    total = (
        await db.execute(select(func.count()).select_from(KnowledgeGap).where(*conditions))
    ).scalar_one()
    rows = (
        (
            await db.execute(
                select(KnowledgeGap)
                .where(*conditions)
                .order_by(KnowledgeGap.occurrences.desc(), KnowledgeGap.created_at.desc())
                .limit(pagination.limit)
                .offset(pagination.offset)
            )
        )
        .scalars()
        .all()
    )
    return Page[KnowledgeGapPublic](
        items=[KnowledgeGapPublic.model_validate(row) for row in rows],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.post("/gaps/{gap_id}/resolve", response_model=Message)
async def resolve_gap(gap_id: uuid.UUID, principal: TenantPrincipal, db: DbSession) -> Message:
    if not principal.can("knowledge:write"):
        raise Forbidden("missing permission knowledge:write")
    gap = (
        await db.execute(
            select(KnowledgeGap).where(
                KnowledgeGap.id == gap_id, KnowledgeGap.tenant_id == principal.tenant_id
            )
        )
    ).scalar_one_or_none()
    if gap is None:
        raise NotFound("gap not found")

    from app.db.types import utcnow

    gap.resolved_at = utcnow()
    await db.commit()
    return Message(message="gap marked resolved")


# --------------------------------------------------------------------------------------
# Knowledge bases
# --------------------------------------------------------------------------------------


@router.get("", response_model=Page[KnowledgeBasePublic])
async def list_bases(
    principal: TenantPrincipal, db: DbSession, pagination: PaginationParams
) -> Page[KnowledgeBasePublic]:
    if not principal.can("knowledge:read"):
        raise Forbidden("missing permission knowledge:read")

    conditions = [
        KnowledgeBase.tenant_id == principal.tenant_id,
        KnowledgeBase.deleted_at.is_(None),
    ]
    total = (
        await db.execute(select(func.count()).select_from(KnowledgeBase).where(*conditions))
    ).scalar_one()
    rows = (
        (
            await db.execute(
                select(KnowledgeBase)
                .where(*conditions)
                .order_by(KnowledgeBase.created_at.desc())
                .limit(pagination.limit)
                .offset(pagination.offset)
            )
        )
        .scalars()
        .all()
    )
    return Page[KnowledgeBasePublic](
        items=[KnowledgeBasePublic.model_validate(row) for row in rows],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.post("", response_model=KnowledgeBasePublic, status_code=status.HTTP_201_CREATED)
async def create_base(
    payload: KnowledgeBaseCreate, principal: TenantPrincipal, db: DbSession, request: Request
) -> KnowledgeBasePublic:
    if not principal.can("knowledge:write"):
        raise Forbidden("missing permission knowledge:write")

    from app.core.licensing import is_rejected

    if is_rejected(payload.embedding_model_key):
        raise Conflict(
            f"embedding model '{payload.embedding_model_key}' is blocked by the licence denylist"
        )

    base = KnowledgeBase(tenant_id=principal.tenant_id, **payload.model_dump())
    db.add(base)
    await db.flush()

    await audit.record(
        db,
        action=AuditAction.CREATE,
        resource_type="knowledge_base",
        resource_id=base.id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        description=f"created knowledge base '{base.name}'",
        changes={"embedding_model": base.embedding_model_key, "language": base.language},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return KnowledgeBasePublic.model_validate(base)


@router.get("/{base_id}", response_model=KnowledgeBasePublic)
async def get_base(
    base_id: uuid.UUID, principal: TenantPrincipal, db: DbSession
) -> KnowledgeBasePublic:
    if not principal.can("knowledge:read"):
        raise Forbidden("missing permission knowledge:read")
    return KnowledgeBasePublic.model_validate(await _load_base(db, principal.tenant_id, base_id))


@router.patch("/{base_id}", response_model=KnowledgeBasePublic)
async def update_base(
    base_id: uuid.UUID,
    payload: KnowledgeBaseUpdate,
    principal: TenantPrincipal,
    db: DbSession,
) -> KnowledgeBasePublic:
    if not principal.can("knowledge:write"):
        raise Forbidden("missing permission knowledge:write")
    base = await _load_base(db, principal.tenant_id, base_id)
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(base, key, value)
    await db.commit()
    return KnowledgeBasePublic.model_validate(base)


@router.delete("/{base_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_base(base_id: uuid.UUID, principal: TenantPrincipal, db: DbSession) -> None:
    if not principal.can("knowledge:write"):
        raise Forbidden("missing permission knowledge:write")
    base = await _load_base(db, principal.tenant_id, base_id)
    base.soft_delete()
    await audit.record(
        db,
        action=AuditAction.DELETE,
        resource_type="knowledge_base",
        resource_id=base.id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        description=f"deleted knowledge base '{base.name}'",
    )


# --------------------------------------------------------------------------------------
# Sources and ingestion
# --------------------------------------------------------------------------------------


@router.get("/{base_id}/sources", response_model=Page[KnowledgeSourcePublic])
async def list_sources(
    base_id: uuid.UUID,
    principal: TenantPrincipal,
    db: DbSession,
    pagination: PaginationParams,
) -> Page[KnowledgeSourcePublic]:
    if not principal.can("knowledge:read"):
        raise Forbidden("missing permission knowledge:read")
    await _load_base(db, principal.tenant_id, base_id)

    conditions = [
        KnowledgeSource.knowledge_base_id == base_id,
        KnowledgeSource.tenant_id == principal.tenant_id,
        KnowledgeSource.deleted_at.is_(None),
    ]
    total = (
        await db.execute(select(func.count()).select_from(KnowledgeSource).where(*conditions))
    ).scalar_one()
    rows = (
        (
            await db.execute(
                select(KnowledgeSource)
                .where(*conditions)
                .order_by(KnowledgeSource.created_at.desc())
                .limit(pagination.limit)
                .offset(pagination.offset)
            )
        )
        .scalars()
        .all()
    )
    return Page[KnowledgeSourcePublic](
        items=[KnowledgeSourcePublic.model_validate(row) for row in rows],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.post("/{base_id}/sources", response_model=IngestResult, status_code=status.HTTP_201_CREATED)
async def create_source(
    base_id: uuid.UUID,
    payload: KnowledgeSourceCreate,
    principal: TenantPrincipal,
    db: DbSession,
    request: Request,
) -> IngestResult:
    """Create a source and ingest it immediately.

    Ingestion is synchronous here because the operation is small and the operator wants to know
    whether it worked. A large crawl belongs in a scheduled job, not a request.
    """
    if not principal.can("knowledge:write"):
        raise Forbidden("missing permission knowledge:write")
    base = await _load_base(db, principal.tenant_id, base_id)

    if (
        payload.source_type
        in (
            SourceType.PDF,
            SourceType.DOCX,
            SourceType.XLSX,
        )
        and not payload.inline_text
    ):
        raise Conflict(
            f"{payload.source_type.value} ingestion needs a text extractor that is not installed. "
            "Convert the file to text first, or use source_type 'pasted_text' with inline_text."
        )

    source = KnowledgeSource(
        tenant_id=principal.tenant_id,
        knowledge_base_id=base.id,
        source_type=payload.source_type,
        name=payload.name,
        uri=payload.uri,
        status=IngestionStatus.PENDING,
        crawl_depth=payload.crawl_depth,
        max_pages=payload.max_pages,
        respect_robots=payload.respect_robots,
        include_patterns=payload.include_patterns,
        exclude_patterns=payload.exclude_patterns,
        refresh_interval_hours=payload.refresh_interval_hours,
    )
    db.add(source)
    await db.flush()

    outcome = await knowledge.ingest_source(
        db,
        tenant_id=principal.tenant_id,
        source=source,
        knowledge_base=base,
        inline_text=payload.inline_text,
    )

    await audit.record(
        db,
        action=AuditAction.CREATE,
        resource_type="knowledge_source",
        resource_id=source.id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        description=f"ingested source '{source.name}' ({outcome.status})",
        changes={
            "documents": outcome.documents,
            "chunks": outcome.chunks,
            "embedded": outcome.embedded,
            "simulated": outcome.simulated,
        },
        success=outcome.status != IngestionStatus.FAILED.value,
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()

    return IngestResult(
        source_id=outcome.source_id,
        status=outcome.status,
        documents=outcome.documents,
        chunks=outcome.chunks,
        embedded=outcome.embedded,
        skipped=outcome.skipped,
        error=outcome.error,
        simulated=outcome.simulated,
        detail=outcome.detail,
    )


@router.post("/sources/{source_id}/reindex", response_model=IngestResult)
async def reindex_source(
    source_id: uuid.UUID,
    principal: TenantPrincipal,
    db: DbSession,
    inline_text: str | None = Query(default=None, max_length=2_000_000),
) -> IngestResult:
    """Re-ingest a source, discarding its existing chunks first."""
    if not principal.can("knowledge:write"):
        raise Forbidden("missing permission knowledge:write")

    source = (
        await db.execute(
            select(KnowledgeSource).where(
                KnowledgeSource.id == source_id,
                KnowledgeSource.tenant_id == principal.tenant_id,
                KnowledgeSource.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if source is None:
        raise NotFound("source not found")

    base = await _load_base(db, principal.tenant_id, source.knowledge_base_id)
    removed = await knowledge.purge_chunks(db, principal.tenant_id, source.id)

    outcome = await knowledge.ingest_source(
        db,
        tenant_id=principal.tenant_id,
        source=source,
        knowledge_base=base,
        inline_text=inline_text,
    )
    await db.commit()
    return IngestResult(
        source_id=outcome.source_id,
        status=outcome.status,
        documents=outcome.documents,
        chunks=outcome.chunks,
        embedded=outcome.embedded,
        skipped=outcome.skipped,
        error=outcome.error,
        simulated=outcome.simulated,
        detail=f"replaced {removed} chunk(s); {outcome.detail}",
    )


@router.delete("/sources/{source_id}", response_model=Message)
async def delete_source(source_id: uuid.UUID, principal: TenantPrincipal, db: DbSession) -> Message:
    if not principal.can("knowledge:write"):
        raise Forbidden("missing permission knowledge:write")

    source = (
        await db.execute(
            select(KnowledgeSource).where(
                KnowledgeSource.id == source_id,
                KnowledgeSource.tenant_id == principal.tenant_id,
            )
        )
    ).scalar_one_or_none()
    if source is None:
        raise NotFound("source not found")

    removed = await knowledge.purge_chunks(db, principal.tenant_id, source.id)
    source.soft_delete()
    await db.commit()
    return Message(message=f"source deleted; {removed} chunk(s) removed")


# --------------------------------------------------------------------------------------
# Documents and chunks
# --------------------------------------------------------------------------------------


@router.get("/{base_id}/documents", response_model=Page[DocumentPublic])
async def list_documents(
    base_id: uuid.UUID,
    principal: TenantPrincipal,
    db: DbSession,
    pagination: PaginationParams,
) -> Page[DocumentPublic]:
    if not principal.can("knowledge:read"):
        raise Forbidden("missing permission knowledge:read")
    await _load_base(db, principal.tenant_id, base_id)

    source_ids = (
        (
            await db.execute(
                select(KnowledgeSource.id).where(KnowledgeSource.knowledge_base_id == base_id)
            )
        )
        .scalars()
        .all()
    )
    conditions = [
        Document.tenant_id == principal.tenant_id,
        Document.source_id.in_(source_ids) if source_ids else Document.id.is_(None),
        Document.deleted_at.is_(None),
    ]
    total = (
        await db.execute(select(func.count()).select_from(Document).where(*conditions))
    ).scalar_one()
    rows = (
        (
            await db.execute(
                select(Document)
                .where(*conditions)
                .order_by(Document.created_at.desc())
                .limit(pagination.limit)
                .offset(pagination.offset)
            )
        )
        .scalars()
        .all()
    )
    return Page[DocumentPublic](
        items=[DocumentPublic.model_validate(row) for row in rows],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.get("/documents/{document_id}/chunks", response_model=list[ChunkPublic])
async def list_chunks(
    document_id: uuid.UUID, principal: TenantPrincipal, db: DbSession
) -> list[ChunkPublic]:
    if not principal.can("knowledge:read"):
        raise Forbidden("missing permission knowledge:read")

    rows = (
        (
            await db.execute(
                select(DocumentChunk)
                .where(
                    DocumentChunk.document_id == document_id,
                    DocumentChunk.tenant_id == principal.tenant_id,
                )
                .order_by(DocumentChunk.ordinal)
            )
        )
        .scalars()
        .all()
    )
    return [ChunkPublic.model_validate(row) for row in rows]
